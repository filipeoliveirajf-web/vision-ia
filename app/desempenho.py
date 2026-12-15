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
    # Parte da capacidade medida da IA que o distribuidor reparte entre as câmeras (app/ai/agenda.py), em %.
    # O resto fica de folga: a fila do detector continua curta e as análises saem sem atraso.
    "carga_max": 85,
    # Placas de vídeo usadas pela IA (índices; vazio = automático: a primeira placa) e sessões por placa
    "gpus": [],
    "sessoes_por_placa": 2,
}
# Opções que mudam como as sessões do detector são criadas (trocar recria o detector)
_PLANO = ("gpus", "sessoes_por_placa")
_revisao = 0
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
            _cache = _validar(out)
        return dict(_cache)


def _validar(d: dict) -> dict:
    try:
        d["carga_max"] = int(min(95, max(50, int(d["carga_max"]))))
    except (TypeError, ValueError):
        d["carga_max"] = DEFAULTS["carga_max"]
    try:
        d["sessoes_por_placa"] = int(min(4, max(1, int(d["sessoes_por_placa"]))))
    except (TypeError, ValueError):
        d["sessoes_por_placa"] = DEFAULTS["sessoes_por_placa"]
    try:
        d["gpus"] = sorted({int(g) for g in (d.get("gpus") or []) if 0 <= int(g) < 16})
    except (TypeError, ValueError):
        d["gpus"] = []
    return d


def update(**changes) -> dict:
    global _cache, _revisao
    cur = get()
    old = {k: cur[k] for k in _PLANO}
    for k, v in changes.items():
        if k in DEFAULTS and v is not None:
            cur[k] = v
    cur = _validar(cur)
    if any(cur[k] != old[k] for k in _PLANO):
        _revisao += 1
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


def revisao() -> int:
    """Muda quando as placas ou as sessões por placa mudam (o detector é recriado)."""
    return _revisao


def carga_max() -> float:
    return get()["carga_max"] / 100.0


def gpus() -> list[int]:
    return list(get()["gpus"])


def sessoes_por_placa() -> int:
    return int(get()["sessoes_por_placa"])
