"""Quantidade no local agora: sobe e desce com quem está na imagem; quem passou só é somado pela linha."""
import time

import numpy as np
import pytest

from app import analytics, events
from app.ai.detector import Detection
from app.presenca import Presence

FRAME = np.zeros((360, 640, 3), np.uint8)


def _person(x, y=100, score=0.9, label="pessoa"):
    return Detection(box=np.array([x, y, x + 40, y + 120], float), score=score, label=label)


@pytest.fixture
def cam(app_client, monkeypatch):
    clock = [time.time()]

    class Fake:
        dets = []

        def detect(self, *_):
            return self.dets

    det = Fake()
    monkeypatch.setattr(analytics.AIService, "detector", classmethod(lambda cls: det))
    monkeypatch.setattr(analytics.time, "time", lambda: clock[0])
    monkeypatch.setattr(analytics.desempenho, "motion_saver", lambda: False)
    a = analytics.CameraAnalytics(985, "Corredor", {"enabled": True, "classes": ["pessoa", "carro"], "zones": [
        {"id": "a1", "name": "Porta", "points": [[0, 0], [0.5, 0], [0.5, 1], [0, 1]], "classes": ["pessoa"], "mode": "contagem"}]})
    monkeypatch.setattr(events, "record", lambda *x, **k: None)

    def step(*dets, dt=0.2):
        clock[0] += dt
        det.dets = list(dets)
        a.process(FRAME)
        return a
    return step


def test_counts_who_is_there_now_not_who_passed(cam):
    a = cam(_person(20), _person(120), _person(220), _person(450))
    assert a.present == {"pessoa": 4, "veiculo": 0} and a.zone_counts["a1"] == 3
    assert len(a.overlay) == 4 and {o["text"] for o in a.overlay} == {"Pessoa"}     # já na primeira análise, sem número
    for _ in range(10):
        a = cam(_person(450))
    assert a.present["pessoa"] == 1 and a.zone_counts["a1"] == 0
    for i in range(12):                          # doze pessoas passam, uma de cada vez
        for _ in range(9):
            a = cam(_person(20 + 45 * i, 100))
        assert a.present["pessoa"] == 1
    for _ in range(10):
        a = cam()
    assert a.present["pessoa"] == 0


def test_one_missed_analysis_does_not_change_the_number(cam):
    for _ in range(5):
        cam(_person(20), _person(220))
    assert cam(_person(20)).present["pessoa"] == 2
    a = cam(_person(20), _person(220), _person(400, score=0.5))     # leitura fraca, vista uma vez só: ainda não conta
    assert a.present["pessoa"] == 2 and len(a.overlay) == 2


def test_slow_analysis_uses_the_last_one():
    p = Presence()
    assert [p.add("pessoa", n, 100 + 2 * i) for i, n in enumerate((3, 1, 0))] == [3, 1, 0]


def test_offline_camera_shows_nothing(cam):
    a = cam(_person(20))
    a.clear_live()
    assert a.present == {} and a.overlay == [] and a.zone_counts == {}


def test_line_totals_of_today(app_client):
    from app import db

    db.execute("DELETE FROM counts WHERE camera_id = 985")
    events._line_totals.clear()
    db.execute("INSERT INTO counts VALUES (985, 'L1', ?, 'pessoa', 'entrada', 50)", (int(time.time()) - 2 * 86400,))
    for d in ("entrada", "entrada", "saida"):
        events.add_count(985, "L1", "pessoa", d)
    assert events.line_today(985, "L1") == (2, 1)
    events._line_totals.clear()                   # servidor reiniciado: lê do banco
    assert events.line_today(985, "L1") == (2, 1)


def test_server_drawing_has_no_accents():
    from app.camera import _ascii, presence_text

    assert presence_text({"pessoa": 4, "veiculo": 1}) == "No local agora: 4 pessoas, 1 veículo"
    assert presence_text({"pessoa": 1, "veiculo": 0}) == "No local agora: 1 pessoa" and presence_text({}) == ""
    assert _ascii("Caminhão no pátio") == "Caminhao no patio"
