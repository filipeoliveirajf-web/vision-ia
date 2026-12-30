"""Junta as leituras da mesma placa: o farol, o ângulo ou a sujeira fazem o mesmo carro ser lido de dois jeitos em
segundos (GUM2720 e GLW2720), e cada leitura virava um registro.

Mesma câmera, até WINDOW_S segundos e até MAX_DIFF caracteres diferentes: é o mesmo carro, e vale a leitura mais forte.
As outras ficam guardadas no registro e também são achadas na busca, então nada se perde se eram dois carros. Ficam
separadas:
- duas placas cadastradas (listas de liberação, monitoramento ou bloqueio);
- placas vistas ao mesmo tempo em lugares diferentes da imagem;
- uma placa lida duas vezes ou mais que para, seguida de outra também lida duas vezes ou mais (carros em fila de uma
  frota, com placas quase iguais). A mesma placa lida de dois jeitos alterna.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

WINDOW_S = 10.0
MAX_DIFF = 2
KNOWN_BONUS = 100.0     # placa cadastrada ganha de qualquer leitura parecida


def similar(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= MAX_DIFF


@dataclass
class Reading:
    score: float = 0.0
    count: int = 0
    first: float = 0.0
    last: float = 0.0
    known: bool = False


@dataclass
class Group:
    texts: dict[str, Reading] = field(default_factory=dict)
    logged: str | None = None        # placa do registro deste carro
    created: bool = False            # o registro nasceu neste grupo (pode mudar de placa)
    last: float = 0.0
    box: np.ndarray | None = None

    def best(self) -> str:
        return max(self.texts, key=lambda t: self.texts[t].score + KNOWN_BONUS * self.texts[t].known)


def _apart(a, b) -> bool:
    """Caixas sem nenhuma sobreposição."""
    return a is not None and b is not None and bool(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


class Grouper:
    """Leituras recentes de uma câmera."""

    def __init__(self):
        self.groups: list[Group] = []

    def add(self, text: str, conf: float, box, now: float, known: bool = False) -> Group:
        self.groups = [g for g in self.groups if now - g.last <= WINDOW_S]
        box = None if box is None else np.asarray(box, float)
        g = next((g for g in self.groups if text in g.texts), None)
        if g is None:
            g = next((g for g in self.groups if self._same_car(g, text, box, now, known)), None)
        if g is None:
            g = Group()
            self.groups.append(g)
        r = g.texts.setdefault(text, Reading(first=now))
        r.score, r.count, r.last, r.known = r.score + conf, r.count + 1, now, r.known or known
        g.last, g.box = now, box
        return self._split(g, text)

    @staticmethod
    def _same_car(g: Group, text: str, box, now: float, known: bool) -> bool:
        if not similar(text, g.best()):
            return False
        if known and any(r.known for r in g.texts.values()):
            return False
        return not (now - g.last < 0.3 and _apart(box, g.box))

    def _split(self, g: Group, text: str) -> Group:
        """Duas leituras seguidas de uma placa nova, depois que a outra (também lida duas vezes) parou: outro carro."""
        r = g.texts[text]
        rest = [o for t, o in g.texts.items() if t != text]
        if text == g.logged or r.count < 2 or not rest or max(o.count for o in rest) < 2 \
                or any(o.last >= r.first for o in rest):
            return g
        del g.texts[text]
        new = Group({text: r}, None, False, g.last, g.box)
        g.last = max(o.last for o in rest)
        self.groups.append(new)
        return new

    def group_of(self, text: str) -> Group | None:
        return next((g for g in self.groups if text in g.texts), None)
