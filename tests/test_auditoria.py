"""Correções da auditoria 1.1.1: retenção (LGPD), senha no caminho do RTSP, isolamento de estações e
alertas por empresa, endereços de câmera, banco liberado depois de erro e rotas antigas removidas."""
import time

import pytest

from conftest import ADMIN, login, new_user


@pytest.fixture(scope="module")
def empresa(app_client, full_license):
    """Uma empresa fictícia para os testes deste arquivo (a licença de teste permite poucas empresas)."""
    login(app_client, *ADMIN)
    comp = app_client.post("/api/companies", json={"name": "Empresa Fictícia Auditoria"}).json()
    new_user(app_client, "adm_auditoria", "admin_empresa", company_id=comp["id"])
    yield comp
    from app import db

    db.execute("DELETE FROM users WHERE company_id = ?", (comp["id"],))
    db.execute("DELETE FROM companies WHERE id = ?", (comp["id"],))


# ------------------------------------------------------------------ senha no caminho (Xiongmai / iCSee)
def test_path_password_sealed_masked_and_kept():
    from app import seguranca as s

    url = "rtsp://10.0.0.5:554/user=admin&password=S3nh@x&channel=1&stream=0.sdp"
    sealed = s.seal_url(url)
    assert "S3nh@x" not in sealed and seguranca_prefix(sealed)
    assert s.open_url(sealed) == url
    masked = s.mask_url(sealed)
    assert "password=********" in masked and "enc.v1." not in masked
    assert s.keep_password(masked, sealed) == url          # editar sem redigitar mantém a senha
    assert s.seal_url(sealed) == sealed                    # não cifra duas vezes


def seguranca_prefix(url):
    from app import seguranca

    return seguranca.PREFIX in url


# ------------------------------------------------------------------ retenção dos dados operacionais
def test_retention_by_company_and_default(app_client):
    from app import db, saude

    now = time.time()
    cid = db.execute("INSERT INTO companies (name, retention_days, created_at) VALUES ('Retenção Fictícia', 30, ?)", (now,))
    ids = {}
    for age, comp in ((10, None), (400, None), (40, cid), (20, cid)):
        ids[(age, comp)] = db.execute("INSERT INTO events (ts, type, title, company_id) VALUES (?,?,?,?)",
                                      (now - age * 86400, "intrusao", "retenção teste", comp))
        db.execute("INSERT INTO event_notes (event_id, ts, action, text) VALUES (?,?,?,?)",
                   (ids[(age, comp)], now, "comentario", "x"))
        db.execute("INSERT INTO plate_passages (ts, company_id, plate) VALUES (?,?,?)",
                   (now - age * 86400, comp, "RET1A23"))
    for age, comp, keep in ((400, None, 0), (400, None, 1), (40, cid, 0), (20, cid, 0)):
        db.execute("INSERT INTO markers (id, camera_id, camera_name, company_id, ts, username, title, keep, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (f"ret-{age}-{comp}-{keep}", 1, "Cam", comp, now - age * 86400,
                                                  "op", "retenção teste", keep, now))
    for age in (10, 800):
        db.execute("INSERT INTO exports (ts, username, kind, camera_ids, camera_names, start_ts, end_ts) "
                   "VALUES (?,?,?,?,?,?,?)", (now - age * 86400, "ret_export", "mp4", "[1]", '["Cam"]', 0, 1))
    saude.prune_operational(now)
    # marcador com "manter" fica (evidência guardada de propósito); os outros seguem o prazo dos eventos
    assert {r["id"] for r in db.query("SELECT id FROM markers WHERE title = 'retenção teste'")} == \
        {"ret-400-None-1", f"ret-20-{cid}-0"}
    # histórico de exportações segue o prazo da auditoria (730 dias)
    assert db.one("SELECT COUNT(*) AS n FROM exports WHERE username = 'ret_export'")["n"] == 1
    db.execute("DELETE FROM markers WHERE title = 'retenção teste'")
    db.execute("DELETE FROM exports WHERE username = 'ret_export'")
    left = {r["id"] for r in db.query("SELECT id FROM events WHERE title = 'retenção teste'")}
    assert left == {ids[(10, None)], ids[(20, cid)]}
    # anotações saem junto com o evento (ON DELETE CASCADE)
    assert not db.one(f"SELECT 1 AS x FROM event_notes WHERE event_id IN ({ids[(400, None)]}, {ids[(40, cid)]})")
    assert db.one("SELECT COUNT(*) AS n FROM plate_passages WHERE plate = 'RET1A23'")["n"] == 2
    db.execute("DELETE FROM companies WHERE id = ?", (cid,))


def test_retencao_lgpd_placas_vencidas_e_pedidos_encerrados(app_client):
    from app import db, saude

    now = time.time()
    dia = 86400
    for placa, validade in (("LGP1A01", now - 100 * dia), ("LGP1A02", now - 10 * dia), ("LGP1A03", None),
                            ("LGP1A04", now + 30 * dia)):
        db.execute("INSERT INTO plates (plate, list, owner, unit, valid_until, created_at) VALUES (?,?,?,?,?,?)",
                   (placa, "visitante", "Dono Fictício", "Bloco Z", validade, now - 200 * dia))
    for titular, status, fechado in (("Titular A", "atendida", now - 1900 * dia),
                                     ("Titular B", "indeferida", now - 1900 * dia),
                                     ("Titular C", "atendida", now - 100 * dia),
                                     ("Titular D", "aberta", None),
                                     ("Titular E", "em_andamento", None)):
        db.execute("INSERT INTO face_requests (titular, kind, status, created_at, closed_at) VALUES (?,?,?,?,?)",
                   (titular, "acesso", status, now - 2000 * dia, fechado))
    out = saude.prune_operational(now)
    assert out["placas_vencidas"] == 1 and out["pedidos_titular"] == 2
    # vencido há 100 dias sai; vencido há 10 dias, sem validade e ainda válido ficam
    assert {r["plate"] for r in db.query("SELECT plate FROM plates WHERE plate LIKE 'LGP1A0%'")} == \
        {"LGP1A02", "LGP1A03", "LGP1A04"}
    # encerrados há mais de 5 anos saem; encerrado recente e pedidos em aberto (mesmo antigos) ficam
    assert {r["titular"] for r in db.query("SELECT titular FROM face_requests WHERE titular LIKE 'Titular %'")} == \
        {"Titular C", "Titular D", "Titular E"}
    # a auditoria registra só a quantidade, sem placa nem nome
    aud = db.query("SELECT target, details FROM audit WHERE action = 'retencao_lgpd' ORDER BY id DESC LIMIT 2")
    assert {a["target"] for a in aud} == {"cadastros de placa vencidos", "pedidos de titular encerrados"}
    assert not any("LGP1A01" in (a["details"] or "") or "Titular" in (a["details"] or "") for a in aud)
    db.execute("DELETE FROM plates WHERE plate LIKE 'LGP1A0%'")
    db.execute("DELETE FROM face_requests WHERE titular LIKE 'Titular %'")


# ------------------------------------------------------------------ banco não fica travado depois de erro
def test_failed_write_releases_database():
    import sqlite3
    import threading

    from app import db

    with pytest.raises(sqlite3.Error):
        db.execute("INSERT INTO events (id, ts, type, title) VALUES (1, 0, 'x', NULL)")   # title NOT NULL
    out = {}

    def other():   # outra thread consegue gravar (antes ficava "database is locked")
        out["id"] = db.execute("INSERT INTO settings (key, value) VALUES ('teste_auditoria', '1') "
                               "ON CONFLICT(key) DO UPDATE SET value = excluded.value")

    t = threading.Thread(target=other)
    t.start()
    t.join(15)
    assert "id" in out


# ------------------------------------------------------------------ endereços de câmera
def test_camera_url_rules(admin, full_license):
    from app import config

    bad = admin.post("/api/cameras", json={"name": "x", "main_url": "file:///etc/passwd", "record": False})
    assert bad.status_code in (400, 422)
    inside = admin.post("/api/cameras", json={"name": "x", "main_url": str(config.DATA_DIR / "vms.db"), "record": False})
    assert inside.status_code in (400, 403)


def test_company_admin_cannot_use_local_file(app_client, empresa, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    login(app_client, "adm_auditoria", "Senha2026ok")
    r = app_client.post("/api/cameras", json={"name": "x", "main_url": str(video), "record": False})
    assert r.status_code == 403


# ------------------------------------------------------------------ estações e alertas por empresa
def test_stations_isolated_by_company(app_client, empresa):
    from app import server

    server.ping({"username": "op_outra", "role": "operador", "company_id": 987654}, "192.0.2.50", "PORTARIA-B", "", "")
    server.ping({"username": "op_mesma", "role": "operador", "company_id": empresa["id"]}, "192.0.2.51", "PORTARIA-A", "", "")
    login(app_client, "adm_auditoria", "Senha2026ok")
    names = {s["station"] for s in app_client.get("/api/server").json()["stations"]}
    assert "PORTARIA-A" in names and "PORTARIA-B" not in names
    login(app_client, *ADMIN)
    names = {s["station"] for s in app_client.get("/api/server").json()["stations"]}
    assert {"PORTARIA-A", "PORTARIA-B"} <= names


# ------------------------------------------------------------------ rotas antigas removidas
@pytest.mark.parametrize("path", ["/api/dashboard", "/api/recordings", "/api/recordings/days"])
def test_legacy_routes_removed(admin, path):
    assert admin.get(path).status_code in (404, 405)


# ------------------------------------------------------------------ configuração global de veículos
def test_vehicle_server_config_needs_server_admin(app_client, empresa):
    login(app_client, "adm_auditoria", "Senha2026ok")
    assert app_client.get("/api/veiculos-admin/status").status_code == 403
    login(app_client, *ADMIN)
    assert app_client.get("/api/veiculos-admin/status").status_code == 200


# ------------------------------------------------------------------ id de câmera nunca reaproveitado
def test_camera_id_never_reused(admin, full_license):
    from app import db

    body = {"name": "Câmera efêmera", "main_url": "rtsp://192.0.2.99:554/x", "record": False, "enabled": False}
    first = admin.post("/api/cameras", json=body).json()["id"]
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
               (first, f"{first}/19990101/000000.mp4", 1.0, 2.0, 1))
    assert admin.delete(f"/api/cameras/{first}").status_code == 200
    second = admin.post("/api/cameras", json=body).json()["id"]
    assert second > first          # a câmera nova não herda a gravação da apagada
    assert not db.one("SELECT 1 AS x FROM recordings WHERE camera_id = ?", (second,))
    admin.delete(f"/api/cameras/{second}")
    db.execute("DELETE FROM recordings WHERE camera_id = ?", (first,))
