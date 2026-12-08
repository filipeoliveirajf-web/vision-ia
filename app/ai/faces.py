"""Detecção (YuNet) e reconhecimento facial (embeddings de 512 dimensões)."""
from __future__ import annotations

import threading
from dataclasses import dataclass

import cv2
import numpy as np

from .. import config
from .engine import BatchEngine
from .runtime import plan, session

# Posição padrão dos 5 pontos do rosto (olhos, nariz, cantos da boca) em 112x112
_REFERENCE = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
    dtype=np.float32,
)


@dataclass
class Face:
    box: np.ndarray        # x1, y1, x2, y2
    landmarks: np.ndarray  # 5x2
    score: float


class FaceDetector:
    """YuNet decodificado manualmente (independe da versão do OpenCV)."""

    def __init__(self, model_file: str = "face_detection_yunet.onnx"):
        p = plan()
        devices = p.devices or [None]
        self.engine = BatchEngine(
            "rostos", lambda i: session(model_file, device=devices[i % len(devices)], threads=p.threads),
            lambda sess, blob: [dict(zip(self.out_names, sess.run(None, {self.input_name: blob})))],
            workers=p.face_workers, batched=False)
        sess = self.engine.sessions[0]
        self.size = int(sess.get_inputs()[0].shape[2])
        self.input_name = sess.get_inputs()[0].name
        self.out_names = [o.name for o in sess.get_outputs()]

    def detect(self, image: np.ndarray, conf: float = 0.7) -> list[Face]:
        h, w = image.shape[:2]
        r = min(self.size / h, self.size / w)
        resized = cv2.resize(image, (max(1, int(w * r)), max(1, int(h * r))))
        pad = np.zeros((self.size, self.size, 3), np.uint8)
        pad[: resized.shape[0], : resized.shape[1]] = resized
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
            kp = (kp + np.stack([col, row], 1)[:, None, :]) * s
            kpss.append(kp)
            scores.append(score[idx])
        if not boxes:
            return []
        boxes_a = np.concatenate(boxes) / r
        kps_a = np.concatenate(kpss) / r
        scores_a = np.concatenate(scores)
        nms = [[float(b[0]), float(b[1]), float(b[2] - b[0]), float(b[3] - b[1])] for b in boxes_a]
        keep = np.array(cv2.dnn.NMSBoxes(nms, scores_a.tolist(), conf, 0.3)).flatten()
        return [Face(boxes_a[i], kps_a[i], float(scores_a[i])) for i in keep]


def align(image: np.ndarray, landmarks: np.ndarray) -> np.ndarray:
    m, _ = cv2.estimateAffinePartial2D(landmarks.astype(np.float32), _REFERENCE, method=cv2.LMEDS)
    return cv2.warpAffine(image, m, (112, 112), borderValue=0)


class FaceEmbedder:
    def __init__(self, model_file: str | None = None):
        self.model_file = model_file or config.FACE_REC_MODEL
        p = plan()
        devices = p.devices or [None]
        probe = session(self.model_file, device=devices[0], threads=p.threads)
        self.input_name = probe.get_inputs()[0].name
        dynamic = not isinstance(probe.get_inputs()[0].shape[0], int)
        sessions = [probe]

        def make(i: int):
            return sessions.pop() if sessions else session(self.model_file, device=devices[i % len(devices)],
                                                           threads=p.threads)

        self.engine = BatchEngine("assinatura_facial", make,
                                  lambda sess, blob: list(sess.run(None, {self.input_name: blob})[0]),
                                  workers=p.face_workers, max_batch=8, batched=dynamic)
        # AdaFace trabalha em BGR; os demais modelos em RGB
        self.bgr = "adaface" in self.model_file

    def embed(self, aligned: np.ndarray) -> np.ndarray:
        img = aligned if self.bgr else cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB)
        blob = ((img.astype(np.float32) - 127.5) / 127.5).transpose(2, 0, 1)[None]
        v = self.engine.infer(np.ascontiguousarray(blob))
        return v / (np.linalg.norm(v) + 1e-9)


def face_quality(face: Face, image: np.ndarray) -> float:
    """Nota simples de qualidade: tamanho do rosto e nitidez."""
    x1, y1, x2, y2 = face.box.astype(int)
    size = min(x2 - x1, y2 - y1)
    crop = image[max(0, y1): y2, max(0, x1): x2]
    if crop.size == 0:
        return 0.0
    sharp = cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
    return float(min(size / 80, 1.0) * min(sharp / 100, 1.0) * face.score)


class FaceGallery:
    """Base de pessoas cadastradas, mantida em memória para comparação rápida."""

    def __init__(self):
        self.lock = threading.Lock()
        self.person_ids: list[int] = []
        self.matrix = np.zeros((0, 512), np.float32)

    def load(self, rows: list[tuple[int, bytes]]):
        with self.lock:
            self.person_ids = [r[0] for r in rows]
            self.matrix = (
                np.stack([np.frombuffer(r[1], np.float32) for r in rows]) if rows else np.zeros((0, 512), np.float32)
            )

    def match(self, emb: np.ndarray) -> tuple[int | None, float]:
        with self.lock:
            if not len(self.person_ids):
                return None, 0.0
            sims = self.matrix @ emb
            i = int(np.argmax(sims))
            return self.person_ids[i], float(sims[i])
