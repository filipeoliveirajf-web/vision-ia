"""HTTPS opcional.

VMS_HTTPS=1 liga o HTTPS. Se VMS_TLS_CERT e VMS_TLS_KEY apontarem para um certificado da empresa,
ele é usado; senão um certificado autoassinado é criado em data/tls (válido por 5 anos, com o nome
do computador e os IPs locais). Navegadores mostram um aviso com certificado autoassinado: para
produção use um certificado emitido pela empresa ou um proxy reverso (veja docs/INSTALACAO.md).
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


def enabled() -> bool:
    return os.environ.get("VMS_HTTPS", "").strip().lower() in ("1", "true", "sim", "yes")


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
    """Opções de TLS para o uvicorn (vazio quando o HTTPS está desligado)."""
    if not enabled():
        return {}
    cert, key = os.environ.get("VMS_TLS_CERT"), os.environ.get("VMS_TLS_KEY")
    if cert and key:
        return {"ssl_certfile": cert, "ssl_keyfile": key}
    c, k = self_signed(config.DATA_DIR / "tls")
    return {"ssl_certfile": str(c), "ssl_keyfile": str(k)}
