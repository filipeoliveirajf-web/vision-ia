"""Catálogo e validação dos modelos de IA do Vision Face.

Nenhum modelo é usado sem passar por aqui. Para cada arquivo conferimos:
- origem (de onde veio) e licença dos PESOS — não basta o código ser aberto;
- integridade: SHA-256 igual ao registrado;
- uso comercial permitido.

Os modelos que acompanham o produto têm licença comercial conferida (YuNet: MIT/BSD-3; SFace: Apache-2.0).
Um modelo próprio do cliente (por exemplo, SCRFD ou ArcFace comprados com licença comercial) pode ser
registrado pelo administrador: ele declara a origem e a licença, o sistema grava o SHA-256 e a declaração
fica na auditoria. Modelos sem licença comercial declarada não são aceitos.

Contrato: `spec(nome)` devolve um dicionário com kind ('detector'|'reconhecimento'), family, versão,
tamanho de entrada, pré-processamento e limiar sugerido. `validate(nome)` levanta ModelError se algo
não confere.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from .. import config, db

MODELS_DIR = config.MODELS_DIR

# Pré-processamento das redes de reconhecimento: (pixel - mean) / std, ordem de cores
PRE_SFACE = {"mean": 0.0, "std": 1.0, "rgb": True}
PRE_ARCFACE = {"mean": 127.5, "std": 127.5, "rgb": True}

CATALOG: dict[str, dict] = {
    "face_detection_yunet.onnx": {
        "kind": "detector", "family": "yunet", "name": "YuNet 320 (rápido)", "version": "n-320 (2022)",
        "sha256": "81dbde155e982455488235acb8ec2dec5d647edf7cf7080d33e4abb69b93a0d2",
        "license": "BSD-3-Clause", "commercial": True,
        "source": "https://github.com/ShiqiYu/libfacedetection.train (onnx/yunet_n_320_320.onnx)",
        "url": "https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/master/onnx/yunet_n_320_320.onnx",
        "notes": "Indicado para câmeras próximas (portarias, controle de acesso).",
    },
    "face_detection_yunet_2023mar.onnx": {
        "kind": "detector", "family": "yunet", "name": "YuNet 640 (rostos menores)", "version": "2023mar",
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "license": "MIT", "commercial": True,
        "source": "https://github.com/opencv/opencv_zoo (models/face_detection_yunet)",
        "url": "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"
               "face_detection_yunet_2023mar.onnx",
        "notes": "Entrada 640x640: encontra rostos menores, custa cerca de 4x mais processamento.",
    },
    "face_recognition_sface_2021dec.onnx": {
        "kind": "reconhecimento", "family": "sface", "name": "SFace", "version": "2021dec", "dim": 128,
        "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        "license": "Apache-2.0", "commercial": True, "pre": PRE_SFACE,
        # Limiar de referência publicado pelo OpenCV (cosseno 0,363). O padrão do Vision IA é mais
        # rigoroso; calibre com scripts/face_avaliacao.py no ambiente do cliente.
        "threshold": 0.42, "threshold_ref": 0.363,
        "source": "https://github.com/opencv/opencv_zoo (models/face_recognition_sface)",
        "url": "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/"
               "face_recognition_sface_2021dec.onnx",
        "notes": "Assinatura de 128 dimensões, similaridade por cosseno.",
    },
}
DEFAULT_DETECTOR = "face_detection_yunet.onnx"
DEFAULT_RECOGNIZER = "face_recognition_sface_2021dec.onnx"

# Famílias que o sistema sabe decodificar. Os pesos públicos do SCRFD e do ArcFace (InsightFace) NÃO têm
# licença comercial: só são aceitos como modelo próprio registrado com licença comercial declarada.
FAMILIES = {
    "detector": {"yunet": "YuNet", "scrfd": "SCRFD (InsightFace) — somente com licença comercial própria"},
    "reconhecimento": {"sface": "SFace", "arcface": "ArcFace / compatível (entrada 112x112, saída normalizada)"},
}
# Licenças aceitas sem declaração adicional (SPDX)
PERMISSIVE = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "Zlib"}


class ModelError(Exception):
    pass


_hash_cache: dict[str, tuple[float, int, str]] = {}
_lock = threading.Lock()


def sha256(path: Path) -> str:
    st = path.stat()
    key = str(path)
    with _lock:
        hit = _hash_cache.get(key)
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _lock:
        _hash_cache[key] = (st.st_mtime, st.st_size, digest)
    return digest


def _custom() -> dict[str, dict]:
    out = {}
    for r in db.query("SELECT * FROM face_models WHERE active = 1"):
        out[r["file"]] = {"kind": r["kind"], "family": r["family"], "name": r["name"], "version": r["version"],
                          "sha256": r["sha256"], "license": r["license"], "commercial": bool(r["commercial"]),
                          "source": r["origin"], "custom": True, "registered_by": r["registered_by"],
                          "registered_at": r["registered_at"], "dim": r["dim"],
                          "pre": json.loads(r["pre"] or "null") or (PRE_ARCFACE if r["kind"] == "reconhecimento" else None),
                          "threshold": r["threshold"], "notes": r["notes"] or ""}
    return out


def all_specs() -> dict[str, dict]:
    return {**CATALOG, **_custom()}


def spec(name: str) -> dict:
    s = all_specs().get(name)
    if not s:
        raise ModelError(f"Modelo {name} não está no catálogo nem registrado")
    return s


def validate(name: str) -> dict:
    """Confere arquivo, SHA-256 e licença comercial. Devolve a especificação."""
    s = spec(name)
    if not s.get("commercial"):
        raise ModelError(f"{name}: modelo sem licença comercial — não pode ser usado em produção")
    path = MODELS_DIR / name
    if not path.exists():
        raise ModelError(f"{name}: arquivo ausente em {MODELS_DIR}")
    digest = sha256(path)
    if s.get("sha256") and digest != s["sha256"]:
        raise ModelError(f"{name}: SHA-256 não confere (arquivo alterado ou corrompido)")
    return s


def listing() -> list[dict]:
    out = []
    for name, s in all_specs().items():
        path = MODELS_DIR / name
        status, err = "ok", ""
        try:
            validate(name)
        except ModelError as e:
            status, err = ("ausente" if not path.exists() else "invalido"), str(e)
        out.append({"file": name, **{k: v for k, v in s.items() if k != "pre"}, "status": status, "erro": err,
                    "size_mb": round(path.stat().st_size / 1e6, 1) if path.exists() else None})
    return out


def register(file: str, kind: str, family: str, name: str, version: str, license_: str, origin: str,
             commercial_declared: bool, username: str, threshold: float | None = None, notes: str = "") -> dict:
    """Registra um modelo próprio já copiado para a pasta models/ (o administrador declara a licença)."""
    if Path(file).name != file or not file.endswith(".onnx"):
        raise ModelError("Informe só o nome do arquivo .onnx (ele deve estar na pasta models do servidor)")
    if file in CATALOG:
        raise ModelError("Este modelo já faz parte do catálogo")
    if kind not in FAMILIES or family not in FAMILIES[kind]:
        raise ModelError("Tipo ou família de modelo não suportados")
    if not license_.strip() or not origin.strip():
        raise ModelError("Informe a licença dos pesos e a origem do arquivo")
    if license_.strip() not in PERMISSIVE and not commercial_declared:
        raise ModelError("Licença não reconhecida como comercial: confirme que possui licença comercial dos pesos")
    path = MODELS_DIR / file
    if not path.exists():
        raise ModelError(f"Arquivo {file} não encontrado em {MODELS_DIR}")
    dim = None
    try:
        import os as _os
        _os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
        import onnxruntime as ort

        sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        if kind == "reconhecimento":
            shape = sess.get_inputs()[0].shape
            if list(shape[1:]) != [3, 112, 112]:
                raise ModelError(f"Entrada esperada 3x112x112, o modelo tem {shape}")
            dim = int(sess.get_outputs()[0].shape[-1])
    except ModelError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ModelError(f"O arquivo não abre no ONNX Runtime: {e}")
    digest = sha256(path)
    db.execute("INSERT INTO face_models (file, kind, family, name, version, sha256, license, commercial, origin, dim, "
               "pre, threshold, notes, registered_by, registered_at, active) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1) "
               "ON CONFLICT(file) DO UPDATE SET kind=excluded.kind, family=excluded.family, name=excluded.name, "
               "version=excluded.version, sha256=excluded.sha256, license=excluded.license, commercial=1, "
               "origin=excluded.origin, dim=excluded.dim, threshold=excluded.threshold, notes=excluded.notes, "
               "registered_by=excluded.registered_by, registered_at=excluded.registered_at, active=1",
               (file, kind, family, name or file, version or "", digest, license_.strip(), 1, origin.strip(), dim,
                None, threshold, notes, username, time.time()))
    return spec(file)
