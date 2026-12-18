"""Licença assinada: assinatura, instalação, módulos, vencimento por módulo e limites."""
import json

from conftest import ADMIN, login, make_license


def _install(client, text):
    login(client, *ADMIN)
    return client.post("/api/license", json={"content": text})


def test_tampered_license_rejected(app_client, license_key):
    doc = json.loads(make_license(license_key, {"CORE": None}))
    doc["dados"]["max_cameras"] = 9999
    r = _install(app_client, json.dumps(doc))
    assert r.status_code == 400 and "Assinatura" in r.json()["detail"]


def test_other_installation_rejected(app_client, license_key):
    r = _install(app_client, make_license(license_key, {"CORE": None}, installation="VIA-0000-0000-0000"))
    assert r.status_code == 400


def test_modules_and_expiry(app_client, license_key):
    text = make_license(license_key, {"CORE": None, "LPR": None, "FACE": "2020-01-01"})
    assert _install(app_client, text).status_code == 200
    me = app_client.get("/api/me").json()
    assert me["license"]["modulos"]["LPR"] is True
    assert me["license"]["modulos"]["FACE"] is False
    assert me["license"]["modulos"].get("FLOW") in (None, False)
    # Servidor bloqueia (não só a interface): 402 = não licenciado
    assert app_client.get("/api/plates").status_code == 200
    assert app_client.get("/api/persons").status_code == 402
    assert app_client.get("/api/flow/report").status_code == 402
    assert app_client.get("/api/heatmap/cameras").status_code == 402
    hist = app_client.get("/api/license/history").json()
    assert hist and hist[0]["action"] in ("ativacao", "atualizacao", "renovacao")


def test_camera_limit(app_client, license_key):
    from app import licenca

    base = None
    if licenca.cameras_na_licenca() == 0:     # rodando sozinho: limite 0 seria "sem limite"
        r = app_client.post("/api/cameras", json={"name": "base", "main_url": "rtsp://192.0.2.49/x", "record": False})
        assert r.status_code == 200, r.text
        base = r.json()["id"]
    used = licenca.cameras_na_licenca()
    assert _install(app_client, make_license(license_key, {"CORE": None}, cameras=used)).status_code == 200
    r = app_client.post("/api/cameras", json={"name": "excedente", "main_url": "rtsp://192.0.2.50/x", "record": False})
    assert r.status_code == 402
    if base:
        app_client.delete(f"/api/cameras/{base}")


def test_ai_camera_limit(app_client, license_key):
    from app import db

    login(app_client, *ADMIN)
    assert _install(app_client, make_license(license_key, {"CORE": None}, cameras=500, max_cameras_ia=1)).status_code == 200
    ids = []
    for i in range(2):
        r = app_client.post("/api/cameras", json={"name": f"ia-{i}", "main_url": f"rtsp://192.0.2.6{i}/x", "record": False})
        assert r.status_code == 200, r.text
        ids.append(r.json()["id"])
    for r in db.query("SELECT id FROM cameras"):
        db.execute("UPDATE cameras SET analytics = '{}' WHERE id = ?", (r["id"],))
    assert app_client.put(f"/api/cameras/{ids[0]}/analytics", json={"enabled": True}).status_code == 200
    r = app_client.put(f"/api/cameras/{ids[1]}/analytics", json={"enabled": True})
    assert r.status_code == 402 and "analíticos" in r.json()["detail"]
    for cid in ids:
        app_client.delete(f"/api/cameras/{cid}")


def test_expired_core_blocks_changes_but_not_viewing(app_client, license_key):
    text = make_license(license_key, {"CORE": "2020-01-01"}, venc="2020-01-01")
    assert _install(app_client, text).status_code == 200
    assert app_client.get("/api/cameras").status_code == 200
    assert app_client.post("/api/cameras", json={"name": "x", "main_url": "rtsp://192.0.2.51/x"}).status_code == 402
    # Renovação volta a liberar (licença completa para os outros testes)
    from app import licenca

    assert _install(app_client, make_license(license_key, {m: None for m in licenca.MODULES})).status_code == 200
