"""Segurança: criptografia de credenciais, autenticação em dois fatores (TOTP), política de senhas e
limite de tentativas.

- Credenciais de câmeras e gravadores ficam cifradas no banco (AES-256-GCM). A chave é derivada do
  arquivo secret.key da pasta de dados, que só administradores do Windows conseguem ler.
- TOTP (RFC 6238) compatível com Google Authenticator, Microsoft Authenticator, Authy etc.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import threading
import time
from urllib.parse import quote, urlsplit, urlunsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config

PREFIX = "enc.v1."
MASK = "********"
_key_file = config.DATA_DIR / "secret.key"


def _master() -> bytes:
    if not _key_file.exists():
        _key_file.write_bytes(secrets.token_bytes(32))
        try:
            _key_file.chmod(0o600)
        except OSError:
            pass
    return _key_file.read_bytes()


def _derive(purpose: bytes, master: bytes | None = None) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=b"vision-ia", info=purpose).derive(master or _master())


_aes = AESGCM(_derive(b"credenciais"))


def encrypt(text: str) -> str:
    if not text or text.startswith(PREFIX):
        return text
    nonce = secrets.token_bytes(12)
    ct = _aes.encrypt(nonce, text.encode(), b"vms")
    return PREFIX + base64.urlsafe_b64encode(nonce + ct).decode().rstrip("=")


_img_aes = AESGCM(_derive(b"imagens"))


def encrypt_bytes(data: bytes) -> bytes:
    """Cifra um arquivo (foto de veículo) com AES-256-GCM; a chave deriva do secret.key da instalação."""
    nonce = secrets.token_bytes(12)
    return b"VIMG1" + nonce + _img_aes.encrypt(nonce, data, b"vms-img")


def decrypt_bytes(blob: bytes) -> bytes:
    if not blob.startswith(b"VIMG1"):
        return blob
    return _img_aes.decrypt(blob[5:17], blob[17:], b"vms-img")


def decrypt(value: str | None) -> str:
    if not value or not value.startswith(PREFIX):
        return value or ""
    raw = value[len(PREFIX):]
    raw += "=" * (-len(raw) % 4)
    data = base64.urlsafe_b64decode(raw)
    try:
        return _aes.decrypt(data[:12], data[12:], b"vms").decode()
    except Exception:  # noqa: BLE001 - chave trocada ou dado corrompido
        return ""


# ------------------------------------------------------------------ endereços com senha (rtsp://u:senha@ip/...)
def _split_userinfo(url: str):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if "@" not in parts.netloc:
        return None
    userinfo, host = parts.netloc.rsplit("@", 1)
    user, sep, pw = userinfo.partition(":")
    return parts, user, sep, pw, host


# Alguns fabricantes (Xiongmai/iCSee) levam a senha no caminho: /user=x&password=y&channel=1...
_PATH_PW = re.compile(r"(?i)([/?&;]password=)([^&;?#/]*)")


def _map_path_pw(url: str, fn) -> str:
    return _PATH_PW.sub(lambda m: m.group(1) + fn(m.group(2)), url)


def seal_url(url: str | None) -> str | None:
    """Cifra a senha que vai dentro do endereço (o resto continua legível para busca e exibição)."""
    if not url:
        return url
    url = _map_path_pw(url, lambda p: encrypt(p) if p and p != MASK else p)
    s = _split_userinfo(url)
    if not s:
        return url
    parts, user, sep, pw, host = s
    if not sep or not pw or pw.startswith(PREFIX):
        return url
    # A senha é guardada exatamente como estava no endereço (com os %XX), para voltar idêntica
    return urlunsplit(parts._replace(netloc=f"{user}:{encrypt(pw)}@{host}"))


def open_url(url: str | None) -> str | None:
    """Endereço com a senha original (para uso interno: FFmpeg, ONVIF, PTZ)."""
    if not url:
        return url
    url = _map_path_pw(url, lambda p: decrypt(p) if p.startswith(PREFIX) else p)
    s = _split_userinfo(url)
    if not s:
        return url
    parts, user, sep, pw, host = s
    if not pw.startswith(PREFIX):
        return url
    return urlunsplit(parts._replace(netloc=f"{user}:{decrypt(pw)}@{host}"))


def mask_url(url: str | None) -> str | None:
    """Endereço para a interface: a senha nunca sai do servidor."""
    if not url:
        return url
    url = _map_path_pw(url, lambda p: MASK if p else p)
    s = _split_userinfo(url)
    if not s:
        return url
    parts, user, sep, pw, host = s
    if not sep or not pw:
        return url
    return urlunsplit(parts._replace(netloc=f"{user}:{MASK}@{host}"))


def keep_password(new_url: str | None, stored_url: str | None) -> str | None:
    """Ao editar sem redigitar a senha (campo com ********), mantém a senha guardada."""
    if not new_url or MASK not in new_url:
        return new_url
    if _PATH_PW.search(new_url):
        old = [m.group(2) for m in _PATH_PW.finditer(open_url(stored_url) or "")]
        it = iter(old)
        new_url = _map_path_pw(new_url, lambda p: next(it, "") if p == MASK else p)
        if MASK not in new_url:
            return new_url
    s_new, s_old = _split_userinfo(new_url), _split_userinfo(open_url(stored_url) or "")
    if not s_new:
        return new_url
    parts, user, sep, pw, host = s_new
    if pw != MASK:
        return new_url
    old_pw = s_old[3] if s_old else ""
    return urlunsplit(parts._replace(netloc=f"{user}:{old_pw}@{host}" if old_pw else f"{user}@{host}"))


# ------------------------------------------------------------------ política de senhas
MIN_LENGTH = 8


def password_problem(password: str, username: str = "") -> str | None:
    """Motivo da senha ser fraca (ou None se atende à política)."""
    if len(password) < MIN_LENGTH:
        return f"A senha precisa ter ao menos {MIN_LENGTH} caracteres"
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "A senha precisa ter letras e números"
    if username and username.lower() in password.lower():
        return "A senha não pode conter o nome do usuário"
    if password.lower() in {"12345678", "password", "senha123", "admin123", "visionia1", "qwerty123"}:
        return "Senha muito comum"
    return None


# ------------------------------------------------------------------ TOTP (autenticação em dois fatores)
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    code = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp(secret: str, at: float | None = None) -> str:
    return _hotp(secret, int((at or time.time()) // 30))


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    code = re.sub(r"\s", "", code or "")
    if not secret or not re.fullmatch(r"\d{6}", code):
        return False
    step = int(time.time() // 30)
    return any(hmac.compare_digest(_hotp(secret, step + i), code) for i in range(-window, window + 1))


def otpauth_uri(secret: str, account: str, issuer: str = "Vision IA") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


def qr_svg(text: str) -> str:
    import io

    import qrcode
    import qrcode.image.svg

    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def new_recovery_codes(n: int = 8) -> list[str]:
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(n)]


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().lower().encode()).hexdigest()


# ------------------------------------------------------------------ limite de tentativas
class LoginGuard:
    """Bloqueia por alguns minutos após várias senhas erradas (por usuário e por IP)."""

    def __init__(self, max_failures: int = 5, window: float = 600, lock_for: float = 300):
        self.max, self.window, self.lock_for = max_failures, window, lock_for
        self.fails: dict[str, list[float]] = {}
        self.locked: dict[str, float] = {}
        self.lock = threading.Lock()

    def blocked(self, *keys: str) -> float:
        now = time.time()
        with self.lock:
            return max([self.locked.get(k, 0) - now for k in keys] + [0])

    def _prune(self, now: float):
        # Tentativas com nomes inventados não podem crescer a memória sem limite
        if len(self.fails) + len(self.locked) < 5000:
            return
        self.fails = {k: v for k, v in self.fails.items() if v and now - v[-1] < self.window}
        self.locked = {k: t for k, t in self.locked.items() if t > now}

    def fail(self, *keys: str):
        now = time.time()
        with self.lock:
            self._prune(now)
            for k in keys:
                lst = [t for t in self.fails.get(k, []) if now - t < self.window] + [now]
                self.fails[k] = lst
                if len(lst) >= self.max:
                    self.locked[k] = now + self.lock_for
                    self.fails[k] = []

    def ok(self, *keys: str):
        with self.lock:
            for k in keys:
                self.fails.pop(k, None)
                self.locked.pop(k, None)


login_guard = LoginGuard()


class RateLimiter:
    """Limite de requisições por IP (proteção contra abuso e varreduras)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, tuple[int, int]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        minute = int(time.time() // 60)
        with self.lock:
            m, n = self.hits.get(key, (minute, 0))
            if m != minute:
                m, n = minute, 0
            n += 1
            self.hits[key] = (m, n)
            if len(self.hits) > 5000:
                self.hits = {k: v for k, v in self.hits.items() if v[0] == minute}
            return n <= self.per_minute


# ------------------------------------------------------------------ migração das senhas já guardadas
def seal_stored():
    """Cifra senhas de câmeras e gravadores gravadas em texto puro por versões anteriores."""
    from . import db

    n = 0
    for c in db.query("SELECT id, main_url, sub_url FROM cameras"):
        m, s = seal_url(c["main_url"]), seal_url(c["sub_url"])
        if (m, s) != (c["main_url"], c["sub_url"]):
            db.execute("UPDATE cameras SET main_url = ?, sub_url = ? WHERE id = ?", (m, s, c["id"]))
            n += 1
    for r in db.query("SELECT id, password FROM recorders"):
        if r["password"] and not r["password"].startswith(PREFIX):
            db.execute("UPDATE recorders SET password = ? WHERE id = ?", (encrypt(r["password"]), r["id"]))
            n += 1
    return n


def opens_with(master: bytes, value: str) -> bool:
    """O valor cifrado abre com esta chave mestra? (teste de restauração: a chave do backup serve para o banco dele)"""
    if not value or not value.startswith(PREFIX):
        return True
    raw = value[len(PREFIX):]
    raw += "=" * (-len(raw) % 4)
    try:
        data = base64.urlsafe_b64decode(raw)
        AESGCM(_derive(b"credenciais", master)).decrypt(data[:12], data[12:], b"vms")
        return True
    except Exception:  # noqa: BLE001
        return False
