"""Regras de analíticos por câmera: cerca virtual, permanência, lotação, linha/contagem, placas e rostos."""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from datetime import datetime

import cv2
import numpy as np

from . import db, events
from .ai.detector import VEHICLES, Detector
from .ai.tracker import Track, Tracker

log = logging.getLogger("vms.analytics")

DEFAULT_CONFIG = {
    "enabled": False,
    "fps": 5,
    "confidence": 0.45,
    "classes": ["pessoa", "carro", "moto", "onibus", "caminhao", "bicicleta"],
    "zones": [],
    "lines": [],
    "lpr": {"enabled": False, "mode": "veiculos", "min_confidence": 0.8},
    "face": {"enabled": False, "threshold": 0.45, "alert_unknown": False},
}


def merged_config(cfg: dict | None) -> dict:
    out = {**DEFAULT_CONFIG, **(cfg or {})}
    out["lpr"] = {**DEFAULT_CONFIG["lpr"], **(cfg or {}).get("lpr", {})}
    out["face"] = {**DEFAULT_CONFIG["face"], **(cfg or {}).get("face", {})}
    return out


class AIService:
    """Modelos carregados uma única vez e compartilhados entre todas as câmeras."""

    _lock = threading.Lock()
    _detector: Detector | None = None
    _face_det = None
    _face_emb = None
    _plates = None
    gallery = None

    @classmethod
    def detector(cls) -> Detector:
        with cls._lock:
            if cls._detector is None:
                cls._detector = Detector()
            return cls._detector

    @classmethod
    def faces(cls):
        with cls._lock:
            if cls._face_det is None:
                from .ai.faces import FaceDetector, FaceEmbedder, FaceGallery

                cls._face_det = FaceDetector()
                cls._face_emb = FaceEmbedder()
                cls.gallery = FaceGallery()
                cls.reload_gallery_locked()
            return cls._face_det, cls._face_emb, cls.gallery

    @classmethod
    def reload_gallery(cls):
        with cls._lock:
            if cls.gallery is not None:
                cls.reload_gallery_locked()

    @classmethod
    def reload_gallery_locked(cls):
        rows = db.query("SELECT person_id, embedding FROM face_embeddings WHERE model = ?",
                        (cls._face_emb.model_file,))
        cls.gallery.load([(r["person_id"], r["embedding"]) for r in rows])

    @classmethod
    def plates(cls):
        with cls._lock:
            if cls._plates is None:
                from .ai.plates import PlateReader

                cls._plates = PlateReader()
            return cls._plates


def _side(a, b, p) -> float:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _segments_cross(p1, p2, a, b) -> bool:
    d1, d2 = _side(a, b, p1), _side(a, b, p2)
    d3, d4 = _side(p1, p2, a), _side(p1, p2, b)
    return d1 * d2 < 0 and d3 * d4 < 0


def _in_schedule(rule: dict) -> bool:
    sch = rule.get("schedule")
    if not sch or not sch.get("start") or not sch.get("end"):
        return True
    now = datetime.now().strftime("%H:%M")
    start, end = sch["start"], sch["end"]
    return start <= now < end if start <= end else (now >= start or now < end)


class CameraAnalytics:
    def __init__(self, camera_id: int, camera_name: str, cfg: dict):
        self.camera_id = camera_id
        self.camera_name = camera_name
        self.cfg = merged_config(cfg)
        self.tracker = Tracker()
        self.overlay: list[dict] = []
        self.line_crossed: dict[tuple[int, str], float] = {}
        self.last_occupancy_alert: dict[str, float] = {}
        self.recent_plates: dict[str, float] = {}
        self.plate_log_t: dict[str, float] = {}
        self.recent_faces: list[tuple[np.ndarray, float]] = []
        self.plate_votes: dict[int, dict[str, float]] = defaultdict(dict)
        self.zone_counts: dict[str, int] = {}
        self.stats = {"last_ms": 0.0, "frames": 0}

    def update_config(self, cfg: dict):
        self.cfg = merged_config(cfg)

    # ------------------------------------------------------------------ principal
    def process(self, frame: np.ndarray):
        cfg = self.cfg
        t0 = time.time()
        h, w = frame.shape[:2]
        dets = AIService.detector().detect(frame, cfg["confidence"], set(cfg["classes"]) or None)
        tracks = [t for t in self.tracker.update(dets, w, h) if t.confirmed]
        overlay: list[dict] = []

        self._zones(frame, tracks, w, h, overlay)
        self._lines(frame, tracks)
        if cfg["lpr"]["enabled"]:
            self._lpr(frame, tracks)
        if cfg["face"]["enabled"]:
            self._faces(frame, tracks)

        for t in tracks:
            text = t.label
            color = (0, 200, 255) if t.label in VEHICLES else (0, 255, 0)
            if t.plate:
                text += f" {t.plate}"
            if t.face_name:
                text += f" {t.face_name}"
                color = (0, 0, 255) if t.face_name.startswith("⚠") else (255, 200, 0)
            if t.zones_inside:
                color = (0, 0, 255)
            overlay.append({"box": t.box.tolist(), "text": f"#{t.id} {text}", "color": color})
        self.overlay = overlay
        self.stats["last_ms"] = (time.time() - t0) * 1000
        self.stats["frames"] += 1
        self._cleanup()

    # ------------------------------------------------------------------ áreas
    def _zones(self, frame, tracks: list[Track], w, h, overlay):
        for z in self.cfg["zones"]:
            pts = np.array(z["points"], np.float32)
            if len(pts) < 3:
                continue
            classes = set(z.get("classes") or self.cfg["classes"])
            active = _in_schedule(z)
            inside = []
            for t in tracks:
                if t.label not in classes:
                    continue
                p = t.history[-1] if t.history else None
                if p is None or cv2.pointPolygonTest(pts, p, False) < 0:
                    t.zones_inside.pop(z["id"], None)
                    continue
                inside.append(t)
                entered = t.zones_inside.setdefault(z["id"], time.time())
                if not active or z["id"] in t.zones_alerted:
                    continue
                mode = z.get("mode", "intrusao")
                if mode == "intrusao":
                    t.zones_alerted.add(z["id"])
                    events.record(self.camera_id, "intrusao", f"{t.label.capitalize()} entrou em {z['name']}",
                                  {"zone": z["id"], "zone_name": z["name"], "label": t.label, "track": t.id},
                                  frame, t.box)
                elif mode == "permanencia" and time.time() - entered >= float(z.get("dwell_seconds", 10)):
                    t.zones_alerted.add(z["id"])
                    secs = int(time.time() - entered)
                    events.record(self.camera_id, "permanencia",
                                  f"{t.label.capitalize()} parado(a) há {secs}s em {z['name']}",
                                  {"zone": z["id"], "zone_name": z["name"], "label": t.label, "seconds": secs},
                                  frame, t.box)
            self.zone_counts[z["id"]] = len(inside)
            limit = int(z.get("max_objects") or 0)
            if active and limit and len(inside) > limit:
                if time.time() - self.last_occupancy_alert.get(z["id"], 0) > 60:
                    self.last_occupancy_alert[z["id"]] = time.time()
                    events.record(self.camera_id, "lotacao",
                                  f"Lotação em {z['name']}: {len(inside)} (limite {limit})",
                                  {"zone": z["id"], "zone_name": z["name"], "count": len(inside), "limit": limit},
                                  frame)

    # ------------------------------------------------------------------ linhas
    def _lines(self, frame, tracks: list[Track]):
        for ln in self.cfg["lines"]:
            a, b = ln["a"], ln["b"]
            classes = set(ln.get("classes") or self.cfg["classes"])
            for t in tracks:
                if t.label not in classes or len(t.history) < 2:
                    continue
                p1, p2 = t.history[-2], t.history[-1]
                if not _segments_cross(p1, p2, a, b):
                    continue
                key = (t.id, ln["id"])
                if time.time() - self.line_crossed.get(key, 0) < 2:
                    continue
                self.line_crossed[key] = time.time()
                # Lado positivo -> negativo = "entrada" (seta desenhada na interface)
                direction = "entrada" if _side(a, b, p1) > 0 else "saida"
                wanted = ln.get("direction", "ambos")
                if wanted != "ambos" and wanted != direction:
                    continue
                if ln.get("count", True):
                    events.add_count(self.camera_id, ln["id"], t.label, direction)
                if ln.get("alert", False) and _in_schedule(ln):
                    events.record(self.camera_id, "linha",
                                  f"{t.label.capitalize()} cruzou {ln['name']} ({direction})",
                                  {"line": ln["id"], "line_name": ln["name"], "label": t.label,
                                   "direction": direction}, frame, t.box)

    # ------------------------------------------------------------------ placas
    def _lpr(self, frame, tracks: list[Track]):
        reader = AIService.plates()
        min_conf = float(self.cfg["lpr"].get("min_confidence", 0.8))
        h, w = frame.shape[:2]
        if self.cfg["lpr"].get("mode") == "quadro_inteiro":
            for p in reader.read(frame):
                if p.confidence >= min_conf and (p.valid_br or len(p.text) >= 5):
                    self._log_plate(frame, p.text, p.confidence, p.box)
                    self._report_plate(frame, p.text, p.confidence, p.box, None)
            return
        for t in tracks:
            if t.label not in VEHICLES or t.plate_reported:
                continue
            x1, y1, x2, y2 = t.box.astype(int)
            if (x2 - x1) < 60:
                continue
            pad = int((x2 - x1) * 0.1)
            cx1, cy1 = max(0, x1 - pad), max(0, y1 - pad)
            crop = frame[cy1: min(h, y2 + pad), cx1: min(w, x2 + pad)]
            for p in reader.read(crop):
                if p.confidence < min_conf * 0.75:
                    continue
                votes = self.plate_votes[t.id]
                votes[p.text] = votes.get(p.text, 0) + p.confidence + (0.5 if p.valid_br else 0)
                best, score = max(votes.items(), key=lambda kv: kv[1])
                t.plate, t.plate_conf = best, p.confidence
                if score >= 2.0 or (p.valid_br and p.confidence >= min_conf):
                    t.plate_reported = True
                    box = p.box + np.array([cx1, cy1, cx1, cy1])
                    self._log_plate(frame, best, p.confidence, box)
                    self._report_plate(frame, best, p.confidence, box, t)

    def _log_plate(self, frame, text: str, conf: float, box):
        """Registro diário de placas (uma linha por placa por dia, atualizada)."""
        from . import plates_log

        now = time.time()
        if now - self.plate_log_t.get(text, 0) < 2:
            return
        self.plate_log_t[text] = now
        try:
            snap = events.save_snapshot(frame, self.camera_id, np.asarray(box), "placa") \
                if plates_log.needs_snapshot(text, conf) else None
            plates_log.record(text, self.camera_id, conf, snap)
        except Exception:
            log.exception("falha ao registrar a placa %s", text)

    def _report_plate(self, frame, text: str, conf: float, box, track: Track | None):
        if time.time() - self.recent_plates.get(text, 0) < 60:
            return
        self.recent_plates[text] = time.time()
        info = db.one("SELECT * FROM plates WHERE plate = ?", (text,))
        lst = info["list"] if info else None
        type_ = "placa_bloqueada" if lst == "bloqueada" else "placa"
        title = f"Placa {text}" + (f" ({lst})" if lst else " (não cadastrada)")
        if info and info.get("owner"):
            title += f" - {info['owner']}"
        events.record(self.camera_id, type_, title,
                      {"plate": text, "confidence": round(conf, 3), "list": lst,
                       "owner": info.get("owner") if info else None,
                       "vehicle": track.label if track else None}, frame, np.asarray(box))

    # ------------------------------------------------------------------ rostos
    def _faces(self, frame, tracks: list[Track]):
        from .ai.faces import align, face_quality

        fdet, femb, gallery = AIService.faces()
        thr = float(self.cfg["face"].get("threshold", 0.45))
        h, w = frame.shape[:2]
        for t in tracks:
            if t.label != "pessoa" or t.face_reported or t.face_attempts >= 15:
                continue
            x1, y1, x2, y2 = t.box.astype(int)
            bh = y2 - y1
            if bh < 80:
                continue
            # Procura o rosto na metade de cima da pessoa (mais preciso que no quadro inteiro)
            cx1, cy1 = max(0, x1 - 10), max(0, y1 - 10)
            crop = frame[cy1: min(h, y1 + bh // 2), cx1: min(w, x2 + 10)]
            if crop.size == 0:
                continue
            faces = fdet.detect(crop, 0.7)
            if not faces:
                continue
            t.face_attempts += 1
            face = max(faces, key=lambda f: f.score)
            if face_quality(face, crop) < 0.15:
                continue
            emb = femb.embed(align(crop, face.landmarks))
            pid, sim = gallery.match(emb)
            fbox = face.box + np.array([cx1, cy1, cx1, cy1])
            if pid is not None and sim >= thr:
                person = db.one("SELECT * FROM persons WHERE id = ?", (pid,))
                if not person:
                    continue
                blocked = person["list"] == "bloqueado"
                t.face_name = ("⚠ " if blocked else "") + person["name"]
                t.face_score = sim
                t.face_reported = True
                events.record(self.camera_id, "rosto_bloqueado" if blocked else "rosto_conhecido",
                              f"{'Pessoa bloqueada' if blocked else 'Reconhecido'}: {person['name']}",
                              {"person_id": pid, "name": person["name"], "list": person["list"],
                               "similarity": round(sim, 3)}, frame, fbox)
            elif t.face_attempts >= 5 and self.cfg["face"].get("alert_unknown"):
                t.face_reported = True
                if self._is_recent_unknown(emb):
                    continue
                events.record(self.camera_id, "rosto_desconhecido", "Rosto desconhecido",
                              {"similarity": round(sim, 3)}, frame, fbox)

    def _is_recent_unknown(self, emb: np.ndarray) -> bool:
        now = time.time()
        self.recent_faces = [(e, ts) for e, ts in self.recent_faces if now - ts < 120]
        if any(float(e @ emb) > 0.5 for e, _ in self.recent_faces):
            return True
        self.recent_faces.append((emb, now))
        return False

    def _cleanup(self):
        now = time.time()
        alive = {t.id for t in self.tracker.tracks}
        self.line_crossed = {k: v for k, v in self.line_crossed.items() if now - v < 30 and k[0] in alive}
        self.recent_plates = {k: v for k, v in self.recent_plates.items() if now - v < 120}
        self.plate_log_t = {k: v for k, v in self.plate_log_t.items() if now - v < 30}
        for tid in list(self.plate_votes):
            if tid not in alive:
                del self.plate_votes[tid]
