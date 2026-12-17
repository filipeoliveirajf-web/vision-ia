"""Autoridade certificadora da Central de Infraestrutura.

A Central tem a própria AC (chave ECDSA P-256 que nunca sai da pasta da Central). Com ela:

* emite o certificado da própria Central (HTTPS da interface e gRPC), com o nome fixo ``visionia-central``
  além dos endereços do computador: os servidores conferem esse nome, não o endereço usado para chegar
  (que muda com NAT, VPN e DNS);
* assina o certificado de cada servidor registrado (CN = identificador global do servidor, uso só de
  cliente). A Central confere, a cada conexão, se o número de série ainda é o do servidor e se não foi revogado.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import os
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

NOME_FIXO = "visionia-central"   # nome conferido pelos servidores (ssl_target_name_override)
URI_SERVIDOR = "urn:visionia:servidor:"


def _agora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _gravar_chave(path: Path, key) -> None:
    data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def impressao(pem: bytes | str) -> str:
    """SHA-256 do certificado (DER), em hexadecimal minúsculo."""
    if isinstance(pem, str):
        pem = pem.encode()
    cert = x509.load_pem_x509_certificate(pem)
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


class Autoridade:
    def __init__(self, pasta: Path):
        self.pasta = Path(pasta)
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.ac_cert_file = self.pasta / "ac.pem"
        self.ac_key_file = self.pasta / "ac-chave.pem"
        self.cert_file = self.pasta / "central.pem"
        self.key_file = self.pasta / "central-chave.pem"
        self._ac_key = None
        self._ac_cert = None

    # ---------------------------------------------------------------- AC
    def garantir(self, nomes: list[str] | None = None) -> None:
        """Cria a AC e o certificado da Central se ainda não existirem (ou se o da Central vencer em < 60 dias)."""
        if not self.ac_cert_file.exists() or not self.ac_key_file.exists():
            self._criar_ac()
        self._carregar()
        renovar = True
        if self.cert_file.exists() and self.key_file.exists():
            cert = x509.load_pem_x509_certificate(self.cert_file.read_bytes())
            atuais = set(self._nomes_do(cert))
            pedidos = set(self._nomes_central(nomes))
            renovar = (cert.not_valid_after_utc - _agora() < dt.timedelta(days=60)) or not pedidos <= atuais
        if renovar:
            self._emitir_central(nomes)

    def _criar_ac(self) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        nome = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Vision IA"),
                          x509.NameAttribute(NameOID.COMMON_NAME, f"Vision IA Central AC {os.urandom(4).hex()}")])
        agora = _agora()
        cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(agora - dt.timedelta(minutes=5)).not_valid_after(agora + dt.timedelta(days=365 * 20))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                             crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        _gravar_chave(self.ac_key_file, key)
        self.ac_cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    def _carregar(self) -> None:
        self._ac_cert = x509.load_pem_x509_certificate(self.ac_cert_file.read_bytes())
        self._ac_key = serialization.load_pem_private_key(self.ac_key_file.read_bytes(), password=None)

    @property
    def ac_pem(self) -> bytes:
        return self.ac_cert_file.read_bytes()

    @property
    def ac_impressao(self) -> str:
        return impressao(self.ac_pem)

    # ---------------------------------------------------------------- certificado da Central
    @staticmethod
    def _nomes_central(extra: list[str] | None) -> list[str]:
        nomes = [NOME_FIXO, "localhost", "127.0.0.1"]
        try:
            nomes.append(socket.gethostname())
        except OSError:
            pass
        for n in extra or []:
            n = (n or "").strip()
            if n and n not in nomes:
                nomes.append(n)
        return nomes

    @staticmethod
    def _nomes_do(cert) -> list[str]:
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            return []
        return [str(v) for v in san.get_values_for_type(x509.DNSName)] + \
               [str(v) for v in san.get_values_for_type(x509.IPAddress)]

    def _emitir_central(self, nomes: list[str] | None) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        alt = []
        for n in self._nomes_central(nomes):
            try:
                alt.append(x509.IPAddress(ipaddress.ip_address(n)))
            except ValueError:
                alt.append(x509.DNSName(n))
        agora = _agora()
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Vision IA"),
                                         x509.NameAttribute(NameOID.COMMON_NAME, NOME_FIXO)]))
                .issuer_name(self._ac_cert.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(agora - dt.timedelta(minutes=5)).not_valid_after(agora + dt.timedelta(days=825))
                .add_extension(x509.SubjectAlternativeName(alt), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self._ac_key.public_key()),
                               critical=False)
                .sign(self._ac_key, hashes.SHA256()))
        _gravar_chave(self.key_file, key)
        self.cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    # ---------------------------------------------------------------- certificados dos servidores
    def assinar_servidor(self, csr_pem: bytes, servidor_uid: str, dias: int = 365 * 5) -> tuple[bytes, str]:
        """Confere o pedido (assinatura e CN = servidor_uid) e emite o certificado de cliente do servidor.

        Devolve (certificado PEM, número de série em hexadecimal)."""
        if self._ac_key is None:
            self._carregar()
        csr = x509.load_pem_x509_csr(csr_pem)
        if not csr.is_signature_valid:
            raise ValueError("pedido de certificado com assinatura inválida")
        cn = csr.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        if not cn or cn[0].value != servidor_uid:
            raise ValueError("o pedido de certificado não é deste servidor")
        pub = csr.public_key()
        if not isinstance(pub, ec.EllipticCurvePublicKey):
            raise ValueError("chave do servidor precisa ser ECDSA")
        serial = x509.random_serial_number()
        agora = _agora()
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Vision IA"),
                                         x509.NameAttribute(NameOID.COMMON_NAME, servidor_uid)]))
                .issuer_name(self._ac_cert.subject).public_key(pub).serial_number(serial)
                .not_valid_before(agora - dt.timedelta(minutes=5)).not_valid_after(agora + dt.timedelta(days=dias))
                .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(URI_SERVIDOR + servidor_uid)]),
                               critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self._ac_key.public_key()),
                               critical=False)
                .sign(self._ac_key, hashes.SHA256()))
        return cert.public_bytes(serialization.Encoding.PEM), format(serial, "x")


def dados_do_certificado(pem: bytes) -> dict:
    """CN, número de série e validade de um certificado PEM."""
    cert = x509.load_pem_x509_certificate(pem)
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    return {"cn": cn[0].value if cn else "", "serial": format(cert.serial_number, "x"),
            "vence": cert.not_valid_after_utc.timestamp()}
