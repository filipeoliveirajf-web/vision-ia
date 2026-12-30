"""Uma única conexão com cada fluxo de vídeo da câmera (principal e extra).

Muitas câmeras e DVRs aceitam poucas conexões ao mesmo tempo (2 a 4) e derrubam as outras quando
passam do limite. Por isso o fluxo principal é aberto UMA vez: o mesmo FFmpeg grava os arquivos e
repassa o vídeo (sem recodificar, em MPEG-TS) para os decodificadores locais da imagem em HD e da
leitura de placas, que abrem e fecham à vontade sem tocar na câmera.

O fluxo extra (substream) usa a mesma classe, sem gravação: os analíticos e o ao vivo direto no
navegador (vídeo H.264/H.265 repassado sem recodificar, ver `AsyncConsumer`) dividem uma conexão só.

O último trecho desde o quadro-chave fica guardado: quem começa a assistir recebe imagem na hora,
sem esperar o próximo quadro-chave da câmera.
"""
from __future__ import annotations

import asyncio
import logging
import queue
import subprocess
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np

from . import config, vigia, webcam
from .recorder import NO_WINDOW, _assign_to_job, _ffmpeg_input_args
from .video import FFmpegReader, friendly_error

log = logging.getLogger("vms.stream")

TS = 188
VIDEO_PID = 0x100   # PIDs padrão do FFmpeg ao gerar MPEG-TS
PMT_PID = 0x1000
GOP_LIMIT = 24 << 20  # guarda no máximo 24 MB do trecho atual
SHORT_RUN = 60        # conexão que cai antes disso é "curta"
SHORT_LIMIT = 3       # quedas curtas seguidas: o fluxo é instável
AUDIO_WAIT = 15       # vídeo chegando e nenhum arquivo gravado depois disso: o áudio da câmera está segurando a gravação
IDLE_STOP = 15        # sem gravação e sem ninguém usando: fecha a conexão após esse tempo
# Tipo do vídeo no MPEG-TS (tabela PMT) -> nome usado pelo FFmpeg e pelo navegador
STREAM_TYPES = {0x1B: "h264", 0x24: "hevc"}



# Descarta pacotes sem marca de tempo. Ao entrar no meio do fluxo RTSP, os primeiros pacotes podem chegar
# sem tempo; o MPEG-TS recusa o primeiro ("first pts and dts value must be set") e a cópia para os
# decodificadores e o ao vivo parava de vez, até a conexão ser derrubada após 25 s (com buraco na gravação).
# Medido: 13 de 288 conexões simultâneas travavam assim; com o filtro, nenhuma. A gravação não usa este filtro.
_DROP_UNTIMED = r"noise=drop=eq(pts\,nopts)+eq(dts\,nopts)"


def _copy_filter(url: str) -> str:
    """Filtro da cópia para os decodificadores locais.

    Câmeras (RTSP/HTTP) já mandam H.264/H.265 no formato de fluxo. Um arquivo MP4 guarda o vídeo
    em outro formato e o dump_extra falha nele ("Error muxing a packet"): converte antes.
    """
    if url.startswith(("rtsp", "http", "rtmp")):
        return f"{_DROP_UNTIMED},dump_extra=freq=keyframe"
    try:
        codec = subprocess.run([config.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=codec_name", "-of", "csv=p=0", url],
                               capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        codec = ""
    if codec in ("h264", "hevc"):
        return f"{codec}_mp4toannexb,dump_extra=freq=keyframe"
    return "dump_extra=freq=keyframe"

class _Consumer:
    def __init__(self):
        self.q: queue.Queue[bytes | None] = queue.Queue(maxsize=400)
        self.resync = False  # ficou para trás: descarta até o próximo quadro-chave


class _AsyncQueue:
    """Fila entre a thread que lê o FFmpeg e o laço assíncrono do servidor (WebSocket).

    Tem a mesma interface usada pelo MainStream (put_nowait, get_nowait e Full/Empty). Quem assiste
    lento demais não segura a câmera: a fila enche, é esvaziada e o envio retoma no próximo
    quadro-chave (o mesmo tratamento dos decodificadores locais).
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, maxsize: int):
        self.loop = loop
        self.maxsize = maxsize
        self.aq: asyncio.Queue = asyncio.Queue()
        self.pending = 0
        self.gen = 0  # trocada ao esvaziar: o que já estava a caminho é descartado
        self.lock = threading.Lock()

    def put_nowait(self, piece):
        with self.lock:
            if piece is not None and self.pending >= self.maxsize:
                raise queue.Full
            self.pending += 1
            gen = self.gen
        try:
            self.loop.call_soon_threadsafe(self.aq.put_nowait, (gen, piece))
        except RuntimeError:  # laço já encerrado (conexão fechada)
            pass

    def get_nowait(self):
        with self.lock:
            if not self.pending:
                raise queue.Empty
            self.gen += 1
            self.pending = 0
        raise queue.Empty  # descarta tudo de uma vez (os itens da geração antiga são ignorados)

    async def get(self):
        while True:
            gen, piece = await self.aq.get()
            with self.lock:
                if gen != self.gen:
                    continue
                self.pending = max(0, self.pending - 1)
            return piece

    def get_ready(self) -> list:
        """O que já chegou, sem esperar (junta vários pedaços num envio só)."""
        out = []
        while True:
            try:
                gen, piece = self.aq.get_nowait()
            except asyncio.QueueEmpty:
                return out
            with self.lock:
                if gen != self.gen:
                    continue
                self.pending = max(0, self.pending - 1)
            out.append(piece)
            if piece is None:
                return out


class AsyncConsumer(_Consumer):
    """Consumidor do fluxo para o laço assíncrono (ao vivo direto por WebSocket, sem decodificar)."""

    def __init__(self, loop: asyncio.AbstractEventLoop | None = None, maxsize: int = 400):
        self.q = _AsyncQueue(loop or asyncio.get_running_loop(), maxsize)
        self.resync = False


class MainStream:
    def __init__(self, camera_id: int, url: str, record: bool, label: str = "principal"):
        self.camera_id = camera_id
        self.url = url
        self.record = record
        self.label = label          # "principal" ou "extra" (nos registros)
        self.codec = ""             # h264 / hevc, lido da descrição do fluxo (PMT)
        self.folder = config.RECORDINGS_DIR / str(camera_id)
        self.proc: subprocess.Popen | None = None
        self.last_error = ""
        self.last_data = 0.0
        self.started = 0.0
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.consumers: set[_Consumer] = set()
        self.used_until = 0.0
        self._psi = b""             # PAT + PMT (descrição do fluxo)
        self._gop: list[bytes] = []  # do último quadro-chave até agora
        self._gop_size = 0
        self.key_seq = 0            # conta os quadros-chave recebidos (miniaturas sem decodificar o vídeo)
        self._key_t = 0.0           # quando chegou o último
        self._stderr: deque[str] = deque(maxlen=30)
        self.drops: deque[tuple[float, str]] = deque(maxlen=500)   # (quando, motivo) das quedas de conexão
        self.short_drops = 0        # quedas curtas seguidas
        self.audio = True           # grava o som; desligado quando o áudio da câmera impede a gravação
        # A thread só existe enquanto o fluxo é usado (gravação, ao vivo, analíticos): o fluxo extra de uma câmera
        # que ninguém assiste não ocupa thread nenhuma
        self.thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self._restart_silent = False
        self._started = False

    # ------------------------------------------------------------------ estado
    def start(self):
        if self.record:
            self.folder.mkdir(parents=True, exist_ok=True)
        self._started = True
        self._ensure_thread()

    def _ensure_thread(self):
        with self._thread_lock:
            if not self._started or self.stop_event.is_set() or not self._wanted():
                return
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True,
                                               name=f"{'main' if self.label == 'principal' else 'sub'}-{self.camera_id}")
                self.thread.start()

    def stop(self):
        self.stop_event.set()
        self._end_process()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def alive(self) -> bool:
        """Recebendo vídeo da câmera agora."""
        return self.running and time.time() - self.last_data < 5

    @property
    def recording(self) -> bool:
        return self.record and self.alive

    @property
    def unstable(self) -> bool:
        """A câmera aceita a conexão ou responde, mas o fluxo cai logo, várias vezes seguidas."""
        return self.short_drops >= SHORT_LIMIT

    def recent_drops(self, seconds: float = 3600) -> list[tuple[float, str]]:
        t = time.time() - seconds
        return [d for d in list(self.drops) if d[0] >= t]

    def _wanted(self) -> bool:
        return self.record or bool(self.consumers) or time.time() < self.used_until

    # ------------------------------------------------------------------ processo
    def _command(self) -> list[str]:
        if webcam.is_webcam(self.url):
            return webcam.command(self.url, str(self.folder / "%Y%m%d" / "%H%M%S.mp4") if self.record else None)
        cmd = [config.FFMPEG, *_ffmpeg_input_args(self.url)]
        if self.record:
            pattern = str(self.folder / "%Y%m%d" / "%H%M%S.mp4")
            cmd += [
                "-map", "0:v:0", "-c:v", "copy",
                *(["-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k"] if self.audio else ["-an"]),
                "-f", "segment", "-segment_time", str(config.SEGMENT_SECONDS),
                "-segment_atclocktime", "1", "-reset_timestamps", "1", "-strftime", "1",
                "-segment_format", "mp4",
                # MP4 fragmentado: o arquivo continua reproduzível mesmo se a gravação for interrompida
                "-segment_format_options", "movflags=+frag_keyframe+empty_moov+default_base_moof",
                pattern,
            ]
        # Cópia do vídeo para os decodificadores locais (com as configurações do vídeo em todo quadro-chave)
        cmd += ["-map", "0:v:0", "-c:v", "copy", "-bsf:v", _copy_filter(self.url),
                "-f", "mpegts", "-muxdelay", "0", "-muxpreload", "0", "-flush_packets", "1", "pipe:1"]
        return cmd

    def _make_folders(self):
        if self.record:
            for delta in (0, 86400):
                (self.folder / datetime.fromtimestamp(time.time() + delta).strftime("%Y%m%d")).mkdir(
                    parents=True, exist_ok=True)

    def _run(self):
        backoff = 2
        while not self.stop_event.is_set():
            if not self._wanted():
                with self._thread_lock:          # sai sem perder quem acabou de pedir o fluxo (_ensure_thread)
                    if not self._wanted():
                        self.thread = None
                        return
                continue
            self._make_folders()
            self._stderr.clear()
            try:
                self.proc = subprocess.Popen(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, bufsize=0, creationflags=NO_WINDOW)
            except FileNotFoundError:
                self.last_error = "FFmpeg não encontrado"
                log.error(self.last_error)
                return
            _assign_to_job(self.proc)
            self.started = time.time()
            vigia.stderr.seguir(self.proc.stderr, self._stderr)
            vigia.tarefa(self._housekeeping_tick(self.proc), 2)
            self._pump(self.proc)
            self._end_process()
            vigia.stderr.terminar(self.proc.stderr)    # a última mensagem do FFmpeg explica a queda
            with self.lock:
                self._psi, self._gop, self._gop_size = b"", [], 0
                for c in self.consumers:
                    c.resync = True
            if self.stop_event.is_set():
                break
            if not self._wanted():
                continue  # fechou por falta de uso
            if self._restart_silent:       # reabre já, sem o som: não é queda da câmera
                self._restart_silent = False
                continue
            err = [ln for ln in self._stderr if ln]
            if webcam.is_webcam(self.url) and (causa := webcam.friendly_error(err)):
                err = [causa]
            self.last_error = friendly_error(err[-1]) if err else f"FFmpeg encerrou (código {self.proc.returncode})"
            log.warning("câmera %s: fluxo %s caiu: %s", self.camera_id, self.label, self.last_error)
            self.drops.append((time.time(), self.last_error))
            self.short_drops = self.short_drops + 1 if time.time() - self.started < SHORT_RUN else 0
            backoff = 2 if time.time() - self.started > 60 else min(backoff * 2, 8)
            self.stop_event.wait(backoff)

    def _housekeeping_tick(self, proc):
        """Pastas do dia seguinte, câmera muda (sem dados) e fechamento por falta de uso, a cada 2 s na thread
        compartilhada (vigia). Encerrar o processo pode levar segundos: vai para uma thread curta."""
        state = {"idle_since": None, "day": "", "video": 0.0, "file": False}

        def tick():
            if proc.poll() is not None or self.stop_event.is_set() or proc is not self.proc:
                return False
            if self.record:
                day = datetime.fromtimestamp(time.time() + 120).strftime("%Y%m%d")
                if day != state["day"]:
                    (self.folder / day).mkdir(parents=True, exist_ok=True)
                    state["day"] = day
            ref = self.last_data if self.last_data > self.started else self.started
            if time.time() - ref > config.CAMERA_TIMEOUT_S + 15:  # conexão aberta, mas sem vídeo (padrão 25 s)
                self._stderr.append("a câmera parou de enviar vídeo")
                vigia.em_segundo_plano(self._end_process)
                return False
            if self.last_data > self.started:
                state["video"] = state["video"] or time.time()
                if time.time() - self.started > SHORT_RUN:
                    self.short_drops = 0
            if self._audio_blocks(state):
                log.warning("câmera %s: anuncia som mas não envia, e isso impedia a gravação; gravando sem som", self.camera_id)
                self.audio, self._restart_silent = False, True
                vigia.em_segundo_plano(self._end_process)
                return False
            if not self._wanted():
                state["idle_since"] = state["idle_since"] or time.time()
                if time.time() - state["idle_since"] > IDLE_STOP:
                    vigia.em_segundo_plano(self._end_process)
                    return False
            else:
                state["idle_since"] = None
            return True

        return tick

    def _audio_blocks(self, state: dict) -> bool:
        """Câmera que anuncia som e não manda: o FFmpeg espera o som para criar o arquivo, nada é gravado e, quando a
        fila enche, a conexão cai. Percebe pela falta do arquivo com o vídeo chegando."""
        if not self.record or not self.audio or state["file"] or not state["video"] or webcam.is_webcam(self.url) \
                or time.time() - state["video"] < AUDIO_WAIT:
            return False
        state["file"] = any(f.stat().st_mtime >= self.started - 1 for day in self._day_folders() for f in day.glob("*.mp4"))
        return not state["file"]

    def _day_folders(self):
        days = {datetime.fromtimestamp(t).strftime("%Y%m%d") for t in (self.started, time.time())}
        return [self.folder / d for d in days if (self.folder / d).is_dir()]

    def _end_process(self):
        proc = self.proc
        if not proc or proc.poll() is not None:
            return
        try:  # "q" pede ao FFmpeg para fechar o arquivo e a sessão corretamente
            proc.stdin.write(b"q")
            proc.stdin.flush()
            proc.wait(5)
        except Exception:  # noqa: BLE001
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass

    # ------------------------------------------------------------------ distribuição
    def _pump(self, proc):
        out = proc.stdout
        rest = b""
        parts: list[bytes] = []
        size, t_flush = 0, time.monotonic()
        while True:
            try:
                chunk = out.read(TS * 512)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            # O FFmpeg entrega pacote a pacote: junta uns 40 ms (ou 64 KB) antes de repassar
            parts.append(chunk)
            size += len(chunk)
            now = time.monotonic()
            if size < 65536 and now - t_flush < 0.04:
                continue
            data = rest + b"".join(parts)
            parts, size, t_flush = [], 0, now
            n = len(data) // TS * TS
            data, rest = data[:n], data[n:]
            if not n:
                continue
            arr = np.frombuffer(data, np.uint8).reshape(-1, TS)
            if arr[0, 0] != 0x47:  # perdeu o alinhamento: procura o próximo início de pacote
                i = data.find(b"\x47")
                rest = data[i:] if i >= 0 else b""
                continue
            self.last_data = time.time()
            self.last_error = ""
            self._dispatch(data, arr)

    def _dispatch(self, data: bytes, arr: np.ndarray):
        pid = ((arr[:, 1].astype(np.int32) & 0x1F) << 8) | arr[:, 2]
        afc = (arr[:, 3] >> 4) & 3
        key = (pid == VIDEO_PID) & ((afc & 2) != 0) & (arr[:, 4] > 0) & ((arr[:, 5] & 0x40) != 0)
        keys = np.flatnonzero(key)
        k = int(keys[-1]) * TS if keys.size else -1
        with self.lock:
            if not self._psi:
                psi = [i for i in np.flatnonzero((pid == 0) | (pid == PMT_PID))[:4]]
                pat = [i for i in psi if pid[i] == 0][:1]
                pmt = [i for i in psi if pid[i] == PMT_PID][:1]
                if pat and pmt:
                    self._psi = data[pat[0] * TS:(pat[0] + 1) * TS] + data[pmt[0] * TS:(pmt[0] + 1) * TS]
                    self.codec = pmt_codec(data[pmt[0] * TS:(pmt[0] + 1) * TS]) or self.codec
            if k >= 0:
                self._gop, self._gop_size = [data[k:]], len(data) - k
                self.key_seq += 1
                self._key_t = time.monotonic()
            elif self._gop:
                self._gop.append(data)
                self._gop_size += len(data)
                if self._gop_size > GOP_LIMIT:
                    self._gop, self._gop_size = [], 0
            for c in self.consumers:
                if c.resync:
                    if k < 0 or not self._psi:
                        continue
                    piece = self._psi + data[k:]
                    c.resync = False
                else:
                    piece = data
                try:
                    c.q.put_nowait(piece)
                except queue.Full:
                    c.resync = True  # decodificador lento: retoma no próximo quadro-chave
                    _clear(c.q)

    KEY_SETTLE = 0.5   # segundos até o quadro-chave ser dado como inteiro

    def keyframe(self, max_bytes: int = 4 << 20, min_age: float = KEY_SETTLE) -> tuple[int, bytes]:
        """Último quadro-chave como MPEG-TS (descrição + trecho desde ele), para decodificar uma imagem só.

        Espera 0,5 s depois do quadro-chave: até lá ele pode não ter chegado inteiro. (0, b"") = ainda não há."""
        with self.lock:
            if not self._psi or not self._gop or time.monotonic() - self._key_t < min_age:
                return 0, b""
            out, size = [self._psi], len(self._psi)
            for piece in self._gop:
                if size >= max_bytes:
                    break
                out.append(piece)
                size += len(piece)
            return self.key_seq, b"".join(out)

    def key_age(self) -> float | None:
        """Há quantos segundos chegou o último quadro-chave (None = ainda não chegou nenhum)."""
        with self.lock:
            return time.monotonic() - self._key_t if self._psi and self._gop else None

    def keep_open(self, seconds: float = 10):
        """Mantém a conexão com a câmera aberta mais um pouco, sem decodificar (miniaturas do painel)."""
        self.used_until = max(self.used_until, time.time() + seconds)
        self._ensure_thread()

    def subscribe(self, consumer: _Consumer | None = None) -> _Consumer:
        c = consumer or _Consumer()
        with self.lock:
            if self._psi and self._gop:
                # de uma vez só: câmeras com quadros-chave raros (H.264+/H.265+ "inteligente") têm muitos pedaços aqui e
                # quem começava a assistir ficava sem imagem até o quadro-chave seguinte
                c.q.put_nowait(b"".join([self._psi, *self._gop]))
            else:
                c.resync = True
            self.consumers.add(c)
        self._ensure_thread()
        return c

    def unsubscribe(self, c: _Consumer):
        with self.lock:
            self.consumers.discard(c)
        self.used_until = time.time() + 5
        try:
            c.q.put_nowait(None)
        except queue.Full:
            _clear(c.q)
            c.q.put_nowait(None)


def keyframe_jpeg(ts: bytes, width: int = 640, quality: int = 5) -> bytes | None:
    """Decodifica só o primeiro quadro (o quadro-chave) de um trecho MPEG-TS e devolve um JPEG pequeno."""
    if not ts:
        return None
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "mpegts", "-i", "pipe:0", "-an", "-sn",
           "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", str(quality),
           "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
    try:
        r = subprocess.run(cmd, input=ts, capture_output=True, timeout=10, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    data = r.stdout
    return data if data[:2] == b"\xff\xd8" else None


def pmt_codec(packet: bytes) -> str:
    """Codec do vídeo descrito num pacote PMT do MPEG-TS ("" se não der para saber)."""
    try:
        if len(packet) < TS or packet[0] != 0x47 or not packet[1] & 0x40:
            return ""
        i = 4
        if (packet[3] >> 4) & 2:  # campo de adaptação
            i += 1 + packet[4]
        i += 1 + packet[i]       # ponteiro da seção
        if packet[i] != 0x02:    # não é PMT
            return ""
        end = min(TS, i + 3 + (((packet[i + 1] & 0x0F) << 8) | packet[i + 2]) - 4)  # sem o CRC
        j = i + 12 + (((packet[i + 10] & 0x0F) << 8) | packet[i + 11])
        while j + 5 <= end:
            stype, pid = packet[j], ((packet[j + 1] & 0x1F) << 8) | packet[j + 2]
            if pid == VIDEO_PID or stype in STREAM_TYPES:
                return STREAM_TYPES.get(stype, "")
            j += 5 + (((packet[j + 3] & 0x0F) << 8) | packet[j + 4])
    except IndexError:
        pass
    return ""


def _clear(q: queue.Queue):
    try:
        while True:
            q.get_nowait()
    except queue.Empty:
        pass


class StreamReader(FFmpegReader):
    """Decodificador local que recebe o fluxo principal já aberto (não abre outra conexão com a câmera)."""

    def __init__(self, stream: MainStream, max_width: int = 1920, max_fps: int = 15):
        super().__init__(stream.url, max_width, max_fps)
        self.stream = stream
        self.consumer: _Consumer | None = None

    def _input_args(self) -> list[str]:
        return ["-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
                "-probesize", "2000000", "-analyzeduration", "1000000", "-f", "mpegts", "-i", "pipe:0"]

    def _stdin(self):
        return subprocess.PIPE

    def open(self) -> bool:
        self.consumer = self.stream.subscribe()
        if not super().open():
            self.stream.unsubscribe(self.consumer)
            return False
        threading.Thread(target=self._feed, args=(self.proc, self.consumer), daemon=True).start()
        return True

    def _feed(self, proc, consumer: _Consumer):
        idle = 0
        while True:
            try:
                piece = consumer.q.get(timeout=1)
            except queue.Empty:
                if proc.poll() is not None:
                    break
                idle += 1
                # A conexão com a câmera caiu e está esperando para tentar de novo: encerra este
                # decodificador para o erro aparecer logo (antes só depois de 20 s sem imagem)
                if idle >= 6 and not self.stream.running and self.stream.last_error:
                    break
                continue
            idle = 0
            if piece is None:
                break
            try:
                proc.stdin.write(piece)
                proc.stdin.flush()
            except (OSError, ValueError):
                break
        try:
            proc.stdin.close()
        except OSError:
            pass

    def _fail(self) -> None:
        super()._fail()
        if self.stream.last_error and not self.stream.alive:
            self.error = self.stream.last_error

    def close(self):
        if self.consumer:
            self.stream.unsubscribe(self.consumer)
            self.consumer = None
        super().close()
