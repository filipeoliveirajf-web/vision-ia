"""Linha do tempo do quadro (API de timeline) e marcadores de gravação."""
import time

import pytest

from conftest import ADMIN, login, new_user

PASSWORD = "Senha2026ok"


@pytest.fixture(scope="module")
def setup(app_client, full_license):
    from app import db, events

    login(app_client, *ADMIN)
    cams = {}
    for tag in ("a", "b"):
        comp = app_client.post("/api/companies", json={"name": f"Empresa Marcadores {tag.upper()}"}).json()
        r = app_client.post("/api/cameras", json={"name": f"Cam M{tag}", "main_url": f"rtsp://192.0.2.7{ord(tag) - 96}/x",
                                                  "record": False, "company_id": comp["id"]})
        assert r.status_code == 200, r.text
        cams[tag] = {"id": r.json()["id"], "company": comp["id"]}
    new_user(app_client, "op1_marc", "operador", company_id=cams["a"]["company"])
    new_user(app_client, "op2_marc", "operador", company_id=cams["a"]["company"])
    new_user(app_client, "sup_marc", "supervisor", company_id=cams["a"]["company"])
    new_user(app_client, "adm_marc_b", "admin_empresa", company_id=cams["b"]["company"])
    # Gravações de mentira só para o índice (arquivos não precisam existir para a API de timeline)
    now = time.time()
    base = now - 6 * 3600
    for i in range(3):
        db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
                   (cams["a"]["id"], f"{cams['a']['id']}/20260101/0{i}.mp4", base + i * 300, base + i * 300 + 300, 1000))
    # buraco de 10 minutos e depois o trecho que ainda está sendo gravado
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
               (cams["a"]["id"], f"{cams['a']['id']}/20260101/live.mp4", now - 120, now - 5, 1000))
    events.record(cams["a"]["id"], "intrusao", "Intrusão do teste de timeline")
    return {"cams": cams, "base": base, "now": now}


def _login(c, user):
    assert login(c, user, PASSWORD).status_code == 200


def test_timeline_returns_segments_events_markers(app_client, setup):
    cid = setup["cams"]["a"]["id"]
    _login(app_client, "op1_marc")
    now = setup["now"]
    r = app_client.get(f"/api/cameras/{cid}/timeline", params={"start": now - 8 * 3600, "end": now + 60})
    assert r.status_code == 200, r.text
    t = r.json()
    assert len(t["local"]) == 4
    assert t["local"][0]["path"].endswith("00.mp4")
    last = t["local"][-1]
    assert last["end"] > last["start"] and last["end"] <= time.time() + 1  # trecho em gravação vai até agora
    assert any(e["title"] == "Intrusão do teste de timeline" for e in t["events"])
    assert t["camera"]["name"] == "Cam Ma" and t["nvr"] == {"available": False}
    # só o que cruza a janela pedida
    r = app_client.get(f"/api/cameras/{cid}/timeline", params={"start": setup["base"] + 310, "end": setup["base"] + 590})
    assert [s["path"].rsplit("/", 1)[1] for s in r.json()["local"]] == ["01.mp4"]


def test_timeline_limits_and_scope(app_client, setup):
    a, b = setup["cams"]["a"]["id"], setup["cams"]["b"]["id"]
    _login(app_client, "op1_marc")
    assert app_client.get(f"/api/cameras/{a}/timeline", params={"start": 10, "end": 5}).status_code == 400
    assert app_client.get(f"/api/cameras/{a}/timeline", params={"start": 0, "end": 5 * 86400}).status_code == 400
    # câmera de outra empresa não existe para este usuário
    assert app_client.get(f"/api/cameras/{b}/timeline", params={"start": 0, "end": 3600}).status_code == 404


def test_marker_lifecycle_and_permissions(app_client, setup):
    cid = setup["cams"]["a"]["id"]
    ts = setup["base"] + 100
    _login(app_client, "op1_marc")
    r = app_client.post("/api/markers", json={"camera_id": cid, "ts": ts, "title": "  Pessoa   no portão  ",
                                              "description": "Entrou sem crachá", "category": "acesso"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["title"] == "Pessoa no portão" and m["username"] == "op1_marc" and m["camera_name"] == "Cam Ma"
    assert len(m["id"]) == 32 and m["ts"] == ts and m["category_name"] == "Acesso indevido"
    assert m["recording_path"].endswith("00.mp4") and m["keep"] is True and m["can_edit"] is True
    assert app_client.post("/api/markers", json={"camera_id": cid, "ts": ts, "title": "x", "category": "inventada"}).status_code == 400
    assert app_client.post("/api/markers", json={"camera_id": cid, "ts": ts, "title": "   "}).status_code == 400
    assert app_client.post("/api/markers", json={"camera_id": cid, "ts": time.time() + 86400, "title": "futuro"}).status_code == 400
    app_client.post("/api/markers", json={"camera_id": cid, "ts": ts + 500, "title": "Veículo parado", "category": "suspeita"})
    # timeline mostra os marcadores do intervalo
    t = app_client.get(f"/api/cameras/{cid}/timeline", params={"start": ts - 60, "end": ts + 60}).json()
    assert [x["title"] for x in t["markers"]] == ["Pessoa no portão"]
    # outro operador: vê, mas não altera nem apaga
    _login(app_client, "op2_marc")
    assert app_client.get(f"/api/markers/{m['id']}").json()["can_edit"] is False
    assert app_client.patch(f"/api/markers/{m['id']}", json={"title": "troca"}).status_code == 403
    assert app_client.delete(f"/api/markers/{m['id']}").status_code == 403
    # supervisor pode
    _login(app_client, "sup_marc")
    r = app_client.patch(f"/api/markers/{m['id']}", json={"title": "Pessoa no portão (revisado)", "category": "evidencia"})
    assert r.status_code == 200 and r.json()["title"].endswith("(revisado)") and r.json()["category"] == "evidencia"
    # empresa B não enxerga
    _login(app_client, "adm_marc_b")
    assert app_client.get(f"/api/markers/{m['id']}").status_code == 404
    assert app_client.get("/api/markers").json()["total"] == 0
    # dono apaga
    _login(app_client, "op1_marc")
    assert app_client.delete(f"/api/markers/{m['id']}").json() == {"ok": True}
    assert app_client.get(f"/api/markers/{m['id']}").status_code == 404


def test_marker_filters(app_client, setup):
    cid = setup["cams"]["a"]["id"]
    ts = setup["base"]
    _login(app_client, "op2_marc")
    for i, (title, cat) in enumerate((("Filtro um", "furto"), ("Filtro dois", "acidente"), ("Filtro tres", "furto"))):
        assert app_client.post("/api/markers", json={"camera_id": cid, "ts": ts + 1000 + i * 100, "title": title,
                                                     "category": cat, "description": "palavra-chave-xyz" if i == 2 else ""}
                               ).status_code == 200
    q = lambda **p: app_client.get("/api/markers", params=p).json()  # noqa: E731
    assert {r["title"] for r in q(category="furto")["rows"]} >= {"Filtro um", "Filtro tres"}
    assert [r["title"] for r in q(q="palavra-chave-xyz")["rows"]] == ["Filtro tres"]
    assert [r["title"] for r in q(user="op2_marc", category="acidente")["rows"]] == ["Filtro dois"]
    r = q(camera_id=cid, since=ts + 1050, until=ts + 1150)
    assert [x["title"] for x in r["rows"]] == ["Filtro dois"] and r["total"] == 1
    assert q(cameras=str(cid))["total"] >= 3
    assert {o["username"] for o in q()["operators"]} >= {"op2_marc"}
    rows = q(camera_id=cid)["rows"]
    assert [x["ts"] for x in rows] == sorted((x["ts"] for x in rows), reverse=True)


def test_marker_protects_recording_from_retention(app_client, setup):
    """A limpeza por dias não apaga o trecho marcado (com 'manter'); os demais antigos são apagados."""
    from app import config, db, recorder

    cid = setup["cams"]["a"]["id"]
    old = time.time() - (config.RETENTION_DAYS + 5) * 86400
    for name in ("marcado", "comum"):
        d = config.RECORDINGS_DIR / str(cid) / "20200101"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.mp4").write_bytes(b"x" * 10)
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
               (cid, f"{cid}/20200101/marcado.mp4", old, old + 300, 10))
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
               (cid, f"{cid}/20200101/comum.mp4", old + 3600, old + 3900, 10))
    db.execute("INSERT INTO markers (id, camera_id, camera_name, ts, username, title, keep, created_at) "
               "VALUES ('protegido01', ?, 'Cam Ma', ?, 'op1_marc', 'Evidência antiga', 1, ?)", (cid, old + 120, time.time()))
    try:
        recorder.enforce_retention()
        left = {r["path"].rsplit("/", 1)[1] for r in db.query("SELECT path FROM recordings WHERE camera_id = ?", (cid,))}
        assert "marcado.mp4" in left and "comum.mp4" not in left
        assert (config.RECORDINGS_DIR / str(cid) / "20200101" / "marcado.mp4").exists()
        # sem 'manter', a gravação deixa de ser protegida
        db.execute("UPDATE markers SET keep = 0 WHERE id = 'protegido01'")
        recorder.enforce_retention()
        assert not db.one("SELECT 1 AS x FROM recordings WHERE path LIKE '%marcado.mp4'")
    finally:
        db.execute("DELETE FROM markers WHERE id = 'protegido01'")


def test_marker_permission_and_audit(app_client, setup):
    cid = setup["cams"]["a"]["id"]
    login(app_client, *ADMIN)
    new_user(app_client, "sem_playback", "leitura", company_id=setup["cams"]["a"]["company"])
    _login(app_client, "sem_playback")
    assert app_client.post("/api/markers", json={"camera_id": cid, "ts": setup["base"], "title": "x"}).status_code == 403
    assert app_client.get("/api/markers").status_code == 403
    login(app_client, *ADMIN)
    acts = {r["action"] for r in app_client.get("/api/audit?limit=300").json()["rows"]}
    assert {"marcador_criado", "marcador_alterado", "marcador_excluido"} <= acts
