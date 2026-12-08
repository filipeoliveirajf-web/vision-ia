"""Motor de inferência compartilhado: fila única, lotes e várias sessões em paralelo.

Antes cada modelo tinha uma única sessão protegida por uma trava: com muitas câmeras, as análises
esperavam umas pelas outras e a placa de vídeo ficava ociosa entre um pedido e outro.

Agora cada câmera entrega a imagem já preparada para a fila do modelo e espera o resultado.
Cada "trabalhador" (uma sessão do ONNX Runtime) pega da fila tudo o que estiver esperando,
até o tamanho máximo do lote, e roda de uma vez. Assim:
- na placa de vídeo, várias câmeras são processadas numa só chamada (muito mais rápido);
- no processador, várias sessões menores rodam em paralelo (rende mais que uma sessão grande);
- com várias placas de vídeo, os trabalhadores são divididos entre elas.
Quando a fila cresce (servidor no limite), cada câmera simplesmente analisa menos quadros por
segundo, por igual; nada trava e nada se acumula.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

log = logging.getLogger("vms.ai")


class _Job:
    __slots__ = ("blob", "done", "result", "error", "t_in", "cancelled")

    def __init__(self, blob: np.ndarray):
        self.blob = blob
        self.done = threading.Event()
        self.result = None
        self.error: BaseException | None = None
        self.t_in = time.monotonic()
        self.cancelled = False


class BatchEngine:
    """Fila de inferência de um modelo.

    make_session(i) cria a sessão do trabalhador i. run_batch(sess, lote) roda o lote e devolve
    uma lista com o resultado de cada item. Com batched=False cada item roda sozinho
    (modelos que não aceitam lote), mas os trabalhadores continuam em paralelo.
    """

    def __init__(self, name: str, make_session: Callable[[int], object],
                 run_batch: Callable[[object, np.ndarray], list], workers: int = 1,
                 max_batch: int = 1, batched: bool = True):
        self.name = name
        self.workers = max(1, workers)
        self.max_batch = max(1, max_batch if batched else 1)
        self.run_batch = run_batch
        self.q: queue.Queue[_Job] = queue.Queue()
        self.sessions = [make_session(i) for i in range(self.workers)]
        self._lock = threading.Lock()
        self._done: deque[tuple[float, int, float, float]] = deque(maxlen=4000)  # fim, itens, ocupado, espera
        self._busy_since: dict[int, float] = {}
        self._stop = False
        self._threads = [threading.Thread(target=self._loop, args=(i,), name=f"ia-{name}-{i}", daemon=True)
                         for i in range(self.workers)]
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------------ uso
    def infer(self, blob: np.ndarray, timeout: float = 120.0):
        """blob com 1 item (1, ...). Bloqueia até o resultado desse item.

        Com o servidor no limite a espera cresce (cada câmera analisa menos vezes por segundo), mas
        nunca se acumula trabalho: cada câmera tem no máximo um pedido na fila.
        """
        job = _Job(blob)
        self.q.put(job)
        if not job.done.wait(timeout):
            job.cancelled = True  # o trabalhador descarta em vez de gastar tempo com ele
            raise TimeoutError(f"IA ({self.name}) não respondeu em {timeout:.0f}s")
        if job.error is not None:
            raise job.error
        return job.result

    def close(self):
        self._stop = True
        for _ in self._threads:
            self.q.put(None)  # type: ignore[arg-type]

    # ------------------------------------------------------------------ trabalhadores
    def _loop(self, idx: int):
        sess = self.sessions[idx]
        while not self._stop:
            job = self.q.get()
            if job is None:
                break
            if job.cancelled:
                continue
            jobs = [job]
            # Junta no mesmo lote tudo o que já está esperando (sem esperar por mais)
            while len(jobs) < self.max_batch:
                try:
                    nxt = self.q.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self._stop = True
                    break
                if nxt.cancelled:
                    continue
                if nxt.blob.shape[1:] != job.blob.shape[1:]:
                    self.q.put(nxt)  # tamanho diferente (outro modelo de entrada): fica para depois
                    break
                jobs.append(nxt)
            t0 = time.monotonic()
            self._busy_since[idx] = t0
            try:
                blob = jobs[0].blob if len(jobs) == 1 else np.concatenate([j.blob for j in jobs])
                results = self.run_batch(sess, blob)
                for j, r in zip(jobs, results):
                    j.result = r
            except BaseException as e:  # noqa: BLE001 - o erro volta para quem pediu
                for j in jobs:
                    j.error = e
            t1 = time.monotonic()
            self._busy_since.pop(idx, None)
            wait = sum(t0 - j.t_in for j in jobs) / len(jobs)
            with self._lock:
                self._done.append((t1, len(jobs), t1 - t0, wait))
            for j in jobs:
                j.done.set()

    # ------------------------------------------------------------------ medições
    def metrics(self, window: float = 10.0) -> dict:
        now = time.monotonic()
        with self._lock:
            recent = [d for d in self._done if now - d[0] <= window]
        items = sum(d[1] for d in recent)
        busy = sum(d[2] for d in recent)
        # Trabalho em andamento também conta como ocupado
        busy += sum(now - t for t in list(self._busy_since.values()))
        span = window
        if recent:
            span = min(window, max(1.0, now - min(d[0] - d[2] for d in recent)))
        return {
            "name": self.name,
            "workers": self.workers,
            "max_batch": self.max_batch,
            "per_second": round(items / span, 1),
            "avg_batch": round(items / len(recent), 2) if recent else 0.0,
            "avg_ms": round(busy / len(recent) * 1000, 1) if recent else 0.0,
            "wait_ms": round(sum(d[3] * d[1] for d in recent) / items * 1000, 1) if items else 0.0,
            "queue": self.q.qsize(),
            # Fração do tempo em que os trabalhadores estiveram ocupados (1.0 = no limite)
            "utilization": round(min(1.0, busy / (span * self.workers)), 3),
        }


class Pool:
    """Conjunto de objetos não compartilháveis (ex.: leitor de placas): cada uso pega um livre."""

    def __init__(self, name: str, items: list):
        self.name = name
        self.items = items
        self.free: queue.Queue = queue.Queue()
        for it in items:
            self.free.put(it)
        self._lock = threading.Lock()
        self._done: deque[tuple[float, float]] = deque(maxlen=2000)

    def use(self, fn: Callable):
        item = self.free.get()
        t0 = time.monotonic()
        try:
            return fn(item)
        finally:
            t1 = time.monotonic()
            self.free.put(item)
            with self._lock:
                self._done.append((t1, t1 - t0))

    def metrics(self, window: float = 10.0) -> dict:
        now = time.monotonic()
        with self._lock:
            recent = [d for d in self._done if now - d[0] <= window]
        busy = sum(d[1] for d in recent)
        return {
            "name": self.name,
            "workers": len(self.items),
            "per_second": round(len(recent) / window, 1),
            "avg_ms": round(busy / len(recent) * 1000, 1) if recent else 0.0,
            "utilization": round(min(1.0, busy / (window * len(self.items))), 3),
        }
