"""Visão veicular do Vision IA: cor da carroceria, qualidade do recorte, descritor de aparência e
modelos ONNX de marca/modelo (VMMR) e de reidentificação (Re-ID).

O que aqui é medido de verdade (sem modelo treinado):
  - cor da carroceria, a partir dos pixels da região da lataria (sem vidros, rodas, faróis e letreiros);
  - qualidade do recorte (nitidez, tamanho, veículo cortado na borda);
  - descritor de aparência básico (histograma de cor + HOG) para comparar passagens entre câmeras.

O que depende de um modelo ONNX instalado pelo administrador (pacote com manifest.json):
  - marca, modelo e geração (tarefa "vmmr");
  - descritor de reidentificação treinado (tarefa "reid"), mais preciso que o básico.
Sem o pacote instalado, marca/modelo/geração ficam "não identificados": nada é inventado.

As pontuações dos modelos são a saída softmax da rede. NÃO são probabilidades calibradas: só viram
estatística depois de medidas contra imagens conferidas por pessoas (ver /api/veiculos/precisao).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import threading
import zipfile
from pathlib import Path

import cv2
import numpy as np

from .. import config

log = logging.getLogger("vms.veiculos.ai")

COLORS = ["branco", "preto", "prata", "cinza", "vermelho", "azul", "verde", "amarelo", "marrom", "bege",
          "laranja", "outras"]
CATEGORIES = {"carro": "Carro", "moto": "Moto", "onibus": "Ônibus", "caminhao": "Caminhão"}
TASKS = {"vmmr": "Marca, modelo e geração", "reid": "Reidentificação entre câmeras"}

# ------------------------------------------------------------------ confiança
DEFAULT_THRESHOLDS = {"high": 0.85, "medium": 0.60, "generation": 0.80}


def tier(score: float | None, high: float = 0.85, medium: float = 0.60) -> str:
    """alta: mostra normalmente · media: mostra como provável · baixa: inconclusivo."""
    if score is None:
        return "baixa"
    return "alta" if score >= high else "media" if score >= medium else "baixa"


# ------------------------------------------------------------------ cor da carroceria
# Faixa vertical/horizontal (fração do recorte) onde fica a lataria de cada tipo de veículo
_BODY = {"carro": (0.40, 0.80, 0.08, 0.92), "caminhao": (0.35, 0.82, 0.08, 0.92),
         "onibus": (0.30, 0.82, 0.06, 0.94), "moto": (0.35, 0.70, 0.25, 0.75)}


def _hsv(img: np.ndarray):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV_FULL).astype(np.float32)
    return hsv[..., 0] * (360.0 / 255.0), hsv[..., 1] / 255.0, hsv[..., 2] / 255.0


def _classify_pixels(hue, sat, val) -> np.ndarray:
    """Índice em COLORS de cada pixel."""
    out = np.full(hue.shape, COLORS.index("outras"), np.int8)
    idx = {c: i for i, c in enumerate(COLORS)}
    dark = val < 0.20
    grey = (sat < 0.14) & ~dark
    out[dark] = idx["preto"]
    out[grey & (val >= 0.78)] = idx["branco"]
    out[grey & (val >= 0.52) & (val < 0.78)] = idx["prata"]
    out[grey & (val >= 0.20) & (val < 0.52)] = idx["cinza"]
    chroma = ~dark & ~grey
    h = hue
    red = chroma & ((h < 12) | (h >= 345)) & (sat >= 0.40)
    orange = chroma & (h >= 12) & (h < 40) & (sat >= 0.55) & (val >= 0.55)
    brown = chroma & (h >= 8) & (h < 45) & (val < 0.55) & (sat >= 0.35)
    beige = chroma & (h >= 20) & (h < 55) & (sat < 0.40) & (val >= 0.55)
    yellow = chroma & (h >= 40) & (h < 70) & (sat >= 0.45) & (val >= 0.55)
    green = chroma & (h >= 70) & (h < 170) & (sat >= 0.20)
    blue = chroma & (h >= 170) & (h < 265) & (sat >= 0.22)
    for mask, name in ((blue, "azul"), (green, "verde"), (yellow, "amarelo"), (beige, "bege"), (orange, "laranja"),
                       (red, "vermelho")):
        out[mask] = idx[name]
    out[brown & ~orange & ~red] = idx["marrom"]
    # tons desbotados (pouca saturação) perto do cinza: contam como cinza/prata, não como "outras"
    weak = chroma & (out == idx["outras"]) & (sat < 0.30)
    out[weak & (val >= 0.52)] = idx["prata"]
    out[weak & (val < 0.52)] = idx["cinza"]
    return out


def body_color(crop: np.ndarray, category: str = "carro") -> dict:
    """Cor predominante da carroceria. Devolve {name, conf, share, low_light, pixels}.

    Usa só a faixa da lataria, descarta pixels de borda forte (faróis, grade, letreiros, frestas) e,
    de noite ou com pouca luz, reduz a confiança (a cor perde confiabilidade com pouca luz).
    """
    if crop is None or crop.size == 0:
        return {"name": None, "conf": 0.0, "share": {}, "low_light": False, "pixels": 0}
    h, w = crop.shape[:2]
    y1f, y2f, x1f, x2f = _BODY.get(category, _BODY["carro"])
    region = crop[int(h * y1f): max(int(h * y1f) + 4, int(h * y2f)), int(w * x1f): max(int(w * x1f) + 4, int(w * x2f))]
    if region.shape[0] < 6 or region.shape[1] < 6:
        return {"name": None, "conf": 0.0, "share": {}, "low_light": False, "pixels": 0}
    scale = 96.0 / max(region.shape[:2])
    if scale < 1:
        region = cv2.resize(region, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(region, (3, 3), 0)
    gray = cv2.cvtColor(blur, cv2.COLOR_BGR2GRAY)
    grad = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    keep = grad < max(40.0, float(np.percentile(grad, 80)))
    hue, sat, val = _hsv(blur)
    # brilho da cena inteira do recorte: decide se é noite / pouca luz
    whole = float(np.median(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))) / 255.0
    low_light = whole < 0.22
    valid = keep.copy()
    if valid.sum() < 30:
        valid = np.ones_like(keep)
    cls = _classify_pixels(hue, sat, val)[valid]
    counts = np.bincount(cls, minlength=len(COLORS)).astype(np.float64)
    total = counts.sum()
    if total <= 0:
        return {"name": None, "conf": 0.0, "share": {}, "low_light": low_light, "pixels": 0}
    share = counts / total
    order = np.argsort(share)[::-1]
    top, second = int(order[0]), int(order[1])
    conf = float(share[top])
    if share[second] > 0.8 * share[top]:
        conf *= 0.8                                # duas cores quase empatadas: pouca certeza
    # Tons neutros (preto/cinza/prata/branco): o gradiente de luz atravessa as fronteiras entre as classes,
    # então decide pela MEDIANA do brilho e baixa a confiança quando ela cai perto de uma fronteira.
    neutral = [COLORS.index(c) for c in ("branco", "preto", "prata", "cinza")]
    neutral_share = float(share[neutral].sum())
    if neutral_share >= 0.6:
        v = val[valid][np.isin(cls, neutral)]
        med = float(np.median(v))
        edges = (0.20, 0.50, 0.76)
        name = "preto" if med < edges[0] else "cinza" if med < edges[1] else "prata" if med < edges[2] else "branco"
        dist = min(abs(med - e) for e in edges)
        margin = min(1.0, 0.55 + dist / 0.10 * 0.45)
        top, conf = COLORS.index(name), neutral_share * margin
        share = np.zeros_like(share)
        share[top] = neutral_share
        share[second if second != top else order[2]] = 1 - neutral_share
        order = np.argsort(share)[::-1]
    if low_light:
        conf *= 0.7                                # pouca luz: cor menos confiável
        if COLORS[top] not in ("preto", "cinza"):
            conf *= 0.8
    return {"name": COLORS[top], "conf": round(min(conf, 0.99), 3), "low_light": low_light, "pixels": int(total),
            "share": {COLORS[i]: round(float(share[i]), 3) for i in order[:4] if share[i] > 0.02}}


# ------------------------------------------------------------------ qualidade do recorte
def crop_quality(crop: np.ndarray, box, frame_shape, margin: int = 4) -> float:
    """0 a 1: nitidez, tamanho e se o veículo está inteiro no quadro. Escolhe o melhor quadro do rastro."""
    if crop is None or crop.size == 0:
        return 0.0
    fh, fw = frame_shape[:2]
    x1, y1, x2, y2 = (float(v) for v in box)
    cut = x1 <= margin or y1 <= margin or x2 >= fw - margin or y2 >= fh - margin
    h, w = crop.shape[:2]
    gray = cv2.cvtColor(cv2.resize(crop, (160, max(8, int(160 * h / max(w, 1)))), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    size = min(1.0, (min(w, h) / 120.0))
    q = 0.45 * min(1.0, sharp / 220.0) + 0.40 * size + 0.15 * (0.0 if cut else 1.0)
    return round(q * (0.6 if cut else 1.0), 3)


# ------------------------------------------------------------------ descritor de aparência (Re-ID básico)
BASIC_DESCRIPTOR = "aparencia-basica@1"


def _gradient_hist(gray: np.ndarray, cell: int = 8, bins: int = 9) -> np.ndarray:
    """Histograma de orientação de gradientes por célula (HOG simples, sem depender da versão do OpenCV)."""
    g = gray.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.arctan2(gy, gx) % np.pi) / np.pi * bins
    b = np.minimum(ang.astype(np.int32), bins - 1)
    h, w = g.shape
    out = []
    for y in range(0, h - cell + 1, cell):
        for x in range(0, w - cell + 1, cell):
            hist = np.bincount(b[y:y + cell, x:x + cell].ravel(), weights=mag[y:y + cell, x:x + cell].ravel(),
                               minlength=bins).astype(np.float32)
            out.append(hist / max(float(np.linalg.norm(hist)), 1e-6))
    v = np.concatenate(out)
    return v / max(float(np.linalg.norm(v)), 1e-9)


def basic_descriptor(crop: np.ndarray) -> np.ndarray:
    """Histograma de cor da carroceria + HOG do recorte. Compara aparência geral, não identifica um veículo."""
    img = cv2.resize(crop, (64, 32), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 3, 3], [0, 180, 0, 256, 0, 256]).flatten()
    hist = np.sqrt(hist / max(hist.sum(), 1e-9))
    hog = _gradient_hist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    ar = crop.shape[1] / max(crop.shape[0], 1)
    vec = np.concatenate([0.55 * hist / max(float(np.linalg.norm(hist)), 1e-9), 0.45 * hog,
                          np.array([min(ar, 3.0) / 3.0 * 0.15], np.float32)]).astype(np.float32)
    return vec / max(float(np.linalg.norm(vec)), 1e-9)


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    if a is None or b is None or a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-9))


# ------------------------------------------------------------------ pacotes de modelos
MODELS_DIR = config.DATA_DIR / "modelos_veiculos"
_lock = threading.RLock()


class ModelError(Exception):
    pass


def _validate_manifest(m: dict, onnx_labels: int | None = None) -> dict:
    task = m.get("task")
    if task not in TASKS:
        raise ModelError("manifest.json: 'task' deve ser 'vmmr' ou 'reid'")
    for key in ("id", "version", "name"):
        if not str(m.get(key) or "").strip():
            raise ModelError(f"manifest.json: falta '{key}'")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", str(m["id"])) or not re.fullmatch(r"[A-Za-z0-9._-]{1,30}", str(m["version"])):
        raise ModelError("manifest.json: 'id' e 'version' só aceitam letras, números, ponto, hífen e sublinhado")
    inp = m.get("input") or {}
    size = inp.get("size")
    if not (isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and 16 <= v <= 1024 for v in size)):
        raise ModelError("manifest.json: input.size deve ser [altura, largura]")
    if task == "vmmr":
        labels = m.get("labels")
        if not (isinstance(labels, list) and labels and all(isinstance(x, str) and x.strip() for x in labels)):
            raise ModelError("manifest.json: 'labels' deve listar 'Marca|Modelo|Geração' de cada classe")
    if not m.get("license"):
        raise ModelError("manifest.json: informe a licença do modelo ('license')")
    return m


def parse_label(text: str) -> tuple[str, str, str | None]:
    parts = [p.strip() for p in text.split("|")]
    return parts[0], (parts[1] if len(parts) > 1 else ""), (parts[2] if len(parts) > 2 and parts[2] else None)


def install_package(data: bytes, activate: bool = False) -> dict:
    """Instala um pacote .zip com manifest.json + model.onnx. Valida tudo antes de gravar."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ModelError("O arquivo não é um pacote .zip válido")
    names = {n for n in zf.namelist() if not n.endswith("/")}
    if "manifest.json" not in names or "model.onnx" not in names:
        raise ModelError("O pacote precisa conter manifest.json e model.onnx na raiz")
    if any(n not in ("manifest.json", "model.onnx", "LICENSE", "LICENSE.txt", "README.md") for n in names):
        raise ModelError("O pacote só pode conter manifest.json, model.onnx e arquivos de licença/leitura")
    if sum(zf.getinfo(n).file_size for n in names) > 1_500_000_000:
        raise ModelError("Pacote grande demais (limite de 1,5 GB)")
    try:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ModelError("manifest.json inválido")
    _validate_manifest(manifest)
    blob = zf.read("model.onnx")
    digest = hashlib.sha256(blob).hexdigest()
    if manifest.get("sha256") and manifest["sha256"].lower() != digest:
        raise ModelError("SHA-256 do model.onnx não confere com o manifest.json (pacote corrompido ou alterado)")
    dest = MODELS_DIR / manifest["task"] / manifest["id"] / manifest["version"]
    if dest.exists():
        raise ModelError(f"A versão {manifest['version']} de {manifest['id']} já está instalada")
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        (tmp / "model.onnx").write_bytes(blob)
        # Prova de funcionamento: carrega e roda uma imagem de teste antes de aceitar
        manifest["sha256"] = digest
        (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        _selftest(tmp, manifest)
        for extra in ("LICENSE", "LICENSE.txt", "README.md"):
            if extra in names:
                (tmp / extra).write_bytes(zf.read(extra))
        tmp.rename(dest)
    except ModelError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(tmp, ignore_errors=True)
        raise ModelError(f"Não foi possível carregar o modelo: {e}")
    info = {"task": manifest["task"], "id": manifest["id"], "version": manifest["version"], "name": manifest["name"],
            "sha256": digest, "key": f"{manifest['id']}@{manifest['version']}"}
    if activate:
        set_active(manifest["task"], info["key"])
    return info


def _selftest(folder: Path, manifest: dict):
    """Carrega e roda uma imagem de teste. Com o processo de IA (padrão), lá: um modelo defeituoso que derrube o
    ONNX Runtime derruba só o processo de IA (que volta sozinho), não o servidor."""
    dummy = np.full((96, 160, 3), 127, np.uint8)
    from . import processo

    if processo.externo():
        from .processo import call_all

        try:
            res = _RemoteModel(folder, manifest).run([dummy])[0]
        finally:
            try:  # solta o modelo de teste (no Windows, a pasta não muda de nome com o arquivo aberto)
                call_all("veiculos.esquecer", str(folder))
            except Exception:  # noqa: BLE001
                log.warning("processo de IA não soltou o modelo de teste %s", folder)
    else:
        res = _Model(folder, manifest).run([dummy])[0]
    _check_selftest(res, manifest)


def _check_selftest(res: np.ndarray, manifest: dict):
    if manifest["task"] == "vmmr":
        if res.shape[-1] != len(manifest["labels"]):
            raise ModelError(f"O modelo tem {res.shape[-1]} saídas, mas o manifest lista {len(manifest['labels'])} classes")
    else:
        emb = res
        if emb.ndim != 1 or emb.shape[0] < 8:
            raise ModelError("O modelo de Re-ID deve devolver um vetor de características")


def list_installed() -> list[dict]:
    out = []
    active = get_active()
    if not MODELS_DIR.exists():
        return out
    for mf in sorted(MODELS_DIR.glob("*/*/*/manifest.json")):
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            key = f"{m['id']}@{m['version']}"
            out.append({"task": m["task"], "id": m["id"], "version": m["version"], "key": key, "name": m["name"],
                        "license": m.get("license"), "source": m.get("source"), "trained_on": m.get("trained_on"),
                        "classes": len(m.get("labels") or []), "sha256": m.get("sha256"),
                        "size_mb": round((mf.parent / "model.onnx").stat().st_size / 1e6, 1),
                        "active": active.get(m["task"]) == key,
                        "installed_at": mf.stat().st_mtime})
        except Exception:  # noqa: BLE001
            log.exception("manifesto inválido em %s", mf)
    return out


def get_active() -> dict:
    from .. import db

    row = db.one("SELECT value FROM settings WHERE key = 'veiculos:modelos'")
    try:
        return json.loads(row["value"]) if row else {}
    except ValueError:
        return {}


def set_active(task: str, key: str | None):
    from .. import db

    if key:
        if not any(m["key"] == key and m["task"] == task for m in list_installed()):
            raise ModelError("Modelo não instalado")
    cur = get_active()
    if key:
        cur[task] = key
    else:
        cur.pop(task, None)
    db.execute("INSERT INTO settings (key, value) VALUES ('veiculos:modelos', ?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(cur),))
    with _lock:
        _loaded.pop(task, None)


def remove_model(task: str, key: str):
    if get_active().get(task) == key:
        raise ModelError("Este modelo está ativo. Ative outro (ou desative) antes de remover.")
    mid, _, ver = key.partition("@")
    folder = MODELS_DIR / task / mid / ver
    if not folder.is_dir() or MODELS_DIR not in folder.resolve().parents:
        raise ModelError("Modelo não encontrado")
    shutil.rmtree(folder)


# ------------------------------------------------------------------ execução dos modelos
class _Model:
    """Sessão ONNX + pré-processamento descrito no manifest."""

    def __init__(self, folder: Path, manifest: dict):
        from . import runtime

        self.manifest = manifest
        self.size = tuple(manifest["input"]["size"])                  # (altura, largura)
        inp = manifest["input"]
        self.mean = np.array(inp.get("mean", [0.0, 0.0, 0.0]), np.float32).reshape(1, 1, 3)
        self.std = np.array(inp.get("std", [1.0, 1.0, 1.0]), np.float32).reshape(1, 1, 3)
        self.scale = float(inp.get("scale", 255.0))
        self.rgb = bool(inp.get("rgb", True))
        self.nchw = inp.get("layout", "NCHW").upper() == "NCHW"
        import os as _os
        _os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, config.AI_THREADS or 2)
        opts.inter_op_num_threads = 1
        self.provider = runtime.providers()[0]
        try:
            self.sess = ort.InferenceSession(str(folder / "model.onnx"), sess_options=opts,
                                             providers=runtime.session_providers(None, False))
        except Exception:  # noqa: BLE001
            self.provider = "CPUExecutionProvider"
            self.sess = ort.InferenceSession(str(folder / "model.onnx"), sess_options=opts,
                                             providers=["CPUExecutionProvider"])
        self.input_name = self.sess.get_inputs()[0].name
        shape = self.sess.get_inputs()[0].shape
        self.dynamic_batch = not isinstance(shape[0], int)
        self.lock = threading.Lock()

    def _prep(self, crop: np.ndarray) -> np.ndarray:
        h, w = self.size
        img = cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA if crop.shape[0] > h else cv2.INTER_LINEAR)
        if self.rgb:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        x = (img.astype(np.float32) / self.scale - self.mean) / self.std
        return np.transpose(x, (2, 0, 1)) if self.nchw else x

    def run(self, crops: list[np.ndarray]) -> list[np.ndarray]:
        xs = [self._prep(c) for c in crops]
        with self.lock:
            if self.dynamic_batch and len(xs) > 1:
                out = self.sess.run(None, {self.input_name: np.stack(xs)})[0]
                return [o.reshape(-1) if o.ndim > 1 else o for o in out]
            return [self.sess.run(None, {self.input_name: x[None]})[0].reshape(-1) for x in xs]


class _RemoteModel:
    """O mesmo _Model, rodando no processo de IA (app/ai/processo.py)."""

    def __init__(self, folder: Path, manifest: dict):
        from .processo import LOAD_TIMEOUT, call

        self._call = call
        self.folder, self.manifest = str(folder), manifest
        self.provider = call("veiculos.rodar", self.folder, [], timeout=LOAD_TIMEOUT)[1]

    def run(self, crops: list[np.ndarray]) -> list[np.ndarray]:
        out, self.provider = self._call("veiculos.rodar", self.folder, [np.ascontiguousarray(c) for c in crops])
        return out


_worker_models: dict[str, _Model] = {}


def remoto_rodar(folder: str, crops: list[np.ndarray]) -> tuple[list[np.ndarray], str]:
    """No processo de IA: carrega o modelo da pasta (uma vez) e roda os recortes."""
    with _lock:
        model = _worker_models.get(folder)
        if model is None:
            path = Path(folder)
            recebidos = (config.DATA_DIR / "ia_rede" / "veiculos").resolve()   # vindos de outro servidor (D3)
            if path.resolve().parent.parent.parent != MODELS_DIR.resolve() and path.resolve().parent != recebidos:
                raise PermissionError("pasta de modelo fora da área de modelos de veículos")
            model = _Model(path, json.loads((path / "manifest.json").read_text(encoding="utf-8")))
            if len(_worker_models) >= 4:
                _worker_models.pop(next(iter(_worker_models)))
            _worker_models[folder] = model
    return (model.run(crops) if crops else []), model.provider


def remoto_esquecer(folder: str) -> bool:
    """No processo de IA: solta o modelo de uma pasta (o de teste, antes de a instalação mudar o nome dela)."""
    with _lock:
        return _worker_models.pop(folder, None) is not None


_loaded: dict[str, tuple[str, object]] = {}


def active_model(task: str) -> _Model | None:
    """Modelo ativo da tarefa (carregado uma vez e reaproveitado). None se não houver nenhum."""
    key = get_active().get(task)
    if not key:
        return None
    with _lock:
        hit = _loaded.get(task)
        if hit and hit[0] == key:
            return hit[1]
        mid, _, ver = key.partition("@")
        folder = MODELS_DIR / task / mid / ver
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            # Por padrão a sessão fica no processo de IA separado (uma falha do modelo não derruba o servidor)
            from . import processo

            model = _RemoteModel(folder, manifest) if processo.externo() else _Model(folder, manifest)
        except Exception:  # noqa: BLE001
            log.exception("não foi possível carregar o modelo %s", key)
            return None
        _loaded[task] = (key, model)
        log.info("modelo de veículos carregado: %s (%s)", key, model.provider)
        return model


def _softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - np.max(x))
    return e / e.sum()


def predict_vmmr(crops: list[np.ndarray], thresholds: dict | None = None) -> list[dict] | None:
    """Marca/modelo/geração para cada recorte, ou None se não houver modelo VMMR ativo.

    Cada atributo traz a sua pontuação: marca = soma das classes da marca; modelo = soma das classes do
    modelo; geração = pontuação da classe (marca+modelo+geração). Quanto mais específico, menor a pontuação.
    """
    model = active_model("vmmr")
    if model is None:
        return None
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    labels = [parse_label(x) for x in model.manifest["labels"]]
    version = f"{model.manifest['id']}@{model.manifest['version']}"
    out = []
    for raw in model.run(crops):
        p = raw.astype(np.float64)
        if model.manifest.get("output", "logits") != "probs":
            p = _softmax(p)
        else:
            p = p / max(p.sum(), 1e-9)
        makes: dict[str, float] = {}
        models: dict[tuple, float] = {}
        for pr, (mk, md, gen) in zip(p, labels):
            makes[mk] = makes.get(mk, 0.0) + float(pr)
            models[(mk, md)] = models.get((mk, md), 0.0) + float(pr)
        mk = max(makes, key=makes.get)
        md_key = max((k for k in models if k[0] == mk), key=lambda k: models[k])
        gens = {(m_, d_, g_): float(pr) for pr, (m_, d_, g_) in zip(p, labels) if m_ == mk and d_ == md_key[1] and g_}
        gen_key = max(gens, key=gens.get) if gens else None
        top = np.argsort(p)[::-1][:3]
        res = {"model_version": version,
               "make": mk, "make_conf": round(makes[mk], 3),
               "model": md_key[1] or None, "model_conf": round(models[md_key], 3),
               "generation": gen_key[2] if gen_key else None, "generation_conf": round(gens[gen_key], 3) if gen_key else None,
               "top": [{"label": model.manifest["labels"][i], "score": round(float(p[i]), 3)} for i in top]}
        # Camadas de confiança por atributo: abaixo do limite, o atributo fica "não identificado"
        res["make_tier"] = tier(res["make_conf"], th["high"], th["medium"])
        res["model_tier"] = tier(res["model_conf"], th["high"], th["medium"])
        res["generation_tier"] = ("alta" if (res["generation_conf"] or 0) >= th["generation"] else
                                  "media" if (res["generation_conf"] or 0) >= th["medium"] else "baixa")
        out.append(res)
    return out


def embed(crop: np.ndarray) -> tuple[np.ndarray, str]:
    """Descritor do veículo e o nome de quem o gerou. Usa o modelo Re-ID ativo; senão, o descritor básico."""
    model = active_model("reid")
    if model is not None:
        v = model.run([crop])[0].astype(np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-9), f"{model.manifest['id']}@{model.manifest['version']}"
    return basic_descriptor(crop), BASIC_DESCRIPTOR
