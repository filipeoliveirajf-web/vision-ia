"""Atividade por câmera ao longo do tempo: movimento, pessoas e veículos vistos pela IA.

Alimenta a faixa verde (movimento) da linha do tempo da Reprodução e a Busca Inteligente (pessoas, veículos,
movimento). Guarda apenas números em blocos de 10 segundos (nenhuma imagem): a foto de cada momento é tirada da
própria gravação quando alguém pede.

Só existe atividade para câmeras com a análise de IA ligada: é ela que detecta movimento e objetos.
"""
from __future__ import annotations

import threading
import time

from . import config, db

BUCKET = 10            # segundos por bloco
MERGE_GAP = 25         # blocos separados por até 25 s viram um único intervalo
KEEP_DAYS_MIN = 30

_lock = threading.Lock()
_pending: dict[tuple[int, int], list[int]] = {}     # (câmera, bloco) -> [movimento, pessoas, veículos]
_last_cleanup = 0.0


def observe(camera_id: int, motion: bool, people: int, vehicles: int, now: float | None = None):
    """Chamado a cada análise. Guarda o máximo visto em cada bloco de 10 s."""
    if not (motion or people or vehicles):
        return
    b = int((now or time.time()) // BUCKET * BUCKET)
    with _lock:
        cur = _pending.setdefault((camera_id, b), [0, 0, 0])
        cur[0] = max(cur[0], int(bool(motion)))
        cur[1] = max(cur[1], int(people))
        cur[2] = max(cur[2], int(vehicles))


def flush():
    global _last_cleanup
    with _lock:
        data = dict(_pending)
        _pending.clear()
    if data:
        with db.transaction() as c:
            for (cam, b), (m, p, v) in data.items():
                c.execute("""INSERT INTO atividade_ia (camera_id, bucket, motion, people, vehicles) VALUES (?,?,?,?,?)
                             ON CONFLICT(camera_id, bucket) DO UPDATE SET motion = MAX(motion, excluded.motion),
                             people = MAX(people, excluded.people), vehicles = MAX(vehicles, excluded.vehicles)""",
                          (cam, b, m, p, v))
    if time.time() - _last_cleanup > 3600:
        _last_cleanup = time.time()
        days = max(KEEP_DAYS_MIN, config.RETENTION_DAYS or 0)
        db.execute("DELETE FROM atividade_ia WHERE bucket < ?", (time.time() - days * 86400,))


KINDS = {"movimento": "motion > 0", "pessoa": "people > 0", "veiculo": "vehicles > 0"}


def intervals(camera_id: int, start: float, end: float, kind: str = "movimento", limit: int = 2000) -> list[dict]:
    """Intervalos com atividade do tipo pedido: [{start, end, peak}] (peak = maior número de pessoas/veículos)."""
    flush()
    cond = KINDS.get(kind, KINDS["movimento"])
    col = "people" if kind == "pessoa" else "vehicles" if kind == "veiculo" else "motion"
    rows = db.query(f"SELECT bucket, {col} AS n FROM atividade_ia WHERE camera_id = ? AND bucket >= ? AND bucket < ? "
                    f"AND {cond} ORDER BY bucket", (camera_id, start - BUCKET, end))
    out: list[dict] = []
    for r in rows:
        b = r["bucket"]
        if out and b - out[-1]["end"] <= MERGE_GAP:
            out[-1]["end"] = b + BUCKET
            out[-1]["peak"] = max(out[-1]["peak"], r["n"])
        else:
            if len(out) >= limit:
                break
            out.append({"start": b, "end": b + BUCKET, "peak": r["n"]})
    return out
