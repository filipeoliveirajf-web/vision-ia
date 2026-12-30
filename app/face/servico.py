"""Face Manager: carrega detector, reconhecedor e galeria no backend escolhido e recupera falhas.

- Os modelos só são carregados depois de validados (origem, SHA-256 e licença comercial).
- O backend vem do Hardware Manager (NVIDIA, Intel ou processador). Se a placa falhar durante o uso
  (3 erros seguidos), o serviço marca o backend como falho e recarrega no próximo disponível; sem o
  fallback permitido, o serviço para com o erro visível no painel (nada é escondido).
- Trocar o modelo de reconhecimento dispara o reprocessamento dos cadastros a partir das fotos de
  referência (as assinaturas de modelos diferentes não são comparáveis).

Contrato:
- service.analyze(img, limits, min_face_px, conf, embed=True) -> [Analysis]
- service.embed(aligned) / service.gallery() / service.status()
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
import onnxruntime as ort

from .. import config
from ..ai.engine import IAIndisponivel, SessionSpec
from . import ajustes, hardware, modelos
from .deteccao import ADAPTERS, Face
from .galeria import Gallery
from .qualidade import Quality, align, assess
from .reconhecimento import Embedder

log = logging.getLogger("vms.face")


def criar_sessao(model: str, choice: hardware.Choice, threads: int, device: int | None = None,
                 cpu_only: bool = False):
    """Sessão do ONNX Runtime de um modelo do Vision Face no backend escolhido (roda no processo de IA)."""
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    opts.log_severity_level = 3   # o SFace exportado gera centenas de avisos inofensivos de inicializador
    if choice.provider == hardware.DML and not cpu_only:
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    provs = ["CPUExecutionProvider"] if cpu_only else hardware.providers_for(choice, device)
    return ort.InferenceSession(str(config.MODELS_DIR / model), sess_options=opts, providers=provs)


class FaceUnavailable(Exception):
    pass


CONFIRM_PX, CONFIRM_PAD, CONFIRM_SCORE = 64, 0.6, 0.6     # segunda conferência do rosto (confirm)


@dataclass
class Analysis:
    face: Face
    aligned: np.ndarray
    align_error: float
    quality: Quality
    embedding: np.ndarray | None = None
    extra: dict = field(default_factory=dict)


class FaceService:
    def __init__(self):
        self.lock = threading.RLock()
        self.detector = None
        self.embedder: Embedder | None = None
        self._gallery: Gallery | None = None
        self.choice: hardware.Choice | None = None
        self.loaded_key: tuple | None = None
        self.failed_backends: set[str] = set()
        self.consecutive_errors = 0
        self.error: str = ""
        self.loaded_at = 0.0
        self.recoveries: list[dict] = []

    # ------------------------------------------------------------------ carga
    def _key(self, s: dict) -> tuple:
        return (s["backend"], bool(s["cpu_fallback"]), tuple(s["gpu_devices"]), s["detector"], s["recognizer"])

    def _session_factory(self, model: str, choice: hardware.Choice, threads: int):
        """Descrição das sessões (criadas no processo de IA, ou aqui com VMS_IA_PROCESSO=0)."""
        return SessionSpec("face.sessao", {"model": model, "choice": choice, "threads": threads},
                           devices=list(choice.devices) or [None])

    def _load_locked(self, s: dict):
        det_spec = modelos.validate(s["detector"])
        rec_spec = modelos.validate(s["recognizer"])
        while True:
            choice = hardware.choose(s, self.failed_backends)
            cpu = os.cpu_count() or 2
            if choice.backend == "cpu":
                workers = int(s.get("workers") or max(1, min(4, cpu // 4)))
                threads = max(1, min(4, cpu // (2 * workers)))
            else:
                workers = int(s.get("workers") or len(choice.devices) + 1)
                threads = 2
            try:
                det_cls = ADAPTERS[det_spec["family"]]
                detector = det_cls(s["detector"], self._session_factory(s["detector"], choice, threads), workers)
                embedder = Embedder(s["recognizer"], rec_spec,
                                    self._session_factory(s["recognizer"], choice, threads), workers)
                break
            except IAIndisponivel:
                raise  # processo de IA reiniciando: não é falha da placa de vídeo (tenta de novo no próximo uso)
            except Exception as e:  # noqa: BLE001 - placa sem memória, driver ausente, etc.
                if choice.backend == "cpu":
                    raise
                log.error("Vision Face: falha ao carregar no backend %s (%s); tentando o próximo", choice.backend, e)
                self.failed_backends.add(choice.backend)
                self.recoveries.append({"ts": time.time(), "backend": choice.backend, "erro": str(e)[:300]})
        old = (self.detector, self.embedder)
        self.detector, self.embedder, self.choice = detector, embedder, choice
        if self._gallery is None or self._gallery.model != s["recognizer"] or self._gallery.dim != embedder.dim:
            self._gallery = Gallery(s["recognizer"], embedder.dim)
            self._gallery.load()
        self.loaded_key = self._key(s)
        self.loaded_at = time.time()
        self.consecutive_errors = 0
        self.error = ""
        for o in old:
            if o is not None:
                o.close()
        log.info("Vision Face: %s + %s em %s (%s)%s", s["detector"], s["recognizer"], choice.backend,
                 choice.provider, f" — {choice.reason}" if choice.reason else "")

    def ensure(self):
        s = ajustes.get()
        with self.lock:
            if self.loaded_key == self._key(s) and self.detector is not None:
                return
            if self.loaded_key and self.loaded_key[:3] != self._key(s)[:3]:
                self.failed_backends.clear()  # configuração de hardware mudou: tenta tudo de novo
            try:
                self._load_locked(s)
            except (modelos.ModelError, hardware.BackendUnavailable) as e:
                self.error = str(e)
                raise FaceUnavailable(str(e))
            except IAIndisponivel as e:
                raise FaceUnavailable(f"processo de IA reiniciando ({e})") from None
            except Exception as e:  # noqa: BLE001
                self.error = f"falha ao carregar o reconhecimento facial: {e}"
                log.exception("Vision Face: falha ao carregar")
                raise FaceUnavailable(self.error)

    def reset(self):
        """Descarta modelos e galeria (testes, restauração de backup, troca de chave)."""
        with self.lock:
            for o in (self.detector, self.embedder):
                if o is not None:
                    o.close()
            self.detector = self.embedder = self._gallery = None
            self.loaded_key = None
            self.failed_backends.clear()

    # ------------------------------------------------------------------ uso
    def _guard(self, fn, *args):
        try:
            out = fn(*args)
            self.consecutive_errors = 0
            return out
        except TimeoutError:
            raise
        except Exception as e:  # noqa: BLE001
            self.consecutive_errors += 1
            if self.consecutive_errors >= 3 and self.choice and self.choice.backend != "cpu":
                with self.lock:
                    log.error("Vision Face: backend %s falhou %d vezes (%s); recarregando", self.choice.backend,
                              self.consecutive_errors, e)
                    self.failed_backends.add(self.choice.backend)
                    self.recoveries.append({"ts": time.time(), "backend": self.choice.backend, "erro": str(e)[:300]})
                    self.loaded_key = None
            raise

    def detect(self, image: np.ndarray, conf: float | None = None) -> list[Face]:
        self.ensure()
        return self._guard(self.detector.detect, image, conf or ajustes.get()["detect_conf"])

    def embed(self, aligned: np.ndarray) -> np.ndarray:
        self.ensure()
        return self._guard(self.embedder.embed, aligned)

    def analyze(self, image: np.ndarray, min_face_px: int | None = None, conf: float | None = None,
                embed: bool = True, only_best: bool = False) -> list[Analysis]:
        limits = ajustes.get()["quality"]
        faces = self.detect(image, conf)
        if only_best and faces:
            faces = [max(faces, key=lambda f: (f.box[2] - f.box[0]) * (f.box[3] - f.box[1]))]
        out = []
        for f in faces:
            aligned, err = align(image, f.landmarks)
            q = assess(f.box, f.landmarks, f.score, aligned, err, limits, min_face_px)
            a = Analysis(f, aligned, err, q)
            if embed and q.ok:
                a.embedding = self.embed(aligned)
            out.append(a)
        return out

    def confirm(self, image: np.ndarray, box: np.ndarray) -> bool:
        """Segunda conferência, só da região do rosto e num tamanho fixo: cabelo, nuca, orelha ou roupa que passaram na
        primeira somem ou perdem nota. Medido em 1.495 pessoas de fotos públicas: mantém 619 de 621 rostos de frente
        aprovados e barra os falsos de quem estava de costas (nota até 0,44; o pior rosto real teve 0,72)."""
        x1, y1, x2, y2 = [float(v) for v in box]
        side = max(x2 - x1, y2 - y1)
        pad = side * CONFIRM_PAD
        h, w = image.shape[:2]
        crop = image[int(max(0, y1 - pad)): int(min(h, y2 + pad)), int(max(0, x1 - pad)): int(min(w, x2 + pad))]
        if side < 1 or crop.size == 0:
            return False
        f = CONFIRM_PX / side
        crop = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
        b = max(crop.shape[:2]) // 4
        crop = cv2.copyMakeBorder(crop, b, b, b, b, cv2.BORDER_REPLICATE)
        return any(d.box[2] - d.box[0] > CONFIRM_PX * 0.55 for d in self.detect(crop, CONFIRM_SCORE))

    def gallery(self) -> Gallery:
        self.ensure()
        assert self._gallery is not None
        return self._gallery

    def reload_gallery(self):
        with self.lock:
            if self._gallery is not None:
                self._gallery.load()

    @property
    def model(self) -> str:
        return self.embedder.model_file if self.embedder else ajustes.get()["recognizer"]

    @property
    def model_version(self) -> str:
        return self.embedder.version if self.embedder else ""

    def status(self) -> dict:
        s = ajustes.get()
        out = {"loaded": self.detector is not None, "error": self.error, "detector": s["detector"],
               "recognizer": s["recognizer"], "loaded_at": self.loaded_at,
               "failed_backends": sorted(self.failed_backends), "recoveries": self.recoveries[-10:]}
        if self.choice:
            out.update(backend=self.choice.backend, provider=self.choice.provider, devices=self.choice.devices,
                       fallback=self.choice.fallback_used, reason=self.choice.reason, requested=self.choice.requested)
        if self.detector is not None:
            out["engines"] = [self.detector.engine.metrics(), self.embedder.engine.metrics()]
        if self._gallery is not None:
            out["gallery"] = {"templates": self._gallery.size(), "persons": self._gallery.persons(),
                              "loaded_at": self._gallery.loaded_at, "errors": self._gallery.errors}
        return out


service = FaceService()
