"""Gravador RTSP simulado para os testes de velocidade: serve um vídeo H.264 com senha Digest.

modo: "obedece" (envia mais rápido, relógio original), "comprime" (confirma o Scale e comprime o relógio do vídeo),
"ignora" (sempre 1x) ou "recusa" (erro no PLAY com Scale)."""
import hashlib
import re
import socket
import subprocess
import threading
import time

FPS = 10


def _nals(data: bytes):
    out = [p.rstrip(b"\0") for p in re.split(b"\0\0\1", data)[1:]]
    return [n for n in out if n]


def video(ffmpeg: str, seconds: int, gop: int = 10) -> list[list[bytes]]:
    """Quadros (listas de NAL) de um vídeo de teste."""
    raw = subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size=160x120:rate={FPS}", "-t", str(seconds),
                          "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-bf", "0", "-g", str(gop), "-sc_threshold", "0",
                          "-bsf:v", "dump_extra", "-f", "h264", "-"], capture_output=True, check=True).stdout
    frames, cur = [], []
    for n in _nals(raw):
        cur.append(n)
        if n[0] & 31 in (1, 5):
            frames.append(cur)
            cur = []
    return frames


class GravadorFalso:
    def __init__(self, frames, modo, user="admin", password="Senh@123"):
        self.frames, self.modo, self.user, self.password = frames, modo, user, password
        self.pedidos: list[tuple[str, str | None]] = []     # (starttime, scale) de cada PLAY
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.closed = True
        self.sock.close()

    def _accept(self):
        while not self.closed:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _auth_ok(self, method, head):
        m = re.search(r'(?im)^authorization: digest .*?uri="([^"]*)".*?response="(\w+)"', head)
        if not m or not m.group(1).startswith(f"rtsp://127.0.0.1:{self.port}/"):
            return False
        md5 = lambda t: hashlib.md5(t.encode()).hexdigest()  # noqa: E731
        return m.group(2) == md5(f"{md5(f'{self.user}:DVR:{self.password}')}:n0nce:{md5(f'{method}:{m.group(1)}')}")

    def _serve(self, c):
        f = c.makefile("rb")
        try:
            while True:
                b = f.read(1)
                if not b:
                    return
                if b == b"$":
                    h = f.read(3)
                    f.read(int.from_bytes(h[1:], "big"))
                    continue
                head = b
                while not head.endswith(b"\r\n\r\n"):
                    line = f.readline()
                    if not line:
                        return
                    head += line
                head = head.decode()
                method, uri = head.split(" ")[:2]
                cseq = re.search(r"(?im)^cseq: *(\d+)", head).group(1)

                def reply(code="200 OK", extra="", body=""):
                    c.sendall(f"RTSP/1.0 {code}\r\nCSeq: {cseq}\r\nSession: 77\r\n{extra}"
                              f"{f'Content-Length: {len(body)}{chr(13)}{chr(10)}' if body else ''}\r\n{body}".encode())
                if method == "OPTIONS":
                    reply(extra="Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n")
                elif not self._auth_ok(method, head):
                    reply("401 Unauthorized", 'WWW-Authenticate: Digest realm="DVR", nonce="n0nce"\r\n')
                elif method == "DESCRIBE":
                    reply(extra=f"Content-Type: application/sdp\r\nContent-Base: {uri}/\r\n",
                          body="v=0\r\no=- 0 0 IN IP4 0.0.0.0\r\ns=DVR\r\nt=0 0\r\nm=video 0 RTP/AVP 96\r\n"
                               "a=rtpmap:96 H264/90000\r\na=control:trackID=0\r\nm=audio 0 RTP/AVP 8\r\na=control:trackID=1\r\n")
                elif method == "SETUP":
                    reply(extra="Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n")
                elif method == "PLAY":
                    m = re.search(r"(?im)^scale: *([\d.]+)", head)
                    ini = re.search(r"starttime=(\w+)", uri)
                    self.pedidos.append((ini.group(1) if ini else "", m and m.group(1)))
                    if m and self.modo == "recusa":
                        reply("457 Invalid Range")
                        continue
                    n = float(m.group(1)) if m and self.modo != "ignora" else 1.0
                    reply(extra=f"Scale: {n:.3f}\r\n" if m and self.modo == "comprime" else "")
                    threading.Thread(target=self._play, args=(c, n), daemon=True).start()
                elif method == "TEARDOWN":
                    reply()
                    return
        except OSError:
            pass
        finally:
            c.close()

    def _play(self, c, n):
        seq, t0 = 0, time.monotonic()
        try:
            for i, nals in enumerate(self.frames):
                due = t0 + i / FPS / n
                time.sleep(max(0, due - time.monotonic()))
                ts = int(i * 90000 / FPS / (n if self.modo == "comprime" else 1))
                parts = []
                for nal in nals:
                    if len(nal) <= 1300:
                        parts.append(nal)
                        continue
                    for o in range(1, len(nal), 1300):
                        fim = o + 1300 >= len(nal)
                        parts.append(bytes([nal[0] & 0xE0 | 28, nal[0] & 31 | (0x80 if o == 1 else 0) | (0x40 if fim else 0)])
                                     + nal[o:o + 1300])
                for k, p in enumerate(parts):
                    seq = (seq + 1) & 0xFFFF
                    pkt = bytes([0x80, 96 | (0x80 if k == len(parts) - 1 else 0)]) + seq.to_bytes(2, "big") \
                        + ts.to_bytes(4, "big") + b"\0\0\0\7" + p
                    c.sendall(b"$\0" + len(pkt).to_bytes(2, "big") + pkt)
        except OSError:
            pass
