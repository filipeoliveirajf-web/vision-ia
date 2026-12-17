"""Processo de IA separado (Etapa 5): queda e travamento da IA não param o ao vivo nem a gravação."""
import subprocess
import time

from pathlib import Path

import numpy as np
import pytest

MODELS = Path(__file__).resolve().parent.parent / "models"
pytestmark = pytest.mark.skipif(not (MODELS / "yolox_tiny.onnx").exists(), reason="modelos não baixados")


def _frame():
    import cv2

    img = np.full((360, 640, 3), 90, np.uint8)
    cv2.rectangle(img, (250, 80), (330, 330), (40, 40, 160), -1)   # algo para o detector olhar
    return img


def _wait(cond, timeout=30.0, step=0.1):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return False


@pytest.fixture
def ia(monkeypatch):
    """Processo de IA com esperas curtas (os valores reais são de minutos)."""
    from app import config
    from app.ai import processo

    monkeypatch.setattr(config, "AI_PROCESS", True)
    monkeypatch.setattr(processo, "BACKOFF", (0.5,))
    p = processo.process()
    p.crashes.clear()
    yield p
    p.crashes.clear()
    _wait(lambda: p.state == "ok", 30)
    if p.force_cpu or p.state != "ok":   # não deixa estado estranho para os próximos testes
        p.shutdown()
        p.force_cpu = p.used_gpu = False


def _detector():
    from app.ai.detector import Detector

    return Detector("yolox_tiny.onnx")


def test_remoto_igual_ao_local(ia, monkeypatch):
    from app import config
    from app.ai.engine import BatchEngine
    from app.ai.processo import RemoteEngine

    img = _frame()
    remote = _detector()
    assert isinstance(remote.engine, RemoteEngine) and ia.state == "ok"
    monkeypatch.setattr(config, "AI_PROCESS", False)
    local = _detector()
    assert isinstance(local.engine, BatchEngine)
    a, b = remote.detect(img, 0.05), local.detect(img, 0.05)
    assert [d.label for d in a] == [d.label for d in b]
    assert all(np.allclose(x.box, y.box, atol=1e-3) for x, y in zip(a, b))
    m = remote.engine.metrics()
    assert m["name"] == "detector" and m["processo"] == "ok"
    remote.close()
    local.close()


def test_queda_do_processo_reinicia_e_recarrega(ia):
    from app.ai import processo
    from app.ai.engine import IAIndisponivel

    det = _detector()
    img = _frame()
    det.detect(img)
    before, pid = ia.restarts, ia.pid
    with pytest.raises(IAIndisponivel):
        processo.call("diag.cair")
    # Enquanto reinicia, as análises são puladas na hora (sem esperar 2 minutos)
    t0 = time.time()
    try:
        det.detect(img)
    except IAIndisponivel:
        pass
    assert time.time() - t0 < 5
    assert _wait(lambda: ia.state == "ok" and ia.restarts > before, 30)
    assert ia.pid != pid
    assert isinstance(det.detect(img), list)   # o mesmo detector volta a funcionar (modelo recarregado)
    assert ia.history[1]["evento"] == "caiu" and ia.history[0]["evento"] == "reiniciado"
    det.close()


def test_travamento_total_sem_sinal_de_vida(ia, monkeypatch):
    """Processo congelado (como um travamento em código nativo): sem sinal de vida, é encerrado e reiniciado."""
    from app.ai import processo

    monkeypatch.setattr(processo, "HEARTBEAT_LOST", 3.0)
    det = _detector()
    before, pid = ia.restarts, ia.pid
    with pytest.raises(TimeoutError):
        processo.call("diag.congelar", timeout=1)
    assert _wait(lambda: ia.state == "ok" and ia.restarts > before, 30)
    assert ia.pid != pid and "sem sinal de vida" in ia.history[1]["erro"]
    assert isinstance(det.detect(_frame()), list)
    det.close()


def test_lote_travado_reinicia(ia, monkeypatch):
    from app import config
    from app.ai import processo

    monkeypatch.setattr(config, "AI_HANG_SECONDS", 2.0)
    det = _detector()
    before = ia.restarts
    assert processo.call("diag.travar_lote") is True
    assert _wait(lambda: ia.state == "ok" and ia.restarts > before, 30)
    assert "análise parada" in ia.history[1]["erro"]
    assert isinstance(det.detect(_frame()), list)
    det.close()


def test_placa_de_video_derrubando_a_ia_passa_para_o_processador(ia, monkeypatch):
    from app.ai import processo

    det = _detector()
    ia.used_gpu = True   # simula: o detector estava numa placa de vídeo
    for i in range(processo.CPU_AFTER_CRASHES):
        n = ia.restarts
        with pytest.raises(processo.IAIndisponivel):
            processo.call("diag.cair")
        assert _wait(lambda: ia.state == "ok" and ia.restarts > n, 30), i
    assert ia.force_cpu
    assert processo.call("diag.provedores") == ["CPUExecutionProvider"]
    assert "processador" in ia.history[1]["erro"]
    assert isinstance(det.detect(_frame()), list)
    det.close()


def test_so_funcoes_da_lista(ia, monkeypatch):
    from app.ai import processo

    _detector().close()
    with pytest.raises(RuntimeError, match="não permitida"):
        processo.call("os.system", "echo oi")
    # Sem o modo de diagnóstico (produção), simular queda também é recusado
    ia.shutdown()
    monkeypatch.delenv("VMS_IA_DIAGNOSTICO")
    with pytest.raises(RuntimeError, match="não permitida"):
        processo.call("diag.cair")
    ia.shutdown()   # o próximo teste volta com o diagnóstico ligado


def test_canal_exige_a_chave(ia):
    """O canal com o processo de IA recusa quem não tem a chave criada no início."""
    from multiprocessing import AuthenticationError
    from multiprocessing.connection import Client, Listener

    lst = Listener(authkey=b"k" * 32)
    import threading

    errors = []

    def accept():
        try:
            lst.accept()
        except AuthenticationError as e:
            errors.append(e)

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    with pytest.raises(AuthenticationError):
        Client(lst.address, authkey=b"x" * 32)
    t.join(5)
    lst.close()
    assert errors


def test_leitura_de_placas_no_processo_de_ia(ia, monkeypatch):
    from app.analytics import AIService
    from app.ai.processo import RemotePlateService

    monkeypatch.setattr(AIService, "_plates", None)
    svc = AIService.plates()
    assert isinstance(svc, RemotePlateService)
    assert svc.provider
    assert svc.read(_frame(), scan=True) == []      # sem placa na imagem
    assert svc.metrics()["name"] == "placas"
    monkeypatch.setattr(AIService, "_plates", None)


def test_modo_antigo_sem_processo(monkeypatch):
    from app import config
    from app.ai.engine import BatchEngine
    from app.analytics import AIService
    from app.ai.plates import PlateService

    monkeypatch.setattr(config, "AI_PROCESS", False)
    det = _detector()
    assert isinstance(det.engine, BatchEngine)
    det.close()
    monkeypatch.setattr(AIService, "_plates", None)
    assert isinstance(AIService.plates(), PlateService)
    monkeypatch.setattr(AIService, "_plates", None)


def test_ao_vivo_e_gravacao_continuam_com_a_ia_caida(admin, full_license, tmp_path, ia):
    """Câmera gravando e com analíticos: a IA cai, o vídeo e a gravação seguem e as análises voltam sozinhas."""
    from app.ai import processo
    from app.camera import manager

    video = tmp_path / "cam.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=15", "-t", "40", "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "15", str(video)], check=True)
    r = admin.post("/api/cameras", json={"name": "IA caindo", "main_url": str(video), "record": True})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        assert admin.put(f"/api/cameras/{cid}/analytics", json={"enabled": True, "fps": 4}).status_code == 200
        w = manager.get(cid)
        assert _wait(lambda: w.analytics.stats["detections"] >= 3, 60), "análises não começaram"
        rec_proc = w.main.proc
        before = ia.restarts
        with pytest.raises(processo.IAIndisponivel):
            processo.call("diag.cair")
        seq, det = w.frame_seq, w.analytics.stats["detections"]
        time.sleep(2)
        assert w.frame_seq > seq + 10, "o vídeo parou junto com a IA"
        assert w.main.proc is rec_proc and rec_proc.poll() is None, "a gravação foi interrompida"
        assert _wait(lambda: ia.state == "ok" and ia.restarts > before, 30)
        assert _wait(lambda: w.analytics.stats["detections"] > det + 3, 30), "as análises não voltaram"
        st = admin.get("/api/system").json()
        assert st["ai"]["engines"]["processo"]["state"] == "ok"
        svcs = {s["name"]: s for s in admin.get("/api/servidor/painel").json()["servicos"]}
        # A queda recente aparece no painel de serviços (atenção) por um minuto, depois volta a "ok"
        assert svcs["processo_ia"]["state"] == "atencao" and "reiniciado" in svcs["processo_ia"]["detail"]
    finally:
        from test_ao_vivo_direto import _forget_camera

        _forget_camera(admin, cid)


def test_limite_de_memoria_reinicio_controlado(ia, monkeypatch):
    from app import config

    det = _detector()
    before = ia.restarts
    monkeypatch.setattr(config, "AI_MAX_MEMORY_MB", 1)
    assert _wait(lambda: ia.restarts > before, 30)
    monkeypatch.setattr(config, "AI_MAX_MEMORY_MB", 0)
    assert _wait(lambda: ia.state == "ok", 30)
    assert any(h["evento"] == "reinício controlado" for h in ia.history)
    assert not ia.crashes            # não conta como queda (não leva a trocar a placa pelo processador)
    assert isinstance(det.detect(_frame()), list)
    det.close()


# ------------------------------------------------------------------ um processo de IA por placa de vídeo
@pytest.fixture
def duas_placas(monkeypatch):
    """Simula um servidor com duas placas de vídeo (no processador): um processo de IA para cada uma."""
    import dataclasses

    from app import config
    from app.ai import processo, runtime

    monkeypatch.setattr(config, "AI_PROCESS", True)
    monkeypatch.setattr(config, "AI_PROCESS_PER_GPU", True)
    monkeypatch.setattr(processo, "BACKOFF", (0.5,))
    monkeypatch.setattr(processo, "_group_cache", (0.0, [None]))   # a lista de placas é lida do plano (abaixo)
    real = runtime.plan
    placas = [0, 1]
    monkeypatch.setattr(runtime, "plan", lambda: dataclasses.replace(
        real(), devices=list(placas), workers=max(1, len(placas)), threads=1))
    procs = [processo.process(0), processo.process(1)]
    procs.append(placas)   # os testes de troca de placas mudam esta lista (como o administrador no painel)
    yield procs
    for p in processo.all_processes():
        if p.device is not None:
            p.shutdown()
            processo._processes.pop(p.device, None)


def test_sem_divisao_com_uma_placa_ou_desligado(monkeypatch):
    from app import config
    from app.ai import processo, runtime

    monkeypatch.setattr(processo, "_group_cache", (0.0, [None]))
    monkeypatch.setattr(config, "AI_PROCESS_PER_GPU", True)
    monkeypatch.setattr(runtime, "plan", lambda: runtime.Plan("CUDAExecutionProvider", [0]))
    assert processo.group_devices() == [None]                        # uma placa: um processo só
    monkeypatch.setattr(processo, "_group_cache", (0.0, [None]))
    monkeypatch.setattr(runtime, "plan", lambda: runtime.Plan("CUDAExecutionProvider", [0, 1]))
    assert processo.group_devices() == [0, 1]
    monkeypatch.setattr(config, "AI_PROCESS_PER_GPU", False)
    assert processo.group_devices() == [None]                        # VMS_IA_PROCESSO_POR_PLACA=0


def test_queda_de_uma_placa_nao_para_as_outras(duas_placas):
    """Duas placas: o driver de uma derruba o processo dela; as análises seguem na outra sem nenhuma falha, só
    aquele processo reinicia e depois volta a receber trabalho."""
    import threading

    from app.ai import processo
    from app.ai.processo import RemotePlateService

    p0, p1, _ = duas_placas
    det = _detector()
    assert [x.p for x in det.engine._parts] == [p0, p1]
    assert p0.state == p1.state == "ok" and p0.pid != p1.pid
    assert p0.request("call", "diag.placa", ()) == 0 and p1.request("call", "diag.placa", ()) == 1
    img = _frame()
    ref = det.detect(img, 0.05)
    plates = RemotePlateService()
    assert plates.read(img, scan=True) == []

    falhas, feitas, parar = [], [0], threading.Event()

    def analisar():
        while not parar.is_set():
            try:
                r = det.detect(img, 0.05)
                assert [d.label for d in r] == [d.label for d in ref]
                plates.read(img)
                feitas[0] += 1
            except Exception as e:  # noqa: BLE001
                falhas.append(repr(e))

    ths = [threading.Thread(target=analisar, daemon=True) for _ in range(3)]
    for t in ths:
        t.start()
    try:
        assert _wait(lambda: feitas[0] >= 10, 30)
        pid0, pid1 = p0.pid, p1.pid
        with pytest.raises(processo.IAIndisponivel):
            p1.request("call", "diag.cair", ())
        n = feitas[0]
        assert _wait(lambda: feitas[0] > n + 10, 30), "as análises pararam com a queda de uma placa"
        assert _wait(lambda: p1.state == "ok" and p1.restarts == 1, 30)
        assert p1.pid != pid1 and p0.pid == pid0 and p0.restarts == 0     # a outra placa nem percebeu
        # A placa que voltou recebe trabalho de novo (modelo recarregado)
        assert _wait(lambda: (det.engine._parts[1].t.metrics or {}).get("per_second", 0) > 0, 30)
    finally:
        parar.set()
        for t in ths:
            t.join(10)
    assert not falhas, falhas[:3]
    m = det.engine.metrics()
    assert m["processo"] == "ok" and [x["placa"] for x in m["placas"]] == [0, 1]
    st = processo.status()
    porplaca = {x["device"]: x for x in st["processos"] if x["device"] is not None}
    assert sorted(porplaca) == [0, 1] and porplaca[1]["restarts"] == 1 and porplaca[0]["restarts"] == 0
    det.close()


def test_troca_para_o_processador_so_na_placa_que_caiu(duas_placas):
    from app.ai import processo

    p0, p1, _ = duas_placas
    det = _detector()
    p1.used_gpu = True   # simula: a placa 1 estava rodando o detector
    for i in range(processo.CPU_AFTER_CRASHES):
        n = p1.restarts
        with pytest.raises(processo.IAIndisponivel):
            p1.request("call", "diag.cair", ())
        assert isinstance(det.detect(_frame()), list)    # a placa 0 atende enquanto a 1 reinicia
        assert _wait(lambda: p1.state == "ok" and p1.restarts > n, 30), i
    assert p1.force_cpu and not p0.force_cpu
    from app.manutencao import _probe_ai_process

    ok, msg = _probe_ai_process()
    assert not ok and "placa 1" in msg and "as outras placas continuam" in msg   # queda recente, só na placa 1
    det.close()


def test_troca_de_placas_pelo_administrador(duas_placas):
    """O administrador troca as placas da IA: o detector novo já nasce na divisão certa (sem esperar o cache da
    lista de placas), as leituras de placas acompanham e os processos que ficaram sem uso são encerrados."""
    import time as _time

    from app.ai import processo
    from app.ai.processo import RemotePlateService

    p0, p1, placas = duas_placas
    img = _frame()
    det = _detector()
    plates = RemotePlateService()
    assert len(det.engine._parts) == 2 and p0.state == p1.state == "ok"
    assert plates.read(img, scan=True) == []

    # De duas placas para uma: um processo só; os processos das placas são encerrados
    placas[:] = [1]
    det.close()
    det = _detector()
    unico = processo.process()
    assert [x.p for x in det.engine._parts] == [unico] and unico.state == "ok"
    assert p0.state == p1.state == "parado"
    assert isinstance(det.detect(img), list) and plates.read(img, scan=True) == []
    assert [x.device for x in processo.all_processes() if x.state != "parado"] == [None]

    # De volta para duas, com a lista de placas ainda em cache (30 s): o detector relê o plano ao ser criado
    placas[:] = [0, 1]
    assert processo._group_cache[1] == [None] and _time.monotonic() - processo._group_cache[0] < 25
    det.close()
    det = _detector()
    assert [x.p for x in det.engine._parts] == [p0, p1] and p0.state == p1.state == "ok"
    # O processo único é encerrado se ficou sem modelos (na suíte completa, outros testes podem ter modelos nele)
    assert unico.state == "parado" or unico.targets
    assert isinstance(det.detect(img), list) and plates.read(img, scan=True) == []
    det.close()
