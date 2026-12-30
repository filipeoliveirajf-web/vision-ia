"""Câmeras que ficavam "conectando e caindo": som anunciado e não enviado, quadros-chave raros e fluxo extra recusado."""
import time

import numpy as np
import pytest

from gravador_falso import GravadorFalso, video


def _espera(cond, segundos):
    fim = time.time() + segundos
    while time.time() < fim:
        if cond():
            return True
        time.sleep(0.2)
    return False


@pytest.fixture(scope="module")
def quadros():
    from app import config

    return video(config.FFMPEG, 90)


def test_som_anunciado_e_nao_enviado_nao_impede_a_gravacao(quadros, tmp_path, monkeypatch):
    """O gravador simulado anuncia áudio no SDP e nunca manda: sem a correção, nenhum arquivo é criado."""
    from app import stream

    monkeypatch.setattr(stream, "AUDIO_WAIT", 4)
    g = GravadorFalso(quadros, "ignora")
    s = stream.MainStream(9901, f"rtsp://admin:Senh%40123@127.0.0.1:{g.port}/cam/playback?starttime=x", True)
    s.folder = tmp_path / "9901"
    s.start()
    try:
        assert _espera(lambda: any(f.stat().st_size > 2000 for f in s.folder.glob("*/*.mp4")), 45)
        assert s.audio is False
        assert not s.drops                     # não conta como queda da câmera
    finally:
        s.stop()
        g.close()


def test_quem_entra_no_meio_de_um_intervalo_longo_recebe_imagem_na_hora():
    from app.stream import MainStream, _Consumer

    s = MainStream(9902, "rtsp://x", False)
    s._psi, s._gop = b"P" * 188, [bytes([i % 250]) * 188 for i in range(1500)]     # 1 min de vídeo desde o quadro-chave
    c = s.subscribe(_Consumer())
    assert not c.resync
    assert c.q.get_nowait() == s._psi + b"".join(s._gop)
    s._dispatch(b"\x47" + b"\0" * 187, np.frombuffer(b"\x47" + b"\0" * 187, np.uint8).reshape(-1, 188))
    assert len(c.q.get_nowait()) == 188


@pytest.fixture
def camera():
    from app.camera import CameraWorker

    w = CameraWorker({"id": 9903, "name": "Instável", "main_url": "rtsp://127.0.0.1:9/p", "sub_url": "rtsp://127.0.0.1:9/s",
                      "record": 1, "analytics": "{}"})
    yield w
    w.stop_event.set()


def test_fluxo_extra_que_cai_toda_hora_usa_o_principal(camera, monkeypatch):
    from app.stream import MainStream

    w = camera
    monkeypatch.setattr(MainStream, "alive", property(lambda s: s is w.main))
    assert w.ts_source() is w.sub
    w.sub.short_drops, w.sub.last_error = 3, "a câmera recusou mais uma conexão"
    assert w.ts_source() is w.main and "indisponível" in w.live_note
    w.sub_fallback_until = time.time() - 1              # passado o tempo, tenta o extra de novo
    assert w.ts_source() is w.sub and w.live_note == ""


def test_camera_fora_do_ar_nao_troca_de_fluxo(camera):
    camera.sub.short_drops, camera.sub.last_error = 5, "tempo esgotado: a câmera não respondeu"
    assert camera.ts_source() is camera.sub


def test_reconexao_rapida_nao_aparece_como_sem_sinal(camera):
    camera.online, camera.seen_ts = True, time.time() - 5
    camera._fail("a câmera encerrou a conexão")
    assert camera.online
    camera.offline_reported = True                      # sem gravar evento: a câmera do teste não existe no banco
    camera.seen_ts = time.time() - 20
    camera._fail("a câmera encerrou a conexão")
    assert not camera.online


def test_quedas_aparecem_na_saude(camera):
    camera.main.drops.append((time.time() - 7200, "antiga"))
    camera.main.drops.append((time.time() - 60, "a câmera encerrou a conexão"))
    camera.sub.drops.append((time.time() - 5, "a câmera recusou mais uma conexão"))
    st = camera.status()
    assert st["drops_1h"] == 2 and "recusou" in st["drop_reason"]
