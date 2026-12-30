"""Ao vivo direto: vídeo da câmera repassado ao navegador sem decodificar nem gerar JPEG (Etapa 4)."""
import json
import subprocess
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import login, new_user


def _video(path, codec="libx264", size="640x360", seconds=6):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size={size}:rate=15", "-t", str(seconds), "-c:v", codec, "-preset", "ultrafast",
                    "-g", "15", *(["-x265-params", "log-level=error"] if codec == "libx265" else []), str(path)],
                   check=True)
    return path


def _ts(codec: str) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=5", "-t", "1",
                           "-c:v", codec, *(["-x265-params", "log-level=error"] if codec == "libx265" else []),
                           "-f", "mpegts", "-"], capture_output=True, check=True).stdout


@pytest.mark.parametrize("codec,expected", [("libx264", "h264"), ("libx265", "hevc")])
def test_pmt_codec(codec, expected):
    from app.stream import PMT_PID, TS, pmt_codec

    data = _ts(codec)
    packets = [data[i:i + TS] for i in range(0, len(data), TS)]
    pmt = next(p for p in packets if ((p[1] & 0x1F) << 8 | p[2]) == PMT_PID)
    assert pmt_codec(pmt) == expected
    assert pmt_codec(packets[-1]) == ""  # pacote de vídeo não é PMT


def test_async_consumer_drops_when_slow_and_resumes():
    """Quem assiste lento demais não acumula: a fila é esvaziada e retoma (sem travar a câmera)."""
    import asyncio
    import queue

    from app.stream import AsyncConsumer, _clear

    async def run():
        c = AsyncConsumer(maxsize=3)
        for i in range(3):
            c.q.put_nowait(b"%d" % i)
        with pytest.raises(queue.Full):
            c.q.put_nowait(b"x")
        _clear(c.q)                 # o que o MainStream faz ao encher
        c.q.put_nowait(b"novo")
        c.q.put_nowait(None)        # fim (unsubscribe) sempre entra
        await asyncio.sleep(0)
        got = [await c.q.get()]
        got += c.q.get_ready()
        return got

    assert asyncio.run(run()) == [b"novo", None]


def _forget_camera(client, cid):
    """Remove a câmera e o que os analíticos dela registraram (não interfere nos testes do painel)."""
    from app import atividade, db

    client.delete(f"/api/cameras/{cid}")
    time.sleep(0.5)  # o laço de análise termina a última análise
    with atividade._lock:
        for k in [k for k in atividade._pending if k[0] == cid]:
            del atividade._pending[k]
    db.execute("DELETE FROM atividade_ia WHERE camera_id = ?", (cid,))


@pytest.fixture
def file_camera(admin, full_license, tmp_path):
    main = _video(tmp_path / "principal.mp4", size="1280x720")
    sub = _video(tmp_path / "extra.mp4")
    r = admin.post("/api/cameras", json={"name": "Direta", "main_url": str(main), "sub_url": str(sub), "record": False})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    yield cid
    _forget_camera(admin, cid)


def _receive_ts(ws, minimum=188 * 50, timeout=25):
    data, t0 = b"", time.time()
    while len(data) < minimum and time.time() - t0 < timeout:
        data += ws.receive_bytes()
    return data


@pytest.mark.parametrize("hd", [False, True])
def test_live_ts_streams_mpegts_without_decoding(admin, file_camera, hd):
    from app.camera import manager

    w = manager.get(file_camera)
    with admin.websocket_connect(f"/api/cameras/{file_camera}/live/ts{'?hd=1' if hd else ''}") as ws:
        data = _receive_ts(ws)
        assert len(data) >= 188 * 50
        assert data[0] == 0x47 and len(data) % 188 == 0  # pacotes MPEG-TS inteiros
        assert w.direct_viewers == 1
        src = w.ts_source(hd)
        assert src is (w.main if hd else w.sub)
        assert src.codec == "h264"
        # Ninguém pediu JPEG nem analíticos: o servidor não decodifica nada para quem assiste
        assert not w.decoding
        cams = {c["id"]: c for c in admin.get("/api/cameras").json()}
        st = cams[file_camera]["status"]
        assert st["codec_hd" if hd else "codec_sd"] == "h264"
        assert st["direct_viewers"] == 1
    for _ in range(50):
        if w.direct_viewers == 0:
            break
        time.sleep(0.1)
    assert w.direct_viewers == 0


def test_two_viewers_share_one_connection(admin, file_camera):
    from app.camera import manager

    w = manager.get(file_camera)
    with admin.websocket_connect(f"/api/cameras/{file_camera}/live/ts") as a, \
            admin.websocket_connect(f"/api/cameras/{file_camera}/live/ts") as b:
        assert _receive_ts(a) and _receive_ts(b)
        assert w.direct_viewers == 2
        assert len(w.sub.consumers) == 2
        proc = w.sub.proc
        assert proc is not None and proc.poll() is None  # uma conexão (um FFmpeg) para os dois


def test_live_ts_requires_login_and_camera_access(app_client, admin, file_camera, full_license):
    app_client.cookies.clear()
    with pytest.raises(WebSocketDisconnect) as e:
        with app_client.websocket_connect(f"/api/cameras/{file_camera}/live/ts") as ws:
            ws.receive_bytes()
    assert e.value.code == 4401
    login(app_client, "admin", "Teste2026adm")
    with pytest.raises(WebSocketDisconnect) as e:
        with app_client.websocket_connect("/api/cameras/999999/live/ts") as ws:
            ws.receive_bytes()
    assert e.value.code == 4404
    # Operador com acesso só a outra câmera não recebe o vídeo desta
    other = app_client.post("/api/cameras", json={"name": "Outra", "main_url": "rtsp://192.0.2.98/x", "record": False,
                                                  "enabled": False}).json()["id"]
    new_user(app_client, "op_direto", "operador", scope={"cameras": [other]})
    login(app_client, "op_direto", "Senha2026ok")
    with pytest.raises(WebSocketDisconnect) as e:
        with app_client.websocket_connect(f"/api/cameras/{file_camera}/live/ts") as ws:
            ws.receive_bytes()
    assert e.value.code in (4401, 4404)


def test_overlay_meta_over_live_ws(admin, file_camera):
    """Desenho dos analíticos em texto (o navegador desenha sobre o vídeo direto)."""
    from app.camera import manager

    zone = {"id": "z1", "name": "Portão", "points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]], "type": "intrusao"}
    line = {"id": "l1", "name": "Entrada", "a": [0.2, 0.8], "b": [0.8, 0.8]}
    r = admin.put(f"/api/cameras/{file_camera}/analytics",
                  json={"enabled": True, "fps": 2, "classes": ["pessoa"], "zones": [zone], "lines": [line]})
    assert r.status_code == 200, r.text
    w = manager.get(file_camera)
    w.analytics.overlay = [{"box": [10, 20, 110, 220], "color": (0, 255, 0), "text": "Pessoa"}]
    with admin.websocket_connect("/api/live/ws") as ws:
        ws.send_json({"subs": [{"cam": file_camera, "meta": True}]})
        msg = None
        for _ in range(20):
            m = ws.receive()
            if m.get("text"):
                msg = json.loads(m["text"])
                break
        assert msg and msg["t"] == "ov" and msg["cam"] == file_camera and msg["on"] is True
        assert msg["z"][0]["n"] == "Portão" and msg["z"][0]["p"] == zone["points"]
        assert msg["l"][0]["n"] == "Entrada" and msg["l"][0]["c"] == [0, 0]
        assert "p" in msg
        assert any(b[4] == "#00ff00" and b[5] == "Pessoa" for b in msg["b"])


def test_miniatura_do_quadro_chave_sem_decodificar(admin, file_camera):
    """Miniaturas do painel: feitas do quadro-chave que já chega, sem ligar o decodificador da câmera."""
    import struct

    import cv2
    import numpy as np

    from app.camera import manager

    w = manager.get(file_camera)
    seen, t0 = [], time.time()
    with admin.websocket_connect("/api/live/ws") as ws:
        ws.send_json({"subs": [{"cam": file_camera, "fps": 1, "thumb": True}]})
        while len(seen) < 2 and time.time() - t0 < 30:
            m = ws.receive()
            if not m.get("bytes"):
                continue
            cam, flags = struct.unpack(">IB", m["bytes"][:5])
            assert cam == file_camera and flags == 4           # miniatura (3º bit), sem analíticos nem HD
            img = cv2.imdecode(np.frombuffer(m["bytes"][5:], np.uint8), cv2.IMREAD_COLOR)
            assert img is not None and img.shape[1] == 640      # do fluxo extra (640x360)
            seen.append(time.time())
            # O vídeo da câmera nunca foi decodificado: só o quadro-chave, por um FFmpeg curto
            assert not w.decoding and w.reader is None
    assert len(seen) == 2, "não chegaram duas miniaturas"
    assert seen[1] - seen[0] >= w.THUMB_INTERVAL - 0.5          # no máximo uma a cada 2 s
    assert w.sub.running                                         # a conexão (sem decodificar) foi aberta


def test_quadro_chave_do_fluxo_vira_jpeg():
    """O trecho guardado desde o último quadro-chave decodifica numa imagem (H.264 e H.265)."""
    import cv2
    import numpy as np

    from app.stream import TS, MainStream, keyframe_jpeg

    for codec in ("libx264", "libx265"):
        data = _ts(codec)
        s = MainStream(999, "rtsp://teste/1", False)
        assert s.keyframe() == (0, b"")
        for i in range(0, len(data) // TS * TS, TS * 64):
            chunk = data[i:i + TS * 64]
            s._dispatch(chunk, np.frombuffer(chunk, np.uint8).reshape(-1, TS))
        assert s.key_seq >= 1
        assert s.keyframe() == (0, b"")                          # acabou de chegar: pode estar incompleto
        assert 0 <= s.key_age() < 0.5
        s._key_t -= 1
        seq, ts = s.keyframe()
        assert seq == s.key_seq and ts[:TS] == s._psi[:TS]
        img = cv2.imdecode(np.frombuffer(keyframe_jpeg(ts), np.uint8), cv2.IMREAD_COLOR)
        assert img.shape[:2] == (240, 320), codec
    assert keyframe_jpeg(b"") is None and keyframe_jpeg(b"\x47" * 188 * 4) is None


def test_miniatura_nao_para_com_quadro_chave_no_ritmo_do_painel(monkeypatch):
    """Câmera com um quadro-chave por segundo e painel pedindo uma miniatura por segundo, no pior encaixe:
    todo pedido chega logo depois de um quadro-chave. A miniatura tem de acompanhar, não ficar na imagem antiga."""
    import numpy as np

    from app import camera, stream
    from app.stream import TS, MainStream

    data = _ts("libx264")
    s = MainStream(998, "rtsp://teste/ritmo", False)
    assert s.key_age() is None and camera.CameraWorker._settled_keyframe(s) == (0, b"")   # sem vídeo: não espera

    def novo_quadro_chave():
        s._psi, s._gop = b"", []
        for i in range(0, len(data) // TS * TS, TS * 64):
            chunk = data[i:i + TS * 64]
            s._dispatch(chunk, np.frombuffer(chunk, np.uint8).reshape(-1, TS))

    vistos = []
    for _ in range(3):
        antes = s.key_seq
        novo_quadro_chave()                                   # chegou agora (dentro do meio segundo de espera)
        assert s.key_seq > antes and s.keyframe() == (0, b"")
        t0 = time.monotonic()
        seq, ts = camera.CameraWorker._settled_keyframe(s)
        assert seq == s.key_seq and ts, "a miniatura desistiu do quadro-chave recém-chegado"
        assert 0.3 < time.monotonic() - t0 < 1.5              # esperou o que faltava, e só isso
        vistos.append(seq)
    assert len(set(vistos)) == 3

    # quadro-chave a cada menos de 0,5 s (nunca "assenta"): usa o mais recente em vez de nunca mostrar nada
    monkeypatch.setattr(stream.time, "monotonic", lambda: s._key_t + 0.2)
    monkeypatch.setattr(camera.time, "sleep", lambda _s: None)
    seq, ts = camera.CameraWorker._settled_keyframe(s)
    assert seq == s.key_seq and ts


def test_broken_substream_falls_back_to_main(admin, full_license, tmp_path):
    """Fluxo extra quebrado (agora pela conexão compartilhada): os analíticos passam a usar o principal."""
    from app import camera as camera_mod
    from app.camera import manager

    main = _video(tmp_path / "principal.mp4")
    r = admin.post("/api/cameras", json={"name": "Extra quebrado", "main_url": str(main),
                                         "sub_url": str(tmp_path / "nao_existe.mp4"), "record": False})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        assert admin.put(f"/api/cameras/{cid}/analytics", json={"enabled": True, "fps": 2}).status_code == 200
        w = manager.get(cid)
        t0 = time.time()
        while time.time() - t0 < 90 and not (w.view_url == w.main_url and w.frame is not None):
            time.sleep(0.5)
        assert w.view_url == w.main_url, (w.live_error, w.sub.last_error if w.sub else None)
        assert "fluxo extra indisponível" in w.live_note
        assert w.frame is not None and time.time() - w.frame_ts < 5
        assert time.time() - t0 < camera_mod.SUB_RETRY
    finally:
        _forget_camera(admin, cid)


def test_copy_filter_drops_untimed_packets():
    """A cópia MPEG-TS descarta pacotes sem marca de tempo (senão o FFmpeg para de entregar vídeo)."""
    import subprocess as sp

    from app import config
    from app.stream import _copy_filter

    f = _copy_filter("rtsp://192.0.2.1/x")
    assert f.startswith("noise=drop=") and f.endswith("dump_extra=freq=keyframe")
    # O FFmpeg instalado aceita o filtro (expressão e escape corretos)
    r = sp.run([config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=5", "-t", "1",
                "-c:v", "libx264", "-bsf:v", f, "-f", "mpegts", "-"], capture_output=True)
    assert r.returncode == 0, r.stderr.decode(errors="ignore")
    assert len(r.stdout) > 188 * 5
