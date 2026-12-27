"""Webcam USB no servidor. O DirectShow só existe no Windows: aqui a imagem vem de um gerador do FFmpeg; a consulta aos
aparelhos e o codificador do instalador são conferidos na CI do Windows."""
import json
import subprocess
import time

import pytest
from conftest import ADMIN, login

from app import webcam

LISTA = '''[dshow @ 000001] "Integrated Camera" (video)
[dshow @ 000001]   Alternative name "@device_pnp_\\\\?\\usb#vid_04f2&pid_b6#6&1#{65e8}\\global"
[dshow @ 000001] "OBS Virtual Camera" (none)
[dshow @ 000001]   Alternative name "@device_sw_{860B}\\{A3FC}"
[dshow @ 000001] "Câmera USB" (video)
[dshow @ 000001]   Alternative name "@device_pnp_A"
[dshow @ 000001] "Câmera USB" (video)
[dshow @ 000001]   Alternative name "@device_pnp_B"
[dshow @ 000001] "Microfone (Realtek)" (audio)
[dshow @ 000001]   Alternative name "@device_cm_{33D9}\\wave_{1}"
Error opening input file dummy.'''
OPCOES = '''[dshow @ 01] DirectShow video device options (from video devices)
[dshow @ 01]  Pin "Capture" (alternative pin name "0")
[dshow @ 01]   vcodec=mjpeg  min s=1280x720 fps=5 max s=1280x720 fps=30
[dshow @ 01]   vcodec=mjpeg  min s=1280x720 fps=5 max s=1280x720 fps=30 (pc, bt470bg/bt709/unknown, center)
[dshow @ 01]   pixel_format=yuyv422  min s=1280x720 fps=5 max s=1280x720 fps=10
[dshow @ 01]   pixel_format=yuyv422  min s=640x480 fps=5 max s=640x480 fps=30.0003
[dshow @ 01]   pixel_format=yuyv422  min s=1920x1080 fps=5 max s=1920x1080 fps=5'''


def test_lista_de_aparelhos_e_resolucoes():
    assert webcam.parse_devices(LISTA) == ["Integrated Camera", "OBS Virtual Camera", "@device_pnp_A", "@device_pnp_B"]
    assert webcam.parse_devices("nada") == []
    modes = webcam.parse_modes(OPCOES)
    assert [(m["width"], m["format"]) for m in modes] == [(1280, "mjpeg"), (640, "yuyv422")]


def test_endereco_ida_e_volta():
    url = webcam.build("Câmera: HD 100%?", webcam.parse_modes(OPCOES)[0])
    p = webcam.parse(url)
    assert p["name"] == "Câmera: HD 100%?" and p["size"] == "1280x720" and p["codec"] == "mjpeg"
    args = webcam.input_args(url)
    assert args[-2:] == ["-i", "video=Câmera_ HD 100%?"] and "-video_size" in args
    assert "-pixel_format" in webcam.input_args(webcam.build("X", webcam.parse_modes(OPCOES)[1]))
    for bad in ("webcam:", "webcam:%22x", "webcam:X?size=1;2", "webcam:X?codec=a%20b"):
        with pytest.raises(ValueError):
            webcam.parse(bad)


def test_erros_explicam_a_causa():
    e = webcam.friendly_error(["[dshow @ 1] Could not run graph (sometimes caused by a device already in use by other "
                               "application)", "Error opening input files: I/O error"])
    assert "em uso por outro programa" in e
    assert "não encontrada" in webcam.friendly_error(["Could not find video device with name [X] among source devices"])
    assert webcam.friendly_error(["outra coisa"]) is None


@pytest.mark.parametrize("record", [True, False])
def test_uma_conversao_serve_gravacao_e_ao_vivo(tmp_path, monkeypatch, record):
    from app import config, stream

    monkeypatch.setattr(webcam, "input_args",
                        lambda url: ["-re", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30"])
    monkeypatch.setattr(config, "RECORDINGS_DIR", tmp_path / "Pasta d'água | 1")
    s = stream.MainStream(7, "webcam:Teste", record)
    assert sum(a == "-c:v" for a in s._command()) == 1, "tem de codificar uma vez só"
    s.start()
    reader = stream.StreamReader(s, max_width=640, max_fps=15)
    try:
        assert reader.open()
        t0, n = time.time(), 0
        while n < 20 and time.time() - t0 < 20:
            f = reader.read()
            assert f is not None, reader.error
            assert f.shape == (360, 640, 3)
            n += 1
        assert n == 20 and s.alive and s.codec == "h264"
        # quem entra no meio também recebe imagem (configurações do vídeo em todo quadro-chave)
        seq, ts, t0 = 0, b"", time.time()
        while seq < 2 and time.time() - t0 < 8:      # o quadro-chave só é entregue inteiro (0,5 s depois de chegar)
            time.sleep(0.2)
            seq, ts = s.keyframe()
        assert seq >= 2 and stream.keyframe_jpeg(ts)
    finally:
        reader.close()
        s.stop()
    files = list((tmp_path / "Pasta d'água | 1").rglob("*.mp4"))
    assert bool(files) is record
    for f in files:
        info = json.loads(subprocess.run([config.FFPROBE, "-v", "error", "-show_entries", "stream=codec_name,avg_frame_rate",
                                          "-of", "json", str(f)], capture_output=True, text=True).stdout)["streams"]
        assert [i["codec_name"] for i in info] == ["h264"]
        num, den = map(int, info[0]["avg_frame_rate"].split("/"))
        assert num / den < 16, "a gravação fica em até 15 quadros por segundo"


def test_testar_conexao(monkeypatch):
    from app import video

    monkeypatch.setattr(webcam, "input_args", lambda url: ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30"])
    assert video.probe("webcam:Teste") == ({"codec_name": "h264", "width": 1280, "height": 720}, "")
    monkeypatch.setattr(webcam, "input_args", lambda url: ["-f", "lavfi", "-i", "nao_existe"])
    info, err = video.probe("webcam:Teste")
    assert info is None and err


def test_cadastro_pela_api(app_client, monkeypatch):
    from app import distribuicao, main, ptz, saude
    from fastapi import HTTPException

    login(app_client, *ADMIN)
    url = "webcam:Integrated%20Camera?size=1280x720&fps=30&codec=mjpeg"
    body = {"name": "Webcam da recepção", "main_url": url, "enabled": False, "record": False}
    monkeypatch.setattr(webcam, "supported", lambda: False)
    assert app_client.post("/api/cameras", json=body).status_code == 400
    assert app_client.get("/api/webcams").json() == {"supported": False, "devices": []}
    monkeypatch.setattr(webcam, "supported", lambda: True)
    monkeypatch.setattr(webcam, "_ask", lambda *a: LISTA if "-list_devices" in a else OPCOES)
    d = app_client.get("/api/webcams").json()["devices"][0]
    assert d["name"] == "Integrated Camera" and d["modes"][0]["url"] == url
    r = app_client.post("/api/cameras", json=body)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        assert r.json()["main_url"] == url
        assert app_client.post("/api/cameras", json={**body, "name": "Outra"}).status_code == 409
        assert app_client.put(f"/api/cameras/{cid}", json={**body, "name": "Novo nome"}).status_code == 200
        assert webcam.present(url) == "" and "não encontrada" in webcam.present("webcam:Sumiu")
        # sem IP: as funções de rede não tentam conectar no "nome" do aparelho
        assert saude.measure_latency(cid, url) == (None, "webcam")
        with pytest.raises(ptz.PtzError):
            ptz.for_camera({"id": cid, "main_url": url})
        with pytest.raises(HTTPException):
            main._check_url(url)                      # transferência entre servidores (Central) é recusada
        assert distribuicao is not None
    finally:
        app_client.delete(f"/api/cameras/{cid}")
