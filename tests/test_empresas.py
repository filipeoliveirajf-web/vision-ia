"""Isolamento entre empresas e por câmera; senhas das câmeras cifradas."""
import sqlite3

import pytest

from conftest import ADMIN, login, new_user


@pytest.fixture(scope="module")
def two_companies(app_client, full_license):
    login(app_client, *ADMIN)
    a = app_client.post("/api/companies", json={"name": "Empresa Fictícia A"}).json()
    b = app_client.post("/api/companies", json={"name": "Empresa Fictícia B"}).json()
    cams = {}
    for comp, tag in ((a, "a"), (b, "b")):
        for n in (1, 2):
            r = app_client.post("/api/cameras", json={
                "name": f"Cam {tag}{n}", "main_url": f"rtsp://admin:Segredo{tag}{n}@192.0.2.{n + (10 if tag == 'b' else 0)}:554/x",
                "record": False, "company_id": comp["id"], "sector": "Portaria" if n == 1 else "Estoque"})
            assert r.status_code == 200, r.text
            cams[f"{tag}{n}"] = r.json()["id"]
    new_user(app_client, "adm_a", "admin_empresa", company_id=a["id"])
    new_user(app_client, "adm_b", "admin_empresa", company_id=b["id"])
    new_user(app_client, "op_a_portaria", "operador", company_id=a["id"], scope={"sectors": ["Portaria"]})
    from app import events

    events.record(cams["a1"], "intrusao", "Intrusão A1 (teste)")
    events.record(cams["b1"], "intrusao", "Intrusão B1 (teste)")
    return {"a": a, "b": b, "cams": cams}


def test_company_sees_only_own_cameras(app_client, two_companies):
    login(app_client, "adm_a", "Senha2026ok")
    names = {c["name"] for c in app_client.get("/api/cameras").json()}
    assert names == {"Cam a1", "Cam a2"}
    other = two_companies["cams"]["b1"]
    assert app_client.get(f"/api/cameras/{other}/snapshot").status_code == 404
    assert app_client.put(f"/api/cameras/{other}", json={"name": "x", "main_url": "rtsp://192.0.2.99/x"}).status_code == 404
    assert app_client.delete(f"/api/cameras/{other}").status_code == 404


def test_company_events_isolated(app_client, two_companies):
    login(app_client, "adm_b", "Senha2026ok")
    titles = {e["title"] for e in app_client.get("/api/events").json()}
    assert "Intrusão B1 (teste)" in titles and "Intrusão A1 (teste)" not in titles


def test_sector_scope(app_client, two_companies):
    login(app_client, "op_a_portaria", "Senha2026ok")
    assert {c["name"] for c in app_client.get("/api/cameras").json()} == {"Cam a1"}


def test_users_isolated(app_client, two_companies):
    login(app_client, "adm_a", "Senha2026ok")
    users = app_client.get("/api/users").json()
    users = users["users"] if isinstance(users, dict) else users
    assert "adm_b" not in {u["username"] for u in users}


def test_camera_password_encrypted_and_masked(app_client, two_companies):
    from app import config, seguranca

    cid = two_companies["cams"]["a1"]
    raw = sqlite3.connect(config.DB_PATH).execute("SELECT main_url FROM cameras WHERE id = ?", (cid,)).fetchone()[0]
    assert "Segredoa1" not in raw and seguranca.PREFIX in raw
    assert seguranca.open_url(raw) == "rtsp://admin:Segredoa1@192.0.2.1:554/x"
    login(app_client, *ADMIN)
    cam = next(c for c in app_client.get("/api/cameras").json() if c["id"] == cid)
    assert cam["main_url"] == "rtsp://admin:********@192.0.2.1:554/x"
    # Editar sem redigitar a senha mantém a guardada
    r = app_client.put(f"/api/cameras/{cid}", json={"name": "Cam a1", "main_url": cam["main_url"], "record": False,
                                                    "sector": "Portaria"})
    assert r.status_code == 200
    raw = sqlite3.connect(config.DB_PATH).execute("SELECT main_url FROM cameras WHERE id = ?", (cid,)).fetchone()[0]
    assert seguranca.open_url(raw) == "rtsp://admin:Segredoa1@192.0.2.1:554/x"


def test_invalid_url_rejected(app_client, two_companies):
    login(app_client, *ADMIN)
    r = app_client.post("/api/cameras", json={"name": "ruim", "main_url": "javascript:alert(1)"})
    assert r.status_code == 400
