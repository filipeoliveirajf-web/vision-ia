"""HTTPS do servidor.

Modos (variável VMS_HTTPS):
- sem valor (padrão, desde a Etapa 7): HTTP na porta VMS_PORT (8080, clientes antigos continuam funcionando) e
  HTTPS na porta VMS_HTTPS_PORT (8443). O Vision IA Cliente passa a usar o HTTPS e fixa o certificado;
- 1: só HTTPS, na própria VMS_PORT (comportamento das versões anteriores com VMS_HTTPS=1);
- 0: só HTTP (desliga o HTTPS).

Se VMS_TLS_CERT e VMS_TLS_KEY apontarem para um certificado da empresa, ele é usado; senão um certificado
autoassinado é criado em data/tls (válido por 5 anos, com o nome do computador e os IPs locais). O Cliente confia
nele pela impressão digital (SHA-256), conferida na primeira conexão e fixada depois (veja docs/SEGURANCA.md).
Navegadores mostram um aviso com certificado autoassinado: use um certificado da empresa para tirar o aviso.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
import socket
from pathlib import Path

from . import config

log = logging.getLogger("vms.tls")


_ON, _OFF = ("1", "true", "sim", "yes"), ("0", "false", "nao", "não", "no")
# Estado em execução, preenchido por vision_ia.run_worker quando o servidor abre as portas
ACTIVE: dict = {}


def mode() -> str:
    """"duplo" (HTTP + HTTPS, padrão), "https" (só HTTPS na porta principal) ou "http" (sem HTTPS)."""
    v = os.environ.get("VMS_HTTPS", "").strip().lower()
    return "https" if v in _ON else "http" if v in _OFF else "duplo"


def enabled() -> bool:
    """A porta principal (VMS_PORT) usa HTTPS?"""
    return mode() == "https"


def files() -> tuple[str, str]:
    """(certificado, chave) em uso: o da empresa ou o autoassinado de data/tls."""
    cert, key = os.environ.get("VMS_TLS_CERT"), os.environ.get("VMS_TLS_KEY")
    if cert and key:
        return cert, key
    c, k = self_signed(config.DATA_DIR / "tls")
    return str(c), str(k)


def fingerprint(cert_file: str | Path) -> str:
    """SHA-256 do certificado (DER), em hexadecimal maiúsculo: o que o Cliente fixa e o painel mostra."""
    import hashlib

    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    cert = x509.load_pem_x509_certificate(Path(cert_file).read_bytes())
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()


def pretty(fp: str | None) -> str:
    return ":".join(fp[i:i + 2] for i in range(0, len(fp), 2)) if fp else ""


def check_pair(cert_file: str | Path, key_file: str | Path) -> None:
    """Confere se certificado e chave formam par e abrem (antes de subir a porta HTTPS)."""
    import ssl

    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(str(cert_file), str(key_file))


def activate(port: int, cert_file: str) -> dict:
    ACTIVE.clear()
    ACTIVE.update({"https_port": port, "sha256": fingerprint(cert_file), "cert": str(cert_file)})
    return ACTIVE


def advertised() -> dict:
    """O que /api/info e a busca na rede anunciam para o Cliente."""
    return {"https_port": ACTIVE["https_port"], "tls_sha256": ACTIVE["sha256"]} if ACTIVE else {}


def _local_ips() -> list[str]:
    ips = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ips)


def self_signed(folder: Path) -> tuple[Path, Path]:
    """Cria (uma vez) um certificado autoassinado e devolve (certificado, chave)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder.mkdir(parents=True, exist_ok=True)
    cert_file, key_file = folder / "certificado.pem", folder / "chave.pem"
    if cert_file.exists() and key_file.exists():
        return cert_file, key_file
    host = socket.gethostname() or "vision-ia"
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, f"{config.APP_NAME} (autoassinado)")])
    alt = [x509.DNSName(host), x509.DNSName("localhost")]
    alt += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in _local_ips()]
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=5 * 365))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    log.warning("certificado autoassinado criado em %s", folder)
    return cert_file, key_file


def uvicorn_options() -> dict:
    """Opções de TLS para o uvicorn na porta principal (vazio quando ela é HTTP)."""
    if not enabled():
        return {}
    c, k = files()
    return {"ssl_certfile": c, "ssl_keyfile": k}


def bind(host: str, port: int) -> socket.socket:
    """Abre a porta HTTPS antes de subir o servidor dela (porta ocupada vira aviso, não derruba o servidor)."""
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(fam, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        sock.bind((host, port))
        sock.set_inheritable(True)
    except OSError:
        sock.close()
        raise
    return sock


# ------------------------------------------------------------------ exigir HTTPS (opção do administrador)
REQUIRE_KEY = "seguranca:exigir_https"
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_ALWAYS_OPEN = ("/api/info", "/api/tls/certificado.crt")  # porta HTTPS e certificado (públicos)
_cache: list = [0.0, False]


def required() -> bool:
    """Opção "Exigir HTTPS" ligada (só vale com a porta HTTPS ativa)."""
    import time

    if time.monotonic() - _cache[0] > 5:
        from . import db

        try:
            row = db.one("SELECT value FROM settings WHERE key = ?", (REQUIRE_KEY,))
        except Exception:  # noqa: BLE001 — banco ainda não aberto
            row = None
        _cache[:] = [time.monotonic(), bool(row) and row["value"] in ("1", "true")]
    return bool(ACTIVE) and _cache[1]


def set_required(on: bool):
    from . import db

    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (REQUIRE_KEY, "1" if on else "0"))
    _cache[0] = 0.0


class RequireHttps:
    """Com "Exigir HTTPS" ligado, HTTP vindo da rede é recusado (páginas são levadas para o endereço HTTPS).
    O próprio computador do servidor continua podendo usar HTTP (ferramentas locais, verificação de saúde)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] not in ("http", "websocket") or scope.get("scheme") in ("https", "wss")
                or scope.get("path") in _ALWAYS_OPEN or not required()
                or (scope.get("client") or ("",))[0] in _LOOPBACK):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "") or "localhost"
        host = host.split("]")[0] + "]" if host.startswith("[") else host.split(":")[0]   # sem a porta
        base = f"https://{host}:{ACTIVE['https_port']}"
        path = scope.get("path", "/")
        if scope.get("method") == "GET" and not path.startswith(("/api/", "/ws")):
            url = base + path + ("?" + scope["query_string"].decode("latin-1") if scope.get("query_string") else "")
            status, headers, body = 307, [(b"location", url.encode())], b""
        else:
            import json

            status, headers = 403, [(b"content-type", b"application/json")]
            body = json.dumps({"detail": f"Este servidor exige HTTPS. Use {base}"}, ensure_ascii=False).encode()
        headers.append((b"content-length", str(len(body)).encode()))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
