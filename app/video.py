"""Leitura de vídeo das câmeras com o FFmpeg (o mesmo programa usado na gravação).

O FFmpeg entrega as imagens já decodificadas por um "cano" (pipe), em PPM: cada imagem traz o próprio
tamanho, então não é preciso consultar a câmera antes (uma conexão a menos e a imagem abre mais rápido).
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from collections import deque

import cv2
import numpy as np

from . import config, hardware, vigia, webcam
from .recorder import NO_WINDOW, _ffmpeg_input_args, timeout_args
from .winjob import kill_on_close_job

log = logging.getLogger("vms.video")

MAX_WIDTH = 1280  # imagens maiores são reduzidas (ao vivo e analíticos não precisam de mais)
MAX_FPS = 15
STALL_SECONDS = 20  # sem imagem por esse tempo: encerra e reconecta
_assign_to_job = kill_on_close_job()

# Endereços em que a decodificação pela placa de vídeo falhou: passam a usar o processador
_HW_FAILED: set[str] = set()


def _probe_args(url: str) -> list[str]:
    args = [config.FFPROBE, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,codec_name", "-of", "json"]
    return args + timeout_args(url) + [url]


def probe(url: str) -> tuple[dict | None, str]:
    """Devolve (informações do vídeo, mensagem de erro)."""
    if webcam.is_webcam(url):
        return webcam.probe(url)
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


_URL = re.compile(r"[a-z][a-z0-9+.\-]*://\S+", re.I)
_URL_SENHA = re.compile(r"([a-z][a-z0-9+.\-]*://)[^/\s@]*(?:@[^/\s@]*)*@", re.I)


def sem_senha(msg: str) -> str:
    """Mensagem técnica para o log: os endereços ficam, sem o usuário e a senha."""
    return _URL_SENHA.sub(r"\1***@", msg)


def friendly_error(msg: str) -> str:
    """Motivo em português, para a tela. O texto do FFmpeg traz o endereço da câmera com a senha: ele nunca passa
    daqui (vai só para o log, sem a senha). O endereço sai antes da procura: um IP com "401" não é erro de senha."""
    if msg.startswith(("a câmera ", "a webcam ", "webcam ")):       # motivo já escrito pelo próprio sistema
        return msg
    m = _URL.sub(" ", msg).lower()
    if "401" in m or "unauthorized" in m:
        return "usuário ou senha incorretos (401)"
    if "404" in m or "not found" in m:
        return "endereço não encontrado na câmera (404): confira o caminho e o canal"
    if "453" in m or "503" in m or "5xx" in m or "not enough bandwidth" in m or "service unavailable" in m:
        return "a câmera recusou mais uma conexão (limite de conexões ou de banda do aparelho)"
    if "connection refused" in m:
        return "conexão recusada: confira o IP e a porta (554)"
    if "timed out" in m or "timeout" in m:
        return "tempo esgotado: a câmera não respondeu"
    if "no route" in m or "unreachable" in m:
        return "câmera inacessível nesta rede"
    if "connection reset" in m or "end of file" in m or "broken pipe" in m:
        return "a câmera encerrou a conexão"
    if "invalid data" in m or "could not find codec" in m or "unspecified size" in m:
        return "a câmera respondeu, mas não enviou vídeo"
    if "400 bad request" in m or "invalid argument" in m or "protocol not found" in m or "option not found" in m:
        return "a câmera não aceitou o endereço do vídeo: confira o caminho e o canal"
    log.warning("vídeo: %s", sem_senha(msg)[:300])
    return "não foi possível abrir o vídeo da câmera"


def is_network_error(msg: str) -> bool:
    """Erro de rede/aparelho fora do ar (não é problema do endereço do fluxo)."""
    m = msg.lower()
    return any(k in m for k in ("tempo esgotado", "não respondeu", "recusada", "inacessível", "recusou",
                                "encerrou a conexão", "parou de enviar"))


class FFmpegReader:
    """Decodifica um fluxo (endereço RTSP/HTTP/arquivo) e entrega imagens BGR."""

    def __init__(self, url: str, max_width: int = MAX_WIDTH, max_fps: int = MAX_FPS):
        self.url = url
        self.max_width = max_width
        self.max_fps = max_fps
        self.proc: subprocess.Popen | None = None
        self.width = self.height = 0
        self.error = ""
        self.frames = 0
        self.started = 0.0
        self.last_frame = 0.0
        self.accel = hardware.hwaccel()  # só o que passou no teste deste computador (ou a escolha do administrador)
        self.hw = self.accel != "none" and url not in _HW_FAILED
        self._stderr: deque[str] = deque(maxlen=30)
        self._closing = False

    # entrada do FFmpeg (substituída no leitor que recebe o vídeo por pipe)
    def _input_args(self) -> list[str]:
        # Análise curta do fluxo: a imagem aparece ~1 s mais cedo (só o vídeo interessa aqui)
        quick = ["-analyzeduration", "1000000", "-probesize", "500000"] if self.url.startswith("rtsp") else []
        return [*quick, *_ffmpeg_input_args(self.url)]

    def _stdin(self):
        return subprocess.DEVNULL

    def command(self) -> list[str]:
        dec = ["-threads", str(config.DECODE_THREADS)]
        if self.hw:
            dec += ["-hwaccel", self.accel]
        vf = f"scale='min({self.max_width},iw)':-2"
        # -fpsmax só descarta quadros quando a câmera manda mais que o limite. O filtro "fps" usado
        # antes também DUPLICAVA quadros de câmeras mais lentas (12 fps viravam 15: trabalho à toa).
        return [config.FFMPEG, *dec, *self._input_args(),
                "-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "1", "-vf", vf,
                "-fpsmax", str(self.max_fps),
                "-f", "image2pipe", "-c:v", "ppm", "-"]

    def open(self) -> bool:
        try:
            self.proc = subprocess.Popen(self.command(), stdin=self._stdin(), stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, bufsize=1 << 20, creationflags=NO_WINDOW)
        except FileNotFoundError:
            self.error = "FFmpeg não encontrado"
            return False
        _assign_to_job(self.proc)
        self.started = self.last_frame = time.time()
        vigia.stderr.seguir(self.proc.stderr, self._stderr)
        vigia.tarefa(self._watchdog_tick(self.proc), 1)
        return True

    def _watchdog_tick(self, proc):
        """Câmera que para de mandar imagem sem fechar a conexão: encerra para reconectar (a cada 1 s, na thread
        compartilhada)."""
        def tick():
            if proc.poll() is not None or self._closing or proc is not self.proc:
                return False
            if time.time() - self.last_frame > STALL_SECONDS:
                self._stderr.append("a câmera parou de enviar vídeo")
                proc.kill()
                return False
            return True

        return tick

    def _fail(self) -> None:
        if self.proc is not None:
            vigia.stderr.terminar(self.proc.stderr, 0.5)   # a última mensagem do FFmpeg explica a falha
        last = self._stderr[-1] if self._stderr else "a câmera parou de enviar vídeo"
        self.error = friendly_error(last)
        # Placa de vídeo não deu conta deste fluxo (sem imagem ou caiu logo): da próxima vez, usa o processador
        if self.hw and not self._closing and (self.frames == 0 or time.time() - self.started < 20) \
                and not is_network_error(self.error):
            _HW_FAILED.add(self.url)
            log.warning("decodificação pela placa de vídeo falhou (%s); usando o processador", self.error)

    def read(self) -> np.ndarray | None:
        out = self.proc.stdout
        try:
            magic = out.readline()
            if magic.strip() != b"P6":
                self._fail()
                return None
            size = out.readline().split()
            out.readline()  # valor máximo (255)
            w, h = int(size[0]), int(size[1])
            # Lê direto para a imagem final (sem cópia intermediária) e troca RGB->BGR no mesmo lugar
            frame = np.empty((h, w, 3), np.uint8)
            view = memoryview(frame).cast("B")
            got, need = 0, w * h * 3
            while got < need:
                n = out.readinto(view[got:])
                if not n:
                    break
                got += n
        except (ValueError, IndexError, OSError, TypeError):
            self._fail()
            return None
        if got < need:
            self._fail()
            return None
        self.width, self.height = w, h
        self.frames += 1
        self.last_frame = time.time()
        return cv2.cvtColor(frame, cv2.COLOR_RGB2BGR, dst=frame)

    def close(self):
        """Fecha com calma: o FFmpeg encerra a sessão na câmera (TEARDOWN) e não deixa conexão presa."""
        self._closing = True
        proc = self.proc
        if not proc or proc.poll() is not None:
            return
        try:
            proc.stdout.close()  # o FFmpeg percebe que ninguém mais lê e termina sozinho
        except OSError:
            pass
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
