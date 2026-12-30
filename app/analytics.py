"""Regras de analíticos por câmera: cerca virtual, permanência, lotação, linha/contagem, placas e rostos."""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque
from datetime import datetime

import cv2
import numpy as np

from . import atividade, config, desempenho, events, placas_iguais, presenca, stats
from .ai.detector import VEHICLES, Detector
from .ai.tracker import Track, Tracker

log = logging.getLogger("vms.analytics")

# Economia por movimento: sem mudança na imagem, reaproveita a última detecção e só confere de novo
# depois deste intervalo (segundos). Pessoa parada numa área continua sendo vista a cada conferida.
MOTION_REFRESH = 2.0
MOTION_PIXEL = 14   # diferença de brilho (0-255) que conta como mudança, depois de suavizar
MOTION_MIN = 6      # pixels mudados (numa miniatura 160x90) para considerar que algo se moveu

DEFAULT_CONFIG = {
    "enabled": False,
    "fps": 5,
    # Prioridade na divisão da IA quando o servidor chega no limite (app/ai/agenda.py): alta, normal ou baixa
    "prioridade": "normal",
    "confidence": 0.45,
    "classes": ["pessoa", "carro", "moto", "onibus", "caminhao", "bicicleta"],
    "zones": [],
    "lines": [],
    # roi: área de leitura [x1, y1, x2, y2] em frações da imagem (None = imagem inteira)
    # fps: leituras de placa por segundo, no máximo (0 = acompanha a detecção, sem limite próprio)
    "lpr": {"enabled": False, "mode": "veiculos", "min_confidence": 0.6, "roi": None, "direction": "ambos", "fps": 2.0},
    # Vision Face (app/face): fps, modo, limiar, tamanho mínimo e coleções têm padrão no servidor
    "face": {"enabled": False, "alert_unknown": False, "capture": True, "hd": True},
}


def merged_config(cfg: dict | None) -> dict:
    out = {**DEFAULT_CONFIG, **(cfg or {})}
    old_lpr = (cfg or {}).get("lpr", {})
    out["lpr"] = {**DEFAULT_CONFIG["lpr"], **old_lpr}
    # Configurações antigas (sem área de leitura) usavam 0,8 como padrão: rigoroso demais para placas reais
    if old_lpr and "roi" not in old_lpr and float(old_lpr.get("min_confidence", 0.8)) == 0.8:
        out["lpr"]["min_confidence"] = 0.6
    roi = out["lpr"].get("roi")
    if roi is not None:
        try:
            x1, y1, x2, y2 = (min(1.0, max(0.0, float(v))) for v in roi)
            out["lpr"]["roi"] = [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]
            if out["lpr"]["roi"][2] - out["lpr"]["roi"][0] < 0.02 or out["lpr"]["roi"][3] - out["lpr"]["roi"][1] < 0.02:
                out["lpr"]["roi"] = None
        except (TypeError, ValueError):
            out["lpr"]["roi"] = None
    try:
        out["lpr"]["fps"] = min(30.0, max(0.0, float(out["lpr"].get("fps", 2.0))))
    except (TypeError, ValueError):
        out["lpr"]["fps"] = 2.0
    out["face"] = {**DEFAULT_CONFIG["face"], **(cfg or {}).get("face", {})}
    if out.get("prioridade") not in ("alta", "normal", "baixa"):
        out["prioridade"] = "normal"
    return out


class AIService:
    """Modelos carregados uma única vez e compartilhados entre todas as câmeras."""

    _lock = threading.Lock()
    _detector: Detector | None = None
    _plates = None
    _rev = 0

    @classmethod
    def detector(cls) -> Detector:
        with cls._lock:
            wanted = desempenho.detector_model()
            rev = desempenho.revisao()
            if cls._detector is not None and (cls._detector.model_file != wanted or cls._rev != rev):
                # Modelo ou placas trocados em Configurações: o antigo termina o que estava fazendo e é descartado
                cls._detector.close()
                cls._detector = None
            if cls._detector is None:
                from .ai.agenda import distribuidor

                distribuidor.reiniciar_medicao()   # a capacidade medida ao vivo era do detector antigo
                cls._detector = Detector(wanted)
                cls._rev = rev
                log.info("detector %s: %s, %d sessão(ões), lote até %d%s", wanted, cls._detector.provider,
                         cls._detector.plan.workers, cls._detector.engine.max_batch,
                         "" if cls._detector.batched else " (modelo sem lote)")
            return cls._detector

    @classmethod
    def metrics(cls) -> dict:
        """Carga de cada parte da IA (para o painel de desempenho)."""
        out: dict = {}
        if cls._detector is not None:
            out["detector"] = cls._detector.engine.metrics() | {"provider": cls._detector.provider,
                                                                 "model": cls._detector.model_file,
                                                                 "batched": cls._detector.batched}
        if cls._plates is not None:
            out["plates"] = cls._plates.metrics()
        from .face.servico import service as face_service

        if face_service.detector is not None:
            out["faces"] = face_service.detector.engine.metrics()
            out["faces_rec"] = face_service.embedder.engine.metrics()
        from .ai import processo

        st = processo.status() if processo.externo() else None
        if st is not None:
            out["processo"] = st
        return out

    @classmethod
    def plates(cls):
        with cls._lock:
            if cls._plates is None:
                from .ai import processo

                if processo.externo():
                    from .ai.processo import RemotePlateService

                    cls._plates = RemotePlateService()   # leitores no processo de IA separado
                else:
                    from .ai.plates import PlateService

                    cls._plates = PlateService()
            return cls._plates


def _detector_metrics():
    d = AIService._detector
    return d.engine.metrics() if d is not None else None


def _configurar_distribuidor():
    from .ai import capacidade
    from .ai.agenda import distribuidor

    distribuidor.configurar(metricas=_detector_metrics, carga_max=desempenho.carga_max,
                            capacidade_medida=capacidade.capacidade_atual)


_configurar_distribuidor()


def _side(a, b, p) -> float:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _segments_cross(p1, p2, a, b) -> bool:
    d1, d2 = _side(a, b, p1), _side(a, b, p2)
    d3, d4 = _side(p1, p2, a), _side(p1, p2, b)
    return d1 * d2 < 0 and d3 * d4 < 0


def roi_pixels(roi, w: int, h: int) -> tuple[int, int, int, int]:
    """Área de leitura (frações) em pixels da imagem; sem área = imagem inteira."""
    if not roi:
        return 0, 0, w, h
    return int(roi[0] * w), int(roi[1] * h), max(int(roi[0] * w) + 1, int(roi[2] * w)), max(int(roi[1] * h) + 1, int(roi[3] * h))


def _cut(box, area, margin: int = 3) -> bool:
    """A placa encosta na borda da área analisada (provavelmente cortada)."""
    return (box[0] <= area[0] + margin or box[1] <= area[1] + margin
            or box[2] >= area[2] - margin or box[3] >= area[3] - margin)


NAMES = {"pessoa": "Pessoa", "carro": "Carro", "moto": "Moto", "onibus": "Ônibus", "caminhao": "Caminhão",
         "bicicleta": "Bicicleta"}


def _similar(a: str, b: str) -> bool:
    """Leituras da mesma placa que diferem em no máximo um caractere."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def _in_schedule(rule: dict, now: datetime | None = None) -> bool:
    """A regra está no seu horário? (faixa de horas, que pode virar a meia-noite, e dias da semana: 0 = segunda)."""
    sch = rule.get("schedule")
    if not sch:
        return True
    now = now or datetime.now()
    start, end, days = sch.get("start"), sch.get("end"), sch.get("days")
    if not start or not end:
        return not days or now.weekday() in days
    hm = now.strftime("%H:%M")
    if start <= end:
        return start <= hm < end and (not days or now.weekday() in days)
    # Faixa que atravessa a meia-noite: a parte depois da meia-noite pertence ao dia em que a faixa começou
    if hm >= start:
        return not days or now.weekday() in days
    if hm < end:
        return not days or (now.weekday() - 1) % 7 in days
    return False


def _rule_on(rule: dict) -> bool:
    return rule.get("enabled", True) is not False


def _passes(rule: dict, t) -> bool:
    """Confiança mínima própria da regra (nunca abaixo da confiança geral da câmera, que já filtra a detecção)."""
    mc = rule.get("min_confidence")
    return mc is None or t.score >= float(mc)


def _alert_data(rule: dict, data: dict) -> dict:
    if rule.get("popup") is False:
        data["silent"] = True
    return data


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
        self.plate_groups = placas_iguais.Grouper()
        self._mods_t = 0.0
        self._mods = {"LPR": False, "FACE": False, "FLOW": False}
        self.plate_log_t: dict[str, float] = {}
        self.plate_votes: dict[int, dict[str, float]] = defaultdict(dict)
        self.zone_counts: dict[str, int] = {}
        self.present: dict[str, int] = {}          # quantos há na imagem agora: pessoa, veiculo
        self._presence = presenca.Presence()
        self.stats = {"last_ms": 0.0, "frames": 0, "detections": 0, "ultima": 0.0}
        self.recent: deque[tuple[float, bool]] = deque(maxlen=400)  # (momento, rodou o detector)
        self.motion_ref: np.ndarray | None = None
        self.act_ref: np.ndarray | None = None      # imagem anterior, só para registrar movimento na atividade
        self.last_dets: list | None = None
        self.last_detect_t = 0.0
        # Imagem em alta resolução (fluxo principal) para ler placas; definida pela câmera
        self.hd_source = None
        self.frame_votes: dict[str, list] = {}  # modo imagem inteira: texto -> [pontos, vezes, último]
        self.plate_overlay: list[tuple[float, dict]] = []
        self.lpr_scan_t = 0.0
        self.lpr_varreduras: deque = deque(maxlen=400)   # horas das leituras de placa (ritmo conseguido)
        self.lpr_ultima = 0.0
        self.lpr_prev: np.ndarray | None = None
        self.lpr_info = {"source": "", "resolution": [0, 0], "last_ms": 0.0, "last_plate": "", "last_ts": 0.0}

    def update_config(self, cfg: dict):
        self.cfg = merged_config(cfg)

    # ------------------------------------------------------------------ principal
    def process(self, frame: np.ndarray, cota=None):
        """Analisa um quadro. cota (app/ai/agenda.Cota): limita as execuções do detector desta câmera quando a
        IA está no limite; sem ficha, reaproveita o último resultado (como numa imagem parada)."""
        cfg = self.cfg
        t0 = time.time()
        p0 = time.perf_counter()   # tempo da análise (relógio de alta resolução: no Windows time() anda de 15 ms)
        h, w = frame.shape[:2]
        detected = True
        gray = self._thumb(frame)
        prev, self.act_ref = self.act_ref, gray
        moved = (prev is not None and prev.shape == gray.shape
                 and int(np.count_nonzero(cv2.absdiff(gray, prev) > MOTION_PIXEL)) >= MOTION_MIN)
        if desempenho.motion_saver():
            ref = self.motion_ref
            still = (ref is not None and ref.shape == gray.shape and self.last_dets is not None
                     and t0 - self.last_detect_t < MOTION_REFRESH
                     and int(np.count_nonzero(cv2.absdiff(gray, ref) > MOTION_PIXEL)) < MOTION_MIN)
            if still:
                detected = False
        wanted = detected
        if detected and cota is not None and self.last_dets is not None and not cota.pegar():
            detected = False   # IA no limite e a cota desta câmera acabou: espera a próxima ficha
        if detected:
            self.motion_ref = gray
            dets = AIService.detector().detect(frame, cfg["confidence"], set(cfg["classes"]) or None)
            self.last_dets, self.last_detect_t = dets, time.time()
            self.stats["detections"] += 1
            self.stats["ultima"] = self.last_detect_t
        else:
            dets = self.last_dets
        self.recent.append((time.time(), detected, wanted))
        # shown: o que aparece na tela e entra na quantidade. tracks: visto duas vezes, o que gera alertas e registros
        shown = presenca.visible(self.tracker.update(dets, w, h))
        tracks = [t for t in shown if t.confirmed]
        self._count_present(shown)
        overlay: list[dict] = []

        try:
            atividade.observe(self.camera_id, moved,
                              sum(1 for t in tracks if t.label == "pessoa"),
                              sum(1 for t in tracks if t.label in VEHICLES))
        except Exception:  # noqa: BLE001
            log.exception("atividade")
        try:
            stats.observe(self.camera_id, tracks, w, h, frame)
        except Exception:  # noqa: BLE001
            log.exception("estatísticas")
        mods = self._licensed()
        self._zones(frame, tracks, w, h, overlay, shown)
        if mods["FLOW"]:
            self._lines(frame, tracks)
        # Imagem parada: placas e rostos dariam o mesmo resultado da última vez
        # (a varredura da imagem inteira tem a sua própria conferência de movimento)
        if cfg["lpr"]["enabled"] and mods["LPR"] and (detected or cfg["lpr"].get("mode") == "quadro_inteiro"):
            self._lpr(frame, tracks)
        if cfg["face"]["enabled"] and mods["FACE"] and detected:
            # Só enfileira: o reconhecimento roda nos trabalhadores do Vision Face (nunca atrasa o vídeo)
            from .face.pipeline import pipeline as face_pipeline

            face_pipeline.submit(self.camera_id, self.camera_name, frame, tracks, cfg["face"],
                                 hd_source=self.hd_source)
        # Identificação visual de veículos (marca, modelo, cor): só escolhe o melhor quadro; a inferência
        # roda em fila própria, fora do caminho do vídeo
        if mods["LPR"] and detected:
            from . import veiculos

            if veiculos.service.active_for(self.camera_id):
                try:
                    veiculos.service.observe(self, frame, tracks)
                except Exception:  # noqa: BLE001
                    log.exception("veículos")

        now = time.time()
        face_on = bool(cfg["face"]["enabled"] and mods["FACE"])
        if face_on:
            from .face.pipeline import pipeline as face_pipeline
        self.plate_overlay = [(ts, o) for ts, o in self.plate_overlay if now - ts < 2]
        overlay.extend(o for _, o in self.plate_overlay)
        for t in shown:
            text = NAMES.get(t.label, t.label)
            color = (0, 200, 255) if t.label in VEHICLES else (0, 255, 0)
            if t.plate:
                text += f" {t.plate}"
            if face_on and (fl := face_pipeline.track_label(self.camera_id, t.id)):
                text += f" {fl[0]}"
                color = fl[1]
            if t.zones_inside:
                color = (0, 0, 255)
            overlay.append({"box": t.box.tolist(), "text": text, "color": color})
        if face_on:
            overlay.extend(face_pipeline.overlay(self.camera_id))
        self.overlay = overlay
        self.stats["last_ms"] = (time.perf_counter() - p0) * 1000
        self.stats["frames"] += 1
        self._cleanup()

    @staticmethod
    def _thumb(frame: np.ndarray) -> np.ndarray:
        small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)

    def rates(self, window: float = 10.0) -> tuple[float, float]:
        """Análises por segundo e, delas, quantas rodaram o detector (as outras: imagem parada)."""
        now = time.time()
        items = [d for t, d, _ in list(self.recent) if now - t <= window]
        # Câmera analisada há pouco tempo (recém-ligada): divide pelo tempo desde que começou
        first = self.recent[0][0] if self.recent else now
        span = min(window, max(1.0, now - first))
        return round(len(items) / span, 2), round(sum(items) / span, 2)

    def need_ratio(self, window: float = 10.0) -> float:
        """Fração das análises em que a imagem mudou e o detector deveria rodar (com ou sem ficha da cota)."""
        now = time.time()
        items = [w for t, _, w in list(self.recent) if now - t <= window]
        return sum(items) / len(items) if items else 1.0

    # ------------------------------------------------------------------ áreas
    def _count_present(self, shown: list[Track]):
        classes = set(self.cfg["classes"]) or {"pessoa", *VEHICLES}
        out = {}
        for key, labels in (("pessoa", {"pessoa"}), ("veiculo", VEHICLES)):
            if classes & set(labels):
                out[key] = self._presence.add(key, sum(t.label in labels for t in shown))
            else:
                self._presence.drop(key)
        self.present = out

    def clear_live(self):
        """Sem análise (desligada, câmera fora do ar): nada na tela."""
        self.overlay, self.present, self.zone_counts = [], {}, {}
        self._presence.clear()

    def _zones(self, frame, tracks: list[Track], w, h, overlay, shown: list[Track] | None = None):
        for z in self.cfg["zones"]:
            pts = np.array(z["points"], np.float32)
            if len(pts) < 3 or not _rule_on(z):
                self.zone_counts.pop(z["id"], None)
                continue
            classes = set(z.get("classes") or self.cfg["classes"])
            active = _in_schedule(z)
            inside = []
            prio = z.get("priority")
            for t in tracks:
                if t.label not in classes or not _passes(z, t):
                    t.zones_inside.pop(z["id"], None)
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
                                  _alert_data(z, {"zone": z["id"], "zone_name": z["name"], "label": t.label,
                                                  "track": t.id}),
                                  frame, t.box, priority=prio)
                elif mode == "permanencia" and time.time() - entered >= float(z.get("dwell_seconds", 10)):
                    t.zones_alerted.add(z["id"])
                    secs = int(time.time() - entered)
                    events.record(self.camera_id, "permanencia",
                                  f"{t.label.capitalize()} parado(a) há {secs}s em {z['name']}",
                                  _alert_data(z, {"zone": z["id"], "zone_name": z["name"], "label": t.label,
                                                  "seconds": secs}),
                                  frame, t.box, priority=prio)
            now_in = sum(1 for t in (tracks if shown is None else shown)
                         if t.label in classes and _passes(z, t) and t.history
                         and cv2.pointPolygonTest(pts, t.history[-1], False) >= 0)
            self.zone_counts[z["id"]] = self._presence.add(f"area:{z['id']}", now_in)
            limit = int(z.get("max_objects") or 0)
            if active and limit and len(inside) > limit:
                if time.time() - self.last_occupancy_alert.get(z["id"], 0) > 60:
                    self.last_occupancy_alert[z["id"]] = time.time()
                    events.record(self.camera_id, "lotacao",
                                  f"Lotação em {z['name']}: {len(inside)} (limite {limit})",
                                  _alert_data(z, {"zone": z["id"], "zone_name": z["name"], "count": len(inside),
                                                  "limit": limit}),
                                  frame, priority=prio)

    # ------------------------------------------------------------------ linhas
    def _lines(self, frame, tracks: list[Track]):
        for ln in self.cfg["lines"]:
            if not _rule_on(ln):
                continue
            a, b = ln["a"], ln["b"]
            classes = set(ln.get("classes") or self.cfg["classes"])
            for t in tracks:
                if t.label not in classes or len(t.history) < 2 or not _passes(ln, t):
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
                                  _alert_data(ln, {"line": ln["id"], "line_name": ln["name"], "label": t.label,
                                                   "direction": direction}),
                                  frame, t.box, priority=ln.get("priority"))

    # ------------------------------------------------------------------ placas
    def _lpr_source(self, frame):
        """Imagem para ler placas: a do fluxo principal (alta resolução) quando disponível."""
        hd = None
        if self.hd_source:
            try:
                hd = self.hd_source()
            except Exception:  # noqa: BLE001
                hd = None
        src = hd if hd is not None else frame
        self.lpr_info["source"] = "principal" if hd is not None else "analisado"
        self.lpr_info["resolution"] = [src.shape[1], src.shape[0]]
        return src

    def _lpr(self, frame, tracks: list[Track]):
        reader = AIService.plates()
        lcfg = self.cfg["lpr"]
        min_conf = float(lcfg.get("min_confidence", 0.6))
        h, w = frame.shape[:2]
        src = self._lpr_source(frame)
        sh, sw = src.shape[:2]
        sx, sy = sw / w, sh / h
        rx1, ry1, rx2, ry2 = roi_pixels(lcfg.get("roi"), sw, sh)
        t0 = time.time()
        if lcfg.get("mode") == "quadro_inteiro":
            if not self._lpr_should_scan(src[ry1:ry2, rx1:rx2]):
                return
            for p in reader.read(src[ry1:ry2, rx1:rx2], scan=True):
                box = p.box + np.array([rx1, ry1, rx1, ry1])
                self._show_plate(box, p.text, sx, sy)
                if p.confidence < min_conf * 0.75 or _cut(box, (rx1, ry1, rx2, ry2)) or not self._plausible(p):
                    continue
                best, score, count = self._frame_vote(p.text, p.confidence, p.valid_br)
                if (count >= 2 and score >= 1.5) or (p.valid_br and p.confidence >= max(min_conf, 0.9)):
                    self._log_plate(src, best, p.confidence, box)
                    self._report_plate(src, best, p.confidence, box, None)
            self.lpr_info["last_ms"] = round((time.time() - t0) * 1000, 1)
            return
        for t in tracks:
            if t.label not in VEHICLES or t.plate_reported:
                continue
            x1, y1, x2, y2 = t.box * np.array([sx, sy, sx, sy])
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            if (x2 - x1) < 80 or not (rx1 <= cx <= rx2 and ry1 <= cy <= ry2):
                continue
            # Margem generosa: o fluxo principal e o analisado não chegam exatamente no mesmo instante
            px, py = (x2 - x1) * 0.25, (y2 - y1) * 0.25
            cx1, cy1 = int(max(0, x1 - px)), int(max(0, y1 - py))
            crop = src[cy1: int(min(sh, y2 + py)), cx1: int(min(sw, x2 + px))]
            if crop.size == 0:
                continue
            for p in reader.read(crop):
                box = p.box + np.array([cx1, cy1, cx1, cy1])
                self._show_plate(box, p.text, sx, sy)
                # Placa cortada na borda da imagem (veículo entrando) gera leitura parcial: ignora
                if p.confidence < min_conf * 0.75 or _cut(box, (0, 0, sw, sh)) or not self._plausible(p):
                    continue
                votes = self.plate_votes[t.id]
                votes[p.text] = votes.get(p.text, 0) + p.confidence + (0.5 if p.valid_br else 0)
                best, score = max(votes.items(), key=lambda kv: kv[1])
                t.plate, t.plate_conf = best, p.confidence
                # Duas leituras concordando, ou uma única muito confiável
                if (score >= 2.0 and best == p.text) or (p.valid_br and p.confidence >= max(min_conf, 0.9)):
                    t.plate_reported = True
                    self._log_plate(src, best, p.confidence, box)
                    self._report_plate(src, best, p.confidence, box, t)
        self.lpr_info["last_ms"] = round((time.time() - t0) * 1000, 1)

    @staticmethod
    def _plausible(p) -> bool:
        """No Brasil só aceita o padrão de placa (antiga ou Mercosul); em outros países, 5 a 8 caracteres."""
        if config.PLATE_COUNTRY == "BR":
            return p.valid_br
        return 5 <= len(p.text) <= 8

    def _lpr_should_scan(self, region) -> bool:
        """Varre a imagem no ritmo das placas desta câmera (padrão 2x por segundo), e só quando algo se move
        (ou a cada 5 s)."""
        now = time.time()
        fps = float(self.cfg["lpr"].get("fps") or 0)
        if fps > 0 and now - self.lpr_scan_t < 1.0 / fps:
            return False
        small = cv2.cvtColor(cv2.resize(region, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        moved = self.lpr_prev is None or float(cv2.absdiff(small, self.lpr_prev).mean()) > 1.5
        self.lpr_prev = small
        if not moved and now - self.lpr_scan_t < 5:
            return False
        self.lpr_scan_t = now
        self.lpr_varreduras.append(now)
        self.lpr_ultima = now
        return True

    def lpr_taxa(self, janela: float = 10.0) -> float:
        """Leituras de placa por segundo nos últimos segundos."""
        agora = time.time()
        return round(sum(1 for t in list(self.lpr_varreduras) if agora - t <= janela) / janela, 2)

    def _frame_vote(self, text: str, conf: float, valid: bool):
        """Junta leituras parecidas da mesma placa em poucos segundos e devolve a mais votada."""
        now = time.time()
        self.frame_votes = {k: v for k, v in self.frame_votes.items() if now - v[2] < 4}
        key = next((k for k in self.frame_votes if _similar(k, text)), text)
        v = self.frame_votes.setdefault(key, [0.0, 0, now, {}])
        v[0] += conf + (0.5 if valid else 0)
        v[1] += 1
        v[2] = now
        v[3][text] = v[3].get(text, 0) + conf + (0.5 if valid else 0)
        best = max(v[3].items(), key=lambda kv: kv[1])[0]
        return best, v[0], v[1]

    def _show_plate(self, box, text: str, sx: float, sy: float):
        b = (np.asarray(box, float) / np.array([sx, sy, sx, sy])).tolist()
        self.plate_overlay.append((time.time(), {"box": b, "text": f"placa {text}", "color": (0, 255, 255)}))
        self.lpr_info["last_plate"], self.lpr_info["last_ts"] = text, time.time()

    def _log_plate(self, frame, text: str, conf: float, box):
        """Registro diário de placas (uma linha por placa por dia, atualizada)."""
        from . import plates_log

        now = time.time()
        if now - self.plate_log_t.get(text, 0) < 2:
            return
        self.plate_log_t[text] = now
        try:
            # o mesmo carro lido de dois jeitos em segundos fica num registro só, com a leitura mais forte
            g = self.plate_groups.add(text, conf, box, now, self._known_plate(text))
            best, read = g.best(), text
            if g.logged and g.logged != best:
                if g.created:
                    plates_log.rename(g.logged, best, now)
                else:              # esta placa já tinha passado hoje: o registro dela fica como está
                    best = g.logged
            text = best
            snap = None
            if plates_log.needs_snapshot(text, conf):
                # Foto recortada em volta da placa (na imagem inteira a placa fica minúscula)
                b = np.asarray(box, float)
                fh, fw = frame.shape[:2]
                cw = min(fw, max(480, (b[2] - b[0]) * 6))
                ch = min(fh, cw * 9 / 16)
                cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                x1 = int(min(max(0, cx - cw / 2), fw - cw))
                y1 = int(min(max(0, cy - ch * 0.6), fh - ch))
                crop = frame[y1:y1 + int(ch), x1:x1 + int(cw)]
                snap = events.save_snapshot(crop, self.camera_id, b - np.array([x1, y1, x1, y1]), "placa",
                                            first=not plates_log.has_snapshot(text))
            created = plates_log.record(text, self.camera_id, conf, snap, variant=read if read != text else None)
            if g.logged is None:
                g.created = created
            g.logged = text
        except Exception:
            log.exception("falha ao registrar a placa %s", text)

    def _known_plate(self, text: str) -> bool:
        from . import lpr_regras

        return lpr_regras.lookup(text, events.camera_company(self.camera_id)) is not None

    def _licensed(self) -> dict:
        """Módulos licenciados para a empresa desta câmera (conferido a cada 30 s, não a cada quadro)."""
        now = time.time()
        if now - self._mods_t > 30:
            from . import licenca

            self._mods_t = now
            comp = events.camera_company(self.camera_id)
            self._mods = {m: licenca.module_ok(m, comp) for m in ("LPR", "FACE", "FLOW")}
        return self._mods

    def _report_plate(self, frame, text: str, conf: float, box, track: Track | None):
        from . import lpr_regras

        if time.time() - self.recent_plates.get(text, 0) < 60:
            return
        # outra leitura de um carro já registrado com outra placa: um aviso só (placa cadastrada sempre avisa)
        g = self.plate_groups.group_of(text)
        if g is not None and g.logged and g.logged != text and not self._known_plate(text):
            return
        self.recent_plates[text] = time.time()
        direction = self.cfg["lpr"].get("direction") or "ambos"
        r = lpr_regras.evaluate(self.camera_id, text, direction)
        info, lst = r["info"], r["list"]
        title = f"Placa {text}" + (f" ({lpr_regras.LIST_NAMES.get(lst, lst)})" if lst else " (não cadastrada)")
        if info and info.get("owner"):
            title += f" - {info['owner']}"
        if r["rule"]:
            title += f" · regra: {r['rule']['name']}"
        events.record(self.camera_id, r["type"], title,
                      {"plate": text, "confidence": round(conf, 3), "list": lst,
                       "owner": info.get("owner") if info else None, "model": info.get("model") if info else None,
                       "color": info.get("color") if info else None, "direction": direction,
                       "rule": r["rule"]["name"] if r["rule"] else None,
                       "vehicle": track.label if track else None}, frame, np.asarray(box),
                      priority=r["priority"])
        lpr_regras.passage(self.camera_id, text, direction, lst, info)

    def _cleanup(self):
        now = time.time()
        alive = {t.id for t in self.tracker.tracks}
        self.line_crossed = {k: v for k, v in self.line_crossed.items() if now - v < 30 and k[0] in alive}
        self.recent_plates = {k: v for k, v in self.recent_plates.items() if now - v < 120}
        self.plate_log_t = {k: v for k, v in self.plate_log_t.items() if now - v < 30}
        for tid in list(self.plate_votes):
            if tid not in alive:
                del self.plate_votes[tid]
