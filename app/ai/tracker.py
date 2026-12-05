"""Rastreamento simples de objetos entre quadros (associação por sobreposição)."""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

import numpy as np

from .detector import Detection

_ids = itertools.count(1)


@dataclass
class Track:
    id: int
    label: str
    box: np.ndarray
    score: float
    first_seen: float
    last_seen: float
    history: list[tuple[float, float]] = field(default_factory=list)  # pontos de referência (normalizados)
    hits: int = 1
    missed: int = 0
    # Estado usado pelos analíticos
    zones_inside: dict[str, float] = field(default_factory=dict)  # id da área -> momento de entrada
    zones_alerted: set[str] = field(default_factory=set)
    plate: str | None = None
    plate_conf: float = 0.0
    plate_reported: bool = False
    face_name: str | None = None
    face_score: float = 0.0
    face_attempts: int = 0
    face_reported: bool = False
    # Estatísticas do painel (contagem por hora e mapa de calor)
    stat_counted: bool = False
    heat_cell: tuple[int, int] | None = None

    @property
    def confirmed(self) -> bool:
        return self.hits >= 2


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0])
    y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2])
    y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = (x2 - x1).clip(0) * (y2 - y1).clip(0)
    area_a = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    area_b = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (area_a[:, None] + area_b[None, :] - inter + 1e-9)


class Tracker:
    def __init__(self, max_missed: int = 8, min_iou: float = 0.2):
        self.tracks: list[Track] = []
        self.max_missed = max_missed
        self.min_iou = min_iou

    def update(self, detections: list[Detection], frame_w: int, frame_h: int) -> list[Track]:
        now = time.time()
        det_boxes = np.array([d.box for d in detections]) if detections else np.zeros((0, 4))
        trk_boxes = np.array([t.box for t in self.tracks]) if self.tracks else np.zeros((0, 4))
        iou = iou_matrix(trk_boxes, det_boxes)
        if iou.size:
            # Com poucas análises por segundo o objeto anda muito entre quadros e a sobreposição cai.
            # Complementa com a distância entre centros, relativa ao tamanho do objeto.
            tc = (trk_boxes[:, :2] + trk_boxes[:, 2:]) / 2
            dc = (det_boxes[:, :2] + det_boxes[:, 2:]) / 2
            size = np.maximum(trk_boxes[:, 2] - trk_boxes[:, 0], trk_boxes[:, 3] - trk_boxes[:, 1])[:, None]
            dist = np.linalg.norm(tc[:, None, :] - dc[None, :, :], axis=2) / (size + 1e-9)
            proximity = (1 - dist / 1.5).clip(0) * 0.6
            iou = np.maximum(iou, proximity)

        # Objetos de classes diferentes nunca se associam (carro e moto contam como veículo)
        for ti, t in enumerate(self.tracks):
            for di, d in enumerate(detections):
                if _group(t.label) != _group(d.label):
                    iou[ti, di] = 0

        matched_t, matched_d = set(), set()
        if iou.size:
            for flat in np.argsort(-iou, axis=None):
                ti, di = np.unravel_index(flat, iou.shape)
                if iou[ti, di] < self.min_iou:
                    break
                if ti in matched_t or di in matched_d:
                    continue
                matched_t.add(ti)
                matched_d.add(di)
                t, d = self.tracks[ti], detections[di]
                t.box = 0.3 * t.box + 0.7 * d.box
                t.score = d.score
                t.label = d.label if d.score > 0.5 else t.label
                t.last_seen = now
                t.hits += 1
                t.missed = 0

        for ti, t in enumerate(self.tracks):
            if ti not in matched_t:
                t.missed += 1

        for di, d in enumerate(detections):
            if di not in matched_d:
                self.tracks.append(Track(next(_ids), d.label, d.box.copy(), d.score, now, now))

        self.tracks = [t for t in self.tracks if t.missed <= self.max_missed]
        for t in self.tracks:
            if t.missed == 0:
                x1, y1, x2, y2 = t.box
                # Ponto de referência: base do objeto (onde ele "pisa")
                t.history.append((float((x1 + x2) / 2 / frame_w), float(y2 / frame_h)))
                del t.history[:-60]
        return [t for t in self.tracks if t.missed == 0]


def _group(label: str) -> str:
    return "veiculo" if label in {"carro", "moto", "onibus", "caminhao"} else label
