"""Hardware Manager do Vision Face: detecta placas NVIDIA e Intel, confere drivers e runtimes e escolhe
o backend de inferência.

Backends (adaptadores independentes, mesmo contrato: criam uma sessão ONNX Runtime para um modelo):
- nvidia: TensorRT → CUDA (onnxruntime-gpu) ou DirectML numa placa NVIDIA (Windows);
- intel:  OpenVINO (onnxruntime-openvino; CPU, GPU integrada, Arc, NPU) ou DirectML numa placa Intel;
- cpu:    processador.
DeepStream não é usado: ele não roda no Windows (servidor padrão do Vision IA) nem em placas Intel.
A decodificação acelerada (NVDEC/QSV) é a do FFmpeg, validada por app/hardware.py antes de ser ligada.

Contrato: `choose(settings)` devolve um Choice(backend, provider, devices, fallback_used, motivo).
`providers_for(choice, device)` devolve a lista de provedores para criar a sessão.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
import onnxruntime as ort

from .. import hardware as core_hw

log = logging.getLogger("vms.face")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NVIDIA_EPS = ["TensorrtExecutionProvider", "CUDAExecutionProvider"]
INTEL_EPS = ["OpenVINOExecutionProvider"]
DML = "DmlExecutionProvider"


class BackendUnavailable(Exception):
    pass


@dataclass
class Choice:
    backend: str                    # nvidia | intel | cpu
    provider: str                   # provedor ONNX Runtime principal
    devices: list = field(default_factory=list)   # índices de placa (vazio = processador)
    requested: str = "auto"
    fallback_used: bool = False
    reason: str = ""
    provider_options: dict = field(default_factory=dict)


# ------------------------------------------------------------------ inventário
_inv_lock = threading.Lock()
_inv: dict | None = None
_inv_t = 0.0


def available_providers() -> list[str]:
    from .. import dxgi

    return [p for p in ort.get_available_providers() if p != DML or dxgi.directml_disponivel()]


def _openvino_devices() -> list[str]:
    try:
        import openvino as ov  # type: ignore

        return list(ov.Core().available_devices)
    except Exception:  # noqa: BLE001 - pacote ausente
        return []


def inventory(force: bool = False) -> dict:
    """Placas, drivers e runtimes (cache de 5 minutos: consultar o Windows é lento)."""
    global _inv, _inv_t
    with _inv_lock:
        if _inv is not None and not force and time.time() - _inv_t < 300:
            return _inv
        gpus = core_hw.gpus()
        provs = available_providers()
        _inv = {
            "gpus": gpus,
            "nvidia": [g for g in gpus if g["vendor"] == "nvidia"],
            "intel": [g for g in gpus if g["vendor"] == "intel"],
            "amd": [g for g in gpus if g["vendor"] == "amd"],
            "providers": provs,
            "onnxruntime": ort.__version__,
            "openvino_devices": _openvino_devices() if "OpenVINOExecutionProvider" in provs else [],
            "nvidia_smi": bool(shutil.which("nvidia-smi")),
            "cpu": core_hw._cpu_name(),
            "cpu_count": os.cpu_count() or 1,
            "decode_accel": _decode_accel(),
        }
        _inv_t = time.time()
        return _inv


def _decode_accel() -> str:
    try:
        return core_hw.hwaccel() or "processador"
    except Exception:  # noqa: BLE001
        return "processador"


def backends() -> dict:
    """Disponibilidade de cada backend, com o motivo quando não está disponível."""
    inv = inventory()
    provs = set(inv["providers"])
    nv_eps = [p for p in NVIDIA_EPS if p in provs]
    in_eps = [p for p in INTEL_EPS if p in provs]
    out = {}
    if inv["nvidia"] and (nv_eps or DML in provs):
        out["nvidia"] = {"ok": True, "provider": nv_eps[0] if nv_eps else DML,
                         "detail": ", ".join(g["name"] for g in inv["nvidia"])}
    else:
        why = "nenhuma placa NVIDIA encontrada" if not inv["nvidia"] else \
            "placa encontrada, mas falta o runtime (onnxruntime-gpu com CUDA/TensorRT, ou DirectML no Windows)"
        out["nvidia"] = {"ok": False, "provider": None, "detail": why}
    intel_dev = inv["intel"] or [d for d in inv["openvino_devices"] if d.startswith(("GPU", "NPU"))]
    if in_eps or (inv["intel"] and DML in provs):
        out["intel"] = {"ok": True, "provider": in_eps[0] if in_eps else DML,
                        "detail": ", ".join(g["name"] for g in inv["intel"]) or ", ".join(inv["openvino_devices"])}
    else:
        why = "nenhum dispositivo Intel compatível" if not intel_dev else \
            "dispositivo encontrado, mas falta o runtime (onnxruntime-openvino, ou DirectML no Windows)"
        out["intel"] = {"ok": False, "provider": None, "detail": why}
    # AMD (Radeon): pelo DirectML no Windows; a placa aparece no Windows ou na lista do DirectML
    amd = inv.get("amd") or [g for g in inv["gpus"] if g["vendor"] == "amd"]
    if not amd and DML in provs:
        from .. import dxgi

        amd = [a for a in dxgi.adapters() if a["vendor"] == "amd"]
    if amd and DML in provs:
        out["amd"] = {"ok": True, "provider": DML, "detail": ", ".join(g["name"] for g in amd)}
    else:
        why = "nenhuma placa AMD encontrada" if not amd else "placa encontrada, mas falta o DirectML (Windows)"
        out["amd"] = {"ok": False, "provider": None, "detail": why}
    out["cpu"] = {"ok": True, "provider": "CPUExecutionProvider", "detail": inv["cpu"]}
    return out


def _dml_index(vendor: str) -> int:
    """Número da placa do fabricante para o DirectML: a ordem do próprio DirectML (DXGI) e, se ela não puder
    ser lida, a posição na lista do Windows."""
    from .. import dxgi

    idx = dxgi.index_of(vendor)
    if idx is not None:
        return idx
    for i, g in enumerate(inventory()["gpus"]):
        if g["vendor"] == vendor:
            return i
    return 0


def choose(settings: dict, failed: set | None = None) -> Choice:
    """Escolhe o backend conforme a configuração. Sem fallback permitido, levanta BackendUnavailable."""
    failed = failed or set()
    req = settings.get("backend", "auto")
    av = backends()
    order = ["nvidia", "amd", "intel", "cpu"] if req == "auto" else [req]
    for b in order:
        if b in failed or not av[b]["ok"]:
            continue
        return _make(b, av[b]["provider"], settings, req, fallback=False, reason="")
    tried = ", ".join(f"{b}: {av[b]['detail'] if b not in failed else 'falhou nesta execução'}" for b in order)
    if req != "cpu" and settings.get("cpu_fallback", True) and "cpu" not in failed:
        return _make("cpu", "CPUExecutionProvider", settings, req, fallback=True,
                     reason=f"backend {req} indisponível ({tried}); usando o processador")
    raise BackendUnavailable(f"Backend {req} indisponível ({tried}) e o uso do processador está desligado")


def _make(backend: str, provider: str, settings: dict, req: str, fallback: bool, reason: str) -> Choice:
    devices: list = []
    opts: dict = {}
    if backend == "nvidia":
        n = len(inventory()["nvidia"]) or 1
        devices = settings.get("gpu_devices") or list(range(n))
        if provider == DML:
            devices = [_dml_index("nvidia")]
    elif backend == "amd":
        devices = [_dml_index("amd")]
    elif backend == "intel":
        if provider == DML:
            devices = [_dml_index("intel")]
        else:
            ovd = inventory()["openvino_devices"]
            dev = "GPU" if any(d.startswith("GPU") for d in ovd) else "CPU"
            opts = {"device_type": dev}
            devices = [0]
    return Choice(backend, provider, devices, req, fallback, reason, opts)


def providers_for(choice: Choice, device: int | None) -> list:
    if choice.backend == "cpu":
        return ["CPUExecutionProvider"]
    p = choice.provider
    if p in ("TensorrtExecutionProvider", "CUDAExecutionProvider", DML):
        main = (p, {"device_id": str(device or 0)})
    elif p == "OpenVINOExecutionProvider":
        main = (p, dict(choice.provider_options))
    else:
        main = p
    rest = []
    if p == "TensorrtExecutionProvider" and "CUDAExecutionProvider" in available_providers():
        rest.append(("CUDAExecutionProvider", {"device_id": str(device or 0)}))
    return [main, *rest]  # sem CPU aqui: a falha da placa precisa aparecer (o fallback é decisão do Manager)


# ------------------------------------------------------------------ medições
_gpu_lock = threading.Lock()
_gpu_cache: tuple[float, list] = (0.0, [])


def gpu_usage() -> list[dict]:
    """Uso, memória e temperatura das placas NVIDIA (nvidia-smi; cache de 5 s)."""
    global _gpu_cache
    with _gpu_lock:
        if time.time() - _gpu_cache[0] < 5:
            return _gpu_cache[1]
        out: list[dict] = []
        exe = shutil.which("nvidia-smi")
        if exe:
            try:
                r = subprocess.run([exe, "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
                                         "temperature.gpu,driver_version", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW)
                for line in r.stdout.strip().splitlines() if r.returncode == 0 else []:
                    p = [x.strip() for x in line.split(",")]
                    if len(p) >= 7:
                        num = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None  # noqa: E731
                        out.append({"index": int(p[0]), "name": p[1], "util": num(p[2]), "mem_used_mb": num(p[3]),
                                    "mem_total_mb": num(p[4]), "temp_c": num(p[5]), "driver": p[6]})
            except (OSError, subprocess.TimeoutExpired):
                pass
        _gpu_cache = (time.time(), out)
        return out


def diagnose() -> dict:
    """Tela de diagnóstico: dispositivos, drivers, runtimes e disponibilidade de cada backend."""
    inv = inventory(force=True)
    import psutil

    vm = psutil.virtual_memory()
    return {**inv, "backends": backends(), "gpu_usage": gpu_usage(),
            "ram_total_mb": round(vm.total / 1048576), "ram_free_mb": round(vm.available / 1048576),
            "deepstream": {"ok": False, "detail": "Não usado: o DeepStream não roda no Windows nem em placas Intel. "
                                                  "Em NVIDIA o Vision Face usa TensorRT/CUDA pelo ONNX Runtime."}}
