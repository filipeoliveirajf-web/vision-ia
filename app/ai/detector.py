"""Detecção de pessoas e veículos com YOLOX (licença Apache-2.0)."""
from __future__ import annotations

import threading
from dataclasses import dataclass

import cv2
import numpy as np

from .. import config
from .runtime import session

# Classes do COCO que interessam para segurança
CLASSES = {
    0: "pessoa",
    1: "bicicleta",
    2: "carro",
    3: "moto",
    5: "onibus",
    7: "caminhao",
}
VEHICLES = {"carro", "moto", "onibus", "caminhao"}


@dataclass
class Detection:
    box: np.ndarray  # x1, y1, x2, y2 em pixels
    score: float
    label: str


class Detector:
    def __init__(self, model_file: str | None = None):
        self.sess = session(model_file or config.DETECTOR_MODEL)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])
        self.lock = threading.Lock()
        self._grids, self._strides = self._make_grid(self.size)

    @staticmethod
    def _make_grid(size: int):
        grids, strides = [], []
        for s in (8, 16, 32):
            n = size // s
            xv, yv = np.meshgrid(np.arange(n), np.arange(n))
            grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)

    def detect(self, frame: np.ndarray, conf: float = 0.4, labels: set[str] | None = None) -> list[Detection]:
        h, w = frame.shape[:2]
        r = min(self.size / h, self.size / w)
        resized = cv2.resize(frame, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
        img = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        img[: resized.shape[0], : resized.shape[1]] = resized
        blob = np.ascontiguousarray(img.transpose(2, 0, 1)[None], dtype=np.float32)
        with self.lock:
            out = self.sess.run(None, {self.input_name: blob})[0][0]

        xy = (out[:, :2] + self._grids) * self._strides
        wh = np.exp(out[:, 2:4]) * self._strides
        cls_ids = np.argmax(out[:, 5:], axis=1)
        scores = out[:, 4] * out[np.arange(len(out)), 5 + cls_ids]

        keep = scores >= conf
        keep &= np.isin(cls_ids, list(CLASSES))
        if labels:
            wanted = [k for k, v in CLASSES.items() if v in labels]
            keep &= np.isin(cls_ids, wanted)
        if not keep.any():
            return []
        xy, wh, scores, cls_ids = xy[keep], wh[keep], scores[keep], cls_ids[keep]
        boxes = np.concatenate([xy - wh / 2, xy + wh / 2], axis=1) / r
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w - 1)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h - 1)

        result: list[Detection] = []
        for c in np.unique(cls_ids):
            idx = np.where(cls_ids == c)[0]
            b = boxes[idx]
            nms_boxes = [[float(x1), float(y1), float(x2 - x1), float(y2 - y1)] for x1, y1, x2, y2 in b]
            kept = cv2.dnn.NMSBoxes(nms_boxes, scores[idx].tolist(), conf, 0.45)
            for k in np.array(kept).flatten():
                i = idx[int(k)]
                result.append(Detection(boxes[i], float(scores[i]), CLASSES[int(c)]))
        return result
