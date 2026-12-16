"""Processos filhos (FFmpeg, processo de IA) não sobrevivem ao servidor.

- Windows: um "job" encerra os filhos junto com o processo pai (serviço parado à força, queda).
- Todos os sistemas: o servidor marca os filhos com o próprio número e horário de início (variável de
  ambiente herdada) e, ao subir, encerra os que levam a marca de um servidor que não existe mais. No Linux
  (Docker) não há job: sem isso, depois de uma queda os FFmpeg antigos continuavam gravando ao lado dos novos
  (gravação em dobro e conexões em dobro com a câmera, que costuma limitar quantas aceita).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

OWNER_ENV = "VISIONIA_PROCESSO_DONO"
log = logging.getLogger("vms.processos")


def _create_job():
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


def kill_on_close_job():
    """Devolve uma função que associa um subprocess.Popen ao job (no Linux não faz nada)."""
    if os.name != "nt":
        return lambda proc: None
    try:
        return _create_job()
    except Exception:  # pragma: no cover
        return lambda proc: None


def _tag(pid: int, created: float) -> str:
    return f"{pid}:{created:.2f}"


def mark_children() -> str:
    """Marca os processos que este servidor criar daqui em diante (herdam o ambiente)."""
    import psutil

    me = psutil.Process()
    os.environ[OWNER_ENV] = _tag(me.pid, me.create_time())
    return os.environ[OWNER_ENV]


def _owner_alive(tag: str) -> bool:
    import psutil

    try:
        pid, created = tag.split(":")
        p = psutil.Process(int(pid))
        return abs(p.create_time() - float(created)) < 1.0
    except (ValueError, psutil.Error):
        return False


def kill_orphans() -> int:
    """Encerra FFmpeg e processos de IA deixados por um servidor que caiu sem parar. Devolve quantos."""
    import psutil

    mine = os.environ.get(OWNER_ENV, "")
    killed = []
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            cmd = p.info["cmdline"] or []
            name = (p.info["name"] or (Path(cmd[0]).name if cmd else "")).lower()
            if not ("ffmpeg" in name or "ffprobe" in name or "app.ai.trabalhador" in cmd):
                continue
            tag = p.environ().get(OWNER_ENV)
            if not tag or tag == mine or _owner_alive(tag):
                continue
            p.terminate()                # o FFmpeg fecha o trecho em andamento; no Windows é imediato
            killed.append(p)
        except psutil.Error:
            continue
    _, alive = psutil.wait_procs(killed, timeout=5)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    if killed:
        log.warning("encerrados %s processo(s) que sobraram de uma queda do servidor (FFmpeg/IA)", len(killed))
    return len(killed)
