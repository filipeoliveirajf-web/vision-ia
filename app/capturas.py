"""Política de captura de imagens (JPG) em disco.

Nenhum módulo grava JPG por conta própria: tudo passa por aqui. A política limita quantas fotos cada câmera pode gravar
por minuto em cada origem (evento, placa, mapa de calor...), conta o que foi gravado e o que foi descartado, e guarda
o volume por hora para o painel do servidor. O ao vivo do mosaico nunca grava arquivo (as imagens ficam na memória).

Fotos de evidência: eventos de prioridade alta têm um limite maior (nunca ficam sem foto por causa de excesso de
eventos comuns), e capturas manuais (cadastro de rosto, foto da câmera) não passam pelo limite.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from . import db, desempenho

log = logging.getLogger("vms.capturas")

ORIGINS = {
    "evento": "Fotos de eventos", "placa": "Fotos de placas", "rosto": "Fotos de rostos cadastrados",
    "rosto_camera": "Rostos capturados nas câmeras",
    "heatmap_fundo": "Fundo do mapa de calor", "manual": "Capturas manuais",
}
PRIORITY_FACTOR = 3
FIRST_PER_MIN = 60       # primeira foto de cada placa no dia: limite só contra leitura descontrolada

_lock = threading.Lock()
_windows: dict[tuple[int, str], deque] = {}
_pending: dict[tuple[int, str, int], list[int]] = {}      # (hora, origem, câmera) -> [gravadas, descartadas, bytes]
_last_flush = 0.0


def policy() -> dict:
    s = desempenho.get()
    from . import config_central

    return {"per_minute": int(s.get("capture_per_min", 6)), "priority_factor": PRIORITY_FACTOR,
            "central": "capturas_por_min" in config_central.gerenciadas()}


def allow(camera_id: int, origin: str, priority: bool = False, first: bool = False) -> bool:
    """Pode gravar mais uma foto desta câmera/origem agora? (janela deslizante de 1 minuto)
    first: a única foto deste registro. Tem conta própria, para não ficar sem foto num minuto movimentado."""
    limit = policy()["per_minute"]
    if limit <= 0:          # 0 = sem limite
        return True
    if priority:
        limit *= PRIORITY_FACTOR
    if first:
        limit, origin = max(limit, FIRST_PER_MIN), f"{origin}:primeira"
    now = time.time()
    with _lock:
        w = _windows.setdefault((camera_id, origin), deque())
        while w and now - w[0] > 60:
            w.popleft()
        if len(w) >= limit:
            return False
        w.append(now)
        return True


def _count(camera_id: int, origin: str, saved: int, dropped: int, size: int):
    key = (int(time.time() // 3600), origin, camera_id or 0)
    with _lock:
        c = _pending.setdefault(key, [0, 0, 0])
        c[0] += saved
        c[1] += dropped
        c[2] += size


def write_jpeg(path: Path, img: np.ndarray, camera_id: int, origin: str, quality: int = 85,
               priority: bool = False, force: bool = False, first: bool = False) -> bool:
    """Grava um JPG se a política deixar. Devolve se gravou. force=True: ação manual (não passa pelo limite)."""
    if not force and not allow(camera_id, origin, priority, first):
        _count(camera_id, origin, 0, 1, 0)
        return False
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(buf.tobytes())
    tmp.replace(path)                    # nunca deixa um arquivo pela metade
    _count(camera_id, origin, 1, 0, len(buf))
    return True


def count_saved(camera_id: int, origin: str, size: int):
    """Conta uma foto gravada por quem tem o próprio limite (capturas de rosto: uma por passagem e espaço máximo)."""
    _count(camera_id, origin, 1, 0, size)


def flush():
    """Grava os contadores no banco (a cada 30 s, junto da manutenção das gravações)."""
    global _last_flush
    with _lock:
        data = dict(_pending)
        _pending.clear()
        _last_flush = time.time()
    if not data:
        return
    with db.transaction() as c:
        for (hour, origin, cam), (saved, dropped, size) in data.items():
            c.execute("""INSERT INTO capture_stats (hour, origin, camera_id, saved, dropped, bytes) VALUES (?,?,?,?,?,?)
                         ON CONFLICT(hour, origin, camera_id) DO UPDATE SET saved = saved + excluded.saved,
                         dropped = dropped + excluded.dropped, bytes = bytes + excluded.bytes""",
                      (hour, origin, cam, saved, dropped, size))


def stats(hours: int = 24) -> dict:
    flush()
    since = int(time.time() // 3600) - hours + 1
    rows = db.query("SELECT hour, origin, SUM(saved) AS saved, SUM(dropped) AS dropped, SUM(bytes) AS bytes "
                    "FROM capture_stats WHERE hour >= ? GROUP BY hour, origin ORDER BY hour", (since,))
    by_origin: dict[str, dict] = {}
    for r in rows:
        o = by_origin.setdefault(r["origin"], {"origin": r["origin"], "name": ORIGINS.get(r["origin"], r["origin"]),
                                               "saved": 0, "dropped": 0, "bytes": 0})
        o["saved"] += r["saved"]; o["dropped"] += r["dropped"]; o["bytes"] += r["bytes"]
    per_hour: dict[int, int] = {}
    for r in rows:
        per_hour[r["hour"]] = per_hour.get(r["hour"], 0) + r["saved"]
    top = db.query("SELECT camera_id, SUM(saved) AS saved, SUM(dropped) AS dropped FROM capture_stats WHERE hour >= ? "
                   "GROUP BY camera_id ORDER BY saved DESC LIMIT 10", (since,))
    for t in top:
        cam = db.one("SELECT name FROM cameras WHERE id = ?", (t["camera_id"],))
        t["camera"] = cam["name"] if cam else ("(sistema)" if not t["camera_id"] else f"#{t['camera_id']}")
    total = sum(o["saved"] for o in by_origin.values())
    return {"hours": hours, "policy": policy(), "total_saved": total,
            "per_hour_avg": round(total / max(1, hours), 1), "by_origin": list(by_origin.values()),
            "per_hour": [{"hour": h * 3600, "saved": n} for h, n in sorted(per_hour.items())], "top_cameras": top}
