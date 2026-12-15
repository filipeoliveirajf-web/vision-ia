"""Leitura de placas (LPR): detector de placas + OCR, com regras de placas brasileiras.

Placas costumam ocupar poucos pixels da imagem. Por isso:
- o OCR sempre lê o recorte na resolução original (nunca da imagem reduzida);
- imagens grandes são varridas em partes sobrepostas (detector de 640 px), além de uma
  passada na imagem inteira para placas grandes (veículo perto da câmera).
"""
from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass

import cv2
import numpy as np

from .. import config

# Placa antiga (ABC1234) e Mercosul (ABC1D23)
_BR_PATTERN = re.compile(r"^[A-Z]{3}[0-9][A-Z0-9][0-9]{2}$")
# Correções comuns de OCR por posição: letras nas 3 primeiras, números nas posições fixas
_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
_TO_DIGIT = {v: k for k, v in _TO_LETTER.items()} | {"Q": "0", "D": "0", "U": "0", "L": "1"}

log = logging.getLogger("vms.ai")

_CPU = ["CPUExecutionProvider"]

TILE = 720       # tamanho de cada parte na varredura (px da imagem original)
OVERLAP = 160    # sobreposição entre partes (uma placa cortada ao meio aparece inteira na vizinha)


@dataclass
class PlateRead:
    text: str
    confidence: float
    box: np.ndarray  # na imagem recebida
    valid_br: bool
    det_score: float = 0.0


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


def _positions(size: int) -> list[int]:
    if size <= TILE:
        return [0]
    step = TILE - OVERLAP
    pos = list(range(0, size - TILE, step)) + [size - TILE]
    return sorted(set(pos))


def _iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if not inter:
        return 0.0
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])  # noqa: E731
    # Também junta caixas contidas uma na outra (placa cortada na borda de uma parte)
    return max(inter / (area(a) + area(b) - inter), inter / min(area(a), area(b)) * 0.9)


def _nms(boxes: list[tuple[float, float, float, float, float]], thr=0.45):
    out = []
    for b in sorted(boxes, key=lambda x: (x[2] - x[0]) * (x[3] - x[1]) * x[4], reverse=True):
        if all(_iou(b, k) < thr for k in out):
            out.append(b)
    return out


class PlateReader:
    """Detector de placas + OCR. Não é compartilhável entre threads: o PlateService mantém vários."""

    def __init__(self, device: int | None = None, cpu_only: bool = True, threads: int = 2):
        os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
        import onnxruntime as ort
        from fast_plate_ocr import LicensePlateRecognizer
        from open_image_models.detection.factory import create_detector

        from .runtime import session_providers

        provs = _CPU if cpu_only else session_providers(device)
        names = [p[0] if isinstance(p, tuple) else p for p in provs]
        self.provider = names[0]

        def opts():
            o = ort.SessionOptions()
            o.intra_op_num_threads = threads
            o.inter_op_num_threads = 1
            if "DmlExecutionProvider" in names:
                o.enable_mem_pattern = False
                o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            return o

        m = config.MODELS_DIR
        conf = 0.3

        def det(local: str, hub: str):
            path = m / local
            if path.exists():
                return create_detector(path, backend="yolo_v9", class_labels=["placa"], conf_thresh=conf,
                                       providers=provs, sess_options=opts())
            return create_detector(hub, conf_thresh=conf, providers=provs, sess_options=opts())

        self.detector = det("yolo-v9-t-384-license-plates-end2end.onnx", "yolo-v9-t-384-license-plate-end2end")
        try:
            self.detector_big = det("yolo-v9-t-640-license-plates-end2end.onnx", "yolo-v9-t-640-license-plate-end2end")
        except Exception:  # noqa: BLE001 - sem o modelo de 640 px, usa só o de 384
            self.detector_big = None
        local_ocr = m / "cct_xs_v2_global.onnx"
        if local_ocr.exists():
            self.ocr = LicensePlateRecognizer(
                onnx_model_path=str(local_ocr), plate_config_path=str(m / "cct_xs_v2_global_plate_config.yaml"),
                providers=provs, sess_options=opts(),
            )
        else:
            self.ocr = LicensePlateRecognizer("cct-xs-v2-global-model", providers=provs, sess_options=opts())
        self.lock = threading.Lock()
        # O ONNX Runtime volta para o processador sem avisar quando não acha a placa de vídeo:
        # registra onde a leitura realmente roda
        try:
            self.provider = self.detector.model.get_providers()[0]
        except Exception:  # noqa: BLE001
            pass

    def selftest(self):
        """Roda uma vez cada modelo (na placa de vídeo, um erro aparece aqui e não com câmeras ligadas)."""
        img = np.full((720, 1280, 3), 90, np.uint8)
        cv2.rectangle(img, (560, 400), (720, 450), (240, 240, 240), -1)
        cv2.putText(img, "ABC1D23", (568, 438), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (20, 20, 20), 3)
        self.detect(img, scan=True)
        self.ocr.run(img[400:450, 560:720], return_confidence=True)

    # ------------------------------------------------------------------ detecção
    def _detect(self, detector, image: np.ndarray, ox: int = 0, oy: int = 0):
        out = []
        for d in detector.predict(image):
            b = d.bounding_box
            out.append((b.x1 + ox, b.y1 + oy, b.x2 + ox, b.y2 + oy, float(getattr(d, "confidence", 0.5))))
        return out

    def detect(self, image: np.ndarray, scan: bool = False):
        """Caixas das placas (x1, y1, x2, y2, score). scan=True varre imagens grandes em partes."""
        h, w = image.shape[:2]
        big = self.detector_big or self.detector
        if not scan or max(h, w) <= TILE * 1.15:
            # Recorte de veículo ou imagem pequena: uma passada só
            det = big if max(h, w) > 520 else self.detector
            return _nms(self._detect(det, image))
        boxes = self._detect(big, image)  # placas grandes (perto da câmera)
        for y in _positions(h):
            for x in _positions(w):
                boxes += self._detect(big, image[y:y + TILE, x:x + TILE], x, y)
        return _nms(boxes)

    # ------------------------------------------------------------------ leitura
    def read(self, image: np.ndarray, scan: bool = False) -> list[PlateRead]:
        results: list[PlateRead] = []
        h, w = image.shape[:2]
        with self.lock:
            for x1, y1, x2, y2, score in self.detect(image, scan):
                x1, y1 = max(0, int(x1)), max(0, int(y1))
                x2, y2 = min(w, int(x2)), min(h, int(y2))
                if (x2 - x1) < 14 or (y2 - y1) < 5:
                    continue
                # Pequena margem: caixa justa demais corta a borda dos caracteres e confunde o OCR
                dx, dy = int((x2 - x1) * 0.05), int((y2 - y1) * 0.15) + 1
                crop = image[max(0, y1 - dy):min(h, y2 + dy), max(0, x1 - dx):min(w, x2 + dx)]
                text, conf = _parse_ocr(self.ocr.run(crop, return_confidence=True))
                if not text:
                    continue
                if config.PLATE_COUNTRY == "BR":
                    text, valid = normalize_br(text)
                else:
                    valid = False
                results.append(PlateRead(text, conf, np.array([x1, y1, x2, y2], float), valid, score))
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


class PlateService:
    """Vários leitores de placas em paralelo (antes um só, e as câmeras esperavam umas pelas outras).

    Com placa de vídeo, os leitores rodam nela (VMS_LPR_GPU=0 força o processador). Se a placa de
    vídeo falhar no teste inicial ou durante o uso, volta tudo para o processador sozinho.
    """

    def __init__(self):
        from .engine import Pool
        from .runtime import accelerated, plan

        self._Pool = Pool
        p = plan()
        self.gpu = False
        readers: list[PlateReader] = []
        if accelerated() and config.LPR_GPU != "0":
            devices = p.devices or [0]
            try:
                readers = [PlateReader(devices[i % len(devices)], cpu_only=False) for i in range(p.plate_workers)]
                readers[0].selftest()
                self.gpu = readers[0].provider != "CPUExecutionProvider"
                if not self.gpu:
                    log.info("leitura de placas: placa de vídeo indisponível; usando o processador")
                    readers = []
            except Exception:  # noqa: BLE001
                log.exception("leitura de placas na placa de vídeo falhou no teste; usando o processador")
                readers = []
        if not readers:
            readers = self._cpu_readers()
        self.pool = Pool("placas", readers)

    @staticmethod
    def _cpu_readers() -> list[PlateReader]:
        cpu = os.cpu_count() or 2
        n = config.LPR_WORKERS or max(1, min(4, cpu // 8))
        return [PlateReader(cpu_only=True) for _ in range(n)]

    @property
    def provider(self) -> str:
        return self.pool.items[0].provider

    def read(self, image: np.ndarray, scan: bool = False) -> list[PlateRead]:
        try:
            return self.pool.use(lambda r: r.read(image, scan))
        except Exception:
            if not self.gpu:
                raise
            log.exception("erro na leitura de placas pela placa de vídeo; passando para o processador")
            self.gpu = False
            self.pool = self._Pool("placas", self._cpu_readers())
            return self.pool.use(lambda r: r.read(image, scan))

    def metrics(self) -> dict:
        return self.pool.metrics() | {"provider": self.provider}


# ------------------------------------------------------------------ no processo de IA (app/ai/processo.py)
_remote: PlateService | None = None
_remote_lock = __import__("threading").Lock()


def remoto_iniciar() -> str:
    global _remote
    with _remote_lock:
        if _remote is None:
            _remote = PlateService()
        return _remote.provider


def remoto_ler(image: np.ndarray, scan: bool = False) -> list[PlateRead]:
    remoto_iniciar()
    return _remote.read(image, scan)


def remoto_metricas() -> dict:
    return _remote.metrics() if _remote is not None else {}
