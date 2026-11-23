"""Criação de sessões ONNX Runtime, usando placa de vídeo automaticamente quando houver."""
from __future__ import annotations

import logging
import os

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


def providers() -> list[str]:
    available = set(ort.get_available_providers())
    return [p for p in _PREFERRED if p in available]


def session(model_file: str) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    # Deixa metade do processador livre para o vídeo e para o Windows
    opts.intra_op_num_threads = config.AI_THREADS or max(1, (os.cpu_count() or 2) // 2)
    opts.inter_op_num_threads = 1
    provs = providers()
    if "DmlExecutionProvider" in provs:
        # Exigências do DirectML
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    path = str(config.MODELS_DIR / model_file)
    try:
        return ort.InferenceSession(path, sess_options=opts, providers=provs)
    except Exception:
        log.exception("falha ao usar %s em %s; usando o processador", provs[0], model_file)
        return ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
