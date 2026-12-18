"""D6 — operador multi-servidor.

O operador entra na Central e vê um **catálogo único** de câmeras (instalação, setor, nome) das instalações que
pode ver, sem precisar saber em qual servidor cada uma roda. O vídeo vem **direto do servidor certo**: a Central
assina, com a chave Ed25519 dela (``certificados/credenciais.pem``; a pública vai aos servidores na abertura do
canal mTLS), uma credencial curta por servidor com as câmeras e as permissões de leitura do operador
(app/credencial_central.py confere no servidor). As buscas de placas e de rosto vão pelo canal a todos os
servidores das instalações do operador e as respostas são juntadas aqui; servidor fora do ar aparece como tal.

Permissões do operador (além de assistir ao vivo):
* ``gravacoes``: assistir gravações;
* ``eventos``: ver os eventos (e as fotos deles);
* ``placas``: busca de placas e eventos de placas;
* ``faces``: busca facial por foto (exige justificativa; cada busca fica no histórico da Central e na auditoria
  de cada servidor) e eventos de reconhecimento facial.
Administradores da Central têm todas as instalações e permissões.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import ipaddress
import json
import logging
import os
import secrets
import threading
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

log = logging.getLogger("central.operadores")

PERMISSOES = {"gravacoes": "Assistir gravações", "eventos": "Ver eventos", "placas": "Busca de placas",
              "faces": "Busca facial por foto (com justificativa)"}
VALIDADE_S = 15 * 60          # credencial de vídeo (a tela renova antes de vencer)
ESPERA_BUSCA_S = 20.0         # quanto a Central espera a resposta de cada servidor numa busca
FOTO_MAX = 4 * 1024 * 1024


class ErroOperador(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def chave_servidor(uid: str) -> str:
    """Identificador opaco do servidor na tela do operador (ele não precisa saber qual servidor é)."""
    return "s" + hashlib.sha256(str(uid).encode()).hexdigest()[:10]


def perms_servidor(permissoes: set[str]) -> list[str]:
    """Permissões de leitura levadas na credencial (nomes do servidor, app/acesso.py)."""
    p = {"live.view"}
    if "gravacoes" in permissoes:
        p.add("playback.view")
    if permissoes & {"eventos", "placas", "faces"}:
        p.add("events.view")
    if "placas" in permissoes:
        p.add("lpr.view")
    if "faces" in permissoes:
        p.add("face.view")
    return sorted(p)


def _ip_util(v: str) -> bool:
    try:
        ip = ipaddress.ip_address(v.split("%")[0])
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified)


class Operadores:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self.arquivo_chave = central.ac.pasta / "credenciais.pem"
        self._chave: Ed25519PrivateKey | None = None
        self._lock = threading.Lock()
        self._esperas: dict[str, threading.Event] = {}

    # ------------------------------------------------------------------ chave das credenciais
    def chave(self) -> Ed25519PrivateKey:
        with self._lock:
            if self._chave is None:
                if self.arquivo_chave.exists():
                    k = serialization.load_pem_private_key(self.arquivo_chave.read_bytes(), None)
                    if not isinstance(k, Ed25519PrivateKey):
                        raise ErroOperador("Chave das credenciais da Central inválida", 500)
                else:
                    k = Ed25519PrivateKey.generate()
                    tmp = self.arquivo_chave.with_suffix(".tmp")
                    tmp.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
                    try:
                        os.chmod(tmp, 0o600)
                    except OSError:
                        pass
                    tmp.replace(self.arquivo_chave)
                    log.warning("chave das credenciais de vídeo criada em %s", self.arquivo_chave)
                self._chave = k
            return self._chave

    def chave_publica_b64(self) -> str:
        pub = self.chave().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return base64.b64encode(pub).decode()

    def assinar(self, dados: dict) -> str:
        corpo = _b64e(json.dumps(dados, separators=(",", ":"), ensure_ascii=False).encode())
        return f"VC1.{corpo}.{_b64e(self.chave().sign(f'VC1.{corpo}'.encode()))}"

    # ------------------------------------------------------------------ quem é o operador
    def escopo(self, u: dict) -> tuple[list[str] | None, set[str]]:
        """(instalações que vê — None = todas, permissões)."""
        if u.get("papel") == "admin":
            return None, set(PERMISSOES)
        if u.get("papel") != "operador":
            raise ErroOperador("Só operadores e administradores usam a operação", 403)
        r = self.banco.um("SELECT instalacoes, permissoes FROM usuarios WHERE id = %s", (u["id"],)) or {}
        inst = r.get("instalacoes")
        return ([str(i) for i in inst] if inst is not None else None), set(r.get("permissoes") or []) & set(PERMISSOES)

    def _filtro(self, inst: list[str] | None, coluna: str) -> tuple[str, list]:
        if inst is None:
            return "", []
        return f" AND {coluna} = ANY(%s::uuid[])", [inst]

    # ------------------------------------------------------------------ catálogo e acesso ao vídeo
    def _servidores(self, inst: list[str] | None) -> dict[str, dict]:
        f, a = self._filtro(inst, "s.instalacao_uid")
        rows = self.banco.todos("SELECT s.uid, s.nome, s.instalacao_uid, s.inventario, s.origem, s.endereco_operadores "
                                "FROM servidores s WHERE NOT s.revogado" + f, tuple(a))
        return {str(r["uid"]): r for r in rows}

    def endereco(self, srv: dict) -> tuple[str, str, str]:
        """(URL base HTTPS, impressão digital do certificado, motivo quando não há como chegar)."""
        inv = srv.get("inventario") or {}
        acesso = (inv.get("extra") or {}).get("acesso") or {}
        porta, sha = acesso.get("https_port"), str(acesso.get("tls_sha256") or "")
        manual = (srv.get("endereco_operadores") or "").strip()
        if manual:
            host, p = host_porta(manual)
            porta = p or porta
        else:
            host = ""
            for rede in inv.get("redes") or []:
                for e in rede.get("enderecos") or []:
                    if ":" not in e and _ip_util(e):
                        host = e
                        break
                if host:
                    break
            if not host:
                origem = str(srv.get("origem") or "")          # ipv4:10.0.0.5:51234 (quem conectou no canal)
                if origem.startswith("ipv4:"):
                    host = origem[5:].rsplit(":", 1)[0]
        if not porta:
            return "", sha, "o servidor não oferece HTTPS (vídeo direto exige conexão criptografada)"
        if not host:
            return "", sha, "endereço do servidor para as estações não definido"
        h = f"[{host}]" if ":" in host and not host.startswith("[") else host
        return f"https://{h}:{int(porta)}", sha.upper(), ""

    def cameras(self, u: dict) -> list[dict]:
        inst, _ = self.escopo(u)
        f, a = self._filtro(inst, "c.instalacao_uid")
        rows = self.banco.todos(
            "SELECT c.uid, c.nome, c.setor, c.online, c.ativa, c.sem_imagem, c.grava, c.servidor_uid, "
            "c.instalacao_uid, i.nome AS instalacao FROM cameras c JOIN instalacoes i ON i.uid = c.instalacao_uid "
            "LEFT JOIN servidores s ON s.uid = c.servidor_uid "
            "WHERE c.servidor_uid IS NOT NULL AND c.ativa AND NOT COALESCE(s.revogado, FALSE)" + f +
            " ORDER BY i.nome, c.setor, c.nome", tuple(a))
        out = []
        for r in rows:
            srv = str(r["servidor_uid"])
            online = self.central.online(srv)
            out.append({"uid": str(r["uid"]), "nome": r["nome"], "setor": r["setor"] or "",
                        "instalacao_uid": str(r["instalacao_uid"]), "instalacao": r["instalacao"],
                        "online": bool(r["online"]) and online, "grava": bool(r["grava"]),
                        "disponivel": online, "motivo": "" if online else "sem comunicação com o local",
                        "s": chave_servidor(srv)})
        return out

    def acesso(self, u: dict, ip: str = "") -> dict:
        """Credenciais de vídeo de cada servidor com câmeras que o operador vê (a tela renova antes de vencer)."""
        inst, perms = self.escopo(u)
        f, a = self._filtro(inst, "instalacao_uid")
        cams: dict[str, list[str]] = {}
        for r in self.banco.todos("SELECT uid, servidor_uid FROM cameras WHERE servidor_uid IS NOT NULL AND ativa" + f,
                                  tuple(a)):
            cams.setdefault(str(r["servidor_uid"]), []).append(str(r["uid"]))
        agora = time.time()
        servidores, locais, indisponiveis = {}, {}, {}
        for uid, srv in self._servidores(inst).items():
            lista = cams.get(uid)
            if not lista:
                continue
            k = chave_servidor(uid)
            url, sha, motivo = self.endereco(srv)
            if not self.central.online(uid):
                motivo = "sem comunicação com o local"
            if motivo:
                indisponiveis[k] = motivo
                continue
            ids = {str(c.get("uid")): int(c.get("id_local") or 0) for c in (srv.get("inventario") or {}).get("cameras") or []}
            dados = {"v": 1, "srv": uid, "usr": u["usuario"], "nome": u.get("nome") or "", "cams": lista,
                     "perms": perms_servidor(perms), "iat": agora, "exp": agora + VALIDADE_S,
                     "jti": secrets.token_hex(12)}
            servidores[k] = {"url": url, "sha256": sha, "credencial": self.assinar(dados), "validade": agora + VALIDADE_S}
            for c in lista:
                if ids.get(c):
                    locais[c] = ids[c]
        return {"servidores": servidores, "cameras": locais, "indisponiveis": indisponiveis,
                "permissoes": sorted(perms), "validade_s": VALIDADE_S}

    # ------------------------------------------------------------------ eventos (já sincronizados na Central)
    def eventos(self, u: dict, horas: float = 24, q: str = "", tipo: str = "", instalacao: str = "",
                limite: int = 200, antes: float | None = None) -> list[dict]:
        inst, perms = self.escopo(u)
        if not perms & {"eventos", "placas", "faces"}:
            raise ErroOperador("Sem permissão para ver eventos", 403)
        where, args = ["e.ts > now() - make_interval(secs => %s)"], [max(0.1, min(horas, 24 * 90)) * 3600]
        if inst is not None:
            where.append("e.instalacao_uid = ANY(%s::uuid[])")
            args.append(inst)
        if instalacao:
            where.append("e.instalacao_uid = %s::uuid")
            args.append(instalacao)
        if "eventos" not in perms:      # só os tipos das buscas que pode fazer
            tipos = (["placa%"] if "placas" in perms else []) + (["rosto%"] if "faces" in perms else [])
            where.append("(" + " OR ".join(["e.tipo LIKE %s"] * len(tipos)) + ")")
            args.extend(tipos)
        if "placas" not in perms:
            where.append("e.tipo NOT LIKE 'placa%%'")
        if "faces" not in perms:
            where.append("e.tipo NOT LIKE 'rosto%%'")
        if tipo:
            where.append("e.tipo = %s")
            args.append(tipo[:64])
        if q.strip():
            where.append("(e.titulo ILIKE %s OR e.camera_nome ILIKE %s OR e.tipo_nome ILIKE %s)")
            args.extend([f"%{q.strip()[:100]}%"] * 3)
        if antes:
            where.append("e.ts < to_timestamp(%s)")
            args.append(antes)
        args.append(max(1, min(limite, 500)))
        rows = self.banco.todos(
            "SELECT e.uid, e.ts, e.servidor_uid, i.nome AS instalacao, e.camera_uid, e.camera_nome, e.tipo, "
            "e.tipo_nome, e.titulo, e.prioridade, e.situacao, e.tem_foto, e.foto FROM eventos e "
            "LEFT JOIN instalacoes i ON i.uid = e.instalacao_uid "
            f"WHERE {' AND '.join(where)} ORDER BY e.ts DESC LIMIT %s", tuple(args))
        out = []
        for r in rows:
            out.append({"uid": str(r["uid"]), "ts": r["ts"].timestamp(), "instalacao": r["instalacao"] or "",
                        "camera_uid": r["camera_uid"], "camera": r["camera_nome"], "tipo": r["tipo"],
                        "tipo_nome": r["tipo_nome"], "titulo": r["titulo"], "prioridade": r["prioridade"],
                        "situacao": r["situacao"], "foto": r["foto"] or "",
                        "s": chave_servidor(str(r["servidor_uid"]))})
        return out

    # ------------------------------------------------------------------ buscas em todos os servidores
    def _cameras_por_servidor(self, inst: list[str] | None) -> dict[str, list[str]]:
        f, a = self._filtro(inst, "instalacao_uid")
        out: dict[str, list[str]] = {}
        for r in self.banco.todos("SELECT uid, servidor_uid FROM cameras WHERE servidor_uid IS NOT NULL" + f,
                                  tuple(a)):
            out.setdefault(str(r["servidor_uid"]), []).append(str(r["uid"]))
        return out

    def comando_concluido(self, cid: str) -> None:
        ev = self._esperas.get(cid)
        if ev is not None:
            ev.set()

    def _espalhar(self, u: dict, tipo: str, dados: dict, inst: list[str] | None) -> tuple[list, list]:
        """Manda o mesmo pedido a cada servidor com câmeras do operador e espera as respostas (em paralelo)."""
        servidores = self._servidores(inst)
        por_srv = self._cameras_por_servidor(inst)
        pedidos, situacao = {}, []
        for uid, srv in servidores.items():
            cams = por_srv.get(uid)
            if not cams:
                continue
            if not self.central.online(uid):
                situacao.append({"servidor": srv["nome"], "s": chave_servidor(uid), "estado": "fora",
                                 "mensagem": "sem comunicação com o local: não pesquisado"})
                continue
            ev = threading.Event()
            cid = self.central.criar_comando(uid, tipo, {**dados, "cameras": cams, "usuario": u["usuario"]},
                                             u["usuario"])
            self._esperas[cid] = ev
            pedidos[cid] = (uid, srv, ev)
        fim = time.monotonic() + ESPERA_BUSCA_S
        resultados = []
        try:
            for cid, (uid, srv, ev) in pedidos.items():
                ev.wait(max(0.0, fim - time.monotonic()))
                r = self.banco.um("SELECT ok, detalhe, resultado, concluido_em FROM comandos WHERE id = %s", (cid,))
                base = {"servidor": srv["nome"], "s": chave_servidor(uid)}
                if not r or not r["concluido_em"]:
                    situacao.append({**base, "estado": "sem_resposta",
                                     "mensagem": f"sem resposta em {int(ESPERA_BUSCA_S)} s: não pesquisado"})
                elif not r["ok"]:
                    situacao.append({**base, "estado": "erro", "mensagem": r["detalhe"] or "erro"})
                else:
                    res = r["resultado"] or {}
                    itens = res.get("resultados") or []
                    situacao.append({**base, "estado": "ok", "mensagem": r["detalhe"] or "", "total": len(itens)})
                    for it in itens:
                        resultados.append({**it, "s": base["s"]})
        finally:
            for cid in pedidos:
                self._esperas.pop(cid, None)
            # Pedido sem resposta não fica guardado para ir depois; e nada da busca (foto, resultados) fica no banco
            if pedidos:
                self.banco.executar(
                    "UPDATE comandos SET concluido_em = COALESCE(concluido_em, now()), "
                    "ok = COALESCE(ok, FALSE), detalhe = COALESCE(detalhe, 'sem resposta a tempo'), "
                    "dados = '{}'::jsonb, resultado = NULL WHERE id = ANY(%s::uuid[])", (list(pedidos),))
        inst_nome = {str(r["uid"]): r["nome"] for r in self.banco.todos("SELECT uid, nome FROM instalacoes")}
        cam_info = {str(r["uid"]): r for r in self.banco.todos("SELECT uid, nome, setor, instalacao_uid FROM cameras")}
        for it in resultados:
            c = cam_info.get(it.get("camera_uid") or "")
            if c:
                it["camera"] = c["nome"] or it.get("camera") or ""
                it["setor"] = c["setor"] or ""
                it["instalacao"] = inst_nome.get(str(c["instalacao_uid"]), "")
        return resultados, situacao

    def buscar_placas(self, u: dict, q: str, desde: str, ate: str, ip: str = "") -> dict:
        inst, perms = self.escopo(u)
        if "placas" not in perms:
            raise ErroOperador("Sem permissão para buscar placas", 403)
        q = "".join(ch for ch in (q or "").upper() if ch.isalnum())[:10]
        if len(q) < 2:
            raise ErroOperador("Digite ao menos 2 letras ou números da placa")
        desde, ate = _data(desde), _data(ate)
        res, sit = self._espalhar(u, "busca.placas", {"q": q, "desde": desde, "ate": ate}, inst)
        res.sort(key=lambda r: (not r.get("exata"), -(r.get("ultima") or 0)))
        self.central.operacao(u["usuario"], "busca de placas", q, {"desde": desde, "ate": ate, "resultados": len(res),
                                                                   "servidores": len(sit)}, ip)
        return {"resultados": res, "servidores": sit}

    def buscar_faces(self, u: dict, foto_b64: str, motivo: str, desde: str, ate: str, ip: str = "") -> dict:
        inst, perms = self.escopo(u)
        if "faces" not in perms:
            raise ErroOperador("Sem permissão para a busca facial", 403)
        motivo = (motivo or "").strip()
        if len(motivo) < 10:
            raise ErroOperador("Informe a justificativa da busca (mínimo 10 caracteres)")
        try:
            foto = base64.b64decode(foto_b64 or "", validate=True)
        except ValueError:
            raise ErroOperador("Foto inválida") from None
        if not foto or len(foto) > FOTO_MAX:
            raise ErroOperador("Foto vazia ou grande demais (máximo 4 MB)")
        desde, ate = _data(desde), _data(ate)
        res, sit = self._espalhar(u, "busca.faces", {"foto": base64.b64encode(foto).decode(), "motivo": motivo[:300],
                                                     "desde": desde, "ate": ate}, inst)
        res.sort(key=lambda r: -(r.get("similaridade") or 0))
        # o histórico guarda quem, quando e por quê — nunca a foto
        self.central.operacao(u["usuario"], "busca facial", "histórico dos servidores",
                              {"motivo": motivo[:300], "desde": desde, "ate": ate, "resultados": len(res),
                               "servidores": len(sit)}, ip)
        return {"resultados": res[:200], "servidores": sit,
                "aviso": "Resultados por similaridade: confirme cada um pela evidência antes de qualquer conclusão."}

    # ------------------------------------------------------------------ revogação
    def revogar(self, usuario: str, por: str) -> int:
        """Operador desativado ou alterado: credenciais emitidas até agora deixam de valer em todos os servidores
        (o comando fica guardado para quem estiver fora do ar)."""
        agora = time.time()
        n = 0
        for r in self.banco.todos("SELECT uid FROM servidores WHERE NOT revogado"):
            self.central.criar_comando(str(r["uid"]), "credenciais.revogar", {"usuario": usuario, "ate": agora}, por)
            n += 1
        return n


def _data(v) -> str | None:
    v = str(v or "").strip()[:10]
    if not v:
        return None
    try:
        dt.datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ErroOperador("Data inválida (use AAAA-MM-DD)") from None
    return v


def host_porta(texto: str) -> tuple[str, int | None]:
    """"10.0.0.5:37443", "servidor.local", "[fe80::1]:37443" -> (host, porta ou None)."""
    t = (texto or "").strip()
    if t.startswith("["):
        host, _, resto = t[1:].partition("]")
        p = resto.lstrip(":")
        return host, int(p) if p.isdigit() else None
    if t.count(":") == 1:
        host, p = t.split(":")
        return host, int(p) if p.isdigit() else None
    return t, None


def endereco_valido(texto: str) -> bool:
    host, porta = host_porta(texto)
    if not host or len(texto) > 200 or any(c in host for c in " /\\?#@"):
        return False
    return porta is None or 0 < porta < 65536
