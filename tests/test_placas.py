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
                 "vram_mb": 6144, "software": False}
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
