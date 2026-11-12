"""Criação de sessões ONNX Runtime, usando GPU automaticamente quando houver."""
from __future__ import annotations

import onnxruntime as ort

from .. import config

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
    if config.AI_THREADS:
        opts.intra_op_num_threads = config.AI_THREADS
    path = config.MODELS_DIR / model_file
    return ort.InferenceSession(str(path), sess_options=opts, providers=providers())
