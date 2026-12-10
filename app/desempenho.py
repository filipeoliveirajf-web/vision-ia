"""Opções de desempenho da IA escolhidas na interface (guardadas em DATA_DIR/desempenho.json)."""
from __future__ import annotations

import json
import os
import threading

from . import config

FILE = config.DATA_DIR / "desempenho.json"

# Modelo de detecção de pessoas e veículos
MODELS = {
    "preciso": "yolox_s.onnx",   # mais preciso (padrão)
    "rapido": "yolox_tiny.onnx",  # 3 a 4 vezes mais leve: mais câmeras por servidor, alcance um pouco menor
}
DEFAULTS = {
    "model": "preciso",
    # Só roda a IA quando algo muda na imagem (e confere a cada poucos segundos mesmo parada)
    "motion_saver": True,
    # Política de captura: fotos por minuto, por câmera e origem (0 = sem limite). Eventos de prioridade alta têm 3x.
    "capture_per_min": 6,
}
_lock = threading.Lock()
_cache: dict | None = None


def get() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            try:
                data = json.loads(FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            out = {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}
            if out["model"] not in MODELS:
                out["model"] = DEFAULTS["model"]
            _cache = out
        return dict(_cache)


def update(**changes) -> dict:
    global _cache
    cur = get()
    for k, v in changes.items():
        if k in DEFAULTS and v is not None:
            cur[k] = v
    with _lock:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(FILE)
        _cache = dict(cur)
    return cur


def detector_model() -> str:
    # Variável de ambiente explícita tem prioridade (instalações antigas e testes)
    if os.environ.get("VMS_DETECTOR_MODEL"):
        return config.DETECTOR_MODEL
    return MODELS[get()["model"]]


def motion_saver() -> bool:
    return bool(get()["motion_saver"])
