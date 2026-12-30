"""Criação de sessões ONNX Runtime e divisão do trabalho entre processador e placas de vídeo."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
import onnxruntime as ort

from .. import config

log = logging.getLogger("vms.ai")

_PREFERRED = [
    "TensorrtExecutionProvider",
    "CUDAExecutionProvider",
    "DmlExecutionProvider",       # Windows (DirectML: placas NVIDIA, AMD e Intel)
    "OpenVINOExecutionProvider",  # Intel
    "CoreMLExecutionProvider",    # Mac
    "CPUExecutionProvider",
]
# Aceleradores que aceitam escolher a placa (várias placas de vídeo no mesmo servidor)
_DEVICE_ID = {"TensorrtExecutionProvider", "CUDAExecutionProvider", "DmlExecutionProvider"}
# Processo de IA de uma placa só (um processo por placa, app/ai/processo.py): sessões sem placa escolhida usam esta
_PINNED = os.environ.get("VMS_IA_PLACA", "")
PINNED_DEVICE = int(_PINNED) if _PINNED.isdigit() else None


def default_device(provider: str) -> int:
    """Placa usada quando ninguém escolheu. No DirectML (Windows), a de mais memória de vídeo na ordem do próprio
    DirectML: com vídeo integrado + placa dedicada (de qualquer fabricante), a posição 0 pode ser o integrado."""
    if provider == "DmlExecutionProvider":
        from .. import dxgi

        best = dxgi.preferred()
        if best is not None:
            return best
    return 0


def providers() -> list[str]:
    from .. import dxgi

    available = set(ort.get_available_providers())
    if not dxgi.directml_disponivel():
        available.discard("DmlExecutionProvider")
    return [p for p in _PREFERRED if p in available]


def accelerated() -> bool:
    return providers()[0] != "CPUExecutionProvider"


@dataclass
class Plan:
    """Como a IA usa o computador: quantas sessões, em quais placas, tamanho do lote."""

    accelerator: str
    devices: list[int] = field(default_factory=list)  # placas de vídeo usadas (vazio = processador)
    workers: int = 1        # sessões do detector rodando em paralelo
    threads: int = 1        # núcleos por sessão (no processador)
    max_batch: int = 1      # imagens por chamada
    plate_workers: int = 1  # leitores de placas em paralelo
    face_workers: int = 1


def plan() -> Plan:
    provs = providers()
    cpu = os.cpu_count() or 2
    # Deixa metade do processador livre para o vídeo e para o Windows
    ai_threads = config.AI_THREADS or max(1, cpu // 2)
    if provs[0] != "CPUExecutionProvider":
        from .. import desempenho

        # Placas: as do arquivo de configuração (VMS_AI_GPUS), senão as escolhidas no Desempenho da IA
        devices = config.AI_GPUS or desempenho.gpus() or [default_device(provs[0])]
        if provs[0] not in _DEVICE_ID:
            devices = [0]
        # Duas sessões por placa (padrão): enquanto uma roda na placa, a outra prepara o próximo lote
        workers = config.AI_WORKERS or desempenho.sessoes_por_placa() * len(devices)
        return Plan(provs[0], devices, workers, threads=2, max_batch=config.AI_BATCH or 8,
                    plate_workers=config.LPR_WORKERS or 2 * len(devices),
                    face_workers=len(devices) + 1)
    # Só processador: várias sessões pequenas rendem mais que uma sessão grande (medido: +20% a +90%)
    workers = config.AI_WORKERS or max(1, ai_threads // 2)
    threads = max(1, ai_threads // workers)
    return Plan("CPUExecutionProvider", [], workers, threads, max_batch=config.AI_BATCH or 4,
                plate_workers=config.LPR_WORKERS or max(1, min(4, cpu // 8)),
                face_workers=max(1, min(2, workers)))


def session_providers(device: int | None = None, cpu_only: bool = False) -> list:
    provs = ["CPUExecutionProvider"] if cpu_only else providers()
    if device is None:
        device = PINNED_DEVICE
    if device is None or provs[0] not in _DEVICE_ID:
        return provs
    return [(provs[0], {"device_id": str(device)})] + provs[1:]


def session(model_file: str, device: int | None = None, threads: int | None = None,
            cpu_only: bool = False) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.intra_op_num_threads = threads or config.AI_THREADS or max(1, (os.cpu_count() or 2) // 2)
    opts.inter_op_num_threads = 1
    provs = session_providers(device, cpu_only)
    names = [p[0] if isinstance(p, tuple) else p for p in provs]
    if "DmlExecutionProvider" in names:
        # Exigências do DirectML
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    elif names[0] == "CPUExecutionProvider":
        # No processador, o "padrão de memória" guarda um plano de memória para cada tamanho de lote já visto e
        # a memória da sessão sobe até o maior lote (yolox_s em lote de 4: 547 MB por sessão). Sem ele, 356 MB
        # e a mesma velocidade (medido: 103-110 ms por imagem contra 112-121 ms com o padrão).
        opts.enable_mem_pattern = False
    path = str(model_path(model_file))
    try:
        return ort.InferenceSession(path, sess_options=opts, providers=provs)
    except Exception:
        log.exception("falha ao usar %s em %s; usando o processador", names[0], model_file)
        opts.enable_mem_pattern = False  # como nas sessões do processador (acima)
        return ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])


def model_path(model_file: str):
    return config.MODELS_DIR / model_file


def batch_variant(model_file: str) -> str | None:
    """Versão do modelo que aceita lote (gerada por scripts/modelo_em_lote.py), se existir."""
    if model_file.endswith("_lote.onnx"):
        return model_file
    name = model_file[:-5] + "_lote.onnx" if model_file.endswith(".onnx") else ""
    return name if name and model_path(name).exists() else None
