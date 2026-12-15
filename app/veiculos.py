"""Vision Vehicle Intelligence: identificação visual de veículos no servidor.

Fluxo (tudo no servidor; os clientes só recebem o resultado):
  câmera → detector → rastreador → (aqui) escolhe o melhor quadro de cada veículo → fila de inferência
  → cor da carroceria + categoria + marca/modelo/geração (se houver modelo VMMR instalado) + descritor
  de aparência → cruza com a placa lida e com o cadastro → grava no banco → envia aos clientes.

Garantias:
  - A inferência roda em threads próprias, com fila limitada e descarte por câmera; nunca no caminho do
    vídeo, da gravação ou da reprodução.
  - Só 1 análise completa por veículo rastreado (até `max_analyses`, e só quando surge um quadro bem melhor).
  - Cada atributo tem a sua pontuação, origem e camada de confiança (alta / média / baixa).
    Atributo de baixa confiança não é exibido: aparece como "não identificado".
  - A identificação visual não depende da consulta externa de dados cadastrais.
  - Divergência entre imagem e cadastro gera um alerta de CONFERÊNCIA HUMANA; nunca uma acusação.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import cv2
import numpy as np
from fastapi import Depends, APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import auditoria, config, db, events, plates_log, saude, seguranca
from .acesso import need
from .ai import vehicles as ai

log = logging.getLogger("vms.veiculos")
router = APIRouter()

CONFIG_KEY = "veiculos:config"
IMAGES_DIR = config.DATA_DIR / "veiculos"
VEHICLE_LABELS = {"carro", "moto", "onibus", "caminhao"}

DEFAULT_CONFIG = {
    "enabled": False,
    "cameras": [],                  # vazio = todas as câmeras com analítico ligado
    "min_quality": 0.35,            # qualidade mínima do recorte para gastar uma inferência
    "max_analyses": 3,              # análises por veículo rastreado
    "fps_limit": 2.0,               # quantas vezes por segundo, por câmera, avalia candidatos
    "max_pending_per_camera": 3,
    "workers": 1,
    "thresholds": dict(ai.DEFAULT_THRESHOLDS),
    "retention_days": 30,
    "store_images": True,
    "store_frame": True,            # foto da cena inteira além do recorte
    "alert_divergence": True,
    "reid": {"possible": 0.80, "probable": 0.90},
    "registry_api": {
        "enabled": False, "url": "", "method": "GET", "key_header": "Authorization", "key_prefix": "Bearer ",
        "api_key": "", "timeout": 5, "ttl_days": 30, "rate_per_minute": 30, "body": "",
        "map": {"make": "marca", "model": "modelo", "version": "versao", "year_model": "anoModelo",
                "year_manufacture": "anoFabricacao", "color": "cor"},
    },
}


# ================================================================== configuração
def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


def get_config(public: bool = False) -> dict:
    row = db.one("SELECT value FROM settings WHERE key = ?", (CONFIG_KEY,))
    cfg = dict(DEFAULT_CONFIG)
    if row:
        try:
            cfg = _merge(DEFAULT_CONFIG, json.loads(row["value"]))
        except (ValueError, TypeError):
            log.warning("configuração de veículos ilegível; usando o padrão")
    if public:                       # a chave da API nunca sai do servidor
        cfg = json.loads(json.dumps(cfg))
        cfg["registry_api"]["has_key"] = bool(cfg["registry_api"].get("api_key"))
        cfg["registry_api"]["api_key"] = ""
    return cfg


class ConfigIn(BaseModel):
    enabled: bool = False
    cameras: list[int] = []
    min_quality: float = Field(0.35, ge=0.05, le=0.95)
    max_analyses: int = Field(3, ge=1, le=10)
    fps_limit: float = Field(2.0, ge=0.2, le=10)
    max_pending_per_camera: int = Field(3, ge=1, le=20)
    workers: int = Field(1, ge=1, le=8)
    high: float = Field(0.85, ge=0.5, le=0.99)
    medium: float = Field(0.60, ge=0.2, le=0.98)
    generation: float = Field(0.80, ge=0.4, le=0.99)
    retention_days: int = Field(30, ge=1, le=3650)
    store_images: bool = True
    store_frame: bool = True
    alert_divergence: bool = True
    reid_possible: float = Field(0.80, ge=0.3, le=0.99)
    reid_probable: float = Field(0.90, ge=0.4, le=0.999)
    api_enabled: bool = False
    api_url: str = Field("", max_length=400)
    api_method: str = "GET"
    api_key: str | None = None          # None = manter a atual; "" = apagar
    api_key_header: str = Field("Authorization", max_length=60)
    api_key_prefix: str = Field("Bearer ", max_length=20)
    api_timeout: int = Field(5, ge=1, le=30)
    api_ttl_days: int = Field(30, ge=1, le=365)
    api_rate: int = Field(30, ge=1, le=600)
    api_map: dict[str, str] = {}


def save_config(body: ConfigIn, ctx) -> dict:
    if body.medium >= body.high:
        raise HTTPException(400, "O limiar de confiança média deve ser menor que o da alta")
    cur = get_config()
    ids = {r["id"] for r in db.query("SELECT id FROM cameras")}
    api = cur["registry_api"]
    method = body.api_method.upper()
    if method not in ("GET", "POST"):
        raise HTTPException(400, "Método da consulta deve ser GET ou POST")
    if body.api_enabled:
        if not re.match(r"^(https://|http://(127\.0\.0\.1|localhost)[:/])", body.api_url.strip()):
            raise HTTPException(400, "A consulta externa exige endereço HTTPS (http só para esta própria máquina)")
        if "{placa}" not in body.api_url and method == "GET":
            raise HTTPException(400, "Use {placa} no endereço (ex.: https://api.exemplo.com/v1/veiculo/{placa})")
    key = api.get("api_key", "") if body.api_key is None else (seguranca.encrypt(body.api_key) if body.api_key else "")
    allowed_map = set(DEFAULT_CONFIG["registry_api"]["map"])
    new = {
        "enabled": body.enabled, "cameras": [c for c in body.cameras if c in ids], "min_quality": body.min_quality,
        "max_analyses": body.max_analyses, "fps_limit": body.fps_limit,
        "max_pending_per_camera": body.max_pending_per_camera, "workers": body.workers,
        "thresholds": {"high": body.high, "medium": body.medium, "generation": body.generation},
        "retention_days": body.retention_days, "store_images": body.store_images,
        "store_frame": body.store_frame, "alert_divergence": body.alert_divergence,
        "reid": {"possible": body.reid_possible, "probable": max(body.reid_probable, body.reid_possible)},
        "registry_api": {
            "enabled": body.api_enabled, "url": body.api_url.strip(), "method": method,
            "key_header": body.api_key_header.strip() or "Authorization", "key_prefix": body.api_key_prefix,
            "api_key": key, "timeout": body.api_timeout, "ttl_days": body.api_ttl_days, "rate_per_minute": body.api_rate,
            "body": "", "map": {**DEFAULT_CONFIG["registry_api"]["map"],
                                **{k: v for k, v in body.api_map.items() if k in allowed_map and v}},
        },
    }
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (CONFIG_KEY, json.dumps(new)))
    service.reload_config()
    shown = json.loads(json.dumps(new))
    shown["registry_api"]["api_key"] = "(definida)" if key else ""
    auditoria.log_action(ctx, "configuracao", "veículos (IA visual)", shown)
    return get_config(public=True)


# ================================================================== comparação com o cadastro
def _norm(text: str | None) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", t).strip()


_MAKE_ALIASES = {"vw": "volkswagen", "gm": "chevrolet", "chevrolet gm": "chevrolet", "mercedes": "mercedes benz",
                 "caoa chery": "chery", "land rover": "landrover"}
_COLOR_WORDS = {"branco": "branco", "branca": "branco", "preto": "preto", "preta": "preto", "prata": "prata",
                "cinza": "cinza", "grafite": "cinza", "chumbo": "cinza", "vermelho": "vermelho", "vermelha": "vermelho",
                "azul": "azul", "verde": "verde", "amarelo": "amarelo", "amarela": "amarelo", "marrom": "marrom",
                "bege": "bege", "laranja": "laranja", "dourado": "bege", "champagne": "bege"}
# cores que a câmera confunde com facilidade (sol, sombra, reflexo): divergência "leve", sem alerta
_NEAR = {frozenset(p) for p in (("branco", "prata"), ("prata", "cinza"), ("cinza", "preto"), ("branco", "bege"),
                                ("bege", "prata"), ("marrom", "preto"), ("bege", "amarelo"), ("marrom", "bege"))}


def registry_color(text: str | None) -> str | None:
    for w in _norm(text).split():
        if w in _COLOR_WORDS:
            return _COLOR_WORDS[w]
    return None


def _make_eq(a: str, b: str) -> bool:
    a, b = _MAKE_ALIASES.get(_norm(a), _norm(a)), _MAKE_ALIASES.get(_norm(b), _norm(b))
    return bool(a and b and (a == b or a in b.split() or b in a.split()))


def _model_in(visual_model: str, registry_text: str) -> bool:
    v, r = _norm(visual_model), _norm(registry_text)
    return bool(v and r and (v == r or f" {v} " in f" {r} " or r.startswith(v)))


def compare(visual: dict, registry: dict | None, th: dict | None = None) -> dict:
    """Cruza a identificação visual com o cadastro. Atributo de baixa confiança fica de fora (inconclusivo)."""
    if not registry:
        return {"status": "sem_cadastro", "fields": {}}
    th = {**ai.DEFAULT_THRESHOLDS, **(th or {})}
    fields: dict[str, dict] = {}
    reg_model = registry.get("model") or ""
    reg_make = registry.get("make") or ""
    if visual.get("make") and visual.get("make_tier") != "baixa":
        if reg_make:
            ok = _make_eq(visual["make"], reg_make) or (not reg_make and _norm(visual["make"]) in _norm(reg_model))
            fields["marca"] = {"visual": visual["make"], "cadastro": reg_make, "resultado": "compativel" if ok else "divergente"}
        elif reg_model and _norm(visual["make"]) in _norm(reg_model):
            fields["marca"] = {"visual": visual["make"], "cadastro": reg_model, "resultado": "compativel"}
    if visual.get("model") and visual.get("model_tier") != "baixa" and reg_model:
        ok = _model_in(visual["model"], reg_model)
        fields["modelo"] = {"visual": visual["model"], "cadastro": reg_model, "resultado": "compativel" if ok else "divergente"}
    vcol, rcol = visual.get("color"), registry_color(registry.get("color"))
    if vcol and rcol:
        if visual.get("low_light") or (visual.get("color_conf") or 0) < 0.60:
            res = "inconclusivo"
        elif vcol == rcol:
            res = "compativel"
        elif frozenset((vcol, rcol)) in _NEAR:
            res = "proximo"
        else:
            res = "divergente"
        fields["cor"] = {"visual": vcol, "cadastro": rcol, "resultado": res}
    results = [f["resultado"] for f in fields.values()]
    if "divergente" in results:
        status = "divergente"
    elif any(r in ("compativel", "proximo") for r in results):
        status = "compativel"
    else:
        status = "inconclusivo"
    return {"status": status, "fields": fields}


# ================================================================== consulta cadastral (local + cache + API externa)
class _RateLimit:
    def __init__(self):
        self.hits: deque[float] = deque()
        self.lock = threading.Lock()

    def allow(self, per_minute: int) -> bool:
        with self.lock:
            now = time.time()
            while self.hits and now - self.hits[0] > 60:
                self.hits.popleft()
            if len(self.hits) >= per_minute:
                return False
            self.hits.append(now)
            return True


_rate = _RateLimit()


def _json_path(data, path: str):
    cur = data
    for part in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(part)] if part.isdigit() and int(part) < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def local_registry(plate: str, company_id: int | None) -> dict | None:
    """Cadastro de veículos da própria instalação (lista de placas)."""
    from . import lpr_regras

    info = lpr_regras.lookup(plate, company_id)
    if not info or not (info.get("model") or info.get("color")):
        return None
    return {"source": "cadastro_local", "make": "", "model": info.get("model") or "", "color": info.get("color") or "",
            "owner_known": bool(info.get("owner"))}


def external_lookup(plate: str, cfg: dict, ctx_user: str = "sistema") -> dict | None:
    """Consulta a API de dados veiculares CONTRATADA pelo cliente. Só roda se configurada e habilitada."""
    api = cfg["registry_api"]
    if not api["enabled"] or not api["url"]:
        return None
    cached = db.one("SELECT data, source, fetched_ts FROM vehicle_registry_cache WHERE plate = ?", (plate,))
    if cached and time.time() - cached["fetched_ts"] < api["ttl_days"] * 86400:
        return json.loads(cached["data"])
    if not _rate.allow(api["rate_per_minute"]):
        raise RuntimeError("limite de consultas por minuto atingido")
    import urllib.error
    import urllib.request

    url = api["url"].replace("{placa}", plate)
    headers = {"Accept": "application/json", "User-Agent": "VisionIA"}
    key = seguranca.decrypt(api.get("api_key"))
    if key:
        headers[api["key_header"]] = (api["key_prefix"] or "") + key
    data = None
    if api["method"] == "POST":
        data = json.dumps({"placa": plate}).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=api["method"])
    try:
        with urllib.request.urlopen(req, timeout=api["timeout"]) as r:  # noqa: S310 (https exigido na configuração)
            payload = json.loads(r.read(1_000_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"a API respondeu HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise RuntimeError(f"falha na consulta: {type(e).__name__}")
    m = api["map"]
    reg = {"source": "api_externa", "fetched_ts": time.time()}
    for field in ("make", "model", "version", "year_model", "year_manufacture", "color"):
        v = _json_path(payload, m.get(field, "")) if m.get(field) else None
        reg[field] = str(v).strip() if v not in (None, "") else ""
    if not any(reg[f] for f in ("make", "model", "color")):
        raise RuntimeError("a resposta da API não trouxe marca, modelo nem cor nos campos configurados")
    db.execute("INSERT INTO vehicle_registry_cache (plate, data, source, fetched_ts) VALUES (?,?,?,?) "
               "ON CONFLICT(plate) DO UPDATE SET data=excluded.data, source=excluded.source, fetched_ts=excluded.fetched_ts",
               (plate, json.dumps(reg, ensure_ascii=False), "api_externa", time.time()))
    auditoria.log_action({"username": ctx_user, "id": None, "company_id": None}, "veiculo_consulta_externa", plate,
                         {"origem": "api_externa"})
    return reg


# ================================================================== serviço de análise
def _annotated(frame: np.ndarray, box, _scale: float) -> np.ndarray:
    """Foto da cena com o veículo marcado, reduzida (largura máx. 1280) para não ocupar memória nem disco."""
    img = frame.copy()
    cv2.rectangle(img, (box[0], box[1]), (box[2], box[3]), (0, 200, 255), max(2, frame.shape[1] // 640))
    if img.shape[1] > 1280:
        f = 1280 / img.shape[1]
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return img


class _TrackState:
    __slots__ = ("sighting_id", "best_crop", "best_q", "best_box", "best_frame", "analyses", "last_q", "first_ts",
                 "last_seen", "plate_sent", "category", "last_eval", "ts_first", "pending")

    def __init__(self, category: str, now: float):
        self.sighting_id: int | None = None
        self.best_crop = None
        self.best_q = 0.0
        self.best_box = None
        self.best_frame = None
        self.analyses = 0
        self.last_q = 0.0
        self.first_ts = self.last_seen = now
        self.last_eval = 0.0
        self.plate_sent: str | None = None
        self.category = category
        self.ts_first = now
        self.pending = False


class VehicleService:
    def __init__(self):
        self.cfg = dict(DEFAULT_CONFIG)
        self.cfg_t = 0.0
        self.states: dict[tuple[int, int], _TrackState] = {}
        self.lock = threading.Lock()
        self.states_lock = threading.Lock()   # várias câmeras chamam observe() ao mesmo tempo
        self.queue: queue.PriorityQueue = queue.PriorityQueue(maxsize=300)
        self.seq = 0
        self.pending: dict[int, int] = {}
        self.threads: list[threading.Thread] = []
        self.stop = threading.Event()
        self.ext_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="veh-api")
        self.metrics = {"processed": 0, "dropped": 0, "failures": 0, "lat": deque(maxlen=500), "started": time.time(),
                        "by_stage": {}, "last_ts": 0.0, "api_calls": 0, "api_failures": 0}

    # ---------------------------------------------------------- configuração
    def reload_config(self):
        self.cfg_t = 0.0

    def config(self) -> dict:
        if time.time() - self.cfg_t > 5:
            self.cfg, self.cfg_t = get_config(), time.time()
        return self.cfg

    def active_for(self, camera_id: int) -> bool:
        cfg = self.config()
        return cfg["enabled"] and (not cfg["cameras"] or camera_id in cfg["cameras"])

    # ---------------------------------------------------------- chamado pelo analítico da câmera (rápido)
    def observe(self, cam, frame: np.ndarray, tracks: list):
        """Escolhe o melhor quadro de cada veículo e enfileira a análise. Não faz inferência aqui."""
        cfg = self.config()
        now = time.time()
        cid = cam.camera_id
        self._ensure_workers(cfg)
        seen = set()
        h, w = frame.shape[:2]
        for t in tracks:
            if t.label not in VEHICLE_LABELS:
                continue
            key = (cid, t.id)
            seen.add(key)
            with self.states_lock:
                st = self.states.get(key)
                if st is None:
                    st = self.states[key] = _TrackState(t.label, now)
            st.last_seen = now
            # placa lida depois da primeira análise: atualiza o registro (cruza com o cadastro)
            if t.plate and t.plate != st.plate_sent and st.sighting_id:
                st.plate_sent = t.plate
                self._submit(cid, key, st, "plate", t.plate, t.plate_conf)
            if st.analyses >= cfg["max_analyses"] or st.pending:
                continue
            if now - st.last_eval < 1.0 / max(cfg["fps_limit"], 0.1):
                continue
            st.last_eval = now
            x1, y1, x2, y2 = (int(v) for v in t.box)
            x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
            if x2 - x1 < 40 or y2 - y1 < 30:
                continue
            crop = frame[y1:y2, x1:x2]
            q = ai.crop_quality(crop, (x1, y1, x2, y2), frame.shape)
            if q > st.best_q:
                st.best_q, st.best_crop, st.best_box = q, crop.copy(), (x1, y1, x2, y2)
                if cfg["store_frame"]:
                    st.best_frame = _annotated(frame, st.best_box, 1.0)
            if st.best_q < cfg["min_quality"]:
                continue
            first = st.analyses == 0
            # reanalisa só quando aparece um quadro bem melhor (o veículo se aproximou / ficou nítido)
            if first or st.best_q >= st.last_q * 1.35:
                # melhor quadro com a imagem do fluxo principal (maior resolução), quando houver
                self._upgrade_hd(cam, st, (w, h))
                self._submit(cid, key, st, "full", t.plate, t.plate_conf)
        self._expire(cid, seen, now)

    def _upgrade_hd(self, cam, st: _TrackState, size):
        if not cam.hd_source or st.best_box is None:
            return
        try:
            hd = cam.hd_source()
        except Exception:  # noqa: BLE001
            return
        if hd is None:
            return
        sx, sy = hd.shape[1] / size[0], hd.shape[0] / size[1]
        if sx <= 1.05 and sy <= 1.05:
            return
        x1, y1, x2, y2 = st.best_box
        c = hd[int(y1 * sy): int(y2 * sy), int(x1 * sx): int(x2 * sx)]
        if c.size:
            st.best_crop = c.copy()
            if self.cfg["store_frame"]:
                st.best_frame = _annotated(hd, (int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy)), 1.0)

    def _expire(self, cid: int, seen: set, now: float):
        with self.states_lock:
            for key in [k for k, s in self.states.items() if k[0] == cid and k not in seen and now - s.last_seen > 4]:
                self.states.pop(key, None)
            if len(self.states) > 2000:                       # proteção contra vazamento
                for key, _ in sorted(self.states.items(), key=lambda kv: kv[1].last_seen)[:500]:
                    self.states.pop(key, None)

    # ---------------------------------------------------------- fila
    def _submit(self, cid: int, key, st: _TrackState, kind: str, plate: str | None, plate_conf: float | None):
        cfg = self.cfg
        with self.lock:
            if self.pending.get(cid, 0) >= cfg["max_pending_per_camera"]:
                self.metrics["dropped"] += 1
                return
            self.seq += 1
            # prioridade: com placa > primeira análise > reanálise > atualização de placa
            prio = 0 if plate else (1 if st.analyses == 0 else 2)
            job = {"kind": kind, "camera_id": cid, "key": key, "category": st.category, "plate": plate,
                   "plate_conf": plate_conf, "crop": st.best_crop if kind == "full" else None,
                   "frame": st.best_frame if kind == "full" else None, "box": st.best_box, "quality": st.best_q,
                   "ts_first": st.ts_first, "sighting_id": st.sighting_id, "t_submit": time.time()}
            try:
                self.queue.put_nowait((prio, self.seq, job))
            except queue.Full:
                self.metrics["dropped"] += 1
                return
            self.pending[cid] = self.pending.get(cid, 0) + 1
            if kind == "full":
                st.pending = True
                st.analyses += 1
                st.last_q = st.best_q
                st.best_frame = None    # a imagem já foi para a fila; não precisa ficar presa na memória
                if plate:
                    st.plate_sent = plate

    def _ensure_workers(self, cfg: dict):
        alive = [t for t in self.threads if t.is_alive()]
        self.threads = alive
        for i in range(len(alive), cfg["workers"]):
            t = threading.Thread(target=self._loop, name=f"veh-{i}", daemon=True)
            t.start()
            self.threads.append(t)

    def _loop(self):
        while not self.stop.is_set():
            try:
                _, _, job = self.queue.get(timeout=1)
            except queue.Empty:
                continue
            cid = job["camera_id"]
            try:
                if job["kind"] == "full":
                    self._analyze(job)
                else:
                    self._plate_update(job)
                self.metrics["processed"] += 1
                self.metrics["lat"].append(time.time() - job["t_submit"])
                self.metrics["last_ts"] = time.time()
            except Exception as e:  # noqa: BLE001  (o serviço se recupera: registra e segue)
                self._fail(cid, "analise", e)
            finally:
                with self.lock:
                    self.pending[cid] = max(0, self.pending.get(cid, 1) - 1)
                st = self.states.get(job["key"])
                if st is not None and job["kind"] == "full":
                    st.pending = False

    def _fail(self, cid, stage: str, err):
        self.metrics["failures"] += 1
        self.metrics["by_stage"][stage] = self.metrics["by_stage"].get(stage, 0) + 1
        log.warning("falha em veículos (%s, câmera %s): %s", stage, cid, err)
        try:
            db.execute("INSERT INTO vehicle_failures (ts, camera_id, stage, error) VALUES (?,?,?,?)",
                       (time.time(), cid, stage, str(err)[:400]))
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------- análise completa
    def analyze_crop(self, crop: np.ndarray, category: str = "carro") -> dict:
        """Cor + categoria + marca/modelo/geração do recorte (sem gravar nada). Usada também pelo teste do admin."""
        cfg = self.config()
        res: dict = {"category": category, "category_conf": None, "sources": {}}
        try:
            col = ai.body_color(crop, category)
            res.update(color=col["name"], color_conf=col["conf"], low_light=col["low_light"], color_share=col["share"])
            res["sources"]["cor"] = "analise_de_pixels"
        except Exception as e:  # noqa: BLE001
            self._fail(None, "cor", e)
        try:
            vm = ai.predict_vmmr([crop], cfg["thresholds"])
            if vm is None:
                res["vmmr"] = "sem_modelo"
            else:
                v = vm[0]
                res["model_version"] = v["model_version"]
                res["vmmr_top"] = v["top"]
                res["make_conf"], res["model_conf"], res["generation_conf"] = v["make_conf"], v["model_conf"], v["generation_conf"]
                res["make_tier"], res["model_tier"], res["generation_tier"] = v["make_tier"], v["model_tier"], v["generation_tier"]
                # baixa confiança: o atributo não é afirmado
                res["make"] = v["make"] if v["make_tier"] != "baixa" else None
                res["model"] = v["model"] if v["model_tier"] != "baixa" and res["make"] else None
                res["generation"] = v["generation"] if v["generation_tier"] == "alta" and res["model"] else None
                for k in ("make", "model", "generation"):
                    res["sources"][k] = f"modelo_ia:{v['model_version']}"
                res["tier"] = v["model_tier"] if res["model"] else v["make_tier"]
        except Exception as e:  # noqa: BLE001
            self._fail(None, "vmmr", e)
        return res

    def _analyze(self, job: dict):
        cfg = self.config()
        crop, cid, key = job["crop"], job["camera_id"], job["key"]
        if crop is None or crop.size == 0:
            return
        res = self.analyze_crop(crop, job["category"])
        res["category_conf"] = 0.9 if job["category"] in ("carro", "moto", "onibus", "caminhao") else None
        res["sources"]["categoria"] = "detector_yolox"
        emb = emb_name = None
        try:
            vec, emb_name = ai.embed(crop)
            emb = vec.astype(np.float16).tobytes()
        except Exception as e:  # noqa: BLE001
            self._fail(cid, "reid", e)
        plate, plate_conf = job.get("plate"), job.get("plate_conf")
        if plate:
            res["sources"]["placa"] = "ocr_lpr"
        company = events.camera_company(cid)
        registry = None
        if plate:
            registry = self._registry_now(plate, company, cfg, job)
        comp = compare(res, registry, cfg["thresholds"]) if plate else None
        crop_path = image_path = None
        sid = job.get("sighting_id")
        row = {
            "plate": plate, "plate_conf": plate_conf, "category": job["category"], "category_conf": res["category_conf"],
            "color": res.get("color"), "color_conf": res.get("color_conf"), "low_light": int(bool(res.get("low_light"))),
            "make": res.get("make"), "make_conf": res.get("make_conf"), "model": res.get("model"),
            "model_conf": res.get("model_conf"), "generation": res.get("generation"),
            "generation_conf": res.get("generation_conf"), "tier": res.get("tier"),
            "model_version": res.get("model_version"),
            "vmmr_raw": json.dumps(res.get("vmmr_top") or [], ensure_ascii=False) if res.get("vmmr_top") else None,
            "quality": job["quality"], "embedding": emb, "emb_model": emb_name,
            "sources": json.dumps(res["sources"], ensure_ascii=False),
            "registry": json.dumps(registry, ensure_ascii=False) if registry else None,
            "match_status": comp["status"] if comp else None,
            "match_detail": json.dumps(comp, ensure_ascii=False) if comp else None,
        }
        now = time.time()
        if sid is None:
            sid = db.execute(
                "INSERT INTO vehicle_sightings (camera_id, track_id, company_id, ts_first, ts_last, plate, plate_conf, category, "
                "category_conf, color, color_conf, low_light, make, make_conf, model, model_conf, generation, generation_conf, "
                "tier, model_version, vmmr_raw, quality, embedding, emb_model, sources, registry, match_status, match_detail) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, key[1], company, job["ts_first"], now, row["plate"], row["plate_conf"], row["category"],
                 row["category_conf"], row["color"], row["color_conf"], row["low_light"], row["make"], row["make_conf"],
                 row["model"], row["model_conf"], row["generation"], row["generation_conf"], row["tier"],
                 row["model_version"], row["vmmr_raw"], row["quality"], row["embedding"], row["emb_model"],
                 row["sources"], row["registry"], row["match_status"], row["match_detail"]))
            st = self.states.get(key)
            if st is not None:
                st.sighting_id = sid
        else:
            sets = ", ".join(f"{k} = ?" for k in row)
            db.execute(f"UPDATE vehicle_sightings SET {sets}, ts_last = ?, analyses = analyses + 1 WHERE id = ?",
                       (*row.values(), now, sid))
        if cfg["store_images"]:
            try:
                crop_path, image_path = self._save_images(sid, crop, job.get("frame") if cfg["store_frame"] else None,
                                                          job.get("box"))
                db.execute("UPDATE vehicle_sightings SET crop_path = ?, image_path = ? WHERE id = ?",
                           (crop_path, image_path, sid))
            except Exception as e:  # noqa: BLE001
                self._fail(cid, "gravacao", e)
        summary = sighting_summary(db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,)))
        _publish(summary, company)
        self._maybe_alert(summary, cfg)
        # consulta externa em segundo plano: não segura a fila de inferência nem o vídeo
        if plate and registry is None and cfg["registry_api"]["enabled"]:
            self.ext_pool.submit(self._external_then_compare, sid, plate, company)

    def _registry_now(self, plate: str, company: int | None, cfg: dict, job) -> dict | None:
        reg = local_registry(plate, company)
        if reg:
            return reg
        cached = db.one("SELECT data, fetched_ts FROM vehicle_registry_cache WHERE plate = ?", (plate,))
        if cached and time.time() - cached["fetched_ts"] < cfg["registry_api"]["ttl_days"] * 86400:
            return json.loads(cached["data"])
        return None

    def _external_then_compare(self, sid: int, plate: str, company: int | None):
        cfg = self.config()
        try:
            self.metrics["api_calls"] += 1
            reg = external_lookup(plate, cfg)
        except Exception as e:  # noqa: BLE001
            self.metrics["api_failures"] += 1
            self._fail(None, "consulta", e)
            return
        if reg:
            self._apply_registry(sid, reg)

    def _apply_registry(self, sid: int, reg: dict):
        r = db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,))
        if not r:
            return
        cfg = self.config()
        visual = _visual_of(r)
        comp = compare(visual, reg, cfg["thresholds"])
        db.execute("UPDATE vehicle_sightings SET registry = ?, match_status = ?, match_detail = ? WHERE id = ?",
                   (json.dumps(reg, ensure_ascii=False), comp["status"], json.dumps(comp, ensure_ascii=False), sid))
        summary = sighting_summary(db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,)))
        _publish(summary, r["company_id"])
        self._maybe_alert(summary, cfg)

    def _plate_update(self, job: dict):
        """A placa foi lida depois da análise visual: grava e cruza com o cadastro."""
        sid, plate = job["sighting_id"], job["plate"]
        cfg = self.config()
        r = db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,))
        if not r or not plate:
            return
        db.execute("UPDATE vehicle_sightings SET plate = ?, plate_conf = ?, ts_last = ? WHERE id = ?",
                   (plate, job["plate_conf"], time.time(), sid))
        src = json.loads(r["sources"] or "{}")
        src["placa"] = "ocr_lpr"
        db.execute("UPDATE vehicle_sightings SET sources = ? WHERE id = ?", (json.dumps(src), sid))
        reg = self._registry_now(plate, r["company_id"], cfg, job)
        if reg:
            self._apply_registry(sid, reg)
        else:
            summary = sighting_summary(db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,)))
            _publish(summary, r["company_id"])
            if cfg["registry_api"]["enabled"]:
                self.ext_pool.submit(self._external_then_compare, sid, plate, r["company_id"])

    def _maybe_alert(self, s: dict, cfg: dict):
        if not cfg["alert_divergence"] or s.get("match_status") != "divergente":
            return
        if db.one("SELECT 1 FROM events WHERE type = 'veiculo_divergencia' AND data LIKE ?", (f'%"sighting": {s["id"]},%',)):
            return
        det = s.get("match_detail") or {}
        parts = [f"{k}: cadastro {v['cadastro']} × imagem {v['visual']}" for k, v in det.get("fields", {}).items()
                 if v["resultado"] == "divergente"]
        events.record(s["camera_id"], "veiculo_divergencia",
                      f"Conferir veículo {s['plate']}: " + "; ".join(parts) + " (conferência humana)",
                      {"sighting": s["id"], "plate": s["plate"], "divergencias": det.get("fields"),
                       "observacao": "A imagem difere do cadastro. Isso não indica fraude por si só: confira o veículo."})

    # ---------------------------------------------------------- imagens (cifradas em disco)
    def _save_images(self, sid: int, crop: np.ndarray, frame: np.ndarray | None, box):
        day = datetime.now().strftime("%Y%m%d")
        folder = IMAGES_DIR / day
        folder.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise RuntimeError("falha ao codificar o recorte")
        cp = folder / f"{sid}_crop.vimg"
        cp.write_bytes(seguranca.encrypt_bytes(buf.tobytes()))
        ip = None
        if frame is not None:
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok:
                ip = folder / f"{sid}_frame.vimg"
                ip.write_bytes(seguranca.encrypt_bytes(buf.tobytes()))
        return f"{day}/{cp.name}", (f"{day}/{ip.name}" if ip else None)

    # ---------------------------------------------------------- manutenção e métricas
    def status(self) -> dict:
        lat = sorted(self.metrics["lat"])
        p = lambda q: round(lat[min(len(lat) - 1, int(len(lat) * q))] * 1000) if lat else None  # noqa: E731
        up = max(1.0, time.time() - self.metrics["started"])
        return {"workers": len([t for t in self.threads if t.is_alive()]), "queue": self.queue.qsize(),
                "pending_by_camera": dict(self.pending), "processed": self.metrics["processed"],
                "per_minute": round(self.metrics["processed"] / up * 60, 1), "dropped": self.metrics["dropped"],
                "failures": self.metrics["failures"], "failures_by_stage": self.metrics["by_stage"],
                "latency_ms": {"p50": p(0.5), "p95": p(0.95), "avg": round(sum(lat) / len(lat) * 1000) if lat else None},
                "tracking": len(self.states), "last_ts": self.metrics["last_ts"],
                "api": {"calls": self.metrics["api_calls"], "failures": self.metrics["api_failures"]}}


service = VehicleService()


# ================================================================== saída
def _visual_of(r: dict) -> dict:
    cfg = service.config()["thresholds"]
    return {"make": r["make"], "model": r["model"], "color": r["color"], "color_conf": r["color_conf"],
            "low_light": bool(r["low_light"]), "make_tier": ai.tier(r["make_conf"], cfg["high"], cfg["medium"]),
            "model_tier": ai.tier(r["model_conf"], cfg["high"], cfg["medium"])}


def _publish(summary: dict, company_id: int | None):
    """Envia aos clientes em tempo real (o filtro por permissão, câmera e empresa fica no /api/events/stream)."""
    events.bus.publish({"kind": "vehicle", "camera_id": summary["camera_id"], "company_id": company_id,
                        "sighting": summary})


def sighting_summary(r: dict, detail: bool = False) -> dict:
    cfg = service.config()["thresholds"]
    t = lambda v: ai.tier(v, cfg["high"], cfg["medium"])  # noqa: E731
    gen_tier = None if r["generation_conf"] is None else (
        "alta" if r["generation_conf"] >= cfg["generation"] else "media" if r["generation_conf"] >= cfg["medium"] else "baixa")

    def attr(value, conf, tier_):
        return {"value": value, "conf": conf, "tier": tier_ if value else "baixa"}

    out = {
        "id": r["id"], "camera_id": r["camera_id"], "track_id": r["track_id"], "ts_first": r["ts_first"], "ts_last": r["ts_last"],
        "plate": r["plate"], "plate_conf": r["plate_conf"],
        "category": attr(r["category"], r["category_conf"], t(r["category_conf"])),
        "color": attr(r["color"], r["color_conf"], t(r["color_conf"])),
        "make": attr(r["make"], r["make_conf"], t(r["make_conf"])),
        "model": attr(r["model"], r["model_conf"], t(r["model_conf"])),
        "generation": attr(r["generation"], r["generation_conf"], gen_tier),
        "low_light": bool(r["low_light"]), "quality": r["quality"], "model_version": r["model_version"],
        "analyses": r["analyses"], "has_crop": bool(r["crop_path"]), "has_frame": bool(r["image_path"]),
        "match_status": r["match_status"], "review": r["review"],
        "vmmr": "ativo" if r["model_version"] else "sem_modelo",
        "match_detail": json.loads(r["match_detail"]) if r.get("match_detail") else None,
        "registry": json.loads(r["registry"]) if r.get("registry") else None,
        "sources": json.loads(r["sources"] or "{}"),
    }
    if detail:
        out["vmmr_top"] = json.loads(r["vmmr_raw"]) if r.get("vmmr_raw") else []
        out["emb_model"] = r["emb_model"]
        out["correction"] = json.loads(r["correction"]) if r.get("correction") else None
        out["review_by"], out["review_ts"] = r["review_by"], r["review_ts"]
    return out


def cleanup():
    """Retenção configurável: apaga registros e imagens antigas."""
    cfg = get_config()
    cutoff = time.time() - cfg["retention_days"] * 86400
    for r in db.query("SELECT id, crop_path, image_path FROM vehicle_sightings WHERE ts_last < ?", (cutoff,)):
        for p in (r["crop_path"], r["image_path"]):
            if p:
                (IMAGES_DIR / p).unlink(missing_ok=True)
    n = db.execute("DELETE FROM vehicle_sightings WHERE ts_last < ?", (cutoff,))
    db.execute("DELETE FROM vehicle_failures WHERE ts < ?", (time.time() - 30 * 86400,))
    # Cache da consulta ao cadastro de veículos: vencido não serve mais (é consultado de novo) e é dado pessoal
    db.execute("DELETE FROM vehicle_registry_cache WHERE fetched_ts < ?",
               (time.time() - int(cfg["registry_api"]["ttl_days"]) * 86400,))
    for d in IMAGES_DIR.glob("*") if IMAGES_DIR.exists() else []:
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    return n


# ================================================================== API do operador
def _scope(ctx) -> tuple[str, list]:
    sql, args = "", []
    q, a = ctx.camera_sql("camera_id")
    sql += q
    args += a
    if ctx.company_id is not None:
        sql += " AND (company_id = ? OR company_id IS NULL)"
        args.append(ctx.company_id)
    return sql, args


def _get(ctx, sid: int) -> dict:
    sql, args = _scope(ctx)
    r = db.one(f"SELECT * FROM vehicle_sightings WHERE id = ?{sql}", (sid, *args))
    if not r:
        raise HTTPException(404, "Registro não encontrado")
    return r


@router.get("/api/veiculos")
def search(make: str = "", model: str = "", color: str = "", category: str = "", plate: str = "", camera_id: int | None = None,
           since: float | None = None, until: float | None = None, match: str = "", tier: str = "", review: str = "",
           limit: int = 60, offset: int = 0, ctx=need("vehicles.view")):
    sql, args = _scope(ctx)
    where = "1=1" + sql
    if make:
        where += " AND make = ? COLLATE NOCASE"
        args.append(make)
    if model:
        where += " AND model = ? COLLATE NOCASE"
        args.append(model)
    if color:
        where += " AND color = ?"
        args.append(color)
    if category:
        where += " AND category = ?"
        args.append(category)
    if plate:
        clean = plates_log.clean(plate)
        if not clean:
            raise HTTPException(400, "Placa inválida")
        where += " AND plate IS NOT NULL AND REPLACE(UPPER(plate), '-', '') LIKE ?"
        args.append(f"%{clean}%")
    if camera_id:
        where += " AND camera_id = ?"
        args.append(camera_id)
    if since:
        where += " AND ts_last >= ?"
        args.append(since)
    if until:
        where += " AND ts_first <= ?"
        args.append(until)
    if match:
        where += " AND match_status = ?"
        args.append(match)
    if tier:
        where += " AND tier = ?"
        args.append(tier)
    if review:
        where += " AND review = ?"
        args.append(review)
    limit = max(1, min(limit, 200))
    total = db.one(f"SELECT COUNT(*) AS n FROM vehicle_sightings WHERE {where}", tuple(args))["n"]
    rows = db.query(f"SELECT * FROM vehicle_sightings WHERE {where} ORDER BY ts_last DESC LIMIT ? OFFSET ?",
                    (*args, limit, max(0, offset)))
    auditoria.log_action(ctx, "veiculo_consulta", "busca",
                         {k: v for k, v in dict(make=make, model=model, color=color, category=category, plate=plate,
                                                camera=camera_id, match=match).items() if v})
    return {"total": total, "items": [sighting_summary(r) for r in rows]}


@router.get("/api/veiculos/filtros")
def filters(ctx=need("vehicles.view")):
    sql, args = _scope(ctx)
    q = lambda col: [r[col] for r in db.query(  # noqa: E731
        f"SELECT DISTINCT {col} FROM vehicle_sightings WHERE {col} IS NOT NULL{sql} ORDER BY {col}", tuple(args))]
    models = db.query(f"SELECT DISTINCT make, model FROM vehicle_sightings WHERE model IS NOT NULL{sql} ORDER BY make, model",
                      tuple(args))
    return {"makes": q("make"), "models": models, "colors": ai.COLORS, "categories": ai.CATEGORIES}


@router.get("/api/veiculos/resumo")
def summary(hours: int = 24, ctx=need("vehicles.view")):
    sql, args = _scope(ctx)
    since = time.time() - max(1, min(hours, 720)) * 3600
    rows = db.query(f"SELECT category, color, make, match_status, tier FROM vehicle_sightings WHERE ts_last >= ?{sql}",
                    (since, *args))

    def count(key, skip_none=True):
        out: dict = {}
        for r in rows:
            v = r[key]
            if v is None and skip_none:
                continue
            out[v] = out.get(v, 0) + 1
        return out
    return {"total": len(rows), "by_category": count("category"), "by_color": count("color"), "by_make": count("make"),
            "divergences": sum(1 for r in rows if r["match_status"] == "divergente"),
            "identified": sum(1 for r in rows if r["tier"] in ("alta", "media"))}


@router.get("/api/veiculos/{sid}")
def detail(sid: int, ctx=need("vehicles.view")):
    r = _get(ctx, sid)
    out = sighting_summary(r, detail=True)
    sql, args = _scope(ctx)
    history = []
    if r["plate"]:
        history = [sighting_summary(x) for x in db.query(
            f"SELECT * FROM vehicle_sightings WHERE plate = ? AND id != ?{sql} ORDER BY ts_last DESC LIMIT 30",
            (r["plate"], sid, *args))]
    out["history"] = history
    cam = db.one("SELECT name FROM cameras WHERE id = ?", (r["camera_id"],))
    out["camera_name"] = cam["name"] if cam else None
    auditoria.log_action(ctx, "veiculo_consulta", f"#{sid}", {"placa": r["plate"], "acao": "detalhe"})
    return out


@router.get("/api/veiculos/{sid}/imagem")
def image(sid: int, tipo: str = "crop", ctx=need("vehicles.view")):
    r = _get(ctx, sid)
    rel = r["crop_path"] if tipo == "crop" else r["image_path"]
    if not rel:
        raise HTTPException(404, "Imagem não armazenada")
    path = (IMAGES_DIR / rel).resolve()
    if IMAGES_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "Imagem não encontrada")
    return Response(seguranca.decrypt_bytes(path.read_bytes()), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"})


class ReviewIn(BaseModel):
    action: str                       # confirmar / corrigir / descartar
    make: str = Field("", max_length=60)
    model: str = Field("", max_length=60)
    generation: str = Field("", max_length=40)
    color: str = Field("", max_length=20)
    note: str = Field("", max_length=300)


@router.post("/api/veiculos/{sid}/revisao")
def review(sid: int, body: ReviewIn, ctx=need("vehicles.review")):
    r = _get(ctx, sid)
    if body.action not in ("confirmar", "corrigir", "descartar"):
        raise HTTPException(400, "Ação inválida")
    status = {"confirmar": "confirmado", "corrigir": "corrigido", "descartar": "descartado"}[body.action]
    corr = None
    if body.action == "corrigir":
        if body.color and body.color not in ai.COLORS:
            raise HTTPException(400, "Cor inválida")
        corr = {k: v for k, v in {"make": body.make, "model": body.model, "generation": body.generation,
                                  "color": body.color, "note": body.note}.items() if v}
        if not corr or set(corr) == {"note"}:
            raise HTTPException(400, "Informe o que estava errado (marca, modelo, geração ou cor)")
    db.execute("UPDATE vehicle_sightings SET review = ?, review_by = ?, review_ts = ?, correction = ? WHERE id = ?",
               (status, ctx.username, time.time(), json.dumps(corr, ensure_ascii=False) if corr else None, sid))
    auditoria.log_action(ctx, "veiculo_revisao", f"#{sid}", {"acao": body.action, "placa": r["plate"], "correcao": corr})
    return sighting_summary(db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,)), detail=True)


@router.get("/api/veiculos/{sid}/semelhantes")
def similar(sid: int, hours: int = 24, limit: int = 12, ctx=need("vehicles.reid")):
    """Possíveis passagens do mesmo veículo em outras câmeras (Re-ID). Nunca afirma identidade."""
    r = _get(ctx, sid)
    if not r["embedding"]:
        raise HTTPException(409, "Este registro não tem descritor de aparência")
    cfg = service.config()
    th = cfg["reid"]
    sql, args = _scope(ctx)
    since = r["ts_first"] - max(1, min(hours, 168)) * 3600
    rows = db.query(f"SELECT * FROM vehicle_sightings WHERE id != ? AND emb_model = ? AND embedding IS NOT NULL "
                    f"AND ts_last >= ? AND ts_first <= ?{sql} ORDER BY ts_last DESC LIMIT 3000",
                    (sid, r["emb_model"], since, r["ts_last"] + hours * 3600, *args))
    ref = np.frombuffer(r["embedding"], np.float16).astype(np.float32)
    out = []
    for c in rows:
        if c["camera_id"] == r["camera_id"] and c["track_id"] == r["track_id"]:
            continue
        if c["category"] and r["category"] and c["category"] != r["category"]:
            continue
        # cores claramente diferentes (as duas medidas com boa confiança) descartam a correspondência
        if (c["color"] and r["color"] and c["color"] != r["color"] and (c["color_conf"] or 0) >= 0.8 and
                (r["color_conf"] or 0) >= 0.8 and frozenset((c["color"], r["color"])) not in _NEAR):
            continue
        v = np.frombuffer(c["embedding"], np.float16).astype(np.float32)
        sim = ai.similarity(ref, v)
        if sim < th["possible"]:
            continue
        # placas lidas e diferentes: veículos diferentes (a placa pesa mais que a aparência)
        if c["plate"] and r["plate"] and plates_log.normalize(c["plate"]) != plates_log.normalize(r["plate"]):
            continue
        same_plate = bool(c["plate"] and r["plate"] and plates_log.normalize(c["plate"]) == plates_log.normalize(r["plate"]))
        level = "provavel" if sim >= th["probable"] or same_plate else "possivel"
        out.append({**sighting_summary(c), "similarity": round(sim, 3),
                    "level": level, "same_plate": same_plate})
    out.sort(key=lambda x: (x["same_plate"], x["similarity"]), reverse=True)
    auditoria.log_action(ctx, "veiculo_consulta", f"#{sid}", {"acao": "semelhantes", "candidatos": len(out)})
    basic = r["emb_model"] == ai.BASIC_DESCRIPTOR
    return {"reference": sighting_summary(r), "descriptor": r["emb_model"], "items": out[:max(1, min(limit, 50))],
            "notice": ("Comparação por aparência geral (cor, forma e textura): indica semelhança, não identidade. "
                       + ("Instale um modelo de Re-ID treinado para maior precisão. " if basic else "")
                       + "Confirme visualmente antes de concluir.")}


# ================================================================== API do administrador
def _server_admin(ctx=need("vehicles.manage")):
    """A configuração de veículos (modelos, API externa, retenção) vale para o servidor inteiro, todas as empresas:
    só quem administra o servidor (settings.manage) mexe nela. O administrador de uma empresa não."""
    if not ctx.can("settings.manage"):
        raise HTTPException(403, "A administração do Vision Vehicle vale para todas as empresas: só o administrador do servidor")
    return ctx


@router.get("/api/veiculos-admin/config")
def read_config(ctx=Depends(_server_admin)):
    cams = db.query("SELECT id, name FROM cameras ORDER BY name")
    return {"config": get_config(public=True), "cameras": cams, "colors": ai.COLORS}


@router.put("/api/veiculos-admin/config")
def write_config(body: ConfigIn, ctx=Depends(_server_admin)):
    return save_config(body, ctx)


@router.get("/api/veiculos-admin/status")
def status(ctx=Depends(_server_admin)):
    s = service.status()
    last = saude.last() or {}
    gpus = last.get("gpus") or []
    sql_total = db.one("SELECT COUNT(*) AS n FROM vehicle_sightings")["n"]
    day = time.time() - 86400
    rows = db.query("SELECT tier, review, match_status, model_version FROM vehicle_sightings WHERE ts_last >= ?", (day,))
    rev = db.query("SELECT review, make, model, correction FROM vehicle_sightings WHERE review IN ('confirmado','corrigido') "
                   "AND model_version IS NOT NULL")
    confirmed = sum(1 for r in rev if r["review"] == "confirmado")
    accuracy = {"reviewed": len(rev), "confirmed": confirmed,
                "rate": round(confirmed / len(rev), 3) if rev else None,
                "note": "Medida só com identificações conferidas por operadores (confirmadas ou corrigidas)."}
    from .ai import runtime

    active = ai.get_active()
    return {
        "enabled": get_config()["enabled"], "service": s,
        "hardware": {"cpu": last.get("cpu"), "ram_percent": last.get("ram_percent"), "temp": last.get("temp"),
                     "gpus": gpus, "provider": runtime.providers()[0]},
        "models": {"active": active, "vmmr_ready": ai.active_model("vmmr") is not None if active.get("vmmr") else False,
                   "reid": active.get("reid") or ai.BASIC_DESCRIPTOR},
        "counts": {"total": sql_total, "last_24h": len(rows),
                   "identified_24h": sum(1 for r in rows if r["tier"] in ("alta", "media")),
                   "divergences_24h": sum(1 for r in rows if r["match_status"] == "divergente")},
        "accuracy": accuracy,
        "storage": {"images_mb": round(sum(f.stat().st_size for f in IMAGES_DIR.rglob("*.vimg")) / 1e6, 1) if IMAGES_DIR.exists() else 0},
    }


@router.get("/api/veiculos-admin/falhas")
def failures(limit: int = 100, ctx=Depends(_server_admin)):
    return db.query("SELECT * FROM vehicle_failures ORDER BY ts DESC LIMIT ?", (max(1, min(limit, 500)),))


@router.get("/api/veiculos-admin/modelos")
def models(ctx=Depends(_server_admin)):
    return {"installed": ai.list_installed(), "active": ai.get_active(), "tasks": ai.TASKS,
            "basic_descriptor": ai.BASIC_DESCRIPTOR, "format": MODEL_FORMAT_HELP}


MODEL_FORMAT_HELP = (
    "Pacote .zip com manifest.json e model.onnx. manifest.json: {task: 'vmmr'|'reid', id, name, version, license, "
    "source, trained_on, sha256 (opcional), input: {size:[altura,largura], mean, std, scale, rgb, layout}, "
    "output: 'logits'|'probs', labels: ['Marca|Modelo|Geração', ...] (vmmr)}.")


@router.post("/api/veiculos-admin/modelos")
async def upload_model(file: UploadFile = File(...), activate: bool = False, ctx=Depends(_server_admin)):
    data = await file.read()
    if len(data) > 1_500_000_000:
        raise HTTPException(413, "Pacote grande demais")
    try:
        info = ai.install_package(data, activate=activate)
    except ai.ModelError as e:
        raise HTTPException(400, str(e))
    auditoria.log_action(ctx, "veiculo_modelo", info["key"], {"acao": "instalado", "ativado": activate,
                                                              "sha256": info["sha256"], "tarefa": info["task"]})
    return info


class ActivateIn(BaseModel):
    task: str
    key: str | None = None


@router.post("/api/veiculos-admin/modelos/ativar")
def activate_model(body: ActivateIn, ctx=Depends(_server_admin)):
    if body.task not in ai.TASKS:
        raise HTTPException(400, "Tarefa inválida")
    try:
        ai.set_active(body.task, body.key)
    except ai.ModelError as e:
        raise HTTPException(400, str(e))
    auditoria.log_action(ctx, "veiculo_modelo", body.key or body.task, {"acao": "ativado" if body.key else "desativado",
                                                                        "tarefa": body.task})
    return {"active": ai.get_active()}


@router.delete("/api/veiculos-admin/modelos/{task}/{key}")
def delete_model(task: str, key: str, ctx=Depends(_server_admin)):
    try:
        ai.remove_model(task, key)
    except ai.ModelError as e:
        raise HTTPException(400, str(e))
    auditoria.log_action(ctx, "veiculo_modelo", key, {"acao": "removido", "tarefa": task})
    return {"ok": True}


@router.post("/api/veiculos-admin/testar-imagem")
async def test_image(file: UploadFile = File(...), category: str = "carro", ctx=Depends(_server_admin)):
    """Roda cor + marca/modelo numa imagem enviada (sem gravar), para validar um modelo recém-instalado."""
    raw = np.frombuffer(await file.read(), np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Imagem inválida")
    if category not in ai.CATEGORIES:
        category = "carro"
    t0 = time.time()
    res = service.analyze_crop(img, category)
    res["ms"] = round((time.time() - t0) * 1000)
    res["quality"] = ai.crop_quality(img, (5, 5, img.shape[1] - 5, img.shape[0] - 5), img.shape)
    return res


class LookupTestIn(BaseModel):
    plate: str = Field(min_length=5, max_length=8)


@router.post("/api/veiculos-admin/testar-consulta")
def test_lookup(body: LookupTestIn, ctx=Depends(_server_admin)):
    plate = plates_log.clean(body.plate)
    cfg = get_config()
    if not cfg["registry_api"]["enabled"]:
        raise HTTPException(409, "A consulta externa está desligada. Configure e habilite primeiro.")
    try:
        reg = external_lookup(plate, cfg, ctx.username)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    auditoria.log_action(ctx, "veiculo_consulta_externa", plate, {"origem": "teste_do_administrador"})
    return {"registry": reg}
