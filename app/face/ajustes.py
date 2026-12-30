"""Configurações do Vision Face (servidor): backend, modelos, limiares, qualidade, filas e retenção.

Ficam na tabela settings (chave face_settings). Configurações por câmera ficam no JSON de analíticos
da câmera (analytics.face): enabled, fps, modo, limiar, tamanho mínimo do rosto, coleções e alerta de
desconhecido.
"""
from __future__ import annotations

import copy
import json
import threading
import time

from .. import db
from . import modelos

KEY = "face_settings"

DEFAULTS: dict = {
    "backend": "auto",              # auto | nvidia | intel | cpu
    "cpu_fallback": True,           # sem a placa escolhida (ou se ela falhar), usa o processador
    "gpu_devices": [],              # placas usadas (vazio = todas do backend escolhido)
    "detector": modelos.DEFAULT_DETECTOR,
    "recognizer": modelos.DEFAULT_RECOGNIZER,
    "thresholds": {},               # limiar de similaridade por modelo de reconhecimento (calibrado)
    "candidates": 3,                # candidatas guardadas por correspondência (1:N)
    "detect_conf": 0.7,
    "quality": {
        "min_face_px": 40,          # menor lado do rosto, em pixels
        "min_sharpness": 8.0,       # variância do Laplaciano no rosto alinhado (112x112)
        "min_brightness": 45.0,     # brilho médio (0-255)
        "max_brightness": 215.0,
        "max_clipped": 0.30,        # fração de pixels estourados ou pretos
        "max_yaw": 35.0,            # graus (giro lateral)
        "max_pitch": 30.0,          # graus (cabeça para cima/baixo)
        "max_occlusion": 0.25,       # fração das regiões olhos/nariz/boca cobertas (0 a 1)
        "min_det_score": 0.72,
        "max_align_error": 0.12,
    },
    "analysis_fps": 4.0,            # padrão por câmera (análises de rosto por segundo)
    "max_attempts": 12,             # tentativas por pessoa rastreada antes de desistir
    "queue_per_camera": 2,          # quadros esperando por câmera (o resto é descartado)
    "workers": 0,                   # trabalhadores do pipeline (0 = automático)
    "match_retention_days": 90,     # correspondências e evidências (a política da empresa pode encurtar)
    "storage_limit_mb": 2048,       # espaço máximo das evidências faciais
    "store_match_templates": True,  # guarda a assinatura (cifrada) das correspondências para a busca forense
    "capture_retention_days": 30,   # capturas de rosto (a política da empresa pode encurtar)
    "capture_storage_mb": 2048,     # espaço máximo das capturas de rosto
    "capture_merge_min": 30,        # a mesma pessoa de volta à câmera neste tempo fica numa captura só
    "capture_low_quality": False,   # guarda também o rosto que não serve para comparar (borrado, de lado, escuro)
    "unknown_dedup_s": 120,
    "alerts": {"popup": True, "priority_watchlist": "alta"},
}

_lock = threading.Lock()
_cache: dict | None = None
_cache_t = 0.0


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict) and k != "thresholds":
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def get(force: bool = False) -> dict:
    global _cache, _cache_t
    with _lock:
        if _cache is not None and not force and time.time() - _cache_t < 5:
            return _cache
        r = db.one("SELECT value FROM settings WHERE key = ?", (KEY,))
        try:
            stored = json.loads(r["value"]) if r and r["value"] else {}
        except ValueError:
            stored = {}
        _cache = _merge(DEFAULTS, stored)
        _cache_t = time.time()
        return _cache


def threshold(model: str | None = None) -> float:
    s = get()
    model = model or s["recognizer"]
    if model in s["thresholds"]:
        return float(s["thresholds"][model])
    try:
        return float(modelos.spec(model).get("threshold") or 0.45)
    except modelos.ModelError:
        return 0.45


def validate(new: dict) -> dict:
    s = _merge(DEFAULTS, new)
    if s["backend"] not in ("auto", "nvidia", "amd", "intel", "cpu"):
        raise ValueError("Backend inválido")
    for key, kind in (("detector", "detector"), ("recognizer", "reconhecimento")):
        sp = modelos.spec(s[key])
        if sp["kind"] != kind:
            raise ValueError(f"{s[key]} não é um modelo de {kind}")
    for m, v in s["thresholds"].items():
        if not 0.2 <= float(v) <= 0.95:
            raise ValueError("Limiar de similaridade deve ficar entre 0,20 e 0,95")
    q = s["quality"]
    if not 16 <= int(q["min_face_px"]) <= 400:
        raise ValueError("Tamanho mínimo do rosto entre 16 e 400 pixels")
    if not 0.2 <= float(s["analysis_fps"]) <= 25:
        raise ValueError("Análises por segundo entre 0,2 e 25")
    if not 1 <= int(s["queue_per_camera"]) <= 8:
        raise ValueError("Fila por câmera entre 1 e 8 quadros")
    if not 1 <= int(s["candidates"]) <= 10:
        raise ValueError("Candidatas entre 1 e 10")
    if not 1 <= int(s["match_retention_days"]) <= 3650:
        raise ValueError("Retenção entre 1 e 3650 dias")
    if not 64 <= int(s["storage_limit_mb"]) <= 1_000_000:
        raise ValueError("Limite de armazenamento inválido")
    if not 1 <= int(s["capture_retention_days"]) <= 3650:
        raise ValueError("Prazo das capturas entre 1 e 3650 dias")
    if not 64 <= int(s["capture_storage_mb"]) <= 1_000_000:
        raise ValueError("Limite de espaço das capturas inválido")
    if not 1 <= int(s["capture_merge_min"]) <= 1440:
        raise ValueError("Tempo para juntar as capturas da mesma pessoa entre 1 e 1440 minutos")
    s["gpu_devices"] = [int(x) for x in s["gpu_devices"]]
    return s


def save(new: dict) -> dict:
    global _cache
    s = validate(new)
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (KEY, json.dumps(s, ensure_ascii=False)))
    with _lock:
        _cache = None
    return get(force=True)


def camera_cfg(analytics_face: dict | None) -> dict:
    """Configuração facial de uma câmera, com os padrões do servidor."""
    s = get()
    f = analytics_face or {}
    return {
        "enabled": bool(f.get("enabled")),
        "fps": float(f.get("fps") or s["analysis_fps"]),
        "mode": f.get("mode") if f.get("mode") in ("pessoas", "direto") else "pessoas",
        "threshold": float(f["threshold"]) if f.get("threshold") else None,
        "min_face_px": int(f.get("min_face_px") or s["quality"]["min_face_px"]),
        "collections": [int(x) for x in (f.get("collections") or [])],
        "alert_unknown": bool(f.get("alert_unknown")),
        "capture": bool(f.get("capture", True)),   # guarda a foto de cada passagem
        "hd": bool(f.get("hd", True)),             # usa o fluxo principal (rosto maior)
    }
