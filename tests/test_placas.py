"""Placas de vídeo de qualquer fabricante: numeração do DirectML (DXGI), escolha padrão e reconhecimento facial."""
import os

# Servidor com vídeo integrado Intel (posição 0 no DirectML), uma Radeon e o adaptador de software do Windows
ADAPTADORES = [
    {"index": 0, "name": "Intel(R) UHD Graphics 770", "vendor": "intel", "vendor_id": "8086", "vram_mb": 128,
     "software": False},
    {"index": 1, "name": "AMD Radeon RX 7600", "vendor": "amd", "vendor_id": "1002", "vram_mb": 8176,
     "software": False},
    {"index": 2, "name": "Microsoft Basic Render Driver", "vendor": "microsoft", "vendor_id": "1414", "vram_mb": 0,
     "software": True},
]


def _sem_software():
    return [a for a in ADAPTADORES if not a["software"]]


def test_dxgi_fora_do_windows_devolve_lista_vazia():
    from app import dxgi

    if os.name != "nt":
        assert dxgi.adapters() == [] and dxgi.preferred() is None and dxgi.index_of("nvidia") is None


def test_dxgi_descricao_fabricante_e_preferida():
    from app import dxgi

    d = dxgi.describe(3, "NVIDIA GeForce GTX 1660", 0x10DE, 0x2184, 6 * 1024 ** 3, 0)
    assert d == {"index": 3, "name": "NVIDIA GeForce GTX 1660", "vendor": "nvidia", "vendor_id": "10DE",
                 "vram_mb": 6144, "software": False, "luid": "luid_0x00000000_0x00000000"}
    assert dxgi.describe(0, "Arc A380", 0x8086, 0x56A5, 0, 0)["vendor"] == "intel"
    assert dxgi.describe(0, "Basic Render", 0x1414, 0x8C, 0, 2)["software"]
    # a placa com mais memória, e não a posição 0 (vídeo integrado)
    assert dxgi.preferred(ADAPTADORES) == 1
    assert dxgi.index_of("amd", ADAPTADORES) == 1 and dxgi.index_of("intel", ADAPTADORES) == 0
    assert dxgi.index_of("nvidia", ADAPTADORES) is None
    assert dxgi.index_of("microsoft", ADAPTADORES) is None  # software não conta


def test_plano_directml_sem_escolha_usa_a_placa_dedicada(monkeypatch):
    from app import config, desempenho, dxgi
    from app.ai import runtime

    monkeypatch.setattr(runtime, "providers", lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])
    monkeypatch.setattr(config, "AI_GPUS", [])
    monkeypatch.setattr(desempenho, "gpus", lambda: [])
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: _sem_software())
    assert runtime.plan().devices == [1]
    # escolha salva continua valendo
    monkeypatch.setattr(desempenho, "gpus", lambda: [0])
    assert runtime.plan().devices == [0]
    # sem a lista do DirectML: comportamento anterior (posição 0)
    monkeypatch.setattr(desempenho, "gpus", lambda: [])
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: [])
    assert runtime.plan().devices == [0]
    # CUDA não usa a ordem do DirectML
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: _sem_software())
    monkeypatch.setattr(runtime, "providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    assert runtime.plan().devices == [0]


def test_cuda_numera_como_o_nvidia_smi():
    from app import config  # noqa: F401 - define a variável ao carregar

    assert os.environ.get("CUDA_DEVICE_ORDER") == "PCI_BUS_ID"


def test_tela_lista_placas_de_qualquer_fabricante(admin, monkeypatch):
    from app import dxgi, main
    from app.ai.runtime import Plan
    from app.face import hardware

    monkeypatch.setattr(main, "ai_plan", lambda: Plan("DmlExecutionProvider", [1], 2))
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: _sem_software())
    monkeypatch.setattr(hardware, "gpu_usage", lambda: [])
    s = admin.get("/api/ai/settings").json()
    assert s["accelerator"] == "DmlExecutionProvider" and s["devices_in_use"] == [1]
    assert [(g["index"], g["vendor"], g["mem_total_mb"]) for g in s["available_gpus"]] == [(0, "intel", 128),
                                                                                         (1, "amd", 8176)]
    # escolher a Radeon pelo número do DirectML é aceito; o adaptador de software (2) não
    from app import desempenho

    try:
        assert admin.put("/api/ai/settings", json={"gpus": [2]}).status_code == 400
        assert admin.put("/api/ai/settings", json={"gpus": [1]}).status_code == 200
        assert desempenho.gpus() == [1]
    finally:
        desempenho.update(gpus=[])


def _inv(monkeypatch, gpus, providers):
    from app.face import hardware

    inv = {"gpus": gpus, "nvidia": [g for g in gpus if g["vendor"] == "nvidia"],
           "intel": [g for g in gpus if g["vendor"] == "intel"], "amd": [g for g in gpus if g["vendor"] == "amd"],
           "providers": list(providers), "onnxruntime": "x", "openvino_devices": [], "nvidia_smi": False,
           "cpu": "CPU de teste", "cpu_count": 8, "decode_accel": "processador"}
    monkeypatch.setattr(hardware, "inventory", lambda force=False: inv)
    monkeypatch.setattr(hardware, "available_providers", lambda: list(providers))
    return hardware


def test_reconhecimento_facial_em_placa_amd(monkeypatch):
    from app import dxgi

    # O Windows lista a Radeon antes do vídeo integrado, mas o DirectML numera o integrado primeiro
    hw = _inv(monkeypatch, [{"name": "AMD Radeon RX 7600", "vendor": "amd", "vram_mb": 8176, "driver": ""},
                            {"name": "Intel(R) UHD Graphics 770", "vendor": "intel", "vram_mb": 128, "driver": ""}],
              ["DmlExecutionProvider", "CPUExecutionProvider"])
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: _sem_software())
    av = hw.backends()
    assert av["amd"]["ok"] and av["amd"]["provider"] == "DmlExecutionProvider"
    c = hw.choose({"backend": "auto", "cpu_fallback": True})
    assert c.backend == "amd" and c.devices == [1]
    assert hw.providers_for(c, c.devices[0])[0] == ("DmlExecutionProvider", {"device_id": "1"})
    # se a AMD falhar, vai para o vídeo integrado Intel (posição 0 no DirectML)
    c = hw.choose({"backend": "auto"}, failed={"amd"})
    assert c.backend == "intel" and c.devices == [0]
    # escolha manual
    assert hw.choose({"backend": "amd"}).backend == "amd"


def test_amd_sem_directml_cai_para_cpu(monkeypatch):
    hw = _inv(monkeypatch, [{"name": "AMD Radeon RX 7600", "vendor": "amd", "vram_mb": 8176, "driver": ""}],
              ["CPUExecutionProvider"])
    av = hw.backends()
    assert not av["amd"]["ok"] and "DirectML" in av["amd"]["detail"]
    c = hw.choose({"backend": "amd", "cpu_fallback": True})
    assert c.backend == "cpu" and c.fallback_used


def test_ajustes_aceitam_amd():
    import pytest

    from app.face import ajustes

    assert ajustes.validate({"backend": "amd"})["backend"] == "amd"
    with pytest.raises(ValueError):
        ajustes.validate({"backend": "radeon"})


# ------------------------------------------------------------------ uso em tempo real (contadores do Windows)
LUID_AMD = "luid_0x00000000_0x0000d1b5"
LUID_INTEL = "luid_0x00000000_0x0000c6a5"
CONTADORES_MOTOR = {
    # dois processos no motor 3D da Radeon somam; o motor de vídeo fica mais livre: vale o mais ocupado
    f"pid_100_{LUID_AMD.upper().replace('LUID_0X', 'luid_0x')}_phys_0_eng_0_engtype_3D": 30.0,
    f"pid_200_{LUID_AMD}_phys_0_eng_0_engtype_3D": 25.5,
    f"pid_200_{LUID_AMD}_phys_0_eng_3_engtype_VideoDecode": 40.0,
    f"pid_300_{LUID_INTEL}_phys_0_eng_0_engtype_3D": 2.0,
    "instancia_sem_luid": 99.0,
}
MEM_DEDICADA = {f"{LUID_AMD}_phys_0": 2048 * 1048576.0, f"{LUID_INTEL}_phys_0": 64 * 1048576.0}
MEM_COMPARTILHADA = {f"{LUID_INTEL}_phys_0": 512 * 1048576.0}


def test_contadores_do_windows_por_placa():
    from app import dxgi

    u = dxgi.aggregate(CONTADORES_MOTOR, MEM_DEDICADA, MEM_COMPARTILHADA)
    assert u[LUID_AMD] == {"util": 55.5, "mem_used_mb": 2048.0, "shared_used_mb": None}
    assert u[LUID_INTEL] == {"util": 2.0, "mem_used_mb": 64.0, "shared_used_mb": 512.0}
    # soma de processos nunca passa de 100%
    assert dxgi.aggregate({f"pid_1_{LUID_AMD}_phys_0_eng_0_engtype_3D": 80.0,
                           f"pid_2_{LUID_AMD}_phys_0_eng_0_engtype_3D": 70.0}, {}, {})[LUID_AMD]["util"] == 100.0
    assert dxgi.luid_key(0, 0xD1B5) == LUID_AMD and dxgi.luid_key(-1, 1) == "luid_0xffffffff_0x00000001"
    assert dxgi.describe(1, "Radeon", 0x1002, 1, 0, 0, (0, 0xD1B5))["luid"] == LUID_AMD


def _com_luid():
    luids = {0: LUID_INTEL, 1: LUID_AMD}
    return [{**a, "luid": luids.get(a["index"], "luid_0x00000000_0x00000001")} for a in _sem_software()]


def _fake_windows(monkeypatch):
    from app import dxgi

    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: _com_luid())
    monkeypatch.setattr(dxgi, "usage", lambda: dxgi.aggregate(CONTADORES_MOTOR, MEM_DEDICADA, MEM_COMPARTILHADA))
    return dxgi


def test_uso_de_placas_amd_e_intel_no_painel(monkeypatch):
    from app import saude

    _fake_windows(monkeypatch)
    monkeypatch.setattr(saude, "_WINDOWS", True)
    monkeypatch.setattr(saude, "_smi_gpus", lambda: [])
    g = saude._gpus()
    # a placa dedicada primeiro (o painel mostra a primeira em destaque)
    assert [(x["vendor"], x["util"], x["vram_used_mb"], x["vram_total_mb"]) for x in g] == [
        ("amd", 55.5, 2048.0, 8176), ("intel", 2.0, 64.0, 128)]
    assert g[0]["temp"] is None


def test_temperatura_nvidia_vem_do_nvidia_smi(monkeypatch):
    from app import dxgi, saude

    nv = [{"index": 0, "name": "NVIDIA GeForce GTX 1660", "vendor": "nvidia", "vendor_id": "10DE", "vram_mb": 6144,
           "software": False, "luid": LUID_AMD}]
    monkeypatch.setattr(dxgi, "adapters", lambda include_software=False: nv)
    monkeypatch.setattr(dxgi, "usage", lambda: {})
    monkeypatch.setattr(saude, "_WINDOWS", True)
    monkeypatch.setattr(saude, "_smi_gpus", lambda: [{"name": "NVIDIA GeForce GTX 1660", "util": 12.0,
                                                      "vram_used_mb": 900.0, "vram_total_mb": 6144.0, "temp": 61.0}])
    assert saude._gpus() == [{"name": "NVIDIA GeForce GTX 1660", "vendor": "nvidia", "util": 12.0,
                              "vram_used_mb": 900.0, "vram_total_mb": 6144, "temp": 61.0}]


def test_tela_da_ia_mostra_uso_de_qualquer_placa(admin, monkeypatch):
    from app import main
    from app.ai.runtime import Plan
    from app.face import hardware

    _fake_windows(monkeypatch)
    monkeypatch.setattr(main, "ai_plan", lambda: Plan("DmlExecutionProvider", [1], 2))
    monkeypatch.setattr(hardware, "gpu_usage", lambda: [])
    g = {x["index"]: x for x in admin.get("/api/ai/settings").json()["available_gpus"]}
    assert (g[1]["util"], g[1]["mem_used_mb"]) == (55.5, 2048.0) and (g[0]["util"], g[0]["mem_used_mb"]) == (2.0, 64.0)


def test_medicao_de_capacidade_usa_o_numero_do_directml(monkeypatch):
    from app.ai import capacidade, runtime

    _fake_windows(monkeypatch)
    monkeypatch.setattr(runtime, "providers", lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])
    assert capacidade._vram() == {0: 64.0, 1: 2048.0}
