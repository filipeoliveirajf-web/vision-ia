"""Quantos estão no local agora: a quantidade que o detector vê neste momento, nunca a soma de quem passou (para somar
entradas e saídas existe a linha de contagem)."""
from __future__ import annotations

import statistics
import time
from collections import deque

WINDOW_S = 1.5       # uma análise que falha (pessoa virada ou borrada) não derruba o número
SURE = 0.6           # visto com esta confiança já conta e aparece na primeira análise


class Presence:
    """Mediana das últimas análises, por chave (tipo de objeto ou área)."""

    def __init__(self):
        self._seen: dict[str, deque[tuple[float, int]]] = {}

    def add(self, key: str, n: int, now: float | None = None) -> int:
        now = now or time.time()
        q = self._seen.setdefault(key, deque(maxlen=60))
        q.append((now, n))
        while now - q[0][0] > WINDOW_S:
            q.popleft()
        return int(statistics.median_high(v for _, v in q))

    def drop(self, key: str):
        self._seen.pop(key, None)

    def clear(self):
        self._seen.clear()


def visible(tracks) -> list:
    """Objetos desta análise que aparecem na tela e entram na quantidade."""
    return [t for t in tracks if t.confirmed or t.score >= SURE]
