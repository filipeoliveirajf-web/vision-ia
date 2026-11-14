"""Login com usuário e senha (senha guardada com scrypt; sessão em cookie assinado)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time

from fastapi import HTTPException, Request

from . import config, db

log = logging.getLogger("vms.auth")
COOKIE = "vms_session"
SESSION_SECONDS = 12 * 3600
REMEMBER_SECONDS = 30 * 86400  # "Manter conectado"
_secret_file = config.DATA_DIR / "secret.key"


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


def make_token(user: dict, seconds: int = SESSION_SECONDS) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(
        {"u": user["id"], "exp": int(time.time()) + seconds}).encode()).decode()
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def read_token(token: str | None) -> dict | None:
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
    return db.one("SELECT id, username, role FROM users WHERE id = ?", (data["u"],))


def current_user(request: Request) -> dict:
    user = read_token(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Faça login")
    return user


def require_admin(request: Request) -> dict:
    user = current_user(request)
    if user["role"] != "admin":
        raise HTTPException(403, "Apenas administradores")
    return user


def ensure_admin():
    if db.one("SELECT id FROM users LIMIT 1"):
        return
    password = config.ADMIN_PASSWORD or secrets.token_urlsafe(9)
    db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
               (config.ADMIN_USER, hash_password(password), "admin", time.time()))
    if config.ADMIN_PASSWORD:
        log.warning("Usuário administrador criado: %s (senha definida na instalação)", config.ADMIN_USER)
        return
    # Senha gerada automaticamente: precisa ser mostrada uma vez para o primeiro acesso
    msg = f"Usuário administrador criado: {config.ADMIN_USER} / senha gerada: {password}"
    log.warning(msg)
    print("\n" + "=" * 70 + f"\n{msg}\nTroque a senha após o primeiro acesso.\n" + "=" * 70 + "\n", flush=True)
