"""Encerrar todos os alertas de uma vez e alerta de câmera sem sinal que se encerra sozinho."""
import time

import pytest

from app import db, events
from conftest import ADMIN, login


@pytest.fixture
def cam(app_client, full_license):
    login(app_client, *ADMIN)
    r = app_client.post("/api/cameras", json={"name": "Cam Alertas", "main_url": "rtsp://192.0.2.1/x",
                                                  "enabled": False, "record": False, "skip_test": True, "force": True})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    app_client.post("/api/events/close-all", json={"until": time.time() + 1})
    yield cid
    db.execute("DELETE FROM events WHERE camera_id = ?", (cid,))
    app_client.delete(f"/api/cameras/{cid}")


def _open(client, cid):
    return [e for e in client.get("/api/events-queue").json()["open"] if e["camera_id"] == cid]


def test_close_all_keeps_history_and_later_alerts(app_client, cam):
    for _ in range(3):
        events.record(cam, "camera_offline", "sem sinal")
    ids = [events.record(cam, "intrusao", f"Entrou {i}")["id"] for i in range(320)]
    q = app_client.get("/api/events-queue").json()
    assert len(q["open"]) == 300 and q["total"] >= 323 and q["offline"] >= 3
    assert sum(q["counts"].values()) == q["total"]
    time.sleep(0.02)
    late = events.record(cam, "intrusao", "Chegou depois")["id"]

    r = app_client.post("/api/events/close-all", json={"until": q["now"], "type": "camera_offline"})
    assert r.json()["closed"] == q["offline"]
    assert app_client.get("/api/events-queue").json()["offline"] == 0

    assert app_client.post("/api/events/close-all", json={"until": q["now"]}).json()["closed"] == q["total"] - q["offline"]
    assert [e["id"] for e in _open(app_client, cam)] == [late]
    e = app_client.get(f"/api/events/{ids[0]}").json()
    assert e["status"] == "encerrado" and e["closed_by"] and e["ack_ts"] and "todos" in e["notes"][-1]["text"]
    assert app_client.post("/api/events/close-all", json={"until": 1, "type": "nada"}).status_code == 400


def test_close_all_needs_permission(app_client, cam):
    from fastapi.testclient import TestClient

    from app.main import app

    assert TestClient(app).post("/api/events/close-all", json={"until": time.time()}).status_code in (401, 403)


def test_offline_alert_closes_when_signal_returns(app_client, cam):
    from app.camera import CameraWorker

    w = CameraWorker.__new__(CameraWorker)
    w.id, w.name, w.online, w.offline_reported, w.live_error = cam, "Cam Alertas", False, False, ""
    w.frame_ts = w.seen_ts = 0
    w._mark_offline()
    first = _open(app_client, cam)
    assert [e["type"] for e in first] == ["camera_offline"]
    w.offline_reported = False                    # servidor reiniciado com a câmera fora do ar: não repete
    w._mark_offline()
    now = _open(app_client, cam)
    assert len(now) == 1 and now[0]["id"] != first[0]["id"]
    w._mark_online()
    assert _open(app_client, cam) == []
    e = db.one("SELECT * FROM events WHERE id = ?", (now[0]["id"],))
    assert e["closed_by"] == "sistema" and e["ack_ts"] is None and e["acknowledged"] == 1

    w._mark_offline()                              # alguém já está atendendo: continua aberto
    eid = _open(app_client, cam)[0]["id"]
    app_client.post(f"/api/events/{eid}/ack")
    w._mark_online()
    assert [x["id"] for x in _open(app_client, cam)] == [eid]
