"""Face Recognition: extração da assinatura facial (embedding) com modelo trocável.

Entrada: rosto alinhado 112x112 BGR. Saída: vetor float32 normalizado (norma 1) com a dimensão do modelo.
O pré-processamento (média, escala e ordem das cores) vem da especificação do modelo (modelos.py),
assim trocar o modelo não muda os demais componentes. Similaridade: cosseno (produto escalar de
vetores normalizados). Assinaturas de modelos diferentes nunca são comparadas entre si.
"""
from __future__ import annotations

from typing import Callable

import cv2
import numpy as np

from ..ai.engine import BatchEngine


class Embedder:
    def __init__(self, model_file: str, spec: dict, make_session: Callable[[int], object], workers: int):
        self.model_file = model_file
        self.version = spec.get("version") or ""
        pre = spec.get("pre") or {"mean": 127.5, "std": 127.5, "rgb": True}
        self.mean, self.std, self.rgb = float(pre["mean"]), float(pre["std"]), bool(pre["rgb"])
        probe = make_session(0)
        inp = probe.get_inputs()[0]
        self.input_name = inp.name
        self.dim = int(probe.get_outputs()[0].shape[-1])
        dynamic = not isinstance(inp.shape[0], int)
        first = [probe]

        def make(i: int):
            return first.pop() if first else make_session(i)

        self.engine = BatchEngine("assinatura-facial", make, self._run, workers=workers, max_batch=16,
                                  batched=dynamic)

    def _run(self, sess, blob):
        return list(sess.run(None, {self.input_name: blob})[0])

    def preprocess(self, aligned: np.ndarray) -> np.ndarray:
        img = cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB) if self.rgb else aligned
        return np.ascontiguousarray(((img.astype(np.float32) - self.mean) / self.std).transpose(2, 0, 1)[None])

    def embed(self, aligned: np.ndarray) -> np.ndarray:
        v = np.asarray(self.engine.infer(self.preprocess(aligned)), np.float32).reshape(-1)
        return v / (np.linalg.norm(v) + 1e-9)

    def close(self):
        self.engine.close()


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))
