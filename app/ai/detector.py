"""Detecção de pessoas e veículos com YOLOX (licença Apache-2.0)."""
from __future__ import annotations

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
    """Detector compartilhado por todas as câmeras; as inferências passam pelo motor de lotes."""

    def __init__(self, model_file: str | None = None):
        from .engine import BatchEngine
        from .runtime import batch_variant, plan

        self.model_file = model_file or config.DETECTOR_MODEL
        lote = batch_variant(self.model_file)
        self.batched = lote is not None
        self.plan = plan()
        p = self.plan
        devices = p.devices or [None]

        def make(i: int):
            return session(lote or self.model_file, device=devices[i % len(devices)], threads=p.threads)

        def run(sess, blob):
            # A fila guarda as imagens em 8 bits (4x menos memória); converte só na hora de rodar
            return list(sess.run(None, {self.input_name: blob.astype(np.float32)})[0])

        self.engine = BatchEngine("detector", make, run, workers=p.workers, max_batch=p.max_batch,
                                  batched=self.batched)
        inp = self.engine.sessions[0].get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])
        self.provider = self.engine.sessions[0].get_providers()[0]
        self._grids, self._strides = self._make_grid(self.size)

    def close(self):
        self.engine.close()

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
        rw, rh = int(w * r), int(h * r)
        resized = cv2.resize(frame, (rw, rh), interpolation=cv2.INTER_LINEAR)
        # Monta a entrada já no formato do modelo (canais primeiro), copiando só a parte com imagem
        blob = np.full((1, 3, self.size, self.size), 114, dtype=np.uint8)
        blob[0, :, :rh, :rw] = resized.transpose(2, 0, 1)
        out = self.engine.infer(blob)

        # Pontuação = objeto x classe, e a classe vale no máximo 1: só as linhas com objeto >= conf
        # podem passar. Filtrar antes evita processar as 8400 posições (resultado idêntico).
        cand = np.flatnonzero(out[:, 4] >= conf)
        if not len(cand):
            return []
        out = out[cand]
        grids, strides = self._grids[cand], self._strides[cand]
        cls_ids = np.argmax(out[:, 5:], axis=1)
        scores = out[:, 4] * out[np.arange(len(out)), 5 + cls_ids]

        keep = scores >= conf
        keep &= np.isin(cls_ids, list(CLASSES))
        if labels:
            wanted = [k for k, v in CLASSES.items() if v in labels]
            keep &= np.isin(cls_ids, wanted)
        if not keep.any():
            return []
        out, grids, strides = out[keep], grids[keep], strides[keep]
        scores, cls_ids = scores[keep], cls_ids[keep]
        xy = (out[:, :2] + grids) * strides
        wh = np.exp(out[:, 2:4]) * strides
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
