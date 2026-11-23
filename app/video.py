"""Leitura de vídeo das câmeras com o FFmpeg (o mesmo programa usado na gravação).

O FFmpeg entrega as imagens já decodificadas por um "cano" (pipe), em formato BGR.
"""
from __future__ import annotations

import json
import subprocess
import threading
from collections import deque

import numpy as np

from . import config
from .recorder import NO_WINDOW, _ffmpeg_input_args
from .winjob import kill_on_close_job

MAX_WIDTH = 1280  # imagens maiores são reduzidas (ao vivo e analíticos não precisam de mais)
MAX_FPS = 15
_assign_to_job = kill_on_close_job()


def _probe_args(url: str) -> list[str]:
    args = [config.FFPROBE, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,codec_name", "-of", "json"]
    if url.startswith("rtsp"):
        args += ["-rtsp_transport", "tcp", "-timeout", "10000000"]
    elif url.startswith(("http", "rtmp")):
        args += ["-rw_timeout", "10000000"]
    return args + [url]


def probe(url: str) -> tuple[dict | None, str]:
    """Devolve (informações do vídeo, mensagem de erro)."""
    try:
        r = subprocess.run(_probe_args(url), capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None, "tempo esgotado ao conectar (verifique IP, porta e rede)"
    except FileNotFoundError:
        return None, "FFprobe não encontrado"
    if r.returncode != 0:
        lines = [ln for ln in r.stderr.strip().splitlines() if ln.strip()]
        return None, friendly_error(lines[-1] if lines else "falha ao conectar")
    streams = json.loads(r.stdout or "{}").get("streams", [])
    if not streams or not streams[0].get("width"):
        return None, "a câmera não enviou vídeo"
    return streams[0], ""


def friendly_error(msg: str) -> str:
    m = msg.lower()
    if "401" in m or "unauthorized" in m:
        return "usuário ou senha incorretos (401)"
    if "404" in m or "not found" in m:
        return "endereço não encontrado na câmera (404): confira o caminho e o canal"
    if "connection refused" in m:
        return "conexão recusada: confira o IP e a porta (554)"
    if "timed out" in m or "timeout" in m:
        return "tempo esgotado: a câmera não respondeu"
    if "no route" in m or "unreachable" in m:
        return "câmera inacessível nesta rede"
    return msg


class FFmpegReader:
    def __init__(self, url: str, max_width: int = MAX_WIDTH, max_fps: int = MAX_FPS):
        self.url = url
        self.max_width = max_width
        self.max_fps = max_fps
        self.proc: subprocess.Popen | None = None
        self.width = self.height = 0
        self.codec = ""
        self.error = ""
        self._stderr: deque[str] = deque(maxlen=20)

    def open(self) -> bool:
        info, err = probe(self.url)
        if not info:
            self.error = err
            return False
        w, h = int(info["width"]), int(info["height"])
        self.codec = info.get("codec_name", "")
        if w > self.max_width:
            h = int(round(h * self.max_width / w / 2) * 2)
            w = self.max_width
        self.width, self.height = w, h
        low_delay = ["-fflags", "nobuffer", "-flags", "low_delay"] if self.url.startswith("rtsp") else []
        # decodificação: poucos núcleos por câmera e, se houver, pela placa de vídeo (com volta automática ao CPU)
        dec = ["-threads", str(config.DECODE_THREADS)]
        if config.HWACCEL and config.HWACCEL != "none":
            dec += ["-hwaccel", config.HWACCEL]
        cmd = [config.FFMPEG, *low_delay, *dec, *_ffmpeg_input_args(self.url),
               "-map", "0:v:0", "-an", "-filter_threads", "1", "-vf", f"fps={self.max_fps},scale={w}:{h}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, bufsize=0, creationflags=NO_WINDOW)
        except FileNotFoundError:
            self.error = "FFmpeg não encontrado"
            return False
        _assign_to_job(self.proc)
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        return True

    def _drain_stderr(self):
        for line in iter(self.proc.stderr.readline, b""):
            text = line.decode(errors="ignore").strip()
            if text:
                self._stderr.append(text)

    def read(self) -> np.ndarray | None:
        size = self.width * self.height * 3
        buf = bytearray(size)
        view = memoryview(buf)
        got = 0
        while got < size:
            n = self.proc.stdout.readinto(view[got:])
            if not n:
                last = self._stderr[-1] if self._stderr else "a câmera parou de enviar vídeo"
                self.error = friendly_error(last)
                return None
            got += n
        return np.frombuffer(buf, np.uint8).reshape(self.height, self.width, 3)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
