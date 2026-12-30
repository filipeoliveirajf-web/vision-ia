"""Velocidade na reprodução das gravações do DVR/NVR: pedido ao aparelho, medição e avanço aos saltos."""
import json
import time
from datetime import datetime

import pytest

from conftest import ADMIN, login, make_license
from gravador_falso import GravadorFalso, video

INICIO = datetime(2026, 12, 9, 0, 0, 0).timestamp()


@pytest.fixture(scope="module")
def quadros():
    from app import config

    return video(config.FFMPEG, 90)


@pytest.fixture
def abrir(app_client, license_key, quadros):
    login(app_client, *ADMIN)
    app_client.post("/api/license", json={"conteudo": make_license(license_key, {"CORE": None})})
    feitos = []

    def _abrir(modo):
        g = GravadorFalso(quadros, modo)
        r = app_client.post("/api/cameras", json={"name": f"Gravador {modo}", "record": False, "enabled": False, "main_url":
                                                  f"rtsp://admin:Senh%40123@127.0.0.1:{g.port}/cam/realmonitor?channel=2&subtype=0"})
        assert r.status_code == 200, r.text
        feitos.append((g, r.json()["id"]))
        return g, r.json()["id"]

    yield _abrir
    for g, cid in feitos:
        g.close()
        app_client.delete(f"/api/cameras/{cid}")


def _assistir(client, cid, speed, segundos):
    """Devolve (imagens, avisos, [(tempo de parede, horário da gravação)])."""
    imagens, avisos, tempos, t0 = 0, [], [], None
    with client.websocket_connect(f"/api/cameras/{cid}/dvr/play?start={INICIO}&speed={speed}") as ws:
        while t0 is None or time.monotonic() - t0 < segundos:
            m = ws.receive()
            assert m["type"] == "websocket.send", m
            t0 = t0 or time.monotonic()
            if m.get("bytes"):
                assert m["bytes"][:2] == b"\xff\xd8"
                imagens += 1
                continue
            d = json.loads(m["text"])
            if "t" in d:
                tempos.append((time.monotonic() - t0, d["t"] - INICIO))
            else:
                avisos.append(d)
    return imagens, avisos, tempos


def _ritmo(tempos, desde):
    p = [x for x in tempos if x[0] >= desde]
    return (p[-1][1] - p[0][1]) / (p[-1][0] - p[0][0])


@pytest.mark.parametrize("modo", ["obedece", "comprime"])
def test_gravador_que_acelera(app_client, abrir, modo):
    g, cid = abrir(modo)
    imagens, avisos, tempos = _assistir(app_client, cid, 4, 7)
    assert avisos == []
    assert _ritmo(tempos, 1) == pytest.approx(4, rel=0.2)
    assert imagens > 40
    assert g.pedidos == [("2026_12_09_00_00_00", "4.000")]


@pytest.mark.parametrize("modo", ["ignora", "recusa"])
def test_gravador_que_nao_acelera_avanca_aos_saltos(app_client, abrir, modo):
    g, cid = abrir(modo)
    imagens, avisos, tempos = _assistir(app_client, cid, 8, 10)
    assert avisos == [{"mode": "quadros"}]
    assert _ritmo(tempos, 6) == pytest.approx(8, rel=0.3)
    assert len(g.pedidos) > 3                                     # um pedido por ponto do tempo
    inicios = [p[0] for p in g.pedidos]
    assert inicios == sorted(inicios) and inicios[-1] > "2026_12_09_00_00_30"


def test_camera_lenta(app_client, abrir):
    g, cid = abrir("ignora")
    _, avisos, tempos = _assistir(app_client, cid, 0.5, 6)
    assert avisos == []
    assert _ritmo(tempos, 1) == pytest.approx(0.5, rel=0.2)
    assert g.pedidos == [("2026_12_09_00_00_00", None)]           # não depende do aparelho


def test_velocidade_invalida(app_client, abrir):
    _, cid = abrir("ignora")
    with app_client.websocket_connect(f"/api/cameras/{cid}/dvr/play?start={INICIO}&speed=3") as ws:
        assert "Velocidade" in ws.receive_json()["error"]
