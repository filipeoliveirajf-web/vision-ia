"""Uma thread para as verificações periódicas e outra para as mensagens de erro de todos os FFmpeg das câmeras.

Antes, cada processo FFmpeg tinha duas threads só para isso: uma lendo as mensagens de erro (stderr) e outra
acordando a cada 1 ou 2 s para conferir se a câmera ainda manda vídeo. Com 128 câmeras eram ~870 threads no
servidor, quase todas dormindo. Aqui:

- `tarefa(fn, intervalo)`: `fn()` roda na thread "vigia-cameras" a cada `intervalo` segundos até devolver False.
  Precisa ser rápida e não esperar nada (o que pode demorar, como encerrar um processo, vai para uma thread curta).
- `stderr.seguir(pipe, linhas)`: as linhas do stderr vão para o deque `linhas` (thread "vigia-stderr").
  No Windows, os pipes são conferidos com PeekNamedPipe a cada 0,1 s (só se lê o que já chegou, nunca trava);
  nos outros sistemas, `selectors`. `stderr.terminar(pipe)` lê o que sobrou depois que o processo fechou, para a
  última mensagem de erro estar disponível na hora de explicar por que a câmera caiu.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque

log = logging.getLogger("vision-ia")

_WINDOWS = os.name == "nt"


# ---------------------------------------------------------------------- tarefas periódicas
class _Tarefas:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[int, list] = {}      # id -> [fn, intervalo, próxima]
        self._seq = 0
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    def __len__(self) -> int:
        return len(self._items)

    def add(self, fn, interval: float) -> int:
        with self._lock:
            self._seq += 1
            self._items[self._seq] = [fn, float(interval), time.monotonic() + interval]
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="vigia-cameras", daemon=True)
                self._thread.start()
            return self._seq

    def cancel(self, tid: int) -> None:
        with self._lock:
            self._items.pop(tid, None)

    def _loop(self):
        while True:
            now = time.monotonic()
            with self._lock:
                due = [(tid, it) for tid, it in self._items.items() if it[2] <= now]
                nxt = min((it[2] for it in self._items.values()), default=now + 1.0)
            for tid, it in due:
                with self._lock:
                    if tid not in self._items:   # cancelada depois de entrar na lista desta volta: não roda mais
                        continue
                try:
                    keep = it[0]() is not False
                except Exception:  # noqa: BLE001 — uma verificação com defeito não para as outras
                    log.exception("verificação periódica")
                    keep = True
                with self._lock:
                    if tid in self._items:
                        if keep:
                            it[2] = max(it[2] + it[1], time.monotonic())
                        else:
                            del self._items[tid]
            time.sleep(min(0.5, max(0.05, nxt - time.monotonic())))


_tarefas = _Tarefas()


def tarefa(fn, interval: float) -> int:
    """Roda fn() a cada `interval` segundos na thread compartilhada até fn devolver False."""
    return _tarefas.add(fn, interval)


def cancelar(tid: int) -> None:
    _tarefas.cancel(tid)


def em_segundo_plano(fn, *args) -> None:
    """Para o que pode demorar (ex.: esperar um processo fechar): não segura a thread compartilhada."""
    threading.Thread(target=fn, args=args, daemon=True, name="vigia-acao").start()


# ---------------------------------------------------------------------- mensagens de erro (stderr)
class _Entrada:
    __slots__ = ("pipe", "fd", "handle", "linhas", "resto", "lock", "fim")

    def __init__(self, pipe, linhas: deque):
        self.pipe = pipe
        self.fd = pipe.fileno()
        self.handle = None
        self.linhas = linhas
        self.resto = b""
        self.lock = threading.Lock()
        self.fim = False

    def receber(self, data: bytes) -> None:
        buf = self.resto + data
        *completas, self.resto = buf.split(b"\n")
        if len(self.resto) > 8192:          # linha sem fim (não deveria acontecer): não acumula memória
            completas.append(self.resto)
            self.resto = b""
        for ln in completas:
            text = ln.decode(errors="ignore").strip().strip("\r").strip()
            if text:
                self.linhas.append(text)

    def encerrar(self) -> None:
        if self.resto:
            self.receber(b"\n")
        self.fim = True
        try:
            self.pipe.close()
        except OSError:
            pass


class _Stderr:
    INTERVALO_WINDOWS = 0.1

    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[int, _Entrada] = {}     # id(pipe) -> entrada
        self._thread: threading.Thread | None = None
        self._sel = None
        if not _WINDOWS:
            import selectors

            self._sel = selectors.DefaultSelector()
            self._rpipe, self._wpipe = os.pipe()     # acorda o select quando entra um pipe novo
            os.set_blocking(self._rpipe, False)
            self._sel.register(self._rpipe, 1, None)
        else:
            import ctypes
            import msvcrt
            from ctypes import wintypes

            self._msvcrt = msvcrt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._peek = k32.PeekNamedPipe
            self._peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                   ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
            self._peek.restype = wintypes.BOOL
            self._dword = wintypes.DWORD

    def __len__(self) -> int:
        return len(self._items)

    def seguir(self, pipe, linhas: deque) -> None:
        if pipe is None:
            return
        e = _Entrada(pipe, linhas)
        if _WINDOWS:
            e.handle = self._msvcrt.get_osfhandle(e.fd)
        else:
            os.set_blocking(e.fd, False)
        with self._lock:
            self._items[id(pipe)] = e
            if not _WINDOWS:
                self._sel.register(e.fd, 1, e)
                os.write(self._wpipe, b"x")
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="vigia-stderr", daemon=True)
                self._thread.start()

    def _tirar(self, e: _Entrada) -> None:
        with self._lock:
            if self._items.get(id(e.pipe)) is e:
                del self._items[id(e.pipe)]
                if not _WINDOWS:
                    try:
                        self._sel.unregister(e.fd)
                    except (KeyError, ValueError, OSError):
                        pass

    # leitura sem travar: devolve False quando o pipe terminou
    def _ler(self, e: _Entrada) -> bool:
        if _WINDOWS:
            n = self._dword(0)
            if not self._peek(e.handle, None, 0, None, n, None):
                return False                          # escritor fechou e não sobrou nada (ERROR_BROKEN_PIPE)
            if n.value:
                e.receber(os.read(e.fd, n.value))
            return True
        for _ in range(16):
            try:
                data = os.read(e.fd, 65536)
            except BlockingIOError:
                return True
            except OSError:
                return False
            if not data:
                return False
            e.receber(data)
        return True

    def _passar(self, e: _Entrada) -> None:
        with e.lock:
            if e.fim:
                return
            try:
                vivo = self._ler(e)
            except (OSError, ValueError):
                vivo = False
            if not vivo:
                self._tirar(e)
                e.encerrar()

    def _loop(self):
        while True:
            if _WINDOWS:
                with self._lock:
                    itens = list(self._items.values())
                for e in itens:
                    self._passar(e)
                time.sleep(self.INTERVALO_WINDOWS)
                continue
            try:
                eventos = self._sel.select(timeout=1.0)
            except OSError:
                time.sleep(0.1)
                continue
            for key, _ in eventos:
                if key.data is None:
                    try:
                        while os.read(self._rpipe, 4096):
                            pass
                    except BlockingIOError:
                        pass
                    continue
                self._passar(key.data)

    def terminar(self, pipe, espera: float = 1.0) -> None:
        """O processo terminou (ou está terminando): lê o que sobrou do stderr agora, até `espera` segundos."""
        if pipe is None:
            return
        with self._lock:
            e = self._items.get(id(pipe))
        if e is None:
            return
        fim = time.monotonic() + espera
        while time.monotonic() < fim:
            self._passar(e)
            if e.fim:
                return
            time.sleep(0.02)


stderr = _Stderr()


def contagem() -> dict:
    """Para o diagnóstico: quantas verificações e quantos stderr estão sendo acompanhados."""
    return {"tarefas": len(_tarefas), "stderr": len(stderr)}
