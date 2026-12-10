"""Estatísticas para o Painel Principal: movimentação por hora e mapa de calor por câmera.

Os analíticos chamam observe() a cada quadro analisado. Os totais ficam na memória e são
gravados no banco a cada minuto (evita uma escrita por quadro).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from datetime import datetime

import cv2
import numpy as np

from . import capturas, config, db

log = logging.getLogger("vms.stats")

GRID_W, GRID_H = 64, 36          # resolução do mapa de calor
FLUSH_SECONDS = 60
HEAT_DIR = config.DATA_DIR / "heatmaps"
HEAT_DIR.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity (
    day TEXT NOT NULL,
    hour INTEGER NOT NULL,
    camera_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    n INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, hour, camera_id, label)
);
CREATE TABLE IF NOT EXISTS heatmap (
    day TEXT NOT NULL,
    camera_id INTEGER NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (day, camera_id)
);
CREATE TABLE IF NOT EXISTS heatmap_dwell (
    day TEXT NOT NULL,
    camera_id INTEGER NOT NULL,
    data BLOB NOT NULL,              -- segundos de permanência de pessoas por célula
    PRIMARY KEY (day, camera_id)
);
"""
DWELL_LABELS = {"pessoa"}

_lock = threading.Lock()
_activity: dict[tuple[str, int, int, str], int] = defaultdict(int)
_heat: dict[tuple[str, int], np.ndarray] = {}
_dwell: dict[tuple[str, int], np.ndarray] = {}
_frames: dict[int, np.ndarray] = {}
_thread: threading.Thread | None = None


def init():
    with db.transaction() as c:
        c.executescript(SCHEMA)


def _day(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time()).strftime("%Y-%m-%d")


def observe(camera_id: int, tracks, w: int, h: int, frame: np.ndarray | None = None):
    """Conta cada objeto novo (por hora) e marca por onde as pessoas e veículos passaram."""
    global _thread
    now = time.time()
    day, hour = _day(now), datetime.fromtimestamp(now).hour
    with _lock:
        grid = _heat.get((day, camera_id))
        if grid is None:
            grid = _heat[(day, camera_id)] = np.zeros((GRID_H, GRID_W), np.float32)
        dgrid = _dwell.get((day, camera_id))
        if dgrid is None:
            dgrid = _dwell[(day, camera_id)] = np.zeros((GRID_H, GRID_W), np.float32)
        for t in tracks:
            if not getattr(t, "stat_counted", False):
                t.stat_counted = True
                _activity[(day, hour, camera_id, t.label)] += 1
            x1, y1, x2, y2 = t.box
            # Ponto de apoio (pés da pessoa / base do veículo)
            cx = int(min(GRID_W - 1, max(0, (x1 + x2) / 2 / w * GRID_W)))
            cy = int(min(GRID_H - 1, max(0, y2 / h * GRID_H)))
            # Só soma quando muda de célula: objeto parado não "esquenta" o mapa
            if getattr(t, "heat_cell", None) != (cx, cy):
                t.heat_cell = (cx, cy)
                grid[cy, cx] += 1
            # Permanência: tempo que a pessoa ficou em cada ponto (parada também conta)
            if t.label in DWELL_LABELS:
                last = getattr(t, "dwell_t", None)
                t.dwell_t = now
                if last is not None:
                    dgrid[cy, cx] += min(2.0, now - last)
        if frame is not None:
            _frames[camera_id] = frame
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_flush_loop, name="stats", daemon=True)
            _thread.start()


def _flush_loop():
    while True:
        time.sleep(FLUSH_SECONDS)
        try:
            flush()
        except Exception:  # noqa: BLE001
            log.exception("falha ao gravar estatísticas")


def flush():
    with _lock:
        act = dict(_activity)
        _activity.clear()
        heat = {k: v for k, v in _heat.items() if v.any()}
        _heat.clear()
        dwell = {k: v for k, v in _dwell.items() if v.any()}
        _dwell.clear()
        frames = dict(_frames)
        _frames.clear()
    if act or heat or dwell:
        with db.transaction() as c:
            for (day, hour, cam, label), n in act.items():
                c.execute("""INSERT INTO activity (day, hour, camera_id, label, n) VALUES (?,?,?,?,?)
                             ON CONFLICT(day, hour, camera_id, label) DO UPDATE SET n = n + excluded.n""",
                          (day, hour, cam, label, n))
            for (day, cam), grid in heat.items():
                row = c.execute("SELECT data FROM heatmap WHERE day = ? AND camera_id = ?", (day, cam)).fetchone()
                if row:
                    grid = grid + np.frombuffer(row[0], np.float32).reshape(GRID_H, GRID_W)
                c.execute("INSERT OR REPLACE INTO heatmap (day, camera_id, data) VALUES (?,?,?)",
                          (day, cam, grid.astype(np.float32).tobytes()))
            for (day, cam), grid in dwell.items():
                row = c.execute("SELECT data FROM heatmap_dwell WHERE day = ? AND camera_id = ?", (day, cam)).fetchone()
                if row:
                    grid = grid + np.frombuffer(row[0], np.float32).reshape(GRID_H, GRID_W)
                c.execute("INSERT OR REPLACE INTO heatmap_dwell (day, camera_id, data) VALUES (?,?,?)",
                          (day, cam, grid.astype(np.float32).tobytes()))
    # Imagem de fundo do mapa de calor (atualizada a cada minuto, pequena)
    for cam, frame in frames.items():
        try:
            fh, fw = frame.shape[:2]
            dest = HEAT_DIR / f"{cam}.jpg"
            if dest.exists() and time.time() - dest.stat().st_mtime < 600:
                continue                       # fundo do mapa de calor: um arquivo por câmera, renovado a cada 10 min
            small = cv2.resize(frame, (640, int(640 * fh / fw)), interpolation=cv2.INTER_AREA)
            capturas.write_jpeg(dest, small, cam, "heatmap_fundo", 80, force=True)
        except Exception:  # noqa: BLE001
            pass


def heat_grid(camera_id: int, days: list[str], kind: str = "passagem") -> np.ndarray:
    """kind: "passagem" (por onde passaram) ou "permanencia" (segundos parados em cada ponto)."""
    total = np.zeros((GRID_H, GRID_W), np.float32)
    if not days:
        return total
    table, mem = ("heatmap_dwell", _dwell) if kind == "permanencia" else ("heatmap", _heat)
    rows = db.query(f"SELECT data FROM {table} WHERE camera_id = ? AND day IN ({','.join('?' * len(days))})",
                    (camera_id, *days))
    for r in rows:
        total += np.frombuffer(r["data"], np.float32).reshape(GRID_H, GRID_W)
    with _lock:
        for d in days:
            g = mem.get((d, camera_id))
            if g is not None:
                total += g
    return total


def render_heatmap(camera_id: int, days: list[str], live_frame: np.ndarray | None = None,
                   kind: str = "passagem") -> bytes:
    """Mapa de calor sobre a imagem da câmera (JPEG)."""
    bg = live_frame
    if bg is None:
        path = HEAT_DIR / f"{camera_id}.jpg"
        bg = cv2.imread(str(path)) if path.exists() else None
    if bg is None:
        bg = np.full((360, 640, 3), 30, np.uint8)
    fh, fw = bg.shape[:2]
    if fw > 960:
        bg = cv2.resize(bg, (960, int(960 * fh / fw)), interpolation=cv2.INTER_AREA)
        fh, fw = bg.shape[:2]
    grid = heat_grid(camera_id, days, kind)
    img = (bg * 0.55).astype(np.uint8)
    if grid.max() > 0:
        g = cv2.GaussianBlur(grid, (0, 0), 1.3)
        g = np.sqrt(g / g.max())  # realça as áreas de pouco movimento
        g = cv2.resize(g, (fw, fh), interpolation=cv2.INTER_CUBIC)
        g = np.clip(g, 0, 1)
        color = cv2.applyColorMap((g * 255).astype(np.uint8), cv2.COLORMAP_JET)
        alpha = np.clip(g * 1.6, 0, 0.75)[..., None]
        img = (img * (1 - alpha) + color * alpha).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return buf.tobytes() if ok else b""


def _cam_filter(camera_id, cameras) -> tuple[str, list]:
    if camera_id:
        return " AND camera_id = ?", [camera_id]
    if cameras is not None:
        ids = sorted(cameras) or [-1]
        return f" AND camera_id IN ({','.join('?' * len(ids))})", ids
    return "", []


def _cam_ok(cam, camera_id, cameras) -> bool:
    if camera_id:
        return cam == camera_id
    return cameras is None or cam in cameras


def activity_by_hour(day: str, camera_id: int | None = None, cameras=None) -> dict[str, list[int]]:
    out: dict[str, list[int]] = defaultdict(lambda: [0] * 24)
    f, fa = _cam_filter(camera_id, cameras)
    sql, args = "SELECT hour, label, SUM(n) AS n FROM activity WHERE day = ?" + f, [day, *fa]
    for r in db.query(sql + " GROUP BY hour, label", tuple(args)):
        out[r["label"]][r["hour"]] += r["n"]
    with _lock:
        for (d, hour, cam, label), n in _activity.items():
            if d == day and _cam_ok(cam, camera_id, cameras):
                out[label][hour] += n
    return dict(out)


def activity_totals(day_from: str, day_to: str, camera_id: int | None = None, cameras=None) -> dict[str, dict[str, int]]:
    """{dia: {rótulo: total}} no intervalo (inclusive)."""
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    f, fa = _cam_filter(camera_id, cameras)
    sql, args = "SELECT day, label, SUM(n) AS n FROM activity WHERE day BETWEEN ? AND ?" + f, [day_from, day_to, *fa]
    for r in db.query(sql + " GROUP BY day, label", tuple(args)):
        out[r["day"]][r["label"]] += r["n"]
    with _lock:
        for (d, _h, cam, label), n in _activity.items():
            if day_from <= d <= day_to and _cam_ok(cam, camera_id, cameras):
                out[d][label] += n
    return {d: dict(v) for d, v in out.items()}


def heat_cameras(days: list[str]) -> list[int]:
    if not days:
        return []
    rows = db.query(f"SELECT DISTINCT camera_id FROM heatmap WHERE day IN ({','.join('?' * len(days))})", tuple(days))
    ids = {r["camera_id"] for r in rows}
    with _lock:
        ids |= {cam for (d, cam), g in _heat.items() if d in days and g.any()}
    return sorted(ids)
