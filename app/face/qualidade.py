"""Face Alignment e Face Quality.

align(image, landmarks) -> (rosto 112x112 alinhado, erro do alinhamento)
assess(face, image, aligned, align_error, limits) -> Quality (cada critério medido + aprovado/reprovado
com os motivos). Rosto reprovado não gera identificação.

As medidas são heurísticas leves (rodam em ~1 ms por rosto no processador):
- nitidez: variância do Laplaciano no rosto alinhado;
- iluminação/exposição: brilho médio e fração de pixels estourados ou pretos;
- resolução: menor lado da caixa do rosto, em pixels da imagem original;
- ângulo horizontal (giro) e vertical (inclinação): estimados pelos 5 pontos do rosto;
- oclusão: regiões dos olhos, nariz e boca sem textura (cobertas por mão, máscara lisa, objeto);
- integridade da detecção: confiança do detector;
- qualidade do alinhamento: distância média dos pontos ao modelo de referência após o alinhamento.
Não estimamos idade, gênero, etnia, emoção nem outro atributo sensível (vedado pela política do produto).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

# Posição padrão dos 5 pontos do rosto (olhos, nariz, cantos da boca) em 112x112 (ArcFace/SFace)
REFERENCE = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
    dtype=np.float32,
)
_EYE_DIST = float(np.linalg.norm(REFERENCE[1] - REFERENCE[0]))
_PITCH_REF = (REFERENCE[2, 1] - REFERENCE[:2, 1].mean()) / (REFERENCE[3:, 1].mean() - REFERENCE[:2, 1].mean())

# Regiões (no rosto alinhado 112x112) usadas na oclusão: olho esq., olho dir., nariz, boca
_PATCHES = [(26, 40, 51, 63), (61, 40, 86, 63), (44, 60, 68, 82), (38, 82, 74, 102)]
# Peso de cada região na nota de oclusão (olhos e boca pesam mais que o nariz)
_PATCH_WEIGHT = (0.3, 0.3, 0.1, 0.3)


def align(image: np.ndarray, landmarks: np.ndarray) -> tuple[np.ndarray, float]:
    src = np.asarray(landmarks, np.float32).reshape(5, 2)
    m, _ = cv2.estimateAffinePartial2D(src, REFERENCE, method=cv2.LMEDS)
    if m is None:
        m = cv2.getAffineTransform(src[:3], REFERENCE[:3])
    aligned = cv2.warpAffine(image, m, (112, 112), borderValue=0)
    mapped = src @ m[:, :2].T + m[:, 2]
    err = float(np.linalg.norm(mapped - REFERENCE, axis=1).mean() / _EYE_DIST)
    return aligned, err


def pose(landmarks: np.ndarray) -> tuple[float, float, float]:
    """(giro, inclinação, rotação) aproximados em graus, a partir dos 5 pontos."""
    le, re_, nose, ml, mr = np.asarray(landmarks, np.float32).reshape(5, 2)
    eye_mid, mouth_mid = (le + re_) / 2, (ml + mr) / 2
    eye_vec = re_ - le
    eye_dist = float(np.linalg.norm(eye_vec)) or 1.0
    roll = math.degrees(math.atan2(float(eye_vec[1]), float(eye_vec[0])))
    # Coordenadas no referencial do rosto (sem a rotação do plano da imagem)
    c, s = math.cos(math.radians(-roll)), math.sin(math.radians(-roll))
    rot = np.array([[c, -s], [s, c]], np.float32)
    n = rot @ (nose - eye_mid)
    mo = rot @ (mouth_mid - eye_mid)
    d = float(n[0]) / (eye_dist / 2)
    yaw = float(np.clip(d, -2, 2)) * 45.0
    ratio = float(n[1]) / (float(mo[1]) or 1.0)
    pitch = (ratio - _PITCH_REF) * 150.0
    return yaw, pitch, roll


@dataclass
class Quality:
    ok: bool
    score: float
    metrics: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)

    def as_dict(self) -> dict:
        def native(v):
            if isinstance(v, np.generic):
                v = v.item()
            return round(v, 3) if isinstance(v, float) else v
        return {"ok": bool(self.ok), "score": round(float(self.score), 3), "reasons": list(self.reasons),
                **{k: native(v) for k, v in self.metrics.items()}}


def occlusion(aligned: np.ndarray) -> float:
    """Fração ponderada das regiões (olhos, nariz, boca) cobertas por algo liso (mão, máscara, faixa, objeto).

    Uma região conta como coberta quando mais da metade dos seus pixels não tem textura (Laplaciano abaixo
    de 35% da mediana do rosto). Usar a fração de pixels lisos, e não a média do Laplaciano, evita que a
    borda do objeto (que tem muito contraste) esconda a oclusão. Calibrado nos vídeos públicos de teste:
    0% de rostos naturais recusados (143) e 96–100% de olhos/boca cobertos detectados."""
    g = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lap = np.abs(cv2.Laplacian(cv2.GaussianBlur(g, (3, 3), 0), cv2.CV_32F))
    ref = float(np.median(lap[30:104, 20:92])) + 1e-3
    covered = 0.0
    for (x1, y1, x2, y2), weight in zip(_PATCHES, _PATCH_WEIGHT):
        if float((lap[y1:y2, x1:x2] < 0.35 * ref).mean()) > 0.5:
            covered += weight
    return round(covered, 3)


def assess(box: np.ndarray, landmarks: np.ndarray, det_score: float, aligned: np.ndarray, align_error: float,
           limits: dict, min_face_px: int | None = None) -> Quality:
    x1, y1, x2, y2 = [float(v) for v in box]
    size = min(x2 - x1, y2 - y1)
    gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    inner = gray[24:108, 16:96]
    sharp = float(cv2.Laplacian(inner, cv2.CV_64F).var())
    bright = float(inner.mean())
    clipped = float(np.count_nonzero((inner < 12) | (inner > 243))) / inner.size
    yaw, pitch, roll = pose(landmarks)
    occ = occlusion(aligned)
    m = {"face_px": round(size, 1), "sharpness": sharp, "brightness": bright, "clipped": clipped,
         "yaw": yaw, "pitch": pitch, "roll": roll, "occlusion": occ, "det_score": float(det_score),
         "align_error": float(align_error)}
    lim = limits
    min_px = int(min_face_px or lim["min_face_px"])
    checks = [
        (size >= min_px, f"rosto pequeno ({size:.0f}px; mínimo {min_px}px)"),
        (sharp >= lim["min_sharpness"], "imagem sem nitidez (borrada ou fora de foco)"),
        (bright >= lim["min_brightness"], "rosto escuro (pouca iluminação)"),
        (bright <= lim["max_brightness"], "rosto claro demais (superexposto)"),
        (clipped <= lim["max_clipped"], "exposição ruim (áreas estouradas ou pretas)"),
        (abs(yaw) <= lim["max_yaw"], f"rosto virado de lado ({abs(yaw):.0f}°)"),
        (abs(pitch) <= lim["max_pitch"], f"cabeça inclinada ({abs(pitch):.0f}°)"),
        (occ <= lim["max_occlusion"], "rosto parcialmente coberto"),
        (det_score >= lim["min_det_score"], "detecção pouco confiável"),
        (align_error <= lim["max_align_error"], "pontos do rosto inconsistentes (alinhamento ruim)"),
    ]
    reasons = [msg for ok, msg in checks if not ok]
    # Nota 0..1 para ordenar as melhores capturas de uma mesma passagem
    score = (min(size / (min_px * 2.0), 1.0) * min(sharp / (lim["min_sharpness"] * 3), 1.0)
             * max(0.0, 1 - abs(yaw) / 90) * max(0.0, 1 - abs(pitch) / 90) * (1 - occ) * float(det_score))
    return Quality(not reasons, float(score), m, reasons)
