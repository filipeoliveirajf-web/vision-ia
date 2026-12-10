"""Login, sessões, política de senha, troca obrigatória e verificação em duas etapas."""
from conftest import ADMIN, login, new_user


def test_login_wrong_and_right(app_client):
    assert login(app_client, "admin", "errada123").status_code == 401
    r = login(app_client, *ADMIN)
    assert r.status_code == 200
    me = app_client.get("/api/me").json()
    assert me["username"] == "admin" and me["superadmin"] and "users.manage" in me["perms"]


def test_requires_login(app_client):
    app_client.cookies.clear()
    assert app_client.get("/api/cameras").status_code == 401
    assert app_client.get("/api/events").status_code == 401


def test_lockout_after_failures(app_client):
    for _ in range(5):
        login(app_client, "admin", "nao-e-essa1")
    r = login(app_client, *ADMIN)
    assert r.status_code == 429


def test_password_policy_and_must_change(admin):
    r = admin.post("/api/users", json={"username": "fraco", "password": "123", "role": "operador"})
    assert r.status_code == 400
    r = admin.post("/api/users", json={"username": "novato", "role": "operador"})
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert temp
    assert login(admin, "novato", temp).json()["must_change"] is True
    # Antes de trocar a senha, nada além do perfil e da troca
    assert admin.get("/api/cameras").status_code == 403
    assert admin.post("/api/me/password", json={"current": temp, "new": "novato123"}).status_code == 400
    assert admin.post("/api/me/password", json={"current": temp, "new": "Trocada2026x"}).status_code == 200
    assert admin.get("/api/cameras").status_code == 200


def test_logout_revokes_session(app_client):
    login(app_client, *ADMIN)
    token = app_client.cookies.get("vms_session") or next(iter(app_client.cookies.values()))
    assert app_client.post("/api/logout").status_code == 200
    app_client.cookies.clear()
    app_client.cookies.set("vms_session", token)
    assert app_client.get("/api/me").status_code == 401


def test_mfa_flow(admin):
    from app import seguranca

    new_user(admin, "doisfatores", "operador")
    login(admin, "doisfatores", "Senha2026ok")
    setup = admin.post("/api/me/mfa/setup").json()
    assert setup["secret"] and "<svg" in setup["qr_svg"]
    assert admin.post("/api/me/mfa/enable", json={"code": "000000"}).status_code == 400
    r = admin.post("/api/me/mfa/enable", json={"code": seguranca.totp(setup["secret"])})
    codes = r.json()["recovery_codes"]
    assert len(codes) == 8
    assert login(admin, "doisfatores", "Senha2026ok").json() == {"mfa_required": True}
    assert login(admin, "doisfatores", "Senha2026ok", "123456").status_code == 401
    assert login(admin, "doisfatores", "Senha2026ok", seguranca.totp(setup["secret"])).status_code == 200
    # Código de recuperação vale uma vez só
    assert login(admin, "doisfatores", "Senha2026ok", codes[0]).status_code == 200
    assert login(admin, "doisfatores", "Senha2026ok", codes[0]).status_code == 401


def test_audit_records_logins(admin):
    rows = admin.get("/api/audit", params={"action": "login_falhou"}).json()["rows"]
    assert any(r["action"] == "login_falhou" for r in rows)
