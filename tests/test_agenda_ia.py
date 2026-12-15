"""Etapa 6: distribuição da capacidade da IA entre as câmeras, prioridades e medição de capacidade."""
import subprocess
import time
from pathlib import Path

import pytest

MODELS = Path(__file__).resolve().parent.parent / "models"
precisa_modelos = pytest.mark.skipif(not (MODELS / "yolox_tiny.onnx").exists(), reason="modelos não baixados")


def _wait(cond, timeout=30.0, step=0.1):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return False


def _novo(capacidade=10.0, util=1.0, carga=0.8, medida=0.0):
    """Distribuidor isolado, com a carga do detector simulada."""
    from app.ai.agenda import Distribuidor

    d = Distribuidor()
    d.aquecimento = 0.0
    estado = {"m": {"per_second": capacidade * util, "utilization": util} if capacidade else None}
    d.configurar(metricas=lambda: estado["m"], carga_max=lambda: carga, capacidade_medida=lambda: medida)
    return d, estado


# ------------------------------------------------------------------ divisão
def test_divisao_cabe_tudo():
    from app.ai.agenda import dividir

    partes, nivel = dividir({1: 2.0, 2: 3.0}, {1: 1.0, 2: 1.0}, 10.0)
    assert partes == {1: 2.0, 2: 3.0} and nivel == float("inf")


def test_divisao_por_peso():
    from app.ai.agenda import dividir

    partes, _ = dividir({1: 5.0, 2: 5.0, 3: 5.0}, {1: 4.0, 2: 2.0, 3: 1.0}, 7.0)
    assert partes == pytest.approx({1: 4.0, 2: 2.0, 3: 1.0})


def test_divisao_max_min_sobra_vai_para_quem_pediu_mais():
    from app.ai.agenda import dividir

    partes, _ = dividir({1: 1.0, 2: 10.0, 3: 10.0}, {1: 1.0, 2: 1.0, 3: 1.0}, 9.0)
    assert partes == pytest.approx({1: 1.0, 2: 4.0, 3: 4.0})
    assert sum(partes.values()) == pytest.approx(9.0)


def test_divisao_128_cameras_gasta_exatamente_o_orcamento():
    import random

    from app.ai.agenda import PESOS, dividir

    rnd = random.Random(7)
    dem = {i: rnd.choice([1, 2, 5, 10, 15]) * rnd.uniform(0.2, 1.0) for i in range(128)}
    pes = {i: PESOS[rnd.choice(list(PESOS))] for i in range(128)}
    partes, nivel = dividir(dem, pes, 150.0)
    assert sum(partes.values()) == pytest.approx(150.0)
    assert all(partes[i] <= dem[i] + 1e-9 for i in dem)
    # Ninguém limitado recebe menos que peso x nível
    assert all(partes[i] == pytest.approx(min(dem[i], pes[i] * nivel)) for i in dem)


# ------------------------------------------------------------------ distribuidor
def test_sem_limite_cada_camera_recebe_o_pedido():
    d, _ = _novo(capacidade=100.0)
    assert d.informar(1, 5) == 5
    assert d.informar(2, 10) == 10
    st = d.status()
    assert not st["limitado"] and st["demanda"] == 15 and st["capacidade"] == 100


def test_no_limite_divide_igual_entre_iguais():
    d, _ = _novo(capacidade=10.0, carga=0.8)   # orçamento 8 imagens/s
    for cid in range(4):
        d.informar(cid, 5)
    d._recalcular(time.monotonic())
    assert [d.efetivo(c) for c in range(4)] == [2.0] * 4
    st = d.status()
    assert st["limitado"] and st["orcamento"] == 8.0 and st["demanda"] == 20.0 and st["cameras_limitadas"] == 4


def test_prioridade_alta_e_atendida_primeiro():
    d, _ = _novo(capacidade=10.0, carga=0.8)
    d.informar(1, 5, "alta")
    d.informar(2, 5, "normal")
    d.informar(3, 5, "baixa")
    d._recalcular(time.monotonic())
    alta, normal, baixa = d.efetivo(1), d.efetivo(2), d.efetivo(3)
    assert alta > normal > baixa
    assert alta + normal + baixa == pytest.approx(8.0, abs=0.05)
    # Com folga para a câmera de prioridade alta inteira: ela fica no ritmo pedido
    d2, _ = _novo(capacidade=20.0, carga=0.5)   # orçamento 10
    d2.informar(1, 4, "alta")
    for c in (2, 3, 4):
        d2.informar(c, 5, "baixa")
    d2._recalcular(time.monotonic())
    assert d2.efetivo(1) == 4 and d2.efetivo(2) == pytest.approx(2.0)


def test_imagem_parada_gasta_menos_detector():
    d, _ = _novo(capacidade=5.0, carga=0.8)   # orçamento 4 imagens/s
    d.informar(1, 5, razao=0.25)   # 3 de cada 4 análises sem detector: pede só 1,25 imagens/s
    d.informar(2, 5)
    d._recalcular(time.monotonic())
    assert d.efetivo(1) == 5               # a câmera parada cabe inteira
    assert d.efetivo(2) == pytest.approx(2.75)
    assert d.status()["demanda"] == pytest.approx(6.2, abs=0.1)


def test_ritmo_minimo_e_saida_da_conta():
    from app.ai import agenda

    d, _ = _novo(capacidade=1.0, carga=0.5)
    for c in range(20):
        d.informar(c, 5)
    d._recalcular(time.monotonic())
    assert d.efetivo(0) == agenda.FPS_MIN    # nunca some da análise
    d.remover(0)
    assert d.efetivo(0) is None and len(d.status()["cameras"]) == 19
    d._cams[1].visto -= agenda.EXPIRA + 1   # câmera que parou de se apresentar
    d._recalcular(time.monotonic())
    assert d.efetivo(1) is None


def test_capacidade_desconhecida_nao_limita_e_usa_a_medicao():
    d, _ = _novo(capacidade=0.0)
    for c in range(10):
        assert d.informar(c, 15) == 15
    assert d.status()["origem"] == ""
    d2, _ = _novo(capacidade=0.0, carga=0.5, medida=20.0)
    for c in range(4):
        d2.informar(c, 5)
    d2._recalcular(time.monotonic())
    st = d2.status()
    assert st["origem"] == "medicao" and st["limitado"] and d2.efetivo(0) == 2.5


def test_capacidade_ao_vivo_suavizada_e_pouca_carga_ignorada():
    from app.ai import agenda

    d, estado = _novo(capacidade=10.0, util=1.0)
    d.informar(1, 5)
    assert d.status()["capacidade"] == 10.0
    estado["m"] = {"per_second": 0.1, "utilization": 0.05}   # quase nenhuma imagem na janela: não muda
    d._recalcular(time.monotonic())
    assert d.status()["capacidade"] == 10.0
    estado["m"] = {"per_second": 20.0, "utilization": 1.0}   # placa ficou mais rápida: sobe aos poucos
    d._recalcular(time.monotonic())
    assert 10.0 < d.status()["capacidade"] < 20.0
    assert d.status()["capacidade"] == pytest.approx(10 + (20 - 10) * agenda.SUAVIZACAO, abs=0.1)
    d.reiniciar_medicao()
    d._recalcular(time.monotonic())
    assert d.status()["capacidade"] == 20.0


def test_prioridade_na_configuracao_da_camera():
    from app.analytics import merged_config

    assert merged_config({})["prioridade"] == "normal"
    assert merged_config({"prioridade": "alta"})["prioridade"] == "alta"
    assert merged_config({"prioridade": "urgente!"})["prioridade"] == "normal"


# ------------------------------------------------------------------ configurações
def test_configuracoes_de_carga_e_placas(admin):
    from app import desempenho

    r = admin.get("/api/ai/settings")
    assert r.status_code == 200
    s = r.json()
    assert s["carga_max"] == 85 and s["gpus"] == [] and s["sessoes_por_placa"] == 2
    assert "available_gpus" in s and "accelerator" in s
    rev = desempenho.revisao()
    r = admin.put("/api/ai/settings", json={"carga_max": 70})
    assert r.status_code == 200 and r.json()["carga_max"] == 70
    assert desempenho.carga_max() == 0.7 and desempenho.revisao() == rev   # não recria o detector
    assert admin.put("/api/ai/settings", json={"carga_max": 99}).status_code == 422
    assert admin.put("/api/ai/settings", json={"sessoes_por_placa": 9}).status_code == 422
    # Placa que não existe neste servidor
    assert admin.put("/api/ai/settings", json={"gpus": [7]}).status_code == 400
    r = admin.put("/api/ai/settings", json={"sessoes_por_placa": 3})
    assert r.status_code == 200 and desempenho.revisao() == rev + 1       # recria o detector
    admin.put("/api/ai/settings", json={"carga_max": 85, "sessoes_por_placa": 2})


def test_plano_usa_placas_e_sessoes_escolhidas(monkeypatch):
    from app import config, desempenho
    from app.ai import runtime

    monkeypatch.setattr(runtime, "providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    monkeypatch.setattr(config, "AI_GPUS", [])
    monkeypatch.setattr(config, "AI_WORKERS", 0)
    monkeypatch.setattr(desempenho, "gpus", lambda: [0, 1])
    monkeypatch.setattr(desempenho, "sessoes_por_placa", lambda: 3)
    p = runtime.plan()
    assert p.devices == [0, 1] and p.workers == 6
    monkeypatch.setattr(config, "AI_GPUS", [1])          # arquivo de configuração tem prioridade
    assert runtime.plan().devices == [1]
    monkeypatch.setattr(desempenho, "gpus", lambda: [])  # automático: a primeira placa
    monkeypatch.setattr(config, "AI_GPUS", [])
    assert runtime.plan().devices == [0]


def test_estado_da_ia_mostra_a_distribuicao(admin):
    st = admin.get("/api/system").json()["ai"]
    ag = st["agenda"]
    assert {"capacidade", "origem", "carga_max", "orcamento", "demanda", "limitado", "cameras"} <= set(ag)


# ------------------------------------------------------------------ medição de capacidade
@precisa_modelos
def test_medicao_local_no_processador():
    from app.ai import capacidade

    r = capacidade.medir_aqui("yolox_tiny.onnx", [None], workers=2, threads=1, lotes=(1, 2), segundos=0.4)
    assert r["provider"] == "CPUExecutionProvider" and r["sessoes"] == 2 and r["placas"] == []
    assert [x["lote"] for x in r["lotes"]] == ([1, 2] if r["modelo_lote"] else [1])
    assert r["capacidade"] > 0 and r["ms_uma_imagem"] > 0
    assert all(x["imagens_s"] > 0 and x["ms_lote_p95"] >= x["ms_lote"] for x in r["lotes"])


def test_medicao_recusa_modelo_fora_da_pasta():
    from app.ai import capacidade

    for bad in ("../segredo.onnx", "/etc/passwd", "naoexiste.onnx", "yolox_tiny.txt"):
        with pytest.raises(ValueError):
            capacidade.remoto_medir({"model_file": bad})


def test_dimensionamento():
    from app.ai import capacidade

    d = {x["fps"]: x for x in capacidade.dimensionar(100.0, 0.8, 0.5)}
    assert d[5]["cameras"] == 16 and d[5]["cameras_com_economia"] == 32
    assert d[1]["cameras"] == 80
    assert capacidade.dimensionar(0.0, 0.8, 1.0)[0]["cameras"] == 0


@precisa_modelos
def test_medir_capacidade_pela_api_no_processo_de_ia(admin, monkeypatch):
    """Botão "Medir capacidade": roda no processo de IA, guarda e passa a dimensionar o servidor."""
    from app import config, desempenho
    from app.ai import capacidade, processo

    monkeypatch.setattr(config, "AI_PROCESS", True)
    monkeypatch.setenv("VMS_DETECTOR_MODEL", "yolox_tiny.onnx")
    monkeypatch.setattr(config, "DETECTOR_MODEL", "yolox_tiny.onnx")
    monkeypatch.setattr(capacidade, "LOTES", (1, 2))
    chamadas = []
    original = processo.call
    monkeypatch.setattr(processo, "call", lambda name, *a, **k: (chamadas.append(name), original(name, *a, **k))[1])
    assert desempenho.detector_model() == "yolox_tiny.onnx"
    r = admin.post("/api/ai/capacidade/medir")
    assert r.status_code == 200, r.text
    m = r.json()
    assert chamadas == ["capacidade.medir"]
    assert m["modelo"] == "yolox_tiny.onnx" and m["capacidade"] > 0 and m["quando"] > 0
    assert capacidade.FILE.exists() and capacidade.ultima()["capacidade"] == m["capacidade"]
    c = admin.get("/api/ai/capacidade").json()
    assert c["ultima"]["capacidade"] == m["capacidade"]
    assert len(c["dimensionamento"]) == 4
    # Uma medição por vez
    assert capacidade._lock.acquire(blocking=False)
    try:
        assert admin.post("/api/ai/capacidade/medir").status_code == 409
    finally:
        capacidade._lock.release()


def test_medir_capacidade_exige_permissao(app_client):
    from conftest import ADMIN, login, new_user

    login(app_client, *ADMIN)
    new_user(app_client, "operador_cap", "operador")
    login(app_client, "operador_cap", "Senha2026ok")
    assert app_client.post("/api/ai/capacidade/medir").status_code == 403
    assert app_client.put("/api/ai/settings", json={"carga_max": 60}).status_code == 403
    login(app_client, *ADMIN)


# ------------------------------------------------------------------ câmeras de verdade
@precisa_modelos
def test_cameras_no_limite_seguem_a_prioridade(admin, full_license, tmp_path, monkeypatch):
    """Duas câmeras pedindo 6 análises/s com o detector limitado a 4 imagens/s: a de prioridade alta fica com mais."""
    from app.ai.agenda import distribuidor
    from app.camera import manager

    from app import config

    monkeypatch.setenv("VMS_DETECTOR_MODEL", "yolox_tiny.onnx")
    monkeypatch.setattr(config, "DETECTOR_MODEL", "yolox_tiny.onnx")
    video = tmp_path / "cam.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=15", "-t", "60", "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "15", str(video)], check=True)
    # Capacidade fixa (5 imagens/s, 80% distribuído): o teste não depende da velocidade desta máquina
    monkeypatch.setattr(distribuidor, "_fonte_metricas", lambda: {"per_second": 5.0, "utilization": 1.0})
    monkeypatch.setattr(distribuidor, "_carga_max", lambda: 0.8)
    distribuidor.reiniciar_medicao()
    cids = []
    try:
        for nome, prio in (("Portaria", "alta"), ("Depósito", "baixa")):
            r = admin.post("/api/cameras", json={"name": nome, "main_url": str(video), "record": False})
            assert r.status_code == 200, r.text
            cid = r.json()["id"]
            cids.append(cid)
            # O vídeo de teste muda a cada quadro: toda análise roda o detector (sem economia por movimento)
            r = admin.put(f"/api/cameras/{cid}/analytics", json={"enabled": True, "fps": 6, "prioridade": prio})
            assert r.status_code == 200, r.text
        alta, baixa = cids
        assert _wait(lambda: distribuidor.cota(alta) is not None and distribuidor.cota(baixa) is not None, 60)
        _wait(lambda: False, 3)
        ca, cb = distribuidor.cota(alta), distribuidor.cota(baixa)
        assert ca + cb <= 4.1 and ca > cb, (ca, cb)
        # Economia por movimento ligada (padrão): a imagem continua conferida no ritmo pedido
        assert distribuidor.efetivo(alta) == 6 and distribuidor.efetivo(baixa) == 6
        st = admin.get("/api/system").json()
        assert st["ai"]["agenda"]["limitado"]
        cam = st["cameras"][str(alta)]
        assert cam["analytics_priority"] == "alta" and cam["analytics_quota"] == ca
        # O detector da câmera de prioridade baixa roda só na cota dela; as análises seguem mais rápidas
        w = manager.get(baixa)
        assert _wait(lambda: w.analytics.stats["frames"] >= 3, 60)
        _wait(lambda: False, 6)
        feitas, detector = w.analytics.rates()
        assert detector <= cb * 1.5 + 0.3, (detector, cb)
        assert feitas > detector, (feitas, detector)
        # Sem a economia por movimento, toda análise usa o detector: o ritmo das análises vira a cota
        assert admin.put("/api/ai/settings", json={"motion_saver": False}).status_code == 200
        assert _wait(lambda: distribuidor.efetivo(baixa) is not None and distribuidor.efetivo(baixa) < 2, 15)
    finally:
        from test_ao_vivo_direto import _forget_camera

        for cid in cids:
            _forget_camera(admin, cid)
        distribuidor.reiniciar_medicao()
        admin.put("/api/ai/settings", json={"motion_saver": True})
    assert _wait(lambda: all(distribuidor.efetivo(c) is None for c in cids), 15)


def test_no_limite_sem_fila_sonda_capacidade_maior():
    """Placa de vídeo com lotes pequenos rende menos: sem fila, a estimativa sobe aos poucos."""
    from app.ai import agenda

    d, estado = _novo(capacidade=10.0, carga=0.8)
    for c in range(4):
        d.informar(c, 5)
    d._recalcular(time.monotonic())
    assert d.status()["limitado"]
    estado["m"] = {"per_second": 8.0, "utilization": 0.8, "wait_ms": 5.0, "avg_ms": 40.0}
    d._recalcular(time.monotonic())
    assert d.status()["capacidade"] == pytest.approx(10.0 * (1 + agenda.SONDAGEM), abs=0.05)
    # Com fila (espera maior que o lote), não sonda
    estado["m"] = {"per_second": 8.0, "utilization": 0.8, "wait_ms": 200.0, "avg_ms": 40.0}
    antes = d._cap_viva
    d._recalcular(time.monotonic())
    assert d._cap_viva <= antes


def test_com_economia_divide_o_detector_e_nao_as_analises():
    d, _ = _novo(capacidade=10.0, carga=0.8)   # 8 imagens/s de detector
    for c in range(4):
        d.informar(c, 5, razao=1.0, economia=True)
    d._recalcular(time.monotonic())
    assert [d.efetivo(c) for c in range(4)] == [5] * 4    # análises (conferir movimento) no ritmo pedido
    assert [d.cota(c) for c in range(4)] == [2.0] * 4     # detector dividido
    st = d.status()["cameras"]["0"]
    assert st["detector_pedido"] == 5 and st["detector_cota"] == 2.0 and st["limitada"]
    # Com folga não há cota
    d2, _ = _novo(capacidade=100.0)
    d2.informar(1, 5, economia=True)
    assert d2.cota(1) is None


def test_balde_de_fichas():
    from app.ai.agenda import Cota

    c = Cota()
    assert all(c.pegar() for _ in range(5))   # sem limite
    c.definir(2.0)
    c.fichas, c.t = 2.0, time.monotonic()
    assert c.pegar() and c.pegar() and not c.pegar()   # rajada de até 1 s (2 fichas)
    c.t -= 0.5                                         # meio segundo depois: mais uma ficha
    assert c.pegar() and not c.pegar()


def test_analise_sem_ficha_reaproveita_o_resultado(monkeypatch):
    """Sem ficha, a análise não chama o detector e conta como "queria detectar" (entra na demanda)."""
    import numpy as np

    from app import analytics, desempenho
    from app.ai.agenda import Cota

    chamadas = []

    class FakeDet:
        def detect(self, frame, conf, labels):
            chamadas.append(1)
            return []

    monkeypatch.setattr(analytics.AIService, "detector", classmethod(lambda cls: FakeDet()))
    monkeypatch.setattr(desempenho, "motion_saver", lambda: True)
    # Câmera fictícia: não registra atividade nem estatísticas (não interfere nos testes do painel)
    monkeypatch.setattr(analytics.atividade, "observe", lambda *a, **k: None)
    monkeypatch.setattr(analytics.stats, "observe", lambda *a, **k: None)
    a = analytics.CameraAnalytics(999001, "teste", {"enabled": True})
    monkeypatch.setattr(a, "_licensed", lambda: {"LPR": False, "FACE": False, "FLOW": False})
    cota = Cota()
    cota.definir(0.001)
    cota.fichas = 0.0   # sem ficha; a primeira análise roda mesmo assim (ainda não há resultado para reaproveitar)
    rng = np.random.default_rng(3)
    for _ in range(4):   # imagem diferente a cada análise: todas querem o detector
        a.process(rng.integers(0, 255, (180, 320, 3), dtype=np.uint8), cota)
    assert len(chamadas) == 1          # só a primeira análise
    feitas, det = a.rates()
    assert a.need_ratio() == 1.0 and det < feitas


def test_aquecimento_e_carga_baixa_no_limite():
    """Primeiras execuções (lentas) não contam; limitado com pouco uso, a estimativa continua se corrigindo."""
    from app.ai import agenda

    d, estado = _novo(capacidade=0.0)
    d.aquecimento = 15.0
    estado["m"] = {"per_second": 0.6, "utilization": 1.0}   # aquecendo: 1,6 s por imagem
    for c in range(1):
        assert d.informar(c, 2) == 2
    assert d.status()["capacidade"] == 0.0 and not d.status()["limitado"]
    d._ativo_desde -= 16                                     # passou o aquecimento
    estado["m"] = {"per_second": 0.5, "utilization": 0.05}  # 10 imagens/s de verdade, com pouca carga
    d._recalcular(time.monotonic())
    assert d.status()["capacidade"] == 10.0 and not d.status()["limitado"]
    estado["m"] = {"per_second": 0.0, "utilization": 0.0}   # IA reiniciou: aquece de novo
    d._recalcular(time.monotonic())
    assert d._ativo_desde is None
    d.reiniciar_medicao()
    assert d._cap_viva == 0.0
