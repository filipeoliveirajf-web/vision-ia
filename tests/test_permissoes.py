"""Perfis: cada um só faz o que pode; módulos sem licença ficam bloqueados no servidor."""
import pytest

from conftest import ADMIN, login, new_user

CAM = {"name": "Câmera de teste", "main_url": "rtsp://usuario:SenhaCam9@192.0.2.10:554/stream1", "record": False}


@pytest.fixture(scope="module")
def users(app_client, full_license):
    login(app_client, *ADMIN)
    for role in ("admin_empresa", "supervisor", "operador", "analista", "auditor", "leitura"):
        new_user(app_client, f"perfil_{role}", role)
    return True


@pytest.mark.parametrize("role,path,method,expected", [
    ("leitura", "/api/cameras", "get", 200),
    ("leitura", "/api/cameras", "post", 403),
    ("leitura", "/api/users", "get", 403),
    ("leitura", "/api/audit", "get", 403),
    ("operador", "/api/users", "post", 403),
    ("operador", "/api/cameras", "post", 403),
    ("operador", "/api/events", "get", 200),
    ("auditor", "/api/audit", "get", 200),
    ("auditor", "/api/cameras", "post", 403),
    ("auditor", "/api/license", "get", 200),
    ("analista", "/api/reports/kinds", "get", 200),
    ("analista", "/api/users", "post", 403),
    ("supervisor", "/api/users", "post", 403),
    ("admin_empresa", "/api/companies", "post", 403),
    ("admin_empresa", "/api/license", "post", 403),
])
def test_role_matrix(app_client, users, role, path, method, expected):
    login(app_client, f"perfil_{role}", "Senha2026ok")
    body = CAM if path == "/api/cameras" else {"username": "x_" + role, "password": "Senha2026ok", "role": "leitura",
                                                "name": "Empresa X", "content": "{}"}
    r = getattr(app_client, method)(path, json=body) if method != "get" else app_client.get(path)
    assert r.status_code == expected, (role, path, r.text)


def test_admin_empresa_cannot_create_superadmin(app_client, users):
    login(app_client, "perfil_admin_empresa", "Senha2026ok")
    r = app_client.post("/api/users", json={"username": "golpe", "password": "Senha2026ok", "role": "superadmin"})
    assert r.status_code in (400, 403)


def test_roles_list(app_client, users):
    login(app_client, *ADMIN)
    roles = app_client.get("/api/roles").json()["roles"]
    assert [r["id"] for r in roles if r["builtin"]] == ["superadmin", "admin_empresa", "supervisor", "operador", "analista",
                                        "auditor", "leitura"]
