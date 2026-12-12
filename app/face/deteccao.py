"""Face Detection: adaptadores de detector com o mesmo contrato.

Entrada: imagem BGR (numpy HxWx3, uint8) e confiança mínima.
Saída:   lista de Face(box=[x1,y1,x2,y2], landmarks=5x2 [olho esq., olho dir., nariz, boca esq., boca dir.],
         score=0..1), em coordenadas da imagem recebida.

Adaptadores: YuNet (padrão, licença comercial) e SCRFD (só com modelo próprio de licença comercial).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from ..ai.engine import BatchEngine


@dataclass
class Face:
    box: np.ndarray        # x1, y1, x2, y2
    landmarks: np.ndarray  # 5x2
    score: float


def _nms(boxes: np.ndarray, scores: np.ndarray, conf: float, iou: float = 0.3) -> list[int]:
    rects = [[float(b[0]), float(b[1]), float(b[2] - b[0]), float(b[3] - b[1])] for b in boxes]
    return [int(i) for i in np.array(cv2.dnn.NMSBoxes(rects, scores.tolist(), conf, iou)).flatten()]


def _letterbox(image: np.ndarray, size: int) -> tuple[np.ndarray, float]:
    h, w = image.shape[:2]
    r = min(size / h, size / w)
    resized = cv2.resize(image, (max(1, int(w * r)), max(1, int(h * r))))
    pad = np.zeros((size, size, 3), np.uint8)
    pad[: resized.shape[0], : resized.shape[1]] = resized
    return pad, r


class Detector:
    family = ""

    def __init__(self, model_file: str, make_session: Callable[[int], object], workers: int):
        self.model_file = model_file
        self.engine = BatchEngine(f"rostos-{self.family}", make_session, self._run, workers=workers, batched=False)
        sess = self.engine.sessions[0]
        inp = sess.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2]) if isinstance(inp.shape[2], int) else 640
        self.out_names = [o.name for o in sess.get_outputs()]

    def _run(self, sess, blob):
        return [dict(zip(self.out_names, sess.run(None, {self.input_name: blob})))]

    def close(self):
        self.engine.close()

    def detect(self, image: np.ndarray, conf: float = 0.7) -> list[Face]:  # pragma: no cover - abstrato
        raise NotImplementedError


class YuNetDetector(Detector):
    """YuNet decodificado manualmente (independe da versão do OpenCV). Entrada BGR sem normalização."""

    family = "yunet"

    def detect(self, image: np.ndarray, conf: float = 0.7) -> list[Face]:
        pad, r = _letterbox(image, self.size)
        blob = np.ascontiguousarray(pad.transpose(2, 0, 1)[None], dtype=np.float32)
        outs = self.engine.infer(blob)
        boxes, scores, kpss = [], [], []
        for s in (8, 16, 32):
            n = self.size // s
            cls = outs[f"cls_{s}"][0, :, 0]
            obj = outs[f"obj_{s}"][0, :, 0]
            score = np.sqrt(np.clip(cls, 0, 1) * np.clip(obj, 0, 1))
            idx = np.where(score >= conf)[0]
            if not len(idx):
                continue
            col, row = (idx % n).astype(np.float32), (idx // n).astype(np.float32)
            bb = outs[f"bbox_{s}"][0, idx]
            cx, cy = (col + bb[:, 0]) * s, (row + bb[:, 1]) * s
            bw, bh = np.exp(bb[:, 2]) * s, np.exp(bb[:, 3]) * s
            boxes.append(np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], 1))
            kp = outs[f"kps_{s}"][0, idx].reshape(-1, 5, 2)
            kpss.append((kp + np.stack([col, row], 1)[:, None, :]) * s)
            scores.append(score[idx])
        if not boxes:
            return []
        boxes_a, kps_a, scores_a = np.concatenate(boxes) / r, np.concatenate(kpss) / r, np.concatenate(scores)
        return [Face(boxes_a[i], kps_a[i], float(scores_a[i])) for i in _nms(boxes_a, scores_a, conf)]


class SCRFDDetector(Detector):
    """SCRFD (formato InsightFace: 3 escalas, 2 âncoras por posição). Entrada RGB, (x-127,5)/128."""

    family = "scrfd"

    def __init__(self, model_file: str, make_session: Callable[[int], object], workers: int):
        super().__init__(model_file, make_session, workers)
        sess = self.engine.sessions[0]
        shapes = {o.name: o.shape for o in sess.get_outputs()}
        self.groups: dict[int, dict[str, str]] = {}
        for name, shape in shapes.items():
            last = shape[-1]
            rows = shape[-2] if len(shape) >= 2 else None
            kind = {1: "score", 4: "bbox", 10: "kps"}.get(last)
            if kind and isinstance(rows, int):
                self.groups.setdefault(rows, {})[kind] = name
        if len(self.groups) != 3 or any(len(g) != 3 for g in self.groups.values()):
            raise ValueError("Saídas do SCRFD não reconhecidas (esperado: 3 escalas com score, bbox e kps)")

    def detect(self, image: np.ndarray, conf: float = 0.7) -> list[Face]:
        pad, r = _letterbox(image, self.size)
        rgb = cv2.cvtColor(pad, cv2.COLOR_BGR2RGB).astype(np.float32)
        blob = np.ascontiguousarray(((rgb - 127.5) / 128.0).transpose(2, 0, 1)[None])
        outs = self.engine.infer(blob)
        boxes, scores, kpss = [], [], []
        for rows in sorted(self.groups, reverse=True):     # mais linhas = passo menor (8, 16, 32)
            g = self.groups[rows]
            n_cells = rows // 2
            side = int(round(np.sqrt(n_cells)))
            stride = self.size // side
            sc = np.asarray(outs[g["score"]]).reshape(-1)
            idx = np.where(sc >= conf)[0]
            if not len(idx):
                continue
            ys, xs = np.mgrid[:side, :side]
            centers = (np.stack([xs, ys], -1).reshape(-1, 2) * stride).astype(np.float32)
            centers = np.repeat(centers, 2, axis=0)[idx]
            bb = np.asarray(outs[g["bbox"]]).reshape(-1, 4)[idx] * stride
            boxes.append(np.stack([centers[:, 0] - bb[:, 0], centers[:, 1] - bb[:, 1],
                                   centers[:, 0] + bb[:, 2], centers[:, 1] + bb[:, 3]], 1))
            kp = np.asarray(outs[g["kps"]]).reshape(-1, 5, 2)[idx] * stride
            kpss.append(kp + centers[:, None, :])
            scores.append(sc[idx])
        if not boxes:
            return []
        boxes_a, kps_a, scores_a = np.concatenate(boxes) / r, np.concatenate(kpss) / r, np.concatenate(scores)
        return [Face(boxes_a[i], kps_a[i], float(scores_a[i])) for i in _nms(boxes_a, scores_a, conf, 0.4)]


ADAPTERS = {"yunet": YuNetDetector, "scrfd": SCRFDDetector}
