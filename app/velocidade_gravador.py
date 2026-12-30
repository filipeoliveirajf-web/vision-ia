"""Velocidade na reprodução das gravações do DVR/NVR.

O FFmpeg não sabe pedir outra velocidade ao gravador. O protocolo (RTSP) sabe: o comando PLAY aceita o cabeçalho
"Scale". Aqui, um intermediário local fica entre o FFmpeg e o gravador, acrescenta esse cabeçalho, cuida da senha e
mede, pelo relógio do próprio vídeo, se o aparelho obedeceu.

- obedeceu: o vídeo chega acelerado e o horário mostrado vem do que foi recebido;
- não obedeceu (nem todo aparelho aceita): quem chama passa a avançar por quadros, um pedido por ponto do tempo;
- câmera lenta: funciona sempre, segurando os pacotes aqui.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import threading
import time
from collections import deque
from urllib.parse import unquote, urlsplit

from .recorder import timeout_args
from .video import FFmpegReader

SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
WARMUP = 1.5          # o começo não conta: muitos aparelhos despejam alguns segundos de uma vez
MEASURE = 4.0         # quando a medição termina
MAX_QUEUE = 32 << 20  # câmera lenta: o que espera na memória
_MD5 = lambda t: hashlib.md5(t.encode()).hexdigest()  # noqa: E731


class RelayError(OSError):
    pass


class Relay:
    """Atende uma única conexão do FFmpeg e fala com o gravador."""

    def __init__(self, url: str, speed: float):
        u = urlsplit(url)
        self.user, self.password = unquote(u.username or ""), unquote(u.password or "")
        self.remote = (u.hostname, u.port or 554)
        host = f"[{u.hostname}]" if ":" in (u.hostname or "") else u.hostname
        self.base = f"rtsp://{host}:{self.remote[1]}"
        self.speed = speed
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=1)
        self.listener.settimeout(15)
        self.local = f"rtsp://127.0.0.1:{self.listener.getsockname()[1]}"
        self.url = self.local + u.path + (f"?{u.query}" if u.query else "")
        self.error = ""
        self.scale: float | None = None       # velocidade que o gravador disse que usou
        self._server = self._client = None
        self._closed = False
        self._send_lock = threading.Lock()
        self._pending: dict[str, tuple[str, str, bytes, bytes, bool]] = {}
        self._challenge = ""
        self._nc = 0
        # medição (relógio do vídeo: 90.000 por segundo)
        self._last_ts: int | None = None
        self._first = 0.0
        self.received = 0.0                   # segundos de gravação recebidos
        self.delivered = 0.0                  # segundos de gravação entregues ao FFmpeg
        self._mark: tuple[float, float] | None = None
        self.ratio: float | None = None
        self._queue: deque[tuple[float, bytes]] = deque()
        self._queued = 0
        self._cond = threading.Condition()

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="gravador-velocidade").start()

    # ------------------------------------------------------------------ resultado
    @property
    def verdict(self) -> str:
        """medindo | ok | ignorado"""
        if self.speed <= 1:
            return "ok"
        if self.ratio is None:
            return "medindo"
        return "ok" if self.ratio >= 0.6 * self.speed or self._scaled() else "ignorado"

    def _scaled(self) -> bool:
        return self.scale is not None and abs(self.scale - self.speed) < 0.01 * self.speed

    def elapsed(self) -> float:
        """Segundos de gravação já mostrados."""
        if not self._first:
            return 0.0
        # o aparelho confirmou a velocidade e "comprimiu" o relógio do vídeo: vale o tempo de parede
        if self.speed > 1 and self._scaled() and (self.ratio is None or self.ratio < 0.6 * self.speed):
            return (time.monotonic() - self._first) * self.speed
        return self.delivered

    # ------------------------------------------------------------------ conexão
    def _run(self):
        try:
            self._client, _ = self.listener.accept()
            self._client.settimeout(None)
            self._server = socket.create_connection(self.remote, 8)
            self._server.settimeout(20)
            for target in (self._requests, self._deliver):
                threading.Thread(target=target, daemon=True, name="gravador-velocidade").start()
            self._responses()
        except (OSError, ValueError) as e:
            if not self._closed:
                self.error = str(e)
        finally:
            with self._cond:
                self._queue.append((self.received, b""))   # fim: entrega o que falta e fecha
                self._cond.notify_all()
            if self._client is None or self._server is None:
                self.close()

    def close(self):
        self._closed = True
        with self._cond:
            self._cond.notify_all()
        for s in (self._client, self._server, self.listener):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()

    # ------------------------------------------------------------------ FFmpeg -> gravador
    @staticmethod
    def _read_message(f, first: bytes) -> tuple[bytes, bytes]:
        head = first
        while not head.endswith(b"\r\n\r\n"):
            line = f.readline(65536)
            if not line or len(head) > 1 << 20:
                raise RelayError("conexão encerrada")
            head += line
        m = re.search(rb"(?im)^content-length:\s*(\d+)", head)
        body = f.read(int(m.group(1))) if m else b""
        return head, body

    def _requests(self):
        f = self._client.makefile("rb")
        try:
            while True:
                b = f.read(1)
                if not b:
                    break
                if b == b"$":              # relatórios de recepção (RTCP)
                    h = f.read(3)
                    self._send(b + h + f.read(int.from_bytes(h[1:3], "big")))
                    continue
                if b in b"\r\n":
                    continue
                head, body = self._read_message(f, b)
                head = head.replace(self.local.encode(), self.base.encode())
                method, uri = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[:2]
                if method == "PLAY" and self.speed > 1:
                    head = head[:-2] + f"Scale: {self.speed:.3f}\r\n\r\n".encode()
                cseq = re.search(rb"(?im)^cseq:\s*(\d+)", head)
                self._request(cseq.group(1).decode() if cseq else "", method, uri, head, body, False)
        except (OSError, ValueError):
            pass
        finally:
            if self._server is not None and not self._closed:
                try:
                    self._server.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _request(self, cseq, method, uri, head, body, retried):
        self._pending[cseq] = (method, uri, head, body, retried)
        auth = self._authorization(method, uri)
        self._send((head[:-2] + f"Authorization: {auth}\r\n\r\n".encode() if auth else head) + body)

    def _send(self, data: bytes):
        with self._send_lock:
            self._server.sendall(data)

    def _authorization(self, method: str, uri: str) -> str:
        import base64

        c = self._challenge
        if not c:
            return ""
        if c.lower().startswith("basic"):
            return "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        p = {k.lower(): a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', c)}
        realm, nonce = p.get("realm", ""), p.get("nonce", "")
        ha1, ha2 = _MD5(f"{self.user}:{realm}:{self.password}"), _MD5(f"{method}:{uri}")
        out = f'Digest username="{self.user}", realm="{realm}", nonce="{nonce}", uri="{uri}"'
        if "auth" in [q.strip() for q in p.get("qop", "").split(",")]:
            self._nc += 1
            nc, cn = f"{self._nc:08x}", os.urandom(8).hex()
            out += f', response="{_MD5(f"{ha1}:{nonce}:{nc}:{cn}:auth:{ha2}")}", qop=auth, nc={nc}, cnonce="{cn}"'
        else:
            out += f', response="{_MD5(f"{ha1}:{nonce}:{ha2}")}"'
        return out + (f', opaque="{p["opaque"]}"' if "opaque" in p else "")

    # ------------------------------------------------------------------ gravador -> FFmpeg
    def _responses(self):
        f = self._server.makefile("rb", buffering=1 << 16)
        while True:
            b = f.read(1)
            if not b:
                return
            if b == b"$":
                h = f.read(3)
                payload = f.read(int.from_bytes(h[1:3], "big"))
                if h[0] == 0 and len(payload) >= 12:      # só o vídeo é pedido: canal 0
                    self._measure(int.from_bytes(payload[4:8], "big"))
                self._put(b + h + payload)
                continue
            if b != b"R":                                  # sobra entre mensagens
                continue
            head, body = self._read_message(f, b)
            cseq = re.search(rb"(?im)^cseq:\s*(\d+)", head)
            req = self._pending.pop(cseq.group(1).decode() if cseq else "", None)
            status = head.split(b" ", 2)[1:2]
            if status == [b"401"] and req and not req[4] and self.user:
                found = [c.strip() for c in re.findall(r"(?im)^www-authenticate:\s*(.+)$", head.decode("latin-1"))]
                self._challenge = next((c for c in found if c.lower().startswith("digest")), found[0] if found else "")
                if self._challenge:
                    self._request(cseq.group(1).decode(), *req[:4], True)
                    continue
            if req and req[0] == "PLAY":
                m = re.search(rb"(?im)^scale:\s*(-?[\d.]+)", head)
                self.scale = float(m.group(1)) if m else None
            self._put(head + body)

    def _measure(self, ts: int):
        now = time.monotonic()
        if self._last_ts is None:
            self._first = now
        else:
            d = (ts - self._last_ts) & 0xFFFFFFFF
            if 0 < d < 90000 * 10:             # saltos maiores: emenda de arquivos ou relógio reiniciado
                self.received += d / 90000
        self._last_ts = ts
        if self.ratio is None:
            wall = now - self._first
            if self._mark is None and wall >= WARMUP:
                self._mark = (wall, self.received)
            elif self._mark and wall >= MEASURE:
                self.ratio = (self.received - self._mark[1]) / (wall - self._mark[0])

    def _put(self, data: bytes):
        with self._cond:
            while self._queued > MAX_QUEUE and not self._closed:
                self._cond.wait(1)
            self._queue.append((self.received, data))
            self._queued += len(data)
            self._cond.notify_all()

    def _deliver(self):
        """Entrega no ritmo pedido: nem mais rápido (aparelho que despeja tudo) nem, na câmera lenta, em tempo real."""
        try:
            while True:
                with self._cond:
                    while not self._queue and not self._closed:
                        self._cond.wait(1)
                    if self._closed:
                        return
                    pos, data = self._queue.popleft()
                    self._queued -= len(data)
                    self._cond.notify_all()
                if self._first:
                    wait = self._first + pos / self.speed - time.monotonic()
                    while wait > 0 and not self._closed:
                        time.sleep(min(wait, 0.5))
                        wait = self._first + pos / self.speed - time.monotonic()
                if not data:
                    break
                self._client.sendall(data)
                self.delivered = pos
        except OSError:
            pass
        self.close()


class SpeedReader(FFmpegReader):
    """Leitor da gravação do gravador em outra velocidade."""

    def __init__(self, url: str, speed: float):
        self.relay = Relay(url, speed)
        super().__init__(self.relay.url)

    def _input_args(self) -> list[str]:
        # o horário de chegada comanda: a velocidade já foi aplicada antes do FFmpeg
        return ["-hide_banner", "-loglevel", "error", *timeout_args(self.url), "-analyzeduration", "1000000",
                "-probesize", "500000", "-allowed_media_types", "video", "-use_wallclock_as_timestamps", "1",
                "-i", self.url]

    def open(self) -> bool:
        self.relay.start()
        return super().open()

    def close(self):
        try:
            super().close()
        finally:
            self.relay.close()


def grab(url: str):
    """Um quadro só (avanço por quadros). Devolve (imagem ou None, erro)."""
    r = FFmpegReader(url)
    try:
        if not r.open():
            return None, r.error
        return r.read(), r.error
    finally:
        r.close()
