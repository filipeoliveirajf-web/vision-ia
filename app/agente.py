"""Agente local: liga este servidor à Central de Infraestrutura (opcional).

* **Registro** (uma vez): o administrador cola o *código de registro* gerado na Central. O código traz o endereço
  da Central, um segredo de uso único e a impressão digital da autoridade certificadora da Central. O agente baixa a
  autoridade, confere a impressão digital, gera a própria chave (que nunca sai deste computador) e recebe o
  certificado assinado pela Central.
* **Canal**: conexão gRPC aberta daqui para a Central (saída: funciona atrás de NAT), com certificado dos dois lados.
  Manda Olá, inventário (hardware, serviços, câmeras com identificador global) e métricas a cada 15 s; recebe
  comandos pelo mesmo canal. Cai a conexão: tenta de novo com espera crescente (até 1 min).
* **Sincronização** (D2): eventos, alterações de atendimento e auditoria entram numa fila de saída no próprio banco
  (``sincronizacao.py``) e sobem em lotes ordenados; só saem da fila quando a Central confirma que gravou. Sem
  internet, a fila acumula (com limite) e esvazia sozinha quando a conexão volta, sem duplicar nada na Central.
* **Independência**: nada do monitoramento, da gravação ou dos analíticos depende da Central. Sem Central, sem
  internet ou com o agente desligado, o servidor funciona exatamente igual.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import logging
import os
import queue
import random
import socket
import ssl
import threading
import time
import urllib.request

from . import config, db

log = logging.getLogger("agente")

PASTA = config.DATA_DIR / "central"
ESTADO = PASTA / "estado.json"
CHAVE = PASTA / "chave.pem"
CERT = PASTA / "certificado.pem"
AC = PASTA / "ac.pem"
NOME_CENTRAL = "visionia-central"
INTERVALO_METRICAS = float(os.environ.get("VISIONIA_AGENTE_INTERVALO", "15"))
INTERVALO_INVENTARIO = 6 * 3600
ESPERA_MAX = 60.0               # espera máxima entre tentativas de reconexão
JANELA_LOTES = 4                # lotes da fila de saída enviados sem confirmação ao mesmo tempo
INTERVALO_PODA = 600.0          # limites da fila de saída conferidos a cada 10 min (com ou sem conexão)


def _funcoes() -> list[str]:
    """Funções reais deste servidor (app/funcoes.py), como a Central mostra."""
    from . import funcoes

    return funcoes.lista_para_central(registrado=True)


class ErroAgente(Exception):
    pass


_status = {"conectado": False, "erro": "", "desde": None, "ultimo_contato": None, "confirmado": 0, "tentativas": 0,
           "sincroniza": False, "distribui": False, "central_versao": ""}
_lock = threading.Lock()
_desligar = threading.Event()   # pedido para largar o canal atual (registro novo ou desligamento)
_acordar_laco = threading.Event()   # registro novo: tenta conectar já, sem esperar a próxima tentativa
_chamada = None                 # chamada gRPC aberta (para cancelar)


# ------------------------------------------------------------------ estado
def estado() -> dict | None:
    try:
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def registrado() -> bool:
    return bool(estado()) and CHAVE.exists() and CERT.exists() and AC.exists()


def status() -> dict:
    e = estado() or {}
    with _lock:
        s = dict(_status)
    from . import sincronizacao

    try:
        fila = sincronizacao.situacao()
    except Exception:  # noqa: BLE001
        fila = {}
    return {"registrado": registrado(), "central": e.get("central_nome", ""), "endereco": e.get("host", ""),
            "porta": e.get("porta_grpc"), "instalacao": e.get("instalacao_nome", ""),
            "registrado_em": e.get("registrado_em"), "servidor_uid": _uid(), "fila": fila, **s}


def _set(**kw) -> None:
    with _lock:
        _status.update(kw)


def _uid() -> str:
    from . import server

    return server.identity()["uid"]


def _gravar(path, data: bytes, secreto: bool = False) -> None:
    PASTA.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    if secreto:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    tmp.replace(path)


class CentralInacessivel(ErroAgente):
    """Não deu para chegar à Central por este endereço (outro endereço pode servir)."""


def _ips(valor) -> list[str]:
    ips = []
    for x in valor if isinstance(valor, list) else []:
        try:
            ips.append(str(ipaddress.ip_address(str(x))))
        except ValueError:
            pass
    return ips[:4]


def _escutando(host: str, porta: int, espera: float = 3) -> bool:
    try:
        with socket.create_connection((host.strip("[]"), porta), timeout=espera):
            return True
    except OSError:
        return False


def host_central(e: dict, porta: int) -> str:
    """Endereço da Central que responde agora: o do registro ou, sem resposta, um dos IPs que vieram no código.
    A identidade é conferida pelo certificado, então um endereço errado nunca passa por Central."""
    reserva = [h for h in e.get("reserva") or [] if h != e["host"]]
    if reserva and not _escutando(e["host"], porta):
        for h in reserva:
            if _escutando(h, porta):
                return h
    return e["host"]


# ------------------------------------------------------------------ código de registro
def decodificar(codigo: str) -> dict:
    codigo = (codigo or "").strip().replace("\n", "").replace("\r", "").replace(" ", "")
    if not codigo.startswith("VIAC1-"):
        raise ErroAgente("Código de registro inválido: copie o código inteiro da Central (começa com VIAC1-)")
    corpo = codigo[6:]
    try:
        dados = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
        dados = {"h": str(dados["h"]), "w": int(dados["w"]), "g": int(dados["g"]), "t": str(dados["t"]),
                 "f": str(dados["f"]).lower(), "i": _ips(dados.get("i"))}
    except (ValueError, KeyError, TypeError):
        raise ErroAgente("Código de registro incompleto ou corrompido") from None
    if len(dados["f"]) != 64:
        raise ErroAgente("Código de registro sem a impressão digital da Central")
    return dados


def _url(host: str, porta: int, caminho: str) -> str:
    h = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"https://{h}:{porta}{caminho}"


def _motivo(e: BaseException, host: str, porta: int) -> str:
    """O que fazer, em vez da mensagem técnica do sistema."""
    causa = getattr(e, "reason", e)
    if isinstance(causa, socket.gaierror):
        return (f"Este servidor não encontrou o computador \"{host}\" na rede. Digite o IP da Central no campo "
                "Endereço da Central e registre de novo com o mesmo código.")
    if isinstance(causa, ConnectionRefusedError):
        return (f"O computador {host} respondeu, mas a Central não está atendendo na porta {porta}. Confira se o IP é o "
                "da Central e se o serviço Vision IA Central está em execução.")
    if isinstance(causa, OSError):
        return (f"A Central não respondeu em {host}:{porta}. Confira se o IP é o da Central, se ela está ligada, se os "
                f"dois computadores estão na mesma rede e se o firewall dela libera a porta {porta}.")
    return f"A resposta de {host}:{porta} não é de uma Central Vision IA. Confira o endereço."


def _baixar_ac(host: str, porta: int, impressao: str) -> bytes:
    """Baixa a autoridade da Central e confere com a impressão digital do código (sem confiar na conexão)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    import hashlib

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # ainda não conhecemos a autoridade: o que vale é a impressão digital abaixo
    try:
        with urllib.request.urlopen(_url(host, porta, "/api/agente/ac.pem"), context=ctx, timeout=15) as r:
            pem = r.read(20000)
        cert = x509.load_pem_x509_certificate(pem)
    except (OSError, ValueError) as e:
        log.warning("Central em %s:%d inacessível: %s", host, porta, e)
        raise CentralInacessivel(_motivo(e, host, porta)) from None
    fp = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    if fp != impressao:
        raise ErroAgente("A Central que respondeu não é a do código de registro (impressão digital diferente). "
                         "Confira o endereço ou gere outro código.")
    return pem


def _contexto_confiavel(ac_pem: bytes) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=ac_pem.decode())
    ctx.check_hostname = False  # o endereço muda (NAT, VPN, DNS); vale o certificado emitido pela autoridade fixada
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def registrar(codigo: str, endereco: str | None = None) -> dict:
    """Registra este servidor na Central. ``endereco`` substitui o endereço que veio no código (NAT/VPN)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    from . import licenca, server

    d = decodificar(codigo)
    host = (endereco or "").strip() or d["h"]
    if any(c in host for c in " /\\?#@"):
        raise ErroAgente("Endereço da Central inválido: use só o nome ou o IP")
    try:
        ac_pem = _baixar_ac(host, d["w"], d["f"])
    except CentralInacessivel:
        if (endereco or "").strip():
            raise          # o administrador escolheu o endereço: não troca por outro
        for ip in d["i"]:
            if ip == host or not _escutando(ip, d["w"]):
                continue
            try:
                ac_pem = _baixar_ac(ip, d["w"], d["f"])
            except ErroAgente:   # outro computador com o mesmo IP nesta rede: a impressão digital não bate
                continue
            log.info("Central não encontrada em %s; usando o IP %s do código", host, ip)
            host = ip
            break
        else:
            raise
    uid = _uid()
    chave = ec.generate_private_key(ec.SECP256R1())
    csr = (x509.CertificateSigningRequestBuilder()
           .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, uid)]))
           .sign(chave, hashes.SHA256()))
    ident = server.identity()
    pedido = {"token": d["t"], "csr_pem": csr.public_bytes(serialization.Encoding.PEM).decode(), "servidor_uid": uid,
              "nome": ident.get("name", ""), "versao": config.VERSION, "id_local": ident.get("id", ""),
              "codigo_instalacao": licenca.installation_id()}
    req = urllib.request.Request(_url(host, d["w"], "/api/agente/registrar"), data=json.dumps(pedido).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, context=_contexto_confiavel(ac_pem), timeout=30) as r:
            resp = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("detail") or str(e)
        except ValueError:
            msg = str(e)
        raise ErroAgente(f"A Central recusou o registro: {msg}") from None
    except (OSError, ValueError) as e:
        raise ErroAgente(f"Não foi possível concluir o registro na Central ({e})") from None
    # para o canal antigo (se houver) antes de trocar as credenciais
    _parar_canal()
    _gravar(CHAVE, chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()), secreto=True)
    _gravar(CERT, resp["certificado_pem"].encode())
    _gravar(AC, resp["ac_pem"].encode())
    _gravar(ESTADO, json.dumps({"host": host, "reserva": [h for h in [d["h"], *d["i"]] if h != host], "porta_web": d["w"], "porta_grpc": int(resp.get("porta_grpc") or d["g"]),
                                "instalacao_uid": resp["instalacao_uid"], "instalacao_nome": resp["instalacao_nome"],
                                "central_nome": resp.get("central_nome", ""), "registrado_em": time.time()},
                               ensure_ascii=False).encode())
    _desligar.clear()
    _set(erro="", tentativas=0)
    _acordar_laco.set()
    from . import sincronizacao

    sincronizacao.ativar()  # daqui em diante, eventos e auditoria sobem para a Central
    log.info("servidor registrado na Central %s (%s), instalação %s", resp.get("central_nome"), host,
             resp["instalacao_nome"])
    return status()


def desligar() -> None:
    """Desliga este servidor da Central: apaga as credenciais locais (a Central passa a vê-lo fora do ar)."""
    _parar_canal()
    for f in (ESTADO, CERT, CHAVE, AC):
        try:
            f.unlink()
        except OSError:
            pass
    from . import sincronizacao

    sincronizacao.desativar()
    from . import licenca

    licenca.remover_cota(motivo="removida: servidor desligado da Central")
    _set(conectado=False, erro="", desde=None)


def _comando_licenca(tipo: str, dados: dict) -> tuple[bool, str, dict]:
    """D5: cota de licença enviada pela Central (a cadeia de assinaturas é conferida aqui, sem confiar no canal)."""
    from . import licenca

    try:
        if tipo == "licenca.cota":
            r = licenca.aplicar_cota(dados, {"username": "Central de Infraestrutura"})
            return True, ("cota já aplicada" if r.get("repetida") else "cota aplicada"), r
        if tipo == "licenca.remover":
            ate = dados.get("seq") if isinstance(dados.get("seq"), int) else None
            apagou = licenca.remover_cota({"username": "Central de Infraestrutura"}, ate_seq=ate)
            return True, ("cota removida" if apagou else "sem cota para remover"), {"removida": True, "seq": ate}
        return False, f"comando desconhecido nesta versão ({config.VERSION})", {}
    except licenca.LicenseError as e:
        return False, str(e), {}
    except Exception as e:  # noqa: BLE001
        log.exception("comando %s", tipo)
        return False, f"falha inesperada: {e.__class__.__name__}", {}


def _parar_canal() -> None:
    _desligar.set()
    c = _chamada
    if c is not None:
        try:
            c.cancel()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ o que é enviado
def _num(v, padrao=-1.0) -> float:
    try:
        return float(v) if v is not None else padrao
    except (TypeError, ValueError):
        return padrao


def inventario_pb():
    import psutil

    from . import hardware, servicos
    from .camera import manager
    from .protocolo import agente_pb2 as pb

    hw = hardware.detect()
    gpus = [pb.Gpu(nome=g.get("name") or "", fabricante=g.get("vendor") or "",
                   memoria_total_mb=_num(g.get("vram_mb"), 0)) for g in hw.get("gpus") or []]
    discos = [pb.Disco(caminho=d.get("caminho", ""), total_gb=_num(d.get("total_gb"), 0),
                       livre_gb=_num(d.get("livre_gb"), 0), tipo=d.get("uso", "")) for d in hw.get("discos") or []]
    enderecos = psutil.net_if_addrs()
    redes = [pb.Rede(nome=r["nome"], velocidade_mbps=_num(r.get("velocidade_mbps"), 0),
                     enderecos=[a.address for a in enderecos.get(r["nome"], [])
                                if a.family.name in ("AF_INET", "AF_INET6") and not a.address.startswith("fe80")])
             for r in hw.get("rede") or []]
    from . import distribuicao

    workers = {w.id: w for w in list(manager.workers.values())}
    cams = []
    for c in db.query("SELECT id, uid, name, enabled, record, analytics, sector, transferida_para FROM cameras "
                      "ORDER BY name"):
        try:
            ia = bool(json.loads(c.get("analytics") or "{}").get("enabled"))
        except ValueError:
            ia = False
        w = workers.get(c["id"])
        tarefas, carga = [], 0.0
        if w is not None:
            try:
                tarefas, carga = distribuicao.tarefas(w)
            except Exception:  # noqa: BLE001 — uma câmera com problema não tira as outras do inventário
                log.exception("tarefas de IA da câmera %s", c["id"])
        cams.append(pb.Camera(uid=c.get("uid") or "", id_local=int(c["id"]), nome=c["name"], ativa=bool(c["enabled"]),
                              online=bool(w and w.online), grava=bool(c["record"]), ia=ia,
                              setor=c.get("sector") or "", carga=carga,
                              tarefas=[pb.TarefaIA(**t) for t in tarefas],
                              transferida_para=c.get("transferida_para") or "",
                              sem_imagem=bool(w is not None and (w.frame is None or time.time() - w.frame_ts > 5))))
    ativos = [s.label for s in list(servicos._services.values()) if s.state == "ok"]  # noqa: SLF001
    try:
        from .ai.runtime import providers
        acel = ", ".join(providers())
    except Exception:  # noqa: BLE001
        acel = ""
    cpu = hw.get("cpu") or {}
    return pb.Inventario(
        sistema=hw.get("so", ""), processador=cpu.get("modelo") or "", nucleos=int(cpu.get("nucleos_fisicos") or 0),
        threads=int(cpu.get("threads") or 0), ram_total_gb=_num((hw.get("ram") or {}).get("total_gb"), 0),
        gpus=gpus, discos=discos, redes=redes, servicos_ativos=ativos, cameras=cams, aceleracao_ia=acel,
        json_extra=json.dumps({"ffmpeg": (hw.get("ffmpeg") or {}).get("version", ""),
                               "aceleracao_video": (hw.get("ffmpeg") or {}).get("hwaccels", []),
                               "licenca": _licenca_resumo(), "acesso": _acesso()}, default=str))


def _acesso() -> dict:
    """Como as estações chegam a este servidor (D6: vídeo direto para os operadores da Central)."""
    from . import tls

    return {"porta": config.PORT, **tls.advertised()}


def _licenca_resumo() -> dict:
    from . import licenca

    try:
        return licenca.resumo()
    except Exception:  # noqa: BLE001
        log.exception("licença para o inventário")
        return {}


class _Rede:
    """Taxa de rede (Mb/s) entre duas leituras."""

    def __init__(self):
        self.antes = None

    def taxa(self) -> tuple[float, float]:
        import psutil

        agora = (time.monotonic(), psutil.net_io_counters())
        if not self.antes:
            self.antes = agora
            return 0.0, 0.0
        (t0, a), (t1, b) = self.antes, agora
        self.antes = agora
        dt = max(t1 - t0, 0.001)
        return (round((b.bytes_recv - a.bytes_recv) * 8 / dt / 1e6, 2),
                round((b.bytes_sent - a.bytes_sent) * 8 / dt / 1e6, 2))


def metricas_pb(rede: _Rede):
    from . import saude, servicos, sincronizacao
    from .protocolo import agente_pb2 as pb

    s = saude.last() or saude.sample()
    disco = s.get("disk") or {}
    gpus = [pb.Gpu(nome=g.get("name") or "", fabricante=g.get("vendor") or "", uso=_num(g.get("util")),
                   memoria_usada_mb=_num(g.get("vram_used_mb"), 0), memoria_total_mb=_num(g.get("vram_total_mb"), 0))
            for g in s.get("gpus") or []]
    rx, tx = rede.taxa()
    falhas = sum(1 for x in list(servicos._services.values()) if x.state == "falhou")  # noqa: SLF001
    return pb.Metricas(
        cpu=_num(s.get("cpu"), 0), ram=_num(s.get("ram_percent"), 0), ram_usada_gb=_num(s.get("ram_used"), 0) / 1e9,
        disco=_num(disco.get("percent"), 0), disco_livre_gb=_num(disco.get("free"), 0) / 1e9, gpus=gpus,
        cameras_total=int(s.get("cameras_total") or 0), cameras_online=int(s.get("cameras_online") or 0),
        fps=_num(s.get("fps"), 0), fila_ia=_num(s.get("ai_queue"), 0), rede_rx_mbps=rx, rede_tx_mbps=tx,
        temperatura=_num(s.get("temp")), api_ms=_num((s.get("api") or {}).get("avg_ms"), 0),
        servicos_com_falha=falhas, ativo_ha_s=_num(s.get("uptime"), 0), **_fila_pb(sincronizacao), **_ia_pb())


def _ia_pb() -> dict:
    from . import distribuicao

    try:
        ia = distribuicao.situacao_ia()
    except Exception:  # noqa: BLE001
        log.exception("situação da IA para a Central")
        return {}
    return {"capacidade_ia": ia["capacidade"], "capacidade_origem": ia["origem_capacidade"],
            "demanda_ia": ia["demanda"], "ia_estado": ia["estado"], "ia_origem": ia["origem"]}


def _fila_pb(sincronizacao) -> dict:
    try:
        f = sincronizacao.situacao()
    except Exception:  # noqa: BLE001
        return {}
    return {"sync_pendentes": f["pendentes"], "sync_mais_antigo": float(f["mais_antigo"] or 0),
            "sync_descartados": f["descartados"]}


# ------------------------------------------------------------------ canal
def _canal_uma_vez(stop: threading.Event) -> None:
    """Abre o canal e fica nele até cair. Exceções sobem para o laço (que espera e tenta de novo)."""
    global _chamada
    import grpc

    from . import server
    from .protocolo import agente_pb2 as pb
    from .protocolo import agente_pb2_grpc as rpc

    e = estado() or {}
    creds = grpc.ssl_channel_credentials(root_certificates=AC.read_bytes(), private_key=CHAVE.read_bytes(),
                                         certificate_chain=CERT.read_bytes())
    host = host_central(e, int(e["porta_grpc"]))
    alvo = f"[{host}]:{e['porta_grpc']}" if ":" in host and not host.startswith("[") else f"{host}:{e['porta_grpc']}"
    canal = grpc.secure_channel(alvo, creds, options=[
        ("grpc.ssl_target_name_override", NOME_CENTRAL), ("grpc.keepalive_time_ms", 30000),
        ("grpc.keepalive_timeout_ms", 10000), ("grpc.keepalive_permit_without_calls", 1),
        ("grpc.http2.max_pings_without_data", 0)])
    saida: queue.Queue = queue.Queue()
    seq = [0]
    trava_seq = threading.Lock()
    fim = object()

    def mandar(**corpo) -> int:
        # número e posição na fila de envio sob a mesma trava: a ordem de saída é a ordem dos números
        with trava_seq:
            seq[0] += 1
            saida.put(pb.MensagemAgente(seq=seq[0], ts=time.time(), **corpo))
            return seq[0]

    def mensagens():
        while True:
            m = saida.get()
            if m is fim:
                return
            yield m

    ident = server.identity()
    from . import licenca

    mandar(ola=pb.Ola(servidor_uid=_uid(), nome=ident.get("name", ""), versao=config.VERSION, funcoes=_funcoes(),
                      id_local=ident.get("id", ""), codigo_instalacao=licenca.installation_id(),
                      fuso=time.strftime("%z")))
    parar_envio = threading.Event()
    inventario_agora = threading.Event()
    inventario_agora.set()

    acordar = threading.Event()

    configs_enviadas = [""]   # assinatura das configurações das câmeras já enviadas nesta conexão
    distribui = threading.Event()

    def produtor():
        from . import distribuicao, servicos

        rede = _Rede()
        prox_inv = 0.0
        while not parar_envio.is_set():
            servicos.beat("central")
            try:
                if distribui.is_set():
                    assinatura = distribuicao.assinatura_configs()
                    if assinatura != configs_enviadas[0]:
                        mandar(configs=pb.ConfigCameras(
                            completo=True, cameras=[pb.ConfigCamera(uid=u, json=j, hash=h)
                                                    for u, j, h in distribuicao.configs()]))
                        configs_enviadas[0] = assinatura
                        inventario_agora.set()
                if inventario_agora.is_set() or time.time() >= prox_inv:
                    inventario_agora.clear()
                    mandar(inventario=inventario_pb())
                    prox_inv = time.time() + INTERVALO_INVENTARIO
                mandar(metricas=metricas_pb(rede))
            except Exception:  # noqa: BLE001 — uma leitura que falha não derruba o canal
                log.exception("coleta para a Central")
            acordar.wait(INTERVALO_METRICAS)
            acordar.clear()

    def tratar_comando(c) -> None:
        if c.tipo.startswith(("busca.", "credenciais.")):
            # D6: buscas do operador da Central (podem levar segundos) e revogação de credenciais
            threading.Thread(target=comando_busca, args=(c,), daemon=True, name="agente-busca").start()
            return
        if c.tipo.startswith(("camera.", "licenca.", "config.", "atualizacao.")):
            # Cadastro e câmera ligando podem levar segundos: fora da thread que lê o canal
            threading.Thread(target=comando_camera, args=(c,), daemon=True, name="agente-comando").start()
            return
        ok, detalhe = True, ""
        if c.tipo == "inventario":
            inventario_agora.set()
            detalhe = "inventário enviado"
        else:
            ok, detalhe = False, f"comando desconhecido nesta versão ({config.VERSION})"
        mandar(resultado=pb.ResultadoComando(comando_id=c.id, ok=ok, detalhe=detalhe))
        if c.tipo == "inventario":
            acordar.set()  # manda já, sem esperar a próxima volta

    trava_comandos = threading.Lock()   # um comando de câmera por vez (a Central pode reenviar o mesmo)

    def comando_busca(c) -> None:
        from . import busca_central

        try:
            dados = json.loads(c.json or "{}")
        except ValueError:
            dados = {}
        ok, detalhe, res = busca_central.executar(c.tipo, dados if isinstance(dados, dict) else {})
        try:
            mandar(resultado=pb.ResultadoComando(comando_id=c.id, ok=ok, detalhe=detalhe[:500],
                                                 json=json.dumps(res, default=str)))
        except Exception:  # noqa: BLE001 — canal caiu: a busca vence na Central (o operador vê "sem resposta")
            log.warning("resultado do comando %s não enviado", c.id)

    def comando_camera(c) -> None:
        from . import distribuicao

        try:
            dados = json.loads(c.json or "{}")
        except ValueError:
            dados = {}
        with trava_comandos:
            if c.tipo.startswith("licenca."):
                ok, detalhe, res = _comando_licenca(c.tipo, dados if isinstance(dados, dict) else {})
            elif c.tipo == "config.aplicar":   # D7: configuração definida na Central
                from . import config_central

                ok, detalhe, res = config_central.aplicar(dados if isinstance(dados, dict) else {})
            elif c.tipo.startswith("atualizacao."):   # D7: atualização em lote pela Central
                from . import atualizacao_central

                ok, detalhe, res = atualizacao_central.executar(c.tipo, dados if isinstance(dados, dict) else {})
            else:
                ok, detalhe, res = distribuicao.executar(c.tipo, dados if isinstance(dados, dict) else {})
        try:
            mandar(resultado=pb.ResultadoComando(comando_id=c.id, ok=ok, detalhe=detalhe[:500],
                                                 json=json.dumps(res, default=str)))
        except Exception:  # noqa: BLE001 — canal caiu: a Central reenvia o comando e ele não duplica
            log.warning("resultado do comando %s não enviado", c.id)
        inventario_agora.set()
        acordar.set()

    # ---- fila de saída (D2): lotes em ordem, no máximo JANELA_LOTES sem confirmação
    from . import sincronizacao

    em_voo: dict[int, int] = {}      # seq da mensagem -> até onde o lote cobre a fila
    trava_voo = threading.Lock()
    acordar_sync = threading.Event()

    def sincronizador():
        enviado_ate = 0  # conexão nova: reenvia tudo o que não foi confirmado (a Central descarta o repetido)
        while not parar_envio.is_set():
            try:
                with trava_voo:
                    cheio = len(em_voo) >= JANELA_LOTES
                itens = [] if cheio else sincronizacao.proximos(enviado_ate)
                if itens:
                    lote, ate = sincronizacao.montar_lote(itens, pb)
                    with trava_voo:
                        em_voo[mandar(lote=lote)] = ate
                    enviado_ate = ate
                    _set(sync_enviado=ate)
                    continue
            except Exception:  # noqa: BLE001 — tenta de novo na próxima volta
                log.exception("fila de saída para a Central")
            acordar_sync.wait(1.0)
            acordar_sync.clear()

    def confirmado(s: int) -> None:
        with trava_voo:
            prontos = [k for k in em_voo if k <= s]
            ate = max((em_voo.pop(k) for k in prontos), default=0)
        if ate:
            sincronizacao.confirmar(ate)
            _set(sync_confirmado=ate, sync_confirmado_em=time.time())
            acordar_sync.set()

    t = threading.Thread(target=produtor, daemon=True, name="agente-envio")
    ts_ = threading.Thread(target=sincronizador, daemon=True, name="agente-sync")
    try:
        _chamada = rpc.AgenteStub(canal).Canal(mensagens())
        t.start()
        for resp in _chamada:
            if stop.is_set() or _desligar.is_set():
                break
            corpo = resp.WhichOneof("corpo")
            agora = time.time()
            if corpo == "confirmacao":
                if not _status["conectado"]:
                    _set(conectado=True, desde=agora, erro="", tentativas=0)
                    log.info("canal com a Central aberto (%s)", alvo)
                _set(ultimo_contato=agora, confirmado=resp.confirmacao.seq)
                if em_voo:
                    confirmado(resp.confirmacao.seq)
            elif corpo == "comando":
                tratar_comando(resp.comando)
            elif corpo == "boas_vindas":
                recursos = set(resp.boas_vindas.recursos)
                if resp.boas_vindas.chave_credenciais:
                    from . import credencial_central

                    credencial_central.guardar_chave(resp.boas_vindas.chave_credenciais)
                _set(central_versao=resp.boas_vindas.versao, sincroniza="sincronizacao" in recursos,
                     distribui="distribuicao" in recursos)
                if "distribuicao" in recursos:
                    distribui.set()
                    acordar.set()
                if "sincronizacao" in recursos and not ts_.is_alive():
                    ts_.start()
    finally:
        parar_envio.set()
        acordar.set()
        acordar_sync.set()
        saida.put(fim)
        if _chamada is not None:
            try:
                _chamada.cancel()
            except Exception:  # noqa: BLE001
                pass
        _chamada = None
        canal.close()
        _set(conectado=False)


def _pausa(stop: threading.Event, segundos: float) -> bool:
    """Espera entre tentativas. Volta antes (True) quando um registro novo pede para conectar já: depois de várias
    quedas a espera chega a 1 minuto, e quem acabou de registrar o servidor não deve esperar por ela."""
    fim = time.time() + segundos
    while not stop.is_set():
        resta = fim - time.time()
        if resta <= 0:
            return False
        if _acordar_laco.wait(min(resta, 0.5)):
            _acordar_laco.clear()
            return True
    return False


def _laco(stop: threading.Event) -> None:
    from . import servicos

    from . import sincronizacao

    espera = 2.0
    poda = [0.0]

    def podar():
        if time.time() >= poda[0]:
            poda[0] = time.time() + INTERVALO_PODA
            try:
                sincronizacao.podar()
            except Exception:  # noqa: BLE001
                log.exception("limites da fila de saída")

    while not stop.is_set():
        servicos.beat("central")
        if not registrado():
            _pausa(stop, 5)
            continue
        podar()
        _desligar.clear()
        inicio = time.time()
        try:
            _canal_uma_vez(stop)
            erro = "a Central encerrou a conexão"
        except Exception as e:  # noqa: BLE001
            erro = _explicar(e)
        if stop.is_set():
            break
        if _desligar.is_set():
            continue  # registro novo ou desligamento: volta já
        if time.time() - inicio > 60:
            espera = 2.0
        with _lock:
            _status["tentativas"] += 1
        _set(conectado=False, erro=erro)
        log.warning("canal com a Central: %s (nova tentativa em %.0f s)", erro, espera)
        espera = 2.0 if _pausa(stop, espera + random.uniform(0, espera / 2)) else min(espera * 2, ESPERA_MAX)


def _explicar(e: Exception) -> str:
    try:
        import grpc

        if isinstance(e, grpc.RpcError):
            code = e.code()
            if code == grpc.StatusCode.PERMISSION_DENIED:
                return "a Central não reconhece mais este servidor (revogado ou registrado de novo): registre outra vez"
            if code == grpc.StatusCode.UNAVAILABLE:
                if "banco da Central" in (e.details() or ""):
                    return "banco de dados da Central indisponível: os dados ficam guardados aqui e sobem quando voltar"
                return "Central fora do ar ou inacessível pela rede"
            if code == grpc.StatusCode.RESOURCE_EXHAUSTED:
                return ("a Central está no limite de servidores conectados ao mesmo tempo "
                        "(VISIONIA_CENTRAL_MAX_SERVIDORES na Central); tentando de novo")
            if code == grpc.StatusCode.CANCELLED:
                return "conexão cancelada"
            return f"{code.name}: {e.details()}"
    except Exception:  # noqa: BLE001
        pass
    return str(e) or e.__class__.__name__


def iniciar(stop: threading.Event) -> None:
    """Liga o laço do agente (vigiado pelos serviços internos; não é crítico para o servidor)."""
    from . import servicos

    servicos.register_loop("central", "Central de Infraestrutura", _laco, (stop,), critical=False, stale_after=180,
                           description="Canal com a Central (opcional): inventário, métricas e comandos. "
                                       "O monitoramento não depende dele")


# ------------------------------------------------------------------ API local (Manutenção → Central)
from fastapi import APIRouter, HTTPException, Request  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from .acesso import need  # noqa: E402

router = APIRouter()
_stop_servidor: threading.Event | None = None


class RegistroIn(BaseModel):
    codigo: str = Field(min_length=10, max_length=2000)
    endereco: str | None = Field(None, max_length=200)


@router.get("/api/central")
def api_status(ctx=need("settings.manage")):
    return status()


@router.post("/api/central/registrar")
def api_registrar(body: RegistroIn, ctx=need("settings.manage")):
    from . import auditoria

    try:
        r = registrar(body.codigo, body.endereco or None)
    except ErroAgente as e:
        auditoria.log_action(ctx, "central_registro_recusado", body.endereco or "", {"motivo": str(e)})
        raise HTTPException(400, str(e)) from None
    auditoria.log_action(ctx, "central_registrado", r.get("endereco", ""),
                         {"central": r.get("central"), "instalacao": r.get("instalacao")})
    if _stop_servidor is not None:
        iniciar(_stop_servidor)
    return r


class EntrarIn(BaseModel):
    credencial: str = Field(min_length=10, max_length=8000)


@router.post("/api/central/entrar")
def api_entrar_pela_central(body: EntrarIn, request: Request):
    """D7: usuário da Central abre o painel deste servidor com o perfil que a Central definiu (credencial assinada,
    curta e de uso único). Sem credencial válida, nada: a tela de login de sempre continua."""
    from fastapi.responses import JSONResponse

    from . import auditoria, auth, credencial_central

    ip = request.client.host if request.client else ""
    try:
        user, sessao = credencial_central.entrar_painel(body.credencial, ip, request.headers.get("user-agent", ""))
    except credencial_central.CredencialInvalida as e:
        auditoria.log_action({"username": "(Central)"}, "login_central_recusado", "", {"motivo": str(e)}, ok=False, ip=ip)
        raise HTTPException(401, f"Credencial da Central recusada ({e}). Abra o painel de novo pela Central.") from None
    resp = JSONResponse({"username": user["username"], "role": user["role"]})
    resp.set_cookie(auth.COOKIE, sessao, httponly=True, samesite="strict", max_age=credencial_central.PAINEL_SESSAO,
                    secure=request.url.scheme == "https")
    return resp


@router.delete("/api/central")
def api_desligar(ctx=need("settings.manage")):
    from . import auditoria

    e = estado() or {}
    desligar()
    auditoria.log_action(ctx, "central_desligado", e.get("host", ""), {"central": e.get("central_nome", "")})
    return status()


def ao_subir(stop: threading.Event) -> None:
    """Na subida do servidor: guarda o sinal de parada e liga o agente se já houver registro."""
    global _stop_servidor
    _stop_servidor = stop
    from . import sincronizacao

    try:
        sincronizacao.alinhar(registrado())
    except Exception:  # noqa: BLE001
        log.exception("fila de saída para a Central")
    if registrado():
        iniciar(stop)
