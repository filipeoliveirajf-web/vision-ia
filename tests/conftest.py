"""Ambiente de teste: pasta de dados temporária, administrador conhecido e chave de licença de teste.

A chave de licença de teste é gerada aqui e só substitui a chave pública dentro do processo de teste
(o servidor real usa sempre app/licenca_publica.pem).
"""
import base64
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_DATA = tempfile.mkdtemp(prefix="visionia-teste-")
os.environ["VMS_DATA_DIR"] = _DATA
os.environ["VMS_ADMIN_USER"] = "admin"
os.environ["VMS_ADMIN_PASSWORD"] = "Teste2026adm"
os.environ["VISIONIA_LIMITE_LOGIN"] = "100000"
os.environ["VISIONIA_LIMITE_REQUISICOES"] = "100000"
os.environ["VISIONIA_METRICS_TOKEN"] = "token-de-teste"
os.environ["VMS_DISCOVERY_PORT"] = "0"
os.environ["VMS_IA_DIAGNOSTICO"] = "1"  # o processo de IA aceita simular queda e travamento (só nos testes)

ADMIN = ("admin", "Teste2026adm")


@pytest.fixture(scope="session")
def license_key(tmp_path_factory):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app import licenca

    key = Ed25519PrivateKey.generate()
    pub = tmp_path_factory.mktemp("chave") / "publica.pem"
    pub.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo))
    licenca.PUBLIC_KEY_FILE = pub
    return key


def make_license(key, modules: dict, cameras=50, users=60, installation=None, venc="2099-12-31", **extra) -> str:
    from app import licenca

    data = {"id": "LIC-" + uuid.uuid4().hex[:8].upper(), "instalacao": installation or licenca.installation_id(),
            "cliente": {"nome": "Cliente Fictício de Teste", "documento": ""}, "plano": "Teste",
            "modulos": {m: {"vencimento": d or venc} for m, d in modules.items()}, "max_cameras": cameras,
            "max_usuarios": users, "max_empresas": 10, "max_cameras_ia": cameras, "vencimento": venc,
            "emitida": "2026-01-01 00:00", "observacoes": "", **extra}
    sig = base64.b64encode(key.sign(licenca.canonical(data))).decode()
    return json.dumps({"formato": "vision-ia-licenca/1", "dados": data, "assinatura": sig})


@pytest.fixture(scope="session")
def app_client(license_key):
    from fastapi.testclient import TestClient

    from app import main

    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_guard():
    from app import seguranca

    seguranca.login_guard.fails.clear()
    seguranca.login_guard.locked.clear()
    yield


def login(client, user, password, code=""):
    client.cookies.clear()
    r = client.post("/api/login", json={"username": user, "password": password, "code": code})
    return r


@pytest.fixture
def admin(app_client):
    r = login(app_client, *ADMIN)
    assert r.status_code == 200, r.text
    return app_client


@pytest.fixture(scope="session")
def full_license(app_client, license_key):
    """Instala uma licença com todos os módulos (para os testes que não tratam de licença)."""
    from app import licenca

    login(app_client, *ADMIN)
    text = make_license(license_key, {m: None for m in licenca.MODULES})
    r = app_client.post("/api/license", json={"content": text})
    assert r.status_code == 200, r.text
    return text


def new_user(client, username, role, password="Senha2026ok", company_id=None, scope=None):
    body = {"username": username, "password": password, "role": role, "must_change": False}
    if company_id:
        body["company_id"] = company_id
    if scope:
        body["scope"] = scope
    r = client.post("/api/users", json=body)
    assert r.status_code == 200, r.text
    return r.json()
