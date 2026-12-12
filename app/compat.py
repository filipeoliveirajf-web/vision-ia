"""Versão compatível (H.264) das gravações, para computadores que não tocam o formato original.

Câmeras que gravam em H.265 geram arquivos que o navegador e o Vision IA Cliente (Edge/WebView2) normalmente
não exibem no Windows. Quando o reprodutor não consegue abrir um trecho, ele pede a versão compatível: o servidor
converte para H.264 a partir do instante pedido e entrega em fluxo (MP4 fragmentado), então o vídeo começa em
um ou dois segundos. A gravação original nunca é alterada e nada é gravado em disco.

Usa o codificador da placa de vídeo quando ele passou no teste de hardware (NVENC, Quick Sync, AMF); senão, o
processador (libx264, perfil rápido).
"""
from __future__ import annotations

import logging
import subprocess
import threading
from collections import deque
from pathlib import Path

from . import config, hardware

log = logging.getLogger("vms.compat")

MAX_WIDTH = 1920
MAX_STREAMS = 6                      # conversões simultâneas (cada uma ocupa núcleos do processador)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CPU_ENCODER = ["-c:v", "libx264", "-preset", "superfast", "-tune", "zerolatency", "-crf", "25",
               "-maxrate", "4M", "-bufsize", "8M"]

_slots = threading.BoundedSemaphore(MAX_STREAMS)


class CompatError(Exception):
    pass


def encoder() -> list[str]:
    """Codificador H.264: o da placa de vídeo se foi aprovado no teste deste computador, senão o processador."""
    tested = (hardware.last_result() or {}).get("codificadores", {})
    for enc, extra in (("h264_nvenc", ["-preset", "p3", "-tune", "ll", "-cq", "25"]),
                       ("h264_qsv", ["-preset", "veryfast", "-global_quality", "25"]),
                       ("h264_amf", ["-usage", "lowlatency", "-quality", "speed"])):
        if tested.get(enc, {}).get("ok"):
            return ["-c:v", enc, *extra]
    return CPU_ENCODER


def export_args() -> list[str]:
    """Opções de saída para exportar um trecho em H.264 (arquivo, não fluxo: qualidade acima da latência)."""
    tested = (hardware.last_result() or {}).get("codificadores", {})
    enc = ["-c:v", "libx264", "-preset", "faster", "-crf", "23"]
    for name, extra in (("h264_nvenc", ["-preset", "p5", "-cq", "23"]),
                        ("h264_qsv", ["-preset", "medium", "-global_quality", "23"]),
                        ("h264_amf", ["-quality", "balanced"])):
        if tested.get(name, {}).get("ok"):
            enc = ["-c:v", name, *extra]
            break
    return ["-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale='min({MAX_WIDTH},iw)':-2,format=yuv420p",
            *enc, "-c:a", "aac", "-b:a", "64k"]


def command(src: Path, offset: float = 0, enc: list[str] | None = None) -> list[str]:
    seek = ["-ss", f"{offset:.2f}"] if offset > 0.05 else []
    return [config.FFMPEG, "-hide_banner", "-loglevel", "error", *seek, "-i", str(src),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", f"scale='min({MAX_WIDTH},iw)':-2,format=yuv420p",
            *(enc or encoder()),
            # quadro-chave a cada 2 s: o navegador recebe pedaços pequenos e começa a tocar logo
            "-force_key_frames", "expr:gte(t,n_forced*2)",
            "-c:a", "aac", "-b:a", "64k",
            "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]


def stream(src: Path, offset: float = 0):
    """Gerador com os bytes do MP4 H.264. Encerra o FFmpeg quando o reprodutor fecha a conexão."""
    if not src.exists():
        raise CompatError("gravação não encontrada")
    if not _slots.acquire(blocking=False):
        raise CompatError("muitas conversões ao mesmo tempo; tente de novo em instantes")
    try:
        proc = subprocess.Popen(command(src, offset), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except OSError as e:
        _slots.release()
        raise CompatError(f"FFmpeg não iniciou: {e}")
    # stderr lido em paralelo: se o FFmpeg escrever muito ali, o cano enche e a conversão trava
    tail: deque[bytes] = deque(maxlen=20)
    drain = threading.Thread(target=lambda: tail.extend(iter(proc.stderr.readline, b"")), daemon=True)
    drain.start()
    first = proc.stdout.read(64 * 1024)
    if not first:                      # falhou antes de produzir qualquer coisa
        proc.wait()
        drain.join(2)
        err = b"".join(tail).decode(errors="ignore").strip()
        _slots.release()
        raise CompatError((err.splitlines() or ["falha na conversão"])[-1][:200])

    def gen():
        try:
            yield first
            while True:
                chunk = proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            _slots.release()

    return gen()
