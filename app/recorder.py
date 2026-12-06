"""Gravação contínua com FFmpeg, copiando o vídeo da câmera sem recodificar (uso mínimo de CPU)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config, db
from .winjob import kill_on_close_job

log = logging.getLogger("vms.recorder")
# No Windows, evita abrir uma janela de console para cada FFmpeg
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


_assign_to_job = kill_on_close_job()


def _ffmpeg_input_args(url: str) -> list[str]:
    args = ["-hide_banner", "-loglevel", "error"]
    if url.startswith("rtsp"):
        args += ["-rtsp_transport", "tcp", "-timeout", "10000000"]
    elif url.startswith(("http", "rtmp")):
        args += ["-rw_timeout", "10000000"]
    else:  # arquivo local (útil para demonstrações)
        args += ["-re", "-stream_loop", "-1"]
    return args + ["-fflags", "+genpts", "-i", url]


def index_recordings():
    """Registra no banco os segmentos gravados (início, fim e tamanho)."""
    for cam_dir in config.RECORDINGS_DIR.iterdir():
        if not cam_dir.is_dir() or not cam_dir.name.isdigit():
            continue
        cam_id = int(cam_dir.name)
        for f in cam_dir.glob("*/*.mp4"):
            try:
                start = datetime.strptime(f.parent.name + f.stem, "%Y%m%d%H%M%S").timestamp()
                st = f.stat()
            except (ValueError, FileNotFoundError):
                continue
            rel = f.relative_to(config.RECORDINGS_DIR).as_posix()
            db.execute(
                """INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET end_ts=excluded.end_ts, size=excluded.size""",
                (cam_id, rel, start, st.st_mtime, st.st_size),
            )


def enforce_retention():
    """Apaga gravações antigas (por dias) e, se configurado, as mais antigas ao passar do limite de espaço."""
    cutoff = time.time() - config.RETENTION_DAYS * 86400
    for rec in db.query("SELECT id, path FROM recordings WHERE start_ts < ?", (cutoff,)):
        _delete(rec)
    if config.MAX_STORAGE_GB > 0:
        limit = config.MAX_STORAGE_GB * 1024 ** 3
        total = (db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings") or {"s": 0})["s"]
        if total > limit:
            for rec in db.query("SELECT id, path, size FROM recordings ORDER BY start_ts"):
                if total <= limit * 0.95:
                    break
                _delete(rec)
                total -= rec.get("size") or 0
    # Remove pastas de dias vazias
    for d in config.RECORDINGS_DIR.glob("*/*"):
        if d.is_dir() and not any(d.iterdir()) and d.name < datetime.now().strftime("%Y%m%d"):
            shutil.rmtree(d, ignore_errors=True)
    # Registro diário de placas tem prazo próprio (VMS_PLATE_LOG_DAYS, padrão 365 dias)
    from . import plates_log
    plates_log.cleanup()
    # Fotos de eventos seguem a mesma retenção
    cutoff_day = datetime.fromtimestamp(cutoff).strftime("%Y%m%d")
    for d in config.SNAPSHOTS_DIR.iterdir():
        if d.is_dir() and d.name < cutoff_day:
            shutil.rmtree(d, ignore_errors=True)


def _delete(rec: dict):
    try:
        (config.RECORDINGS_DIR / rec["path"]).unlink(missing_ok=True)
    except OSError as e:
        log.warning("falha ao apagar %s: %s", rec["path"], e)
    db.execute("DELETE FROM recordings WHERE id = ?", (rec["id"],))


def maintenance_loop(stop: threading.Event):
    last_retention = 0.0
    while not stop.is_set():
        try:
            index_recordings()
            if time.time() - last_retention > 600:
                enforce_retention()
                last_retention = time.time()
        except Exception:
            log.exception("erro na manutenção das gravações")
        stop.wait(30)


def storage_info() -> dict:
    usage = shutil.disk_usage(config.RECORDINGS_DIR)
    used = (db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings") or {"s": 0})["s"]
    return {"recordings_bytes": used, "disk_total": usage.total, "disk_free": usage.free,
            "retention_days": config.RETENTION_DAYS, "max_storage_gb": config.MAX_STORAGE_GB}


def segment_path(rel: str) -> Path:
    p = (config.RECORDINGS_DIR / rel).resolve()
    if config.RECORDINGS_DIR.resolve() not in p.parents:
        raise ValueError("caminho inválido")
    return p
