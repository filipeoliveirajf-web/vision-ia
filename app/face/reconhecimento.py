"""Face Recognition: extração da assinatura facial (embedding) com modelo trocável.

Entrada: rosto alinhado 112x112 BGR. Saída: vetor float32 normalizado (norma 1) com a dimensão do modelo.
O pré-processamento (média, escala e ordem das cores) vem da especificação do modelo (modelos.py),
assim trocar o modelo não muda os demais componentes. Similaridade: cosseno (produto escalar de
vetores normalizados). Assinaturas de modelos diferentes nunca são comparadas entre si.
"""
from __future__ import annotations

import cv2
import numpy as np

from ..ai.engine import motor


class Embedder:
    def __init__(self, model_file: str, spec: dict, make_session, workers: int):
        """make_session: SessionSpec (pode rodar no processo de IA) ou função make_session(i) (só local)."""
        self.model_file = model_file
        self.version = spec.get("version") or ""
        pre = spec.get("pre") or {"mean": 127.5, "std": 127.5, "rgb": True}
        self.mean, self.std, self.rgb = float(pre["mean"]), float(pre["std"]), bool(pre["rgb"])
        # Lote só se o modelo aceitar (primeira dimensão variável)
        self.engine = motor("assinatura-facial", make_session, "first", workers=workers, max_batch=16,
                            batched="auto")
        sess = self.engine.sessions[0]
        self.input_name = sess.get_inputs()[0].name
        self.dim = int(sess.get_outputs()[0].shape[-1])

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
