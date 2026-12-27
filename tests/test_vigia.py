"""Threads compartilhadas das câmeras: verificações periódicas e stderr dos FFmpeg (app/vigia.py)."""
import subprocess
import sys
import threading
import time
from collections import deque

import pytest


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_stderr_de_muitos_processos_sem_travar_e_com_a_ultima_mensagem():
    from app import vigia

    # Cada processo escreve 1 MB no stderr (bem mais que o buffer do pipe) e termina com a mensagem de erro:
    # se ninguém lesse, o processo travaria na escrita
    code = ("import sys\nfor i in range(20000): sys.stderr.write(f'linha {i} ' + 'x' * 40 + '\\n')\n"
            "sys.stderr.write('Connection refused\\n'); sys.stderr.flush()")
    procs, sinks = [], []
    for _ in range(12):
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        d = deque(maxlen=30)
        vigia.stderr.seguir(p.stderr, d)
        procs.append(p)
        sinks.append(d)
    for p in procs:
        assert p.wait(30) == 0
    for p, d in zip(procs, sinks):
        vigia.stderr.terminar(p.stderr)
        assert d[-1] == "Connection refused"
        assert d[-2].startswith("linha 19999 ")
    assert _wait(lambda: all(p.stderr.closed for p in procs))


def test_stderr_linha_sem_quebra_no_fim_e_pipe_ja_fechado():
    from app import vigia

    p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stderr.write('erro final sem quebra')"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    d = deque(maxlen=5)
    vigia.stderr.seguir(p.stderr, d)
    p.wait(10)
    vigia.stderr.terminar(p.stderr)
    assert list(d) == ["erro final sem quebra"]
    vigia.stderr.terminar(p.stderr)           # de novo: não faz nada
    vigia.stderr.seguir(None, d)              # processo sem stderr: ignora


def test_tarefas_periodicas_param_quando_pedem_e_sobrevivem_a_erro():
    from app import vigia

    calls = {"a": 0, "b": 0, "c": 0}

    def a():
        calls["a"] += 1
        return calls["a"] < 3          # para sozinha na 3ª vez

    def b():
        calls["b"] += 1
        raise RuntimeError("defeito numa verificação")

    def c():
        calls["c"] += 1

    vigia.tarefa(a, 0.05)
    tb = vigia.tarefa(b, 0.05)
    tc = vigia.tarefa(c, 0.05)
    assert _wait(lambda: calls["a"] == 3 and calls["b"] >= 3 and calls["c"] >= 3)
    time.sleep(0.3)
    assert calls["a"] == 3              # não roda mais
    vigia.cancelar(tb)
    vigia.cancelar(tc)
    n = calls["c"]
    time.sleep(0.3)
    assert calls["c"] == n


def test_tarefa_lenta_nao_e_chamada_em_dobro():
    from app import vigia

    running = []
    overlap = []

    def slow():
        if running:
            overlap.append(1)
        running.append(1)
        time.sleep(0.15)
        running.pop()
        return len(overlap) == 0 and slow.n < 4

    slow.n = 0

    def wrapper():
        slow.n += 1
        return slow()

    vigia.tarefa(wrapper, 0.01)
    assert _wait(lambda: slow.n >= 4)
    assert not overlap


def test_fluxo_sem_uso_nao_ocupa_thread(monkeypatch, tmp_path):
    """Fluxo extra (sem gravação) de câmera que ninguém usa: nenhuma thread; ao pedir o vídeo, a thread nasce;
    depois de parar de usar, ela some sozinha."""
    from app import config, stream

    monkeypatch.setattr(stream, "IDLE_STOP", 0.5)
    monkeypatch.setattr(config, "RECORDINGS_DIR", tmp_path)
    s = stream.MainStream(9901, "rtsp://192.0.2.1:9/nada", record=False, label="extra")
    s.start()
    assert s.thread is None
    names = lambda: [t.name for t in threading.enumerate() if t.name == "sub-9901"]  # noqa: E731
    assert not names()
    c = s.subscribe()
    assert s.thread is not None and s.thread.is_alive()
    s.unsubscribe(c)
    s.used_until = 0                     # sem os 5 s de folga depois de parar de usar
    assert _wait(lambda: s.thread is None and not names(), timeout=20)
    s.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="contagem de threads medida no Linux")
def test_threads_por_fluxo_de_gravacao(monkeypatch, tmp_path):
    """Um fluxo gravando ocupa só a própria thread (a leitura do vídeo); stderr e verificação ficam nas
    compartilhadas."""
    import shutil

    from app import config, stream, vigia

    if not shutil.which("ffmpeg"):
        pytest.skip("sem ffmpeg")
    monkeypatch.setattr(config, "RECORDINGS_DIR", tmp_path)
    antes = set(threading.enumerate())
    ss = [stream.MainStream(9910 + i, "rtsp://192.0.2.1:9/nada", record=True) for i in range(6)]
    for s in ss:
        s.start()
    try:
        assert _wait(lambda: all(s.proc is not None for s in ss))
        # 6 fluxos = 6 threads próprias (+ no máximo as 2 compartilhadas, se ainda não existiam). Só conta as threads
        # criadas pelo vídeo: na suíte inteira, outros serviços do servidor de teste também abrem as deles.
        # "vigia-acao" é passageira (espera um processo fechar).
        novas = [t for t in threading.enumerate() if t not in antes and t.name != "vigia-acao"
                 and getattr(getattr(t, "_target", None), "__module__", "") in ("app.stream", "app.vigia", "app.video")]
        nomes = sorted(t.name for t in novas)
        assert sum(n.startswith("main-991") for n in nomes) == 6, nomes
        assert len(nomes) <= 6 + 2, nomes
        assert vigia.contagem()["tarefas"] >= 1
    finally:
        for s in ss:
            s.stop()


def test_tempo_sem_resposta_da_camera_configuravel(monkeypatch):
    """VMS_CAMERA_TIMEOUT_S: o FFmpeg desiste de uma câmera que não responde nesse tempo (queda percebida antes)."""
    import socket
    import subprocess
    import time

    from app import config, recorder, video

    assert config.CAMERA_TIMEOUT_S == 10.0  # padrão: o mesmo de antes
    assert recorder.timeout_args("rtsp://x/1") == ["-rtsp_transport", "tcp", "-timeout", "10000000"]
    monkeypatch.setattr(config, "CAMERA_TIMEOUT_S", 3.0)
    assert recorder.timeout_args("http://x/1") == ["-rw_timeout", "3000000"]
    assert "3000000" in video._probe_args("rtsp://x/1")
    assert recorder.timeout_args("/arquivo.mp4") == []
    args = recorder._ffmpeg_input_args("rtsp://127.0.0.1:1/x")
    assert args[args.index("-timeout") + 1] == "3000000"

    # Câmera que aceita a conexão e nunca responde: o FFmpeg desiste em ~3 s (antes, 10 s fixos)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        t0 = time.monotonic()
        p = subprocess.run([config.FFMPEG, *recorder._ffmpeg_input_args(f"rtsp://127.0.0.1:{port}/x"), "-f", "null", "-"],
                           capture_output=True, timeout=30)
        took = time.monotonic() - t0
    finally:
        srv.close()
    assert p.returncode != 0
    assert 2.0 <= took < 8.0, took
