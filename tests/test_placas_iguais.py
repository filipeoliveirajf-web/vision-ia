"""Leituras diferentes da mesma placa viram um registro só."""
import time

import numpy as np
import pytest

from app.placas_iguais import Grouper

BOX = [100, 100, 180, 130]
IMG = np.full((360, 640, 3), 90, np.uint8)


def _names(gr):
    return sorted(g.best() for g in gr.groups)


def test_same_car_read_two_ways():
    gr = Grouper()
    for i, t in enumerate(("GLW2720", "GUM2720", "GUM2720")):
        gr.add(t, 0.8, BOX, 100 + i * 2)
    assert _names(gr) == ["GUM2720"]
    gr.add("GUM2720", 0.8, BOX, 200)             # voltou bem depois: outra passagem
    assert len(gr.groups) == 1 and len(gr.groups[0].texts) == 1


def test_different_cars_stay_apart():
    gr = Grouper()
    gr.add("HGK4938", 0.9, BOX, 100)
    gr.add("GUM2720", 0.9, BOX, 101)
    assert len(gr.groups) == 2
    # quase iguais, vistas no mesmo quadro em lugares diferentes
    gr = Grouper()
    gr.add("ABC1D23", 0.9, BOX, 100)
    gr.add("ABC1D24", 0.9, [400, 100, 480, 130], 100.05)
    assert _names(gr) == ["ABC1D23", "ABC1D24"]
    # carros em fila de uma frota
    gr = Grouper()
    for i, t in enumerate(("ABC1D23", "ABC1D23", "ABC1D24", "ABC1D24", "ABC1D24")):
        gr.add(t, 0.9, BOX, 100 + i)
    assert _names(gr) == ["ABC1D23", "ABC1D24"]
    # leitura alternando é o mesmo carro
    gr = Grouper()
    for i, t in enumerate(("HNN1613", "HNN7613", "HNN1613", "HNN7613", "HNN1613")):
        gr.add(t, 0.9, BOX, 100 + i)
    assert _names(gr) == ["HNN1613"]


def test_registered_plate_wins_and_two_registered_never_merge():
    gr = Grouper()
    for i in range(3):
        gr.add("GLW2720", 0.95, BOX, 100 + i)
    gr.add("GUM2720", 0.7, BOX, 103, known=True)
    assert _names(gr) == ["GUM2720"]
    gr.add("GUN2720", 0.9, BOX, 104, known=True)
    assert _names(gr) == ["GUM2720", "GUN2720"]


@pytest.fixture
def cam(app_client, monkeypatch):
    from app import db, events, lpr_regras
    from app.analytics import CameraAnalytics

    a = CameraAnalytics(986, "Portaria", {})
    sent, clock = [], [time.time()]
    monkeypatch.setattr(events, "record", lambda *x, **k: sent.append(x[3]["plate"]))
    monkeypatch.setattr(lpr_regras, "passage", lambda *x: None)
    db.execute("DELETE FROM plate_reads WHERE plate LIKE 'QW%'")

    def read(text, conf=0.8):
        a.plate_log_t.clear()
        a._log_plate(IMG, text, conf, BOX)
        a._report_plate(IMG, text, conf, BOX, None)
    yield read, sent
    db.execute("DELETE FROM plate_reads WHERE plate LIKE 'QW%'")
    db.execute("DELETE FROM plates WHERE plate LIKE 'QW%'")


def test_log_keeps_one_row_and_search_finds_the_other_reading(cam, app_client):
    from app import plates_log

    read, sent = cam
    for t in ("QWL2720", "QWM2720", "QWM2720", "QWL2720", "QWM2720"):
        read(t)
    rows = plates_log.search("QW", camera_id=986)
    assert [(r["plate"], r["count"], r["variants"]) for r in rows] == [("QWM2720", 5, ["QWL2720"])]
    assert rows[0]["snapshot"]
    assert [r["plate"] for r in plates_log.search("QWL2720")] == ["QWM2720"]
    assert sent == ["QWL2720", "QWM2720"]          # a primeira leitura e a correção; as repetidas não avisam


def test_blocked_plate_always_alerts(cam, app_client):
    from app import db, plates_log

    read, sent = cam
    db.execute("INSERT INTO plates (plate, list, created_at) VALUES ('QWX2720', 'bloqueada', ?)", (time.time(),))
    for t in ("QWY2720", "QWY2720", "QWY2720", "QWX2720"):
        read(t)
    assert "QWX2720" in sent
    assert [r["plate"] for r in plates_log.search("QW", camera_id=986)] == ["QWX2720"]


def test_plate_seen_earlier_today_is_not_renamed(cam, app_client):
    from app import plates_log

    read, _ = cam
    plates_log.record("QWA2720", 986, 0.9, ts=time.time() - 60)
    for t in ("QWA2720", "QWB2720", "QWB2720", "QWA2720", "QWB2720"):
        read(t)
    assert [r["plate"] for r in plates_log.search("QW", camera_id=986)] == ["QWA2720"]
