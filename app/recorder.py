"""Gravação contínua com FFmpeg, copiando o vídeo da câmera sem recodificar (uso mínimo de CPU)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config, db

log = logging.getLogger("vms.recorder")
# No Windows, evita abrir uma janela de console para cada FFmpeg
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _windows_job():
    """No Windows, coloca os FFmpeg num "job" que é encerrado junto com o Vision IA,
    para não sobrarem gravações órfãs se o serviço for parado à força."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job = k32.CreateJobObjectW(None, None)
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))  # 9 = ExtendedLimitInformation
    return lambda proc: k32.AssignProcessToJobObject(job, int(proc._handle))


try:
    _assign_to_job = _windows_job() if os.name == "nt" else (lambda proc: None)
except Exception:  # pragma: no cover
    _assign_to_job = lambda proc: None  # noqa: E731


def _ffmpeg_input_args(url: str) -> list[str]:
    args = ["-hide_banner", "-loglevel", "error"]
    if url.startswith("rtsp"):
        args += ["-rtsp_transport", "tcp", "-timeout", "10000000"]
    elif url.startswith(("http", "rtmp")):
        args += ["-rw_timeout", "10000000"]
    else:  # arquivo local (útil para demonstrações)
        args += ["-re", "-stream_loop", "-1"]
    return args + ["-fflags", "+genpts", "-i", url]


class Recorder:
    def __init__(self, camera_id: int, url: str):
        self.camera_id = camera_id
        self.url = url
        self.proc: subprocess.Popen | None = None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name=f"rec-{camera_id}", daemon=True)
        self.folder = config.RECORDINGS_DIR / str(camera_id)
        self.last_error = ""

    def start(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.proc and self.proc.poll() is None:
            try:  # "q" pede ao FFmpeg para fechar o arquivo corretamente (funciona também no Windows)
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
                self.proc.wait(5)
            except Exception:
                self.proc.terminate()
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _command(self) -> list[str]:
        pattern = str(self.folder / "%Y%m%d" / "%H%M%S.mp4")
        return [
            config.FFMPEG, *_ffmpeg_input_args(self.url),
            "-map", "0:v:0", "-c:v", "copy",
            "-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k",
            "-f", "segment", "-segment_time", str(config.SEGMENT_SECONDS),
            "-segment_atclocktime", "1", "-reset_timestamps", "1", "-strftime", "1",
            "-segment_format", "mp4",
            # MP4 fragmentado: o arquivo continua reproduzível mesmo se a gravação for interrompida
            "-segment_format_options", "movflags=+frag_keyframe+empty_moov+default_base_moof",
            pattern,
        ]

    def _run(self):
        backoff = 2
        while not self.stop_event.is_set():
            # Pastas dos próximos dias precisam existir antes do FFmpeg abrir o arquivo
            for delta in (0, 86400):
                (self.folder / datetime.fromtimestamp(time.time() + delta).strftime("%Y%m%d")).mkdir(
                    parents=True, exist_ok=True)
            started = time.time()
            try:
                self.proc = subprocess.Popen(self._command(), stdin=subprocess.PIPE,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                             creationflags=NO_WINDOW)
                _assign_to_job(self.proc)
            except FileNotFoundError:
                self.last_error = "FFmpeg não encontrado"
                log.error(self.last_error)
                return
            while self.proc.poll() is None and not self.stop_event.is_set():
                # Cria a pasta do dia seguinte perto da meia-noite
                (self.folder / datetime.fromtimestamp(time.time() + 120).strftime("%Y%m%d")).mkdir(
                    parents=True, exist_ok=True)
                self.stop_event.wait(5)
            if self.stop_event.is_set():
                break
            err = (self.proc.stderr.read() or b"").decode(errors="ignore").strip().splitlines()
            self.last_error = err[-1] if err else f"FFmpeg encerrou (código {self.proc.returncode})"
            log.warning("camera %s: gravação parou: %s", self.camera_id, self.last_error)
            backoff = 2 if time.time() - started > 60 else min(backoff * 2, 60)
            self.stop_event.wait(backoff)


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
