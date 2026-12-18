"""Verificação em duas etapas (TOTP, RFC 6238) usada pelo servidor e pela Central.

Compatível com Google Authenticator, Microsoft Authenticator, Authy etc. Fica em ``app/protocolo`` porque vai
também no instalador da Central (que leva só esta pasta do servidor).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import secrets
import struct
import time
from urllib.parse import quote


def novo_segredo() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(segredo: str, contador: int) -> str:
    chave = base64.b32decode(segredo + "=" * (-len(segredo) % 8), casefold=True)
    h = hmac.new(chave, struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    codigo = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{codigo:06d}"


def codigo(segredo: str, em: float | None = None) -> str:
    return _hotp(segredo, int((em or time.time()) // 30))


def passo(codigo_digitado: str, segredo: str, janela: int = 1) -> int | None:
    """Passo de 30 s em que o código vale (para recusar o mesmo código duas vezes), ou None se não vale."""
    c = re.sub(r"\s", "", codigo_digitado or "")
    if not segredo or not re.fullmatch(r"\d{6}", c):
        return None
    agora = int(time.time() // 30)
    for i in range(-janela, janela + 1):
        if hmac.compare_digest(_hotp(segredo, agora + i), c):
            return agora + i
    return None


def confere(segredo: str, codigo_digitado: str, janela: int = 1) -> bool:
    return passo(codigo_digitado, segredo, janela) is not None


def uri(segredo: str, conta: str, emissor: str = "Vision IA") -> str:
    return (f"otpauth://totp/{quote(emissor)}:{quote(conta)}?secret={segredo}&issuer={quote(emissor)}"
            "&digits=6&period=30")


def qr_svg(texto: str) -> str:
    import qrcode
    import qrcode.image.svg

    img = qrcode.make(texto, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def codigos_recuperacao(n: int = 8) -> list[str]:
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(n)]


def hash_recuperacao(c: str) -> str:
    return hashlib.sha256(c.strip().lower().encode()).hexdigest()
