"""D6 — credencial de acesso emitida pela Central (operador multi-servidor).

O operador entra na Central; a Central confere as instalações e permissões dele e assina, com a própria chave
Ed25519 (chave pública recebida pelo canal mTLS, ``BoasVindas.chave_credenciais``), uma credencial curta para
**este** servidor, com as câmeras (identificador global) e as permissões de leitura que ele pode usar aqui. O
navegador (ou o Vision IA Cliente) pega o vídeo direto deste servidor, sem passar pela Central.

* Formato: ``VC1.<dados em base64url>.<assinatura em base64url>``; a assinatura cobre ``VC1.<dados>``.
* Conferida aqui sem consultar a Central: servidor de destino, prazo (no máximo 1 h para abrir), chave da Central
  em que este servidor está registrado, operador não revogado depois da emissão.
* Só leitura (GET e vídeo ao vivo), só as permissões de ``PERMITIDAS``, só as câmeras listadas.
* Vídeo já aberto continua enquanto a credencial não for revogada e o servidor seguir na mesma Central (no máximo
  ``DURACAO_MAX`` desde a emissão); a revogação (operador desativado na Central) chega pelo canal.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import threading
import time

from . import config, db

log = logging.getLogger("credencial")

PREFIXO = "VC1"
PERMITIDAS = {"live.view", "playback.view", "events.view", "lpr.view", "face.view"}
PRAZO_MAX = 3600            # credencial vale no máximo 1 h para abrir conexões
DURACAO_MAX = 12 * 3600     # conexão aberta com ela dura no máximo 12 h
FOLGA_RELOGIO = 300         # diferença de relógio aceita entre a Central e este servidor
INTERVALO_VIGIA = 30.0      # conexões abertas conferem revogação e chave a cada 30 s
ARQUIVO = config.DATA_DIR / "central" / "credenciais.json"

_trava = threading.Lock()
_usadas: dict[str, float] = {}   # credenciais já usadas (auditoria uma vez por credencial)


class CredencialInvalida(Exception):
    pass


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


# ------------------------------------------------------------------ chave e revogações
def chave_central() -> str:
    from . import agente

    if not agente.registrado():
        return ""
    return (agente.estado() or {}).get("chave_credenciais", "")


def guardar_chave(chave_b64: str) -> None:
    """Chave pública recebida da Central na abertura do canal (troca: credenciais antigas deixam de valer)."""
    from . import agente

    chave_b64 = (chave_b64 or "").strip()
    if not chave_b64:
        return
    try:
        if len(base64.b64decode(chave_b64, validate=True)) != 32:
            raise ValueError
    except (ValueError, binascii.Error):
        log.warning("chave de credenciais da Central ignorada (formato inválido)")
        return
    e = agente.estado()
    if not e or e.get("chave_credenciais") == chave_b64:
        return
    e["chave_credenciais"] = chave_b64
    agente._gravar(agente.ESTADO, json.dumps(e, ensure_ascii=False).encode("utf-8"))  # noqa: SLF001
    log.info("chave das credenciais de vídeo da Central atualizada")


def _revogacoes() -> dict:
    try:
        d = json.loads(ARQUIVO.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def revogar(usuario: str, ate: float | None = None) -> dict:
    """Credenciais do operador emitidas até ``ate`` deixam de valer ("*" = de todos os operadores)."""
    usuario = str(usuario or "").strip()[:120]
    if not usuario:
        raise CredencialInvalida("operador não informado")
    ate = float(ate or time.time())
    with _trava:
        d = _revogacoes()
        rev = d.setdefault("revogados", {})
        rev[usuario] = max(float(rev.get(usuario) or 0), ate)
        ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        tmp = ARQUIVO.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ARQUIVO)
    return {"usuario": usuario, "ate": ate}


def _revogada(dados: dict) -> bool:
    rev = _revogacoes().get("revogados") or {}
    emitida = float(dados.get("iat") or 0)
    return any(emitida <= float(rev.get(k) or 0) for k in (dados.get("usr"), "*"))


# ------------------------------------------------------------------ conferência
def _assinada(token: str) -> dict:
    """Confere formato e assinatura da Central em que este servidor está registrado; devolve os dados."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    partes = (token or "").strip().split(".")
    if len(partes) != 3 or partes[0] != PREFIXO or len(token) > 8000:
        raise CredencialInvalida("formato")
    chave = chave_central()
    if not chave:
        raise CredencialInvalida("servidor sem Central ou sem a chave das credenciais")
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(chave))
        pub.verify(_b64d(partes[2]), f"{partes[0]}.{partes[1]}".encode())
        dados = json.loads(_b64d(partes[1]))
    except (InvalidSignature, ValueError, binascii.Error):
        raise CredencialInvalida("assinatura") from None
    if not isinstance(dados, dict) or dados.get("v") != 1:
        raise CredencialInvalida("versão")
    return dados


def ler(token: str, agora: float | None = None) -> dict:
    """Confere a credencial e devolve os dados dela. Erro: CredencialInvalida (com o motivo, para o log)."""
    from . import server

    agora = time.time() if agora is None else agora
    dados = _assinada(token)
    if dados.get("tipo", "video") != "video":
        raise CredencialInvalida("tipo")
    if dados.get("srv") != server.identity()["uid"]:
        raise CredencialInvalida("emitida para outro servidor")
    try:
        iat, exp = float(dados["iat"]), float(dados["exp"])
    except (KeyError, TypeError, ValueError):
        raise CredencialInvalida("prazo") from None
    if exp - iat > PRAZO_MAX or iat > agora + FOLGA_RELOGIO:
        raise CredencialInvalida("prazo")
    if agora > exp:
        raise CredencialInvalida("vencida")
    if not isinstance(dados.get("usr"), str) or not dados["usr"]:
        raise CredencialInvalida("operador")
    if not isinstance(dados.get("cams"), list) or not isinstance(dados.get("perms"), list):
        raise CredencialInvalida("câmeras ou permissões")
    if _revogada(dados):
        raise CredencialInvalida("revogada")
    return dados


def ainda_vale(dados: dict, chave: str) -> bool:
    """Para conexões abertas: mesma chave da Central, não revogada, dentro da duração máxima."""
    try:
        return (chave_central() == chave and not _revogada(dados)
                and time.time() < float(dados["iat"]) + DURACAO_MAX)
    except (KeyError, TypeError, ValueError):
        return False


def contexto(token: str, ip: str = ""):
    """Contexto de acesso (acesso.Ctx) de quem chega com a credencial: só leitura, só as câmeras dela."""
    from . import acesso, empresas

    dados = ler(token)
    uids = [str(u) for u in dados["cams"][:2000] if isinstance(u, str)]
    ids = [r["id"] for r in db.query(f"SELECT id FROM cameras WHERE uid IN ({','.join('?' * len(uids)) or 'NULL'}) "
                                     "AND COALESCE(transferida_para, '') = ''", tuple(uids))] if uids else []
    usuario = {"id": None, "username": f"{dados['usr'][:100]} (Central)", "role": "central", "company_id": None,
               "full_name": str(dados.get("nome") or "")[:120], "must_change": 0, "active": 1, "scope": "{}"}
    ctx = acesso.Ctx(user=usuario, perms={p for p in dados["perms"] if p in PERMITIDAS},
                     company_id=empresas.default_company_id(), scope={"cameras": ids or [-1]}, ip=ip)
    ctx.credencial = dados
    ctx.chave_central = chave_central()
    _auditar(ctx, dados)
    return ctx


def _auditar(ctx, dados: dict) -> None:
    """Primeiro uso de cada credencial vai para a auditoria (quem, de qual Central, quais câmeras)."""
    from . import auditoria

    jti = str(dados.get("jti") or "")
    agora = time.time()
    with _trava:
        for k, t in list(_usadas.items()):
            if t < agora - PRAZO_MAX - FOLGA_RELOGIO:
                del _usadas[k]
        if not jti or jti in _usadas:
            return
        _usadas[jti] = agora
    auditoria.log_action(ctx, "central_credencial", dados.get("usr", ""),
                         {"cameras": len(dados.get("cams") or []), "permissoes": sorted(ctx.perms),
                          "validade": dados.get("exp")})


class Vigia:
    """Mesmo papel do auth.SessionWatch para conexões abertas com credencial da Central."""

    def __init__(self, ctx, every: float | None = None):
        self.dados, self.chave = ctx.credencial, ctx.chave_central
        self.every = INTERVALO_VIGIA if every is None else every
        self.next = time.monotonic() + self.every

    def alive(self) -> bool:
        now = time.monotonic()
        if now < self.next:
            return True
        self.next = now + self.every
        return ainda_vale(self.dados, self.chave)


# ------------------------------------------------------------------ painel do servidor (D7)
PAINEL_PRAZO = 300          # a credencial de painel vale no máximo 5 min e uma vez só
PAINEL_SESSAO = 8 * 3600    # sessão aberta com ela
SUFIXO = "@central"          # usuários locais criados para quem vem da Central
_painel_usadas: dict[str, float] = {}


def usuario_local(usuario: str) -> str:
    return f"{usuario}{SUFIXO}"


def ler_painel(token: str, agora: float | None = None) -> dict:
    """Credencial para abrir o painel deste servidor com o perfil definido na Central (uso único)."""
    from . import acesso, server

    agora = time.time() if agora is None else agora
    dados = _assinada(token)
    if dados.get("tipo") != "painel":
        raise CredencialInvalida("tipo")
    if dados.get("srv") != server.identity()["uid"]:
        raise CredencialInvalida("emitida para outro servidor")
    try:
        iat, exp = float(dados["iat"]), float(dados["exp"])
    except (KeyError, TypeError, ValueError):
        raise CredencialInvalida("prazo") from None
    if exp - iat > PAINEL_PRAZO or iat > agora + FOLGA_RELOGIO:
        raise CredencialInvalida("prazo")
    if agora > exp:
        raise CredencialInvalida("vencida")
    usr = dados.get("usr")
    if not isinstance(usr, str) or not usr or len(usr) > 60 or any(c in usr for c in " @/\\"):
        raise CredencialInvalida("usuário")
    perfil = dados.get("perfil")
    if not isinstance(perfil, str) or perfil not in acesso.ROLES:
        raise CredencialInvalida("perfil")
    if _revogada(dados):
        raise CredencialInvalida("revogada")
    jti = str(dados.get("jti") or "")
    with _trava:
        for k, t in list(_painel_usadas.items()):
            if t < agora - PAINEL_PRAZO - FOLGA_RELOGIO:
                del _painel_usadas[k]
        if not jti or jti in _painel_usadas:
            raise CredencialInvalida("já usada")
        _painel_usadas[jti] = agora
    return dados


def entrar_painel(token: str, ip: str = "", agente: str = "") -> tuple[dict, str]:
    """Abre uma sessão local para o usuário da Central (criado na primeira vez; o perfil vem sempre da Central).
    Devolve (usuário, token da sessão)."""
    import secrets as _secrets

    from . import auditoria, auth, empresas

    dados = ler_painel(token)
    nome = usuario_local(dados["usr"])
    perfil = dados["perfil"]
    empresa = None if perfil == "superadmin" else empresas.default_company_id()
    completo = (str(dados.get("nome") or dados["usr"])[:100] + " (Central)")
    u = db.one("SELECT id FROM users WHERE username = ?", (nome,))
    if u:
        db.execute("UPDATE users SET role = ?, company_id = ?, full_name = ?, active = 1, must_change = 0 WHERE id = ?",
                   (perfil, empresa, completo, u["id"]))
    else:
        # senha aleatória que ninguém conhece: este usuário só entra pela Central
        db.execute("INSERT INTO users (username, password_hash, role, company_id, full_name, created_at, "
                   "password_changed_at, must_change, active) VALUES (?,?,?,?,?,?,?,0,1)",
                   (nome, auth.hash_password(_secrets.token_urlsafe(32)), perfil, empresa, completo, time.time(),
                    time.time()))
    user = db.one(f"SELECT {auth.USER_FIELDS} FROM users WHERE username = ?", (nome,))
    sessao = auth.create_session(user, PAINEL_SESSAO, ip, agente)
    auditoria.log_action(user, "login_central", nome, {"perfil": perfil, "credencial": dados.get("jti")}, ip=ip,
                         company_id=empresa)
    return user, sessao


def desativar_locais(usuario: str) -> int:
    """Revogação na Central: o usuário local correspondente é desativado e as sessões dele caem."""
    from . import auth

    if usuario == "*":
        rows = db.query("SELECT id FROM users WHERE username LIKE ?", ("%" + SUFIXO,))
    else:
        rows = db.query("SELECT id FROM users WHERE username = ?", (usuario_local(usuario),))
    for r in rows:
        db.execute("UPDATE users SET active = 0 WHERE id = ?", (r["id"],))
        auth.revoke_user(r["id"])
    return len(rows)


# ------------------------------------------------------------------ emissão (testes e ferramentas)
def assinar(dados: dict, chave_privada) -> str:
    """Monta uma credencial (a Central usa o mesmo formato em central/operacao.py)."""
    corpo = _b64e(json.dumps(dados, separators=(",", ":"), ensure_ascii=False).encode())
    return f"{PREFIXO}.{corpo}.{_b64e(chave_privada.sign(f'{PREFIXO}.{corpo}'.encode()))}"
