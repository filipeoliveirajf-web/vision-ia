"""IA pela rede (D3): um servidor de IA atende as câmeras de outro servidor.

Encaixe: todo pedido de IA do servidor (detector, Vision Face, leitura de placas, veículos, medição de capacidade)
passa por um "processo de IA" (``processo.AIProcess``). Com IA remota configurada (``funcoes.ia_remota``), esse
processo é um ``IARemota``: a mesma interface, falando pela rede com o servidor de IA. Nada mais muda nas câmeras.

Segurança:
* TLS 1.3 com certificado dos dois lados, emitidos pela Central em que os dois servidores estão registrados.
  O servidor de IA exige certificado de cliente da autoridade da Central; o servidor de vídeo confere o certificado
  do servidor de IA contra a mesma autoridade (assinatura direta, validade e identificador) e guarda o
  identificador na primeira conexão: um outro computador no mesmo endereço é recusado.
* Só servidores **autorizados no servidor de IA** são atendidos. Um servidor novo aparece em "Pedidos de acesso"
  até o administrador autorizar.
* Nada de pickle pela rede: as mensagens são JSON com marcação de tipos e os vetores vão como bytes crus com tipo
  numérico e formato conferidos. Só as funções da lista do processo de IA podem ser pedidas; caminhos de arquivo
  viram nomes relativos e são resolvidos (e conferidos) dentro das pastas do servidor de IA.

O servidor de IA decide como usa o próprio hardware: placas, sessões, lote e núcleos vêm do plano DELE
(``runtime.plan``), não do servidor de vídeo. Motores iguais pedidos por mais de um servidor de vídeo são
compartilhados (as imagens dos dois entram nos mesmos lotes).

Se a IA remota cair (rede, servidor de IA desligado ou reiniciando): o ao vivo, a gravação e os eventos continuam;
as análises daquele momento são puladas (``IAIndisponivel``) e a conexão é refeita com espera crescente,
recarregando os modelos, exatamente como no reinício do processo de IA local.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import shutil
import socket
import ssl
import struct
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .. import config
from .engine import IAIndisponivel, SessionInfo, SessionSpec

log = logging.getLogger("vms.ia.rede")

VERSAO_PROTOCOLO = 1
HB_INTERVALO = 1.0            # sinal de vida nos dois sentidos
HB_PERDIDO = 10.0             # sem sinal do servidor de IA = conexão perdida (refaz)
CLIENTE_MUDO = 30.0           # servidor de IA: cliente sem mandar nada há tanto tempo = conexão morta
TEMPO_CONEXAO = 8.0
TEMPO_ENVIO = 30.0
CARGA_MAX = 900.0             # carregar um modelo no servidor de IA (TensorRT pode levar minutos na 1ª vez)
ESPERAS = (1, 2, 5, 10, 30, 60)
JSON_MAX = 16 * 2**20
VETOR_MAX = 700 * 2**20
VETORES_MAX = 4096
PROFUNDIDADE_MAX = 64
CACHE_VEICULOS = 10           # modelos de veículos recebidos guardados no servidor de IA
PEDIDOS_MAX = 50
ESPERA_PENDENTE = 10.0        # aguardando autorização no servidor de IA: tenta de novo a cada 10 s

# Funções que o servidor de vídeo pode pedir (as mesmas do processo de IA local)
CHAMADAS = ("placas.iniciar", "placas.ler", "placas.metricas", "veiculos.rodar", "veiculos.esquecer",
            "capacidade.medir")
_TIPOS_NUM = set("biuf")


class ErroProtocolo(Exception):
    pass


class _FaltaModelo(Exception):
    """Servidor de IA sem o modelo de veículos pedido: o servidor de vídeo manda os arquivos e repete."""


# ------------------------------------------------------------------ codificação (sem pickle)
def _plate_cls():
    from .plates import PlateRead

    return PlateRead


def empacotar(obj) -> tuple[bytes, list]:
    """Objeto -> (JSON, vetores crus). Tipos aceitos: None, bool, int, float, str, list, tuple, dict, bytes,
    numpy (vetor ou número), SessionInfo e PlateRead. Qualquer outro tipo é erro (nada de objetos arbitrários)."""
    bufs: list = []

    def enc(o, d=0):
        if d > PROFUNDIDADE_MAX:
            raise ErroProtocolo("estrutura funda demais")
        if o is None or isinstance(o, (bool, str)):
            return o
        if isinstance(o, (int, float)) and not isinstance(o, bool):
            return o
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            if o.dtype.kind not in _TIPOS_NUM or o.dtype.hasobject:
                raise ErroProtocolo(f"tipo de vetor não aceito: {o.dtype}")
            a = np.ascontiguousarray(o)
            bufs.append(memoryview(a.reshape(-1).view(np.uint8)) if a.nbytes else b"")
            return {"a": [len(bufs) - 1, list(a.shape), a.dtype.str]}
        if isinstance(o, (bytes, bytearray, memoryview)):
            bufs.append(bytes(o))
            return {"b": len(bufs) - 1}
        if isinstance(o, list):
            return [enc(x, d + 1) for x in o]
        if isinstance(o, tuple):
            return {"t": [enc(x, d + 1) for x in o]}
        if isinstance(o, dict):
            return {"d": [[enc(k, d + 1), enc(v, d + 1)] for k, v in o.items()]}
        if isinstance(o, SessionInfo):
            return {"si": enc(o.__getstate__(), d + 1)}
        if type(o).__name__ == "PlateRead":
            return {"pr": enc(asdict(o), d + 1)}
        raise ErroProtocolo(f"tipo não aceito na IA pela rede: {type(o).__name__}")

    texto = json.dumps(enc(obj), separators=(",", ":")).encode()
    return texto, bufs


def desempacotar(texto: bytes, bufs: list):
    def dec(o, d=0):
        if d > PROFUNDIDADE_MAX:
            raise ErroProtocolo("estrutura funda demais")
        if o is None or isinstance(o, (bool, int, float, str)):
            return o
        if isinstance(o, list):
            return [dec(x, d + 1) for x in o]
        if not isinstance(o, dict) or len(o) != 1:
            raise ErroProtocolo("mensagem malformada")
        (tag, v), = o.items()
        if tag == "t":
            return tuple(dec(x, d + 1) for x in v)
        if tag == "d":
            out = {}
            for kv in v:
                k = dec(kv[0], d + 1)
                if not isinstance(k, (str, int, float, bool, type(None), tuple)):
                    raise ErroProtocolo("chave inválida")
                out[k] = dec(kv[1], d + 1)
            return out
        if tag == "a":
            i, shape, dt = v
            dtype = np.dtype(str(dt))
            if dtype.kind not in _TIPOS_NUM or dtype.hasobject:
                raise ErroProtocolo(f"tipo de vetor não aceito: {dt}")
            shape = tuple(int(s) for s in shape)
            if any(s < 0 for s in shape) or len(shape) > 8:
                raise ErroProtocolo("formato de vetor inválido")
            raw = bufs[int(i)]
            if int(np.prod(shape, dtype=np.int64)) * dtype.itemsize != len(raw):
                raise ErroProtocolo("tamanho do vetor não confere")
            return np.frombuffer(raw, dtype).reshape(shape).copy() if len(raw) else np.zeros(shape, dtype)
        if tag == "b":
            return bytes(bufs[int(v)])
        if tag == "si":
            st = dec(v, d + 1)
            info = SessionInfo.__new__(SessionInfo)
            info.__setstate__(tuple(st))
            return info
        if tag == "pr":
            f = dec(v, d + 1)
            cls = _plate_cls()
            return cls(text=str(f["text"]), confidence=float(f["confidence"]), box=np.asarray(f["box"]),
                       valid_br=bool(f["valid_br"]), det_score=float(f.get("det_score", 0.0)))
        raise ErroProtocolo(f"marca desconhecida: {tag}")

    return dec(json.loads(texto))


def _quadro(obj) -> list:
    """Mensagem -> pedaços de bytes: [cabeçalho (tamanhos) + JSON, vetor 1, vetor 2…]."""
    texto, bufs = empacotar(obj)
    if len(texto) > JSON_MAX or len(bufs) > VETORES_MAX:
        raise ErroProtocolo("mensagem grande demais")
    cab = [struct.pack(">II", len(texto), len(bufs))]
    for b in bufs:
        if len(b) > VETOR_MAX:
            raise ErroProtocolo("vetor grande demais")
        cab.append(struct.pack(">Q", len(b)))
    return [b"".join(cab) + texto] + [b for b in bufs if len(b)]


class _Montador:
    """Junta os bytes recebidos em mensagens inteiras (com os limites de tamanho conferidos antes de alocar)."""

    def __init__(self):
        self.buf = bytearray()
        self.total = 0                 # tamanho da mensagem em montagem (0 = ainda não se sabe)

    def alimentar(self, dados) -> list:
        self.buf += dados
        prontas = []
        while True:
            if not self.total:
                if len(self.buf) < 8:
                    break
                n, nb = struct.unpack_from(">II", self.buf, 0)
                if n > JSON_MAX or nb > VETORES_MAX:
                    raise ErroProtocolo("mensagem grande demais")
                if len(self.buf) < 8 + 8 * nb:
                    break
                tams = struct.unpack_from(f">{nb}Q", self.buf, 8) if nb else ()
                if any(t > VETOR_MAX for t in tams):
                    raise ErroProtocolo("vetor grande demais")
                self.total, self._n, self._tams = 8 + 8 * nb + n + sum(tams), n, tams
            if len(self.buf) < self.total:
                break
            mv = memoryview(self.buf)
            pos = 8 + 8 * len(self._tams)
            texto = bytes(mv[pos:pos + self._n])
            pos += self._n
            bufs = []
            for t in self._tams:
                bufs.append(bytes(mv[pos:pos + t]))
                pos += t
            mv.release()
            del self.buf[:self.total]
            self.total = 0
            prontas.append(desempacotar(texto, bufs))
        return prontas


class Canal:
    """Conexão TLS por memória: a criptografia fica num objeto protegido por trava e o soquete é lido e escrito
    fora dela. Assim uma thread lê enquanto outras escrevem, sem disputar o estado do TLS (com o soquete TLS comum,
    ler e escrever ao mesmo tempo derrubava a conexão de vez em quando sob carga) e sem travar uma ponta esperando
    a outra: quem envia não segura a trava do TLS enquanto o soquete espera a rede."""

    PEDACO = 1 << 20

    def __init__(self, cru: socket.socket, ctx: ssl.SSLContext, servidor: bool):
        self.cru = cru
        self.entra, self.sai = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = ctx.wrap_bio(self.entra, self.sai, server_side=servidor)
        self.trava_tls = threading.Lock()
        self.trava_envio = threading.Lock()
        self.montador = _Montador()
        self.prontas: deque = deque()
        self.recebidos = 0

    def aperto_tls(self):
        while True:
            try:
                self.tls.do_handshake()
                break
            except ssl.SSLWantReadError:
                pendente = self.sai.read()
                if pendente:
                    self.cru.sendall(pendente)
                dados = self.cru.recv(65536)
                if not dados:
                    raise ConnectionError("conexão fechada durante o aperto de mão TLS")
                self.entra.write(dados)
        pendente = self.sai.read()
        if pendente:
            self.cru.sendall(pendente)
        # A última leitura do aperto de mão pode ter trazido junto a primeira mensagem do outro lado (o olá): ela
        # já está no TLS e não vai chegar de novo pelo soquete. Sem isto, as duas pontas ficavam esperando.
        if self.entra.pending:
            self._decifrar(b"")

    def der_par(self) -> bytes | None:
        return self.tls.getpeercert(binary_form=True)

    def enviar(self, obj):
        partes = _quadro(obj)
        with self.trava_envio:
            for parte in partes:
                mv = memoryview(parte)
                for i in range(0, len(mv), self.PEDACO):
                    with self.trava_tls:
                        self.tls.write(mv[i:i + self.PEDACO])
                        cifrado = self.sai.read()
                    self.cru.sendall(cifrado)

    def _ler_rede(self):
        dados = self.cru.recv(256 * 1024)
        if not dados:
            raise ConnectionError("conexão fechada pelo outro lado")
        self.recebidos += len(dados)
        self._decifrar(dados)

    def _decifrar(self, dados: bytes):
        claro = bytearray()
        with self.trava_tls:
            if dados:
                self.entra.write(dados)
            while True:
                try:
                    pedaco = self.tls.read(4 * 2**20)
                except ssl.SSLWantReadError:
                    break
                except ssl.SSLZeroReturnError:
                    raise ConnectionError("conexão encerrada pelo outro lado") from None
                if not pedaco:
                    break
                claro += pedaco
        # O que o TLS tiver para responder (raro: mensagens do próprio TLS 1.3) sai junto do próximo envio
        if claro:
            self.prontas.extend(self.montador.alimentar(claro))

    def receber(self, parar=None):
        """Próxima mensagem. Sem `parar`, tempo esgotado é erro; com `parar`, espera até parar() dizer que chega."""
        while not self.prontas:
            try:
                self._ler_rede()
            except TimeoutError:
                if parar is None:
                    raise ConnectionError("tempo esgotado esperando o outro lado") from None
                if parar():
                    raise ConnectionError("conexão encerrada") from None
        return self.prontas.popleft()

    def fechar(self):
        try:
            self.cru.close()
        except OSError:
            pass


# ------------------------------------------------------------------ menos bytes pela rede (sem perda)
FUNDO = 114   # cor da borda que o detector põe em volta da imagem (letterbox)


def recortar(blob):
    """Imagem do detector (1, 3, N, N) em 8 bits: manda só a parte com imagem; a borda lisa é refeita lá.
    Numa câmera 16:9 a análise cai de 1,2 MB para 0,7 MB. Sem perda: o resultado é idêntico."""
    if not (isinstance(blob, np.ndarray) and blob.dtype == np.uint8 and blob.ndim == 4 and blob.shape[0] == 1):
        return blob
    linhas = np.flatnonzero((blob[0] != FUNDO).any(axis=(0, 2)))
    colunas = np.flatnonzero((blob[0] != FUNDO).any(axis=(0, 1)))
    h = int(linhas[-1]) + 1 if len(linhas) else 0
    w = int(colunas[-1]) + 1 if len(colunas) else 0
    if h * w >= blob.shape[2] * blob.shape[3] * 0.9:
        return blob
    return {"recorte": np.ascontiguousarray(blob[:, :, :h, :w]), "forma": list(blob.shape), "fundo": FUNDO}


def completar(args):
    if not isinstance(args, dict) or "recorte" not in args:
        return args
    forma = tuple(int(x) for x in args["forma"])
    parte = args["recorte"]
    if len(forma) != 4 or parte.ndim != 4 or any(a > b for a, b in zip(parte.shape, forma)) or parte.dtype != np.uint8:
        raise ErroProtocolo("recorte inválido")
    blob = np.full(forma, int(args.get("fundo", FUNDO)) & 255, np.uint8)
    blob[:, :, :parte.shape[2], :parte.shape[3]] = parte
    return blob


# ------------------------------------------------------------------ certificados (os da Central)
def _arquivos():
    from .. import agente

    if not agente.registrado():
        raise IAIndisponivel("IA pela rede precisa dos dois servidores registrados na mesma Central de "
                             "Infraestrutura (Manutenção > Central)")
    return agente.CHAVE, agente.CERT, agente.AC


def _base_ctx(lado) -> ssl.SSLContext:
    ctx = ssl.SSLContext(lado)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3   # os dois lados são Vision IA: só TLS 1.3 (sem renegociação)
    chave, cert, _ = _arquivos()
    ctx.load_cert_chain(str(cert), str(chave))
    return ctx


def ctx_servidor() -> ssl.SSLContext:
    ctx = _base_ctx(ssl.PROTOCOL_TLS_SERVER)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=str(_arquivos()[2]))
    return ctx


def ctx_cliente() -> ssl.SSLContext:
    ctx = _base_ctx(ssl.PROTOCOL_TLS_CLIENT)
    # O certificado do servidor de IA é de servidor registrado (uso "cliente", emitido pela Central para o canal
    # do agente): a validação padrão do TLS o recusaria pelo uso. Ele é conferido logo abaixo, à mão, contra a
    # mesma autoridade (verificar_par) — a conexão não é usada antes disso.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def uid_do_cert(cert) -> str:
    from cryptography.x509.oid import NameOID

    attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    return str(attrs[0].value) if attrs else ""


def verificar_par(der: bytes | None) -> str:
    """Confere o certificado do servidor de IA: emitido pela autoridade da Central deste servidor e dentro da
    validade. Devolve o identificador (uid) dele."""
    from cryptography import x509

    if not der:
        raise ErroProtocolo("o servidor de IA não apresentou certificado")
    cert = x509.load_der_x509_certificate(der)
    ac = x509.load_pem_x509_certificate(_arquivos()[2].read_bytes())
    try:
        cert.verify_directly_issued_by(ac)
    except Exception:  # noqa: BLE001 - assinatura, emissor ou algoritmo
        raise ErroProtocolo("certificado do servidor de IA não foi emitido pela Central deste servidor "
                            "(os dois precisam estar registrados na mesma Central)") from None
    agora = time.time()
    if not cert.not_valid_before_utc.timestamp() - 300 <= agora <= cert.not_valid_after_utc.timestamp():
        raise ErroProtocolo("certificado do servidor de IA fora da validade")
    uid = uid_do_cert(cert)
    if not uid:
        raise ErroProtocolo("certificado do servidor de IA sem identificador")
    return uid


# ------------------------------------------------------------------ caminhos
def _raizes() -> dict[str, Path]:
    return {"@modelos": config.MODELS_DIR, "@dados": config.DATA_DIR}


def caminho_relativo(caminho: str) -> str:
    """Caminho local -> nome relativo às pastas do servidor ('@modelos/...'): o outro computador tem as suas."""
    p = Path(caminho).resolve()
    for nome, raiz in _raizes().items():
        try:
            return nome + "/" + p.relative_to(raiz.resolve()).as_posix()
        except ValueError:
            continue
    raise ErroProtocolo(f"arquivo fora das pastas do servidor: {caminho}")


def resolver(rel: str) -> Path:
    """Nome relativo -> caminho dentro das pastas DESTE servidor (recusa '..', absolutos e o que escape delas)."""
    raiz_nome, _, resto = str(rel).partition("/")
    raiz = _raizes().get(raiz_nome)
    if raiz is None or not resto or "\\" in resto or any(x in ("", ".", "..") for x in resto.split("/")):
        raise PermissionError(f"caminho não permitido: {rel}")
    p = (raiz / resto).resolve()
    if raiz.resolve() not in p.parents:
        raise PermissionError(f"caminho não permitido: {rel}")
    return p


def _nome_simples(nome) -> str:
    n = str(nome)
    if not n or "/" in n or "\\" in n or n in (".", "..") or ":" in n:
        raise PermissionError(f"nome de modelo inválido: {n}")
    return n


# ------------------------------------------------------------------ autorizações (no servidor de IA)
def _ler_json(chave: str) -> dict:
    from .. import db

    r = db.one("SELECT value FROM settings WHERE key = ?", (chave,))
    try:
        v = json.loads(r["value"]) if r else {}
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def _gravar_json(chave: str, valor: dict):
    from .. import db

    db.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (chave, json.dumps(valor, ensure_ascii=False)))


_auth_lock = threading.Lock()


def autorizados() -> dict:
    return _ler_json("ia_rede:autorizados")


def pedidos() -> dict:
    return _ler_json("ia_rede:pedidos")


def _anotar_pedido(uid: str, nome: str, ip: str):
    with _auth_lock:
        p = pedidos()
        item = p.get(uid) or {"primeiro": time.time(), "tentativas": 0}
        item.update(nome=nome[:120], ip=ip, ultimo=time.time(), tentativas=int(item.get("tentativas", 0)) + 1)
        p[uid] = item
        if len(p) > PEDIDOS_MAX:   # guarda só os mais recentes
            p = dict(sorted(p.items(), key=lambda kv: kv[1].get("ultimo", 0), reverse=True)[:PEDIDOS_MAX])
        _gravar_json("ia_rede:pedidos", p)


def autorizar(uid: str, por: str) -> dict:
    with _auth_lock:
        p = pedidos()
        item = p.pop(uid, None)
        if item is None:
            raise KeyError(uid)
        a = autorizados()
        a[uid] = {"nome": item.get("nome", ""), "ip": item.get("ip", ""), "desde": time.time(), "por": por}
        _gravar_json("ia_rede:autorizados", a)
        _gravar_json("ia_rede:pedidos", p)
        return a[uid]


def recusar(uid: str) -> bool:
    with _auth_lock:
        p = pedidos()
        ok = p.pop(uid, None) is not None
        _gravar_json("ia_rede:pedidos", p)
        return ok


def revogar(uid: str) -> bool:
    with _auth_lock:
        a = autorizados()
        ok = a.pop(uid, None) is not None
        _gravar_json("ia_rede:autorizados", a)
    if ok and _servidor is not None:
        _servidor.derrubar(uid)   # para de atender na hora
    return ok


# ------------------------------------------------------------------ servidor de IA
def _plano() -> dict:
    from .runtime import plan

    p = plan()
    return {"acelerador": p.accelerator, "placas": list(p.devices), "sessoes": p.workers, "nucleos": p.threads,
            "lote": p.max_batch, "leitores_placas": p.plate_workers}


def _reescrever_motor(payload: dict) -> tuple[tuple, dict]:
    """Pedido de motor do servidor de vídeo -> motor com o plano DESTE servidor. Devolve (chave, parâmetros)."""
    from .runtime import plan

    spec = payload.get("spec") or {}
    fab = spec.get("factory")
    kw = dict(spec.get("kwargs") or {})
    base = {"name": str(payload.get("name", ""))[:60], "outputs": "all" if payload.get("outputs") == "all" else "first",
            "float32": bool(payload.get("float32")),
            "batched": payload.get("batched") if payload.get("batched") in (True, False, "auto") else True}
    if fab == "runtime.session":
        p = plan()
        modelo = _nome_simples(kw.get("model_file"))
        if not (config.MODELS_DIR / modelo).exists():
            raise FileNotFoundError(f"o modelo {modelo} não existe no servidor de IA (versões diferentes?)")
        devs = p.devices or [None]
        nova = SessionSpec("runtime.session", {"model_file": modelo, "threads": p.threads}, devs)
        lote = p.max_batch if int(payload.get("max_batch") or 1) > 1 else 1
        params = base | {"spec": nova, "workers": p.workers, "max_batch": lote}
    elif fab == "face.sessao":
        from ..face import hardware

        modelo = _nome_simples(kw.get("model"))
        if not (config.MODELS_DIR / modelo).exists():
            raise FileNotFoundError(f"o modelo {modelo} não existe no servidor de IA")
        pedido = (kw.get("choice") or {}).get("requested", "auto")
        escolha = hardware.choose({"backend": "cpu" if pedido == "cpu" else "auto", "cpu_fallback": True})
        cpu = os.cpu_count() or 2
        if escolha.backend == "cpu":
            workers = max(1, min(4, cpu // 4))
            threads = max(1, min(4, cpu // (2 * workers)))
        else:
            workers, threads = len(escolha.devices) + 1, 2
        nova = SessionSpec("face.sessao", {"model": modelo, "choice": escolha, "threads": threads},
                           devices=list(escolha.devices) or [None])
        params = base | {"spec": nova, "workers": workers, "max_batch": max(1, int(payload.get("max_batch") or 1))}
    else:
        raise PermissionError(f"fábrica de sessão não permitida: {fab}")
    s = params["spec"]
    chave = (params["name"], s.factory, json.dumps({k: (v if k != "choice" else asdict(v)) for k, v in s.kwargs.items()},
                                                     sort_keys=True, default=str),
             tuple(s.devices), params["outputs"], params["float32"], str(params["batched"]), params["workers"],
             params["max_batch"])
    return chave, params


class _Compartilhados:
    """Motores no servidor de IA, compartilhados entre os servidores de vídeo que pedem o mesmo."""

    def __init__(self):
        self.lock = threading.Lock()
        self.motores: dict[tuple, list] = {}    # chave -> [motor, contagem]

    def pegar(self, chave: tuple, params: dict):
        from .engine import motor

        with self.lock:
            item = self.motores.get(chave)
            if item is not None:
                item[1] += 1
                return item[0]
        eng = motor(params["name"], params["spec"], params["outputs"], params["float32"], params["workers"],
                    params["max_batch"], params["batched"])
        with self.lock:
            item = self.motores.get(chave)
            if item is not None:      # outro pedido criou ao mesmo tempo: usa aquele
                item[1] += 1
                novo_sobra = eng
            else:
                self.motores[chave] = item = [eng, 1]
                novo_sobra = None
        if novo_sobra is not None:
            novo_sobra.close()
        return item[0]

    def soltar(self, chave: tuple):
        with self.lock:
            item = self.motores.get(chave)
            if item is None:
                return
            item[1] -= 1
            if item[1] > 0:
                return
            del self.motores[chave]
        try:
            item[0].close()
        except Exception:
            log.exception("IA pela rede: falha ao fechar motor")

    def fechar_todos(self):
        with self.lock:
            itens, self.motores = list(self.motores.values()), {}
        for eng, _ in itens:
            try:
                eng.close()
            except Exception:  # noqa: BLE001
                pass


def _pasta_veiculos_recebidos() -> Path:
    return config.DATA_DIR / "ia_rede" / "veiculos"


def _chamar_local(nome: str, *args, timeout: float = 120.0):
    """Função da lista no próprio servidor de IA (no processo de IA dele, ou no próprio servidor)."""
    from . import processo

    if processo.externo():
        return processo.call(nome, *args, timeout=timeout)
    import importlib

    from .trabalhador import CALLS

    mod, fn = CALLS[nome]
    return getattr(importlib.import_module(mod), fn)(*args)


class _Sessao:
    """Uma conexão de um servidor de vídeo."""

    def __init__(self, servidor: ServidorIA, canal: Canal, ip: str, uid: str, nome: str):
        self.srv, self.canal, self.ip, self.uid, self.nome = servidor, canal, ip, uid, nome
        self.alvos: dict[int, tuple] = {}         # tid do cliente -> (chave, motor)
        self.alvos_lock = threading.Lock()
        self.fim = threading.Event()
        self.ultimo = time.monotonic()
        self.desde = time.time()
        self.pedidos = 0
        self.bytes_in = 0
        self.execs = ThreadPoolExecutor(48, thread_name_prefix="ia-rede-pedido")
        self.cargas = ThreadPoolExecutor(2, thread_name_prefix="ia-rede-carga")
        self._taxa: deque = deque(maxlen=4000)

    def mandar(self, msg):
        if self.fim.is_set():
            return
        try:
            self.canal.enviar(msg)
        except (OSError, ErroProtocolo, ValueError, ssl.SSLError) as e:
            log.warning("IA pela rede: falha ao responder %s (%s): %s", self.nome, self.ip, e)
            self.encerrar()

    def encerrar(self):
        if self.fim.is_set():
            return
        self.fim.set()
        self.canal.fechar()
        with self.alvos_lock:
            alvos, self.alvos = list(self.alvos.values()), {}
        for chave, _ in alvos:
            self.srv.motores.soltar(chave)
        self.execs.shutdown(wait=False, cancel_futures=True)
        self.cargas.shutdown(wait=False, cancel_futures=True)

    def rodar(self):
        threading.Thread(target=self._sinal, name="ia-rede-sinal", daemon=True).start()
        try:
            while not self.fim.is_set():
                msg = self.canal.receber(parar=lambda: self.fim.is_set() or
                                         time.monotonic() - self.ultimo > CLIENTE_MUDO)
                self.ultimo = time.monotonic()
                self._tratar(msg)
        except (ConnectionError, OSError, ErroProtocolo, ValueError, KeyError, IndexError, TypeError, ssl.SSLError) as e:
            if not self.fim.is_set():
                log.info("IA pela rede: %s (%s) desconectou: %s", self.nome, self.ip, e)
        finally:
            self.encerrar()

    def _tratar(self, msg):
        op = msg[0]
        if op == "hb":
            return
        if op == "unload":
            with self.alvos_lock:
                item = self.alvos.pop(int(msg[2]), None)
            if item is not None:
                self.srv.motores.soltar(item[0])
            return
        rid = int(msg[1])
        self.pedidos += 1
        if op == "infer":
            with self.alvos_lock:
                item = self.alvos.get(int(msg[2]))
            if item is None:
                self.mandar(("unavail", rid, "modelo sendo carregado no servidor de IA"))
                return
            self.execs.submit(self._inferir, rid, item[1], completar(msg[3]), float(msg[4]) if len(msg) > 4 else 120.0)
        elif op == "load":
            self.cargas.submit(self._carregar, rid, int(msg[2]), msg[3])
        elif op == "call":
            self.execs.submit(self._chamar, rid, str(msg[2]), msg[3])
        elif op == "files":
            self.cargas.submit(self._receber_arquivos, rid, msg[2])
        else:
            self.mandar(("err", rid, f"operação desconhecida: {op}"))

    def _responder_erro(self, rid, e: BaseException):
        if isinstance(e, IAIndisponivel):
            self.mandar(("unavail", rid, f"servidor de IA: {e}"))
        elif isinstance(e, _FaltaModelo):
            self.mandar(("missing", rid, str(e)))
        else:
            self.mandar(("err", rid, f"{type(e).__name__}: {e}"[:1000]))

    def _inferir(self, rid, eng, blob, timeout):
        try:
            res = eng.infer(blob, timeout=timeout)
            self._taxa.append(time.monotonic())
            self.mandar(("ok", rid, res))
        except BaseException as e:  # noqa: BLE001
            self._responder_erro(rid, e)

    def _carregar(self, rid, tid, args):
        try:
            kind, payload = args
            if kind != "engine":
                raise ValueError(f"tipo desconhecido: {kind}")
            chave, params = _reescrever_motor(payload)
            eng = self.srv.motores.pegar(chave, params)
            with self.alvos_lock:
                antigo = self.alvos.get(tid)
                self.alvos[tid] = (chave, eng)
            if antigo is not None:
                self.srv.motores.soltar(antigo[0])
            if self.fim.is_set():
                self.srv.motores.soltar(chave)
                return
            log.info("IA pela rede: motor %s carregado para %s (%s)", params["name"], self.nome, self.ip)
            s0 = eng.sessions[0]
            info = s0 if isinstance(s0, SessionInfo) else SessionInfo.of(s0)
            self.mandar(("ok", rid, {"info": info, "max_batch": int(eng.max_batch)}))
        except BaseException as e:  # noqa: BLE001
            log.warning("IA pela rede: falha ao carregar motor para %s: %s", self.nome, e)
            self._responder_erro(rid, e)

    def _chamar(self, rid, nome, args):
        try:
            if nome not in CHAMADAS:
                raise PermissionError(f"função não permitida: {nome}")
            args = tuple(args)
            if nome.startswith("placas."):
                from ..analytics import AIService

                svc = AIService.plates()
                res = (svc.provider if nome == "placas.iniciar" else
                       svc.read(*args) if nome == "placas.ler" else svc.metrics())
            elif nome in ("veiculos.rodar", "veiculos.esquecer"):
                pasta = self._pasta_veiculo(args[0])
                if nome == "veiculos.esquecer":
                    from . import processo

                    if processo.externo():
                        processo.call_all("veiculos.esquecer", str(pasta))
                        res = True
                    else:
                        res = _chamar_local(nome, str(pasta))
                else:
                    res = _chamar_local(nome, str(pasta), list(args[1]), timeout=CARGA_MAX)
            else:   # capacidade.medir: com o plano deste servidor
                params = dict(args[0])
                p = _plano()
                params.update(model_file=_nome_simples(params.get("model_file")), devices=p["placas"] or [None],
                              workers=p["sessoes"], threads=p["nucleos"],
                              lotes=[b for b in (params.get("lotes") or [1]) if isinstance(b, int) and b <= max(1, p["lote"])] or [1])
                res = _chamar_local(nome, params, timeout=600) | {"acelerador": p["acelerador"]}
            self.mandar(("ok", rid, res))
        except BaseException as e:  # noqa: BLE001
            self._responder_erro(rid, e)

    @staticmethod
    def _pasta_veiculo(ref) -> Path:
        sha = str((ref or {}).get("sha", "")) if isinstance(ref, dict) else ""
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise PermissionError("modelo de veículos sem identificação")
        pasta = _pasta_veiculos_recebidos() / sha
        if not (pasta / "model.onnx").exists():
            raise _FaltaModelo(sha)
        try:
            os.utime(pasta)   # usado agora: o último a sair do cache
        except OSError:
            pass
        return pasta

    def _receber_arquivos(self, rid, dados):
        """Modelo de veículos que o servidor de IA ainda não tem: confere o SHA-256 e guarda (cache limitado)."""
        try:
            sha = str(dados["sha"])
            arquivos = dados["arquivos"]
            if len(sha) != 64 or set(arquivos) - {"manifest.json", "model.onnx"} or "model.onnx" not in arquivos:
                raise PermissionError("pacote de modelo inválido")
            if hashlib.sha256(arquivos["model.onnx"]).hexdigest() != sha:
                raise PermissionError("SHA-256 do modelo recebido não confere")
            json.loads(arquivos.get("manifest.json", b"{}"))
            raiz = _pasta_veiculos_recebidos()
            raiz.mkdir(parents=True, exist_ok=True)
            destino = raiz / sha
            if not (destino / "model.onnx").exists():
                tmp = raiz / f".{sha}.{os.getpid()}.{rid}"
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir()
                for n, b in arquivos.items():
                    (tmp / n).write_bytes(b)
                try:
                    tmp.rename(destino)
                except OSError:
                    shutil.rmtree(tmp, ignore_errors=True)   # outro pedido gravou o mesmo ao mesmo tempo
            pastas = sorted((p for p in raiz.iterdir() if p.is_dir() and not p.name.startswith(".")),
                            key=lambda p: p.stat().st_mtime, reverse=True)
            for velha in pastas[CACHE_VEICULOS:]:
                shutil.rmtree(velha, ignore_errors=True)
            log.info("IA pela rede: modelo de veículos %s recebido de %s", sha[:12], self.nome)
            self.mandar(("ok", rid, True))
        except BaseException as e:  # noqa: BLE001
            self._responder_erro(rid, e)

    def _sinal(self):
        from . import processo

        while not self.fim.wait(HB_INTERVALO):
            with self.alvos_lock:
                alvos = dict(self.alvos)
            motores = {}
            for tid, (_, eng) in alvos.items():
                try:
                    motores[tid] = eng.metrics()
                except Exception:  # noqa: BLE001
                    pass
            st = processo.status() if processo.externo() else None
            self.mandar(("hb", {"engines": motores, "estado": (st or {}).get("state", "ok"),
                                "detalhe": (st or {}).get("detail", "")}))

    def resumo(self) -> dict:
        agora = time.monotonic()
        recentes = sum(1 for t in list(self._taxa) if agora - t <= 10)
        return {"uid": self.uid, "nome": self.nome, "ip": self.ip, "desde": self.desde, "modelos": len(self.alvos),
                "analises_por_s": round(recentes / 10, 1), "pedidos": self.pedidos}


class ServidorIA:
    """Escuta na porta da IA pela rede e atende os servidores de vídeo autorizados."""

    def __init__(self, porta: int, host: str = "0.0.0.0"):
        self.porta, self.host = porta, host
        self.motores = _Compartilhados()
        self.sessoes: dict[int, _Sessao] = {}
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self.sock: socket.socket | None = None
        self.erro = ""
        self.parar = threading.Event()
        self.recusas: deque = deque(maxlen=50)

    def iniciar(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", 0) or socket.SO_REUSEADDR, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.porta))
        s.listen(64)
        s.settimeout(1.0)
        self.sock = s
        threading.Thread(target=self._aceitar, name="ia-rede-escuta", daemon=True).start()
        log.info("IA pela rede: atendendo na porta %d", self.porta)

    def _aceitar(self):
        while not self.parar.is_set():
            try:
                cli, addr = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._atender, args=(cli, addr[0]), name="ia-rede-conexao", daemon=True).start()

    def _atender(self, cli: socket.socket, ip: str):
        canal = None
        try:
            cli.settimeout(TEMPO_CONEXAO)
            cli.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                ctx = ctx_servidor()
            except IAIndisponivel as e:
                self.erro = str(e)
                cli.close()
                return
            canal = Canal(cli, ctx, servidor=True)
            try:
                canal.aperto_tls()
            except (ssl.SSLError, OSError, ConnectionError) as e:
                self.recusas.appendleft({"ts": time.time(), "ip": ip, "motivo": f"TLS: {e}"[:200]})
                canal.fechar()
                canal = None
                return
            from cryptography import x509

            uid = uid_do_cert(x509.load_der_x509_certificate(canal.der_par()))
            ola = canal.receber()
            if not (isinstance(ola, dict) and ola.get("op") == "ola"):
                raise ErroProtocolo("esperava o olá")
            nome = str(ola.get("nome", ""))[:120] or uid
            from .. import server

            ident = server.identity()
            base = {"uid": ident["uid"], "nome": ident.get("name", ""), "versao": config.VERSION,
                    "protocolo": VERSAO_PROTOCOLO}
            if int(ola.get("protocolo", 0)) != VERSAO_PROTOCOLO:
                canal.enviar(base | {"ok": False, "erro": "versão do protocolo de IA diferente: atualize os dois "
                                                         "servidores para a mesma versão"})
                return
            from .. import funcoes

            if not funcoes.tem("ia_rede"):
                canal.enviar(base | {"ok": False, "erro": "este servidor não está atendendo a IA de outros"})
                return
            if uid not in autorizados():
                _anotar_pedido(uid, nome, ip)
                self.recusas.appendleft({"ts": time.time(), "ip": ip, "uid": uid, "nome": nome,
                                         "motivo": "aguardando autorização"})
                canal.enviar(base | {"ok": False, "pendente": True,
                                     "erro": f"este servidor ainda não foi autorizado no servidor de IA "
                                             f"{base['nome'] or base['uid']}: autorize em Manutenção > Funções "
                                             f"deste servidor > Pedidos de acesso (lá)"})
                return
            canal.enviar(base | {"ok": True, "plano": _plano()})
            cli.settimeout(5.0)
            sessao = _Sessao(self, canal, ip, uid, nome)
            sid = next(self.ids)
            with self.lock:
                self.sessoes[sid] = sessao
            log.info("IA pela rede: %s (%s) conectado", nome, ip)
            canal = None   # a sessão cuida dele daqui em diante
            try:
                sessao.rodar()
            finally:
                with self.lock:
                    self.sessoes.pop(sid, None)
        except (OSError, ErroProtocolo, ValueError, ConnectionError, KeyError, TypeError, ssl.SSLError) as e:
            log.info("IA pela rede: conexão de %s recusada: %s", ip, e)
        finally:
            if canal is not None:
                canal.fechar()

    def derrubar(self, uid: str):
        with self.lock:
            alvo = [s for s in self.sessoes.values() if s.uid == uid]
        for s in alvo:
            s.encerrar()

    def encerrar(self):
        self.parar.set()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        with self.lock:
            sessoes = list(self.sessoes.values())
        for s in sessoes:
            s.encerrar()
        self.motores.fechar_todos()

    def situacao(self) -> dict:
        with self.lock:
            sessoes = [s.resumo() for s in self.sessoes.values()]
        return {"porta": self.porta, "escutando": self.sock is not None and not self.parar.is_set(),
                "erro": self.erro, "conectados": sessoes, "recusas": list(self.recusas)[:20],
                "motores_compartilhados": len(self.motores.motores)}


_servidor: ServidorIA | None = None


def servir(porta: int) -> ServidorIA | None:
    """Liga o atendimento da IA pela rede (função ia_rede). Erro de porta ocupada fica na situação, sem derrubar."""
    global _servidor
    if _servidor is not None:
        return _servidor
    srv = ServidorIA(porta)
    try:
        srv.iniciar()
    except OSError as e:
        srv.erro = f"não foi possível abrir a porta {porta}: {e}"
        log.error("IA pela rede: %s", srv.erro)
    _servidor = srv
    return srv


def parar_servidor():
    global _servidor
    srv, _servidor = _servidor, None
    if srv is not None:
        srv.encerrar()


def situacao_servidor() -> dict | None:
    return _servidor.situacao() if _servidor is not None else None


# ------------------------------------------------------------------ cliente (no servidor de vídeo)
class _Recusado(ErroProtocolo):
    def __init__(self, msg: str, resp: dict):
        super().__init__(msg)
        self.resp = resp


def aperto(host: str, porta: int, fixado: str = ""):
    """Conecta, confere o servidor de IA e se apresenta. Devolve (canal, resposta, uid).
    _Recusado se o servidor de IA não atender (ainda não autorizado, função desligada, versão)."""
    from .. import server

    ctx = ctx_cliente()
    cru = socket.create_connection((host, porta), timeout=TEMPO_CONEXAO)
    canal = Canal(cru, ctx, servidor=False)
    try:
        cru.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        canal.aperto_tls()
        uid = verificar_par(canal.der_par())
        if fixado and fixado != uid:
            raise ErroProtocolo("o servidor neste endereço não é o servidor de IA conhecido (identificador "
                                "diferente). Se ele foi trocado de propósito, salve o endereço de novo em "
                                "Manutenção > Funções deste servidor")
        ident = server.identity()
        canal.enviar({"op": "ola", "protocolo": VERSAO_PROTOCOLO, "nome": ident.get("name", ""),
                      "versao": config.VERSION})
        resp = canal.receber()
        if not isinstance(resp, dict) or resp.get("uid") != uid:
            raise ErroProtocolo("resposta inválida do servidor de IA")
        if not resp.get("ok"):
            raise _Recusado(str(resp.get("erro") or "recusado pelo servidor de IA"),
                            {k: resp.get(k) for k in ("uid", "nome", "versao")} | {"pendente": bool(resp.get("pendente"))})
    except BaseException:
        canal.fechar()
        raise
    cru.settimeout(5.0)
    return canal, resp, uid


def testar(endereco: str) -> dict:
    """Teste de conexão pela tela (não guarda nada; um servidor novo vira pedido de acesso no servidor de IA)."""
    from .. import funcoes

    try:
        host, porta = funcoes.separar_endereco(endereco)
        canal, resp, uid = aperto(host, porta)
    except _Recusado as e:
        return {"ok": False, "erro": str(e), **e.resp}
    except (OSError, ErroProtocolo, ValueError, IAIndisponivel, ssl.SSLError, ConnectionError) as e:
        return {"ok": False, "erro": str(e) or type(e).__name__}
    canal.fechar()
    return {"ok": True, "uid": uid, "nome": resp.get("nome"), "versao": resp.get("versao"), "plano": resp.get("plano")}


class _Pendente:
    __slots__ = ("falta", "feito", "ok", "valor")

    def __init__(self):
        self.feito = threading.Event()
        self.ok = False
        self.valor = None
        self.falta = False


class IARemota:
    """Mesma interface do processo de IA local (processo.AIProcess), com as sessões num servidor de IA."""

    device = None

    def __init__(self, host: str, porta: int):
        from .processo import _Target

        self._Target = _Target
        self.host, self.porta = host, porta
        self.lock = threading.RLock()
        self.canal: Canal | None = None
        self.state = "parado"          # parado / iniciando / carregando / ok / reiniciando / falhou
        self.detail = ""
        self.targets: dict[int, object] = {}
        self.pending: dict[int, _Pendente] = {}
        self.ids = itertools.count(1)
        self.used_gpu = False
        self.restarts = 0
        self.quedas: deque = deque(maxlen=20)
        self.history: deque = deque(maxlen=30)
        self.next_try = 0.0
        self.tentativas = 0
        self.par: dict = {}            # o servidor de IA (uid, nome, versão, plano)
        self.hb: dict = {}
        self.ultimo_hb = 0.0
        self.desde = 0.0
        self.bytes_env = 0
        self._ger = 0
        self._parando = False
        self._vigia: threading.Thread | None = None
        self._sha_cache: dict[str, str] = {}

    @property
    def label(self) -> str:
        return f" remota ({self.host}:{self.porta})"

    # -------------------------------------------------------------- conexão
    def ensure(self):
        with self.lock:
            if self.state in ("ok", "iniciando", "carregando"):
                return
            if self.state in ("reiniciando", "falhou"):
                raise IAIndisponivel(f"IA remota indisponível: {self.detail}")
            self._parando = False
            self._garantir_vigia()
            try:
                self._conectar()
                self._recarregar()
                self.state = "ok"
            except Exception as e:  # noqa: BLE001
                self._caiu(str(e), falhou=True)
                raise IAIndisponivel(f"IA remota indisponível: {e}") from None

    def _garantir_vigia(self):
        if self._vigia is None or not self._vigia.is_alive():
            self._vigia = threading.Thread(target=self._vigiar, name="ia-remota-vigia", daemon=True)
            self._vigia.start()

    def _conectar(self):
        from .. import db

        self.state, self.detail = "iniciando", ""
        fixado = db.one("SELECT value FROM settings WHERE key = 'funcoes:ia_remota_uid'")
        fixado = fixado["value"] if fixado and fixado["value"] else ""
        try:
            canal, resp, uid = aperto(self.host, self.porta, fixado)
        except _Recusado as e:
            self.par = e.resp
            raise ErroProtocolo(str(e)) from None
        if not fixado:
            db.execute("INSERT INTO settings(key, value) VALUES ('funcoes:ia_remota_uid', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (uid,))
        self._ger += 1
        self.canal = canal
        self.par = {k: resp.get(k) for k in ("uid", "nome", "versao", "plano")} | {"pendente": False}
        self.ultimo_hb = time.monotonic()
        self.desde = time.time()
        self.tentativas = 0
        self.state = "carregando"
        threading.Thread(target=self._ler, args=(canal, self._ger), name="ia-remota-respostas", daemon=True).start()
        log.info("IA remota: conectado a %s (%s:%d), versão %s", resp.get("nome") or uid, self.host, self.porta,
                 resp.get("versao"))
        if resp.get("versao") != config.VERSION:
            log.warning("IA remota: servidor de IA na versão %s e este na %s (atualize os dois)", resp.get("versao"),
                        config.VERSION)

    def _recarregar(self):
        for t in list(self.targets.values()):
            try:
                self._carregar_alvo(t)
            except IAIndisponivel:
                raise
            except Exception as e:  # noqa: BLE001 - modelo que não existe lá, por exemplo
                t.error = str(e)[:300]
                log.error("IA remota: não foi possível carregar um modelo no servidor de IA: %s", e)

    def _caiu(self, motivo: str, falhou: bool = False):
        agora = time.time()
        with self.lock:
            canal, self.canal = self.canal, None
            self._ger += 1
            self.state, self.detail = ("falhou" if falhou else "reiniciando"), motivo
            self.quedas.append(agora)
            self.tentativas += 1
            espera = ESPERAS[min(self.tentativas - 1, len(ESPERAS) - 1)]
            if self.par.get("pendente"):
                espera = max(espera, ESPERA_PENDENTE)
            self.next_try = time.monotonic() + espera
            self.history.appendleft({"ts": agora, "evento": "caiu", "erro": motivo})
        if canal is not None:
            canal.fechar()
        log.warning("IA remota (%s:%d): %s; nova tentativa em %d s", self.host, self.porta, motivo, espera)
        self._falhar_pendentes(f"IA remota indisponível: {motivo}")

    def _falhar_pendentes(self, motivo: str):
        pend, self.pending = self.pending, {}
        for p in pend.values():
            p.valor = IAIndisponivel(motivo)
            p.feito.set()

    def _vigiar(self):
        while not self._parando:
            time.sleep(1.0)
            try:
                if self.state in ("ok", "carregando") and self.canal is not None:
                    if time.monotonic() - self.ultimo_hb > HB_PERDIDO:
                        self._caiu(f"sem sinal do servidor de IA há {int(time.monotonic() - self.ultimo_hb)} s")
                        continue
                    try:
                        self._enviar(("hb",))
                    except IAIndisponivel:
                        pass
                elif self.state in ("reiniciando", "falhou") and time.monotonic() >= self.next_try:
                    self._refazer()
            except Exception:
                log.exception("vigia da IA remota")

    def _refazer(self):
        with self.lock:
            if self._parando:
                return
            try:
                self._conectar()
                self._recarregar()
                self.restarts += 1
                self.state = "ok"
                self.history.appendleft({"ts": time.time(), "evento": "reconectado", "erro": self.detail})
                self.detail = ""
                log.info("IA remota: reconectado e modelos recarregados (%d)", len(self.targets))
            except Exception as e:  # noqa: BLE001
                self._caiu(str(e), falhou=True)

    def shutdown(self):
        with self.lock:
            self._parando = True
            canal, self.canal = self.canal, None
            self._ger += 1
            self.state = "parado"
        if canal is not None:
            canal.fechar()
        self._falhar_pendentes("IA remota encerrada")

    def kill(self, reason: str):
        if self.canal is not None:
            self._caiu(reason)

    # -------------------------------------------------------------- envio e recebimento
    def _enviar(self, msg):
        canal = self.canal
        if canal is None:
            raise IAIndisponivel(f"IA remota indisponível: {self.detail or 'reconectando'}")
        erro = ""
        try:
            canal.enviar(msg)
        except ErroProtocolo:
            raise
        except (OSError, ValueError, ssl.SSLError) as e:
            erro = str(e) or type(e).__name__
        if erro:
            if canal is self.canal:
                self._caiu(f"falha ao enviar ({erro})")
            raise IAIndisponivel(f"IA remota indisponível ({erro})")

    def _ler(self, canal: Canal, ger: int):
        try:
            while ger == self._ger:
                msg = canal.receber(parar=lambda: ger != self._ger)
                self.ultimo_hb = time.monotonic()
                tipo = msg[0]
                if tipo == "hb":
                    self.hb = msg[1]
                    for tid, m in msg[1].get("engines", {}).items():
                        t = self.targets.get(tid)
                        if t is not None:
                            t.metrics = m
                    continue
                p = self.pending.pop(msg[1], None)
                if p is None:
                    continue
                if tipo == "ok":
                    p.valor, p.ok = msg[2], True
                elif tipo == "missing":
                    p.falta, p.valor = True, RuntimeError(msg[2])
                elif tipo == "err":
                    p.valor = RuntimeError(msg[2])
                else:
                    p.valor = IAIndisponivel(msg[2])
                p.feito.set()
        except (ConnectionError, OSError, ErroProtocolo, ValueError, IndexError, TypeError, ssl.SSLError) as e:
            if ger == self._ger:
                self._caiu(f"conexão perdida: {e}")

    def _pedir(self, msg_sem_rid: tuple, timeout: float):
        p = _Pendente()
        rid = next(self.ids)
        self.pending[rid] = p
        op, *resto = msg_sem_rid
        try:
            self._enviar((op, rid, *resto))
        except BaseException:
            self.pending.pop(rid, None)
            raise
        if not p.feito.wait(timeout):
            self.pending.pop(rid, None)
            raise TimeoutError(f"IA remota não respondeu em {timeout:.0f}s")
        if p.falta:
            raise _FaltaModelo(str(p.valor))
        if not p.ok:
            raise p.valor
        return p.valor

    def request(self, op: str, target, args, timeout: float = 120.0, size_hint: int = 0):
        if self.state != "ok" and not (op == "load" and self.state == "carregando"):
            if self.state == "parado":
                self.ensure()
            if self.state != "ok" and not (op == "load" and self.state == "carregando"):
                raise IAIndisponivel(f"IA remota {self.state}: {self.detail}")
        if op == "infer":
            return self._pedir(("infer", target, recortar(args), timeout), timeout)
        if op == "load":
            kind, payload = args
            return self._pedir(("load", target, (kind, _payload_para_rede(payload))), timeout)
        if op == "call":
            return self._chamar(target, tuple(args), timeout)
        raise ValueError(f"operação desconhecida: {op}")

    def _chamar(self, nome: str, args: tuple, timeout: float):
        if nome in ("veiculos.rodar", "veiculos.esquecer"):
            pasta = Path(args[0])
            ref = {"sha": self._sha_modelo(pasta), "pasta": caminho_relativo(str(pasta))}
            args = (ref, *args[1:])
            try:
                return self._pedir(("call", nome, args), timeout)
            except _FaltaModelo:
                if nome == "veiculos.esquecer":
                    return False
                self._mandar_modelo(pasta, ref["sha"])
                return self._pedir(("call", nome, args), timeout)
        if nome == "capacidade.medir":
            params = dict(args[0])
            params["model_file"] = Path(str(params.get("model_file", ""))).name
            args = (params,)
        return self._pedir(("call", nome, args), timeout)

    def _sha_modelo(self, pasta: Path) -> str:
        arq = pasta / "model.onnx"
        st = arq.stat()
        chave = f"{arq}|{st.st_size}|{st.st_mtime_ns}"
        sha = self._sha_cache.get(chave)
        if sha is None:
            h = hashlib.sha256()
            with open(arq, "rb") as f:
                for bloco in iter(lambda: f.read(4 * 2**20), b""):
                    h.update(bloco)
            sha = self._sha_cache[chave] = h.hexdigest()
        return sha

    def _mandar_modelo(self, pasta: Path, sha: str):
        arquivos = {"model.onnx": (pasta / "model.onnx").read_bytes()}
        if (pasta / "manifest.json").exists():
            arquivos["manifest.json"] = (pasta / "manifest.json").read_bytes()
        log.info("IA remota: enviando o modelo de veículos %s (%d MB) ao servidor de IA", pasta.name,
                 len(arquivos["model.onnx"]) // 2**20)
        self._pedir(("files", {"sha": sha, "arquivos": arquivos}), CARGA_MAX)

    # -------------------------------------------------------------- modelos carregados
    def load(self, kind: str, payload: dict, keep: bool = False):
        t = self._Target(next(self.ids), kind, payload)
        try:
            self.ensure()
            self._carregar_alvo(t)
        except IAIndisponivel as e:
            if not keep:
                raise
            t.error = str(e)[:300]
            with self.lock:
                self.targets[t.tid] = t
            return t
        with self.lock:
            self.targets[t.tid] = t
        return t

    def _carregar_alvo(self, t):
        info = self.request("load", t.tid, (t.kind, t.payload), timeout=CARGA_MAX)
        t.info, t.max_batch, t.error = info["info"], int(info["max_batch"]), ""
        if t.info.get_providers()[0] != "CPUExecutionProvider":
            self.used_gpu = True

    def unload(self, tid: int):
        with self.lock:
            self.targets.pop(tid, None)
        if self.state == "ok":
            try:
                self._enviar(("unload", 0, tid))
            except IAIndisponivel:
                pass

    # -------------------------------------------------------------- painel
    def status(self) -> dict:
        return {"mode": "remota", "device": None, "state": self.state, "detail": self.detail, "pid": None,
                "endereco": f"{self.host}:{self.porta}", "servidor_ia": {k: self.par.get(k) for k in
                                                                       ("uid", "nome", "versao", "plano", "pendente")},
                "uptime": int(time.time() - self.desde) if self.state == "ok" else None,
                "restarts": self.restarts, "force_cpu": False, "rss_mb": None, "cpu": None,
                "remoto_estado": self.hb.get("estado"), "remoto_detalhe": self.hb.get("detalhe"),
                "models": len(self.targets), "pending": len(self.pending), "shm_mb": 0,
                "last_crash": self.quedas[-1] if self.quedas else None, "history": list(self.history)[:10]}


def _payload_para_rede(payload: dict) -> dict:
    """Pedido de motor -> só dados (a escolha de placa do Vision Face vira o pedido de backend)."""
    spec = payload.get("spec")
    out = {k: v for k, v in payload.items() if k != "spec"}
    if isinstance(spec, SessionSpec):
        kw = {}
        for k, v in spec.kwargs.items():
            if k == "choice":
                kw[k] = {"requested": getattr(v, "requested", "auto"), "backend": getattr(v, "backend", "")}
            elif k in ("model_file", "model"):
                kw[k] = Path(str(v)).name
            elif isinstance(v, (str, int, float, bool)) or v is None:
                kw[k] = v
        out["spec"] = {"factory": spec.factory, "kwargs": kw, "devices": []}
    return out


class SemIA:
    """Servidor sem IA (função desligada e sem IA remota): as análises são puladas, sem tentar nada."""

    device = None
    label = " (sem IA neste servidor)"
    state = "desligada"
    detail = "este servidor não tem a função de IA nem IA remota configurada"
    used_gpu = False

    def __init__(self):
        self.targets: dict = {}
        self.lock = threading.RLock()

    def ensure(self):
        raise IAIndisponivel(self.detail)

    def request(self, *a, **k):
        raise IAIndisponivel(self.detail)

    def load(self, *a, **k):
        raise IAIndisponivel(self.detail)

    def unload(self, tid):
        pass

    def shutdown(self):
        pass

    def kill(self, reason):
        pass

    def status(self) -> dict:
        return {"mode": "sem IA", "device": None, "state": self.state, "detail": self.detail, "pid": None,
                "uptime": None, "restarts": 0, "force_cpu": False, "rss_mb": None, "cpu": None, "models": 0,
                "pending": 0, "shm_mb": 0, "last_crash": None, "history": []}
