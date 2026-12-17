"""Login: senha (scrypt), verificação em duas etapas opcional (TOTP) e sessões revogáveis.

O navegador recebe um cookie assinado (HttpOnly, SameSite=Strict) com o id da sessão; cada sessão
fica registrada no banco (IP, programa, último acesso) e pode ser encerrada pelo usuário ou por um
administrador. Tentativas erradas seguidas bloqueiam o usuário e o IP por alguns minutos.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time

from fastapi import HTTPException, Request

from . import config, db, seguranca

log = logging.getLogger("vms.auth")
COOKIE = "vms_session"
SESSION_SECONDS = 12 * 3600
REMEMBER_SECONDS = 30 * 86400  # "Manter conectado"
_secret_file = config.DATA_DIR / "secret.key"
USER_FIELDS = ("id, username, role, company_id, full_name, email, scope, must_change, mfa_enabled, active, "
               "last_login, perm_grant, perm_deny, interface")


def _secret() -> bytes:
    if not _secret_file.exists():
        _secret_file.write_bytes(secrets.token_bytes(32))
        _secret_file.chmod(0o600)
    return _secret_file.read_bytes()


SECRET = _secret()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:
        return False


# ------------------------------------------------------------------ sessões
def create_session(user: dict, seconds: int, ip: str = "", agent: str = "") -> str:
    sid = secrets.token_urlsafe(18)
    now = time.time()
    db.execute("INSERT INTO sessions (id, user_id, created_at, last_seen, expires, ip, agent) VALUES (?,?,?,?,?,?,?)",
               (sid, user["id"], now, now, now + seconds, ip, (agent or "")[:300]))
    db.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, user["id"]))
    # limpeza de sessões antigas
    db.execute("DELETE FROM sessions WHERE expires < ?", (now - 7 * 86400,))
    return make_token(user, seconds, sid)


def make_token(user: dict, seconds: int = SESSION_SECONDS, sid: str = "") -> str:
    payload = base64.urlsafe_b64encode(json.dumps(
        {"u": user["id"], "s": sid, "exp": int(time.time()) + seconds}).encode()).decode()
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _decode(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    payload, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest(), sig):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except ValueError:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return data


def read_token(token: str | None) -> dict | None:
    data = _decode(token)
    if not data or not data.get("s"):
        return None
    s = db.one("SELECT * FROM sessions WHERE id = ?", (data["s"],))
    now = time.time()
    if not s or s["revoked"] or s["expires"] < now or s["user_id"] != data["u"]:
        return None
    if now - s["last_seen"] > 60:
        db.execute("UPDATE sessions SET last_seen = ? WHERE id = ?", (now, s["id"]))
    user = db.one(f"SELECT {USER_FIELDS} FROM users WHERE id = ?", (data["u"],))
    if not user or not user["active"]:
        return None
    if user["role"] != "superadmin" and user.get("company_id") and _company_blocked(user["company_id"]):
        return None
    user["session_id"] = s["id"]
    return user


class SessionWatch:
    """Conexões longas (vídeo ao vivo, eventos em tempo real) conferem de tempos em tempos se a sessão
    continua valendo: saiu do sistema, foi desativado ou a empresa foi suspensa -> a transmissão para."""

    def __init__(self, token: str | None, every: float = 30.0):
        self.token, self.every = token, every
        self.next = time.monotonic() + every

    def alive(self) -> bool:
        now = time.monotonic()
        if now < self.next:
            return True
        self.next = now + self.every
        user = read_token(self.token)
        return bool(user) and not user["must_change"]


def _company_blocked(cid: int) -> bool:
    """Empresa suspensa ou cancelada: os usuários dela não entram (o servidor continua gravando)."""
    r = db.one("SELECT status FROM companies WHERE id = ?", (cid,))
    return bool(r) and (r["status"] or "ativo") != "ativo"


def revoke(session_id: str):
    db.execute("UPDATE sessions SET revoked = 1 WHERE id = ?", (session_id,))


def revoke_user(user_id: int, except_session: str | None = None):
    db.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ? AND id != ?", (user_id, except_session or ""))


# Rotas liberadas enquanto o usuário precisa trocar a senha
CHANGE_ALLOWED = ("/api/me", "/api/me/password", "/api/logout", "/api/info")


def current_user(request: Request) -> dict:
    user = read_token(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Faça login")
    if user["must_change"] and request.url.path not in CHANGE_ALLOWED:
        raise HTTPException(403, "Troque a senha para continuar")
    return user


# ------------------------------------------------------------------ login
def login(username: str, password: str, code: str, ip: str) -> dict:
    """Confere usuário, senha e (se ativado) o código de verificação. Devolve o usuário ou lança erro."""
    from . import auditoria

    keys = (f"u:{username.lower()}", f"ip:{ip}")
    wait = seguranca.login_guard.blocked(*keys)
    if wait > 0:
        auditoria.log_action({"username": username}, "login_bloqueado", username, {"ip": ip}, ok=False, ip=ip)
        raise HTTPException(429, f"Muitas tentativas. Tente de novo em {int(wait // 60) + 1} minuto(s).")
    u = db.one("SELECT * FROM users WHERE username = ?", (username,))
    if not u or not verify_password(password, u["password_hash"]):
        seguranca.login_guard.fail(*keys)
        auditoria.log_action({"username": username, "id": u["id"] if u else None}, "login_falhou", username,
                             {"motivo": "senha"}, ok=False, ip=ip, company_id=u["company_id"] if u else None)
        time.sleep(1)
        raise HTTPException(401, "Usuário ou senha inválidos")
    if not u["active"]:
        raise HTTPException(403, "Usuário desativado")
    if u["role"] != "superadmin" and u.get("company_id") and _company_blocked(u["company_id"]):
        auditoria.log_action(u, "login_falhou", username, {"motivo": "empresa suspensa"}, ok=False, ip=ip)
        raise HTTPException(403, "Acesso suspenso para esta empresa. Fale com o fornecedor.")
    if u["mfa_enabled"]:
        if not code:
            return {"mfa_required": True}
        ok = seguranca.verify_totp(seguranca.decrypt(u["mfa_secret"]), code)
        if not ok:
            codes = json.loads(u["recovery_codes"] or "[]")
            h = seguranca.hash_code(code)
            if h in codes:
                codes.remove(h)
                db.execute("UPDATE users SET recovery_codes = ? WHERE id = ?", (json.dumps(codes), u["id"]))
                ok = True
        if not ok:
            seguranca.login_guard.fail(*keys)
            auditoria.log_action(u, "login_falhou", username, {"motivo": "codigo"}, ok=False, ip=ip)
            raise HTTPException(401, "Código de verificação inválido")
    seguranca.login_guard.ok(*keys)
    return u


def ensure_admin():
    if db.one("SELECT id FROM users LIMIT 1"):
        _forget_install_password()  # instalações antigas (0.11 e anteriores) deixavam a senha no arquivo
        return
    password = config.ADMIN_PASSWORD or secrets.token_urlsafe(9)
    db.execute("INSERT INTO users (username, password_hash, role, created_at, password_changed_at, must_change) "
               "VALUES (?,?,?,?,?,?)",
               (config.ADMIN_USER, hash_password(password), "superadmin", time.time(), time.time(),
                0 if config.ADMIN_PASSWORD else 1))
    if config.ADMIN_PASSWORD:
        log.warning("Usuário administrador criado: %s (senha definida na instalação)", config.ADMIN_USER)
        _forget_install_password()
        return
    # Senha gerada automaticamente: precisa ser mostrada uma vez para o primeiro acesso
    msg = f"Usuário administrador criado: {config.ADMIN_USER} / senha gerada: {password}"
    log.warning(msg)
    print("\n" + "=" * 70 + f"\n{msg}\nTroque a senha após o primeiro acesso.\n" + "=" * 70 + "\n", flush=True)


def _forget_install_password():
    """A senha da instalação só serve para criar o primeiro usuário: some do arquivo de configuração."""
    import os
    from pathlib import Path

    path = os.environ.get("VMS_CONFIG")
    if not path or not Path(path).is_file():
        return
    try:
        p = Path(path)
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = [ln for ln in lines if not ln.strip().startswith("VMS_ADMIN_PASSWORD=")]
        if len(kept) != len(lines):
            kept.append("# VMS_ADMIN_PASSWORD removida após criar o administrador (recuperação: vision_ia.py --redefinir-senha admin)")
            p.write_text("\r\n".join(kept) + "\r\n", encoding="utf-8")
            log.warning("senha inicial removida de %s", p)
    except OSError as e:
        log.warning("não foi possível remover a senha inicial de %s: %s", path, e)


def reset_password_cli(username: str) -> str:
    """Recuperação local (no próprio servidor): gera senha temporária e exige a troca no próximo acesso."""
    db.init()
    u = db.one("SELECT id FROM users WHERE username = ?", (username,))
    if not u:
        raise SystemExit(f"Usuário {username} não existe")
    temp = "Tmp" + secrets.token_hex(4) + "9"
    db.execute("UPDATE users SET password_hash = ?, must_change = 1, mfa_enabled = 0, mfa_secret = NULL, "
               "active = 1 WHERE id = ?", (hash_password(temp), u["id"]))
    revoke_user(u["id"])
    from . import auditoria

    auditoria.log_action({"username": "console-local"}, "senha_redefinida", username, {"via": "linha de comando"})
    return temp
