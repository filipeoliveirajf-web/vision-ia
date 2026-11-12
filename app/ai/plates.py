"""Leitura de placas (LPR): detector de placas + OCR, com regras de placas brasileiras."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

import numpy as np

from .. import config

# Placa antiga (ABC1234) e Mercosul (ABC1D23)
_BR_PATTERN = re.compile(r"^[A-Z]{3}[0-9][A-Z0-9][0-9]{2}$")
# Correções comuns de OCR por posição: letras nas 3 primeiras, números nas posições fixas
_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
_TO_DIGIT = {v: k for k, v in _TO_LETTER.items()} | {"Q": "0", "D": "0", "U": "0", "L": "1"}


# Modelos de placa são pequenos: rodam no processador (evita conflito com a placa de vídeo)
_CPU = ["CPUExecutionProvider"]


@dataclass
class PlateRead:
    text: str
    confidence: float
    box: np.ndarray  # na imagem recebida
    valid_br: bool


def normalize_br(text: str) -> tuple[str, bool]:
    t = re.sub(r"[^A-Z0-9]", "", text.upper())
    if len(t) != 7:
        return t, False
    chars = list(t)
    for i in (0, 1, 2):
        chars[i] = _TO_LETTER.get(chars[i], chars[i])
    for i in (3, 5, 6):
        chars[i] = _TO_DIGIT.get(chars[i], chars[i])
    t = "".join(chars)
    return t, bool(_BR_PATTERN.match(t))


class PlateReader:
    def __init__(self):
        from fast_plate_ocr import LicensePlateRecognizer
        from open_image_models.detection.factory import create_detector

        m = config.MODELS_DIR
        local_det = m / "yolo-v9-t-384-license-plates-end2end.onnx"
        local_ocr = m / "cct_xs_v2_global.onnx"
        if local_det.exists():
            self.detector = create_detector(
                local_det, backend="yolo_v9", class_labels=["placa"], conf_thresh=0.4, providers=_CPU
            )
        else:
            self.detector = create_detector("yolo-v9-t-384-license-plate-end2end", conf_thresh=0.4, providers=_CPU)
        if local_ocr.exists():
            self.ocr = LicensePlateRecognizer(
                onnx_model_path=str(local_ocr), plate_config_path=str(m / "cct_xs_v2_global_plate_config.yaml"),
                providers=_CPU,
            )
        else:
            self.ocr = LicensePlateRecognizer("cct-xs-v2-global-model", providers=_CPU)
        self.lock = threading.Lock()

    def read(self, image: np.ndarray) -> list[PlateRead]:
        results: list[PlateRead] = []
        with self.lock:
            dets = self.detector.predict(image)
            for d in dets:
                b = d.bounding_box
                x1, y1, x2, y2 = max(0, b.x1), max(0, b.y1), b.x2, b.y2
                crop = image[y1:y2, x1:x2]
                if crop.size == 0 or (x2 - x1) < 20:
                    continue
                pred = self.ocr.run(crop, return_confidence=True)
                text, conf = _parse_ocr(pred)
                if not text:
                    continue
                if config.PLATE_COUNTRY == "BR":
                    text, valid = normalize_br(text)
                else:
                    valid = False
                results.append(PlateRead(text, conf, np.array([x1, y1, x2, y2], float), valid))
        return results


def _parse_ocr(pred) -> tuple[str, float]:
    """Compatível com as versões do fast-plate-ocr (lista de textos ou objetos)."""
    if isinstance(pred, tuple) and len(pred) == 2:
        texts, probs = pred
        text = texts[0] if isinstance(texts, (list, tuple)) else str(texts)
        p = np.asarray(probs[0] if len(np.shape(probs)) > 1 else probs, float)
        return text.replace("_", ""), float(p[: len(text.replace("_", ""))].mean()) if p.size else 0.0
    if isinstance(pred, list) and pred:
        item = pred[0]
        if hasattr(item, "plate"):
            probs = getattr(item, "char_probs", None)
            conf = float(np.mean(probs)) if probs is not None and len(probs) else 0.0
            return str(item.plate).replace("_", ""), conf
        if isinstance(item, str):
            return item.replace("_", ""), 0.0
    return "", 0.0
