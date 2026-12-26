"""Face Capture, Face Tracking e Face Performance Monitor: o caminho câmera → evento.

Câmera RTSP → decodificação (camera.py, independente da gravação) → seleção de quadros (FPS de análise
por câmera, movimento) → [este módulo] fila limitada por câmera → detecção → qualidade → alinhamento →
assinatura → busca 1:N → correspondência → evento → revisão humana.

Garantias:
- a gravação e o ao vivo nunca esperam pelo reconhecimento: `submit()` só enfileira e volta;
- cada câmera tem fila própria de no máximo N quadros; chegando mais, o mais antigo é descartado
  (backpressure) e quadros com mais de 3 s são descartados sem processar (descarte de atrasados);
- uma câmera nunca é processada por dois trabalhadores ao mesmo tempo (sem tarefa duplicada);
- captura: toda passagem deixa uma foto (a melhor), mesmo de quem não está no cadastro (capturas.py);
- rastreamento: cada pessoa rastreada é identificada uma única vez por passagem; tentativas por pessoa
  são limitadas (não reprocessa o mesmo rosto quadro a quadro);
- falha de banco: o evento fica numa fila de reenvio limitada e o processamento continua;
- falha da placa de vídeo: o Face Manager recarrega no backend seguinte (servico.py).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from .. import db, events
from . import ajustes, capturas, eventos
from . import licenca as face_lic
from .servico import FaceUnavailable, service

log = logging.getLogger("vms.face")
LATE_S = 3.0
TRACK_TTL = 30.0
GONE_S = 4.0             # rosto fora da imagem há mais que isto: a passagem acabou
CAPTURE_MERGE_S = 60.0   # a mesma pessoa na mesma câmera dentro deste tempo é a mesma captura
CAPTURE_MERGE_MARGIN = 0.1  # exige mais que o limiar para juntar (na dúvida, guarda as duas fotos)
CAPTURE_BETTER = 0.05    # quanto a nota precisa melhorar para trocar a foto
CAPTURE_SWAPS = 4        # trocas de foto por passagem
GREEN, YELLOW, GRAY, RED = (0, 200, 0), (0, 200, 255), (160, 160, 160), (0, 0, 255)


@dataclass
class TrackInfo:
    attempts: int = 0
    resolved: bool = False
    label: str = ""
    color: tuple = YELLOW
    last_seen: float = 0.0
    unknown_reported: bool = False
    # captura desta passagem
    cap_id: int | None = None
    cap_score: float = 0.0
    cap_swaps: int = 0
    cap_wait: bool = False            # gravação da captura esperando o banco (não repete)
    cap_low: dict | None = None       # melhor foto que ainda não serve para comparar
    person_id: int | None = None
    similarity: float | None = None
    match_id: int | None = None


@dataclass
class FaceTrack:
    id: int
    box: np.ndarray
    last_seen: float


@dataclass
class CamState:
    camera_id: int
    name: str = ""
    company_id: int | None = None
    cfg: dict = field(default_factory=dict)
    q: deque = field(default_factory=lambda: deque(maxlen=2))
    lock: threading.Lock = field(default_factory=threading.Lock)
    scheduled: bool = False
    busy: bool = False
    tracks: dict = field(default_factory=dict)
    face_tracks: list = field(default_factory=list)
    next_face_id: int = 1
    recent_unknown: list = field(default_factory=list)
    recent_caps: list = field(default_factory=list)   # [assinatura, id, última vez, nota, caixa]
    boxes: list = field(default_factory=list)
    last_submit: float = 0.0
    last_frame_ts: float = 0.0
    stats: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)
    lat: deque = field(default_factory=lambda: deque(maxlen=300))
    done_ts: deque = field(default_factory=lambda: deque(maxlen=600))
    last_event_ts: float = 0.0
    last_error: str = ""
    last_error_ts: float = 0.0
    blocked: str = ""


class FacePipeline:
    def __init__(self):
        self.states: dict[int, CamState] = {}
        self.lock = threading.Lock()
        self.ready: queue.Queue = queue.Queue()
        self.threads: list[threading.Thread] = []
        self.stop_flag = False
        self.pending: deque = deque(maxlen=500)  # escritas no banco que falharam (reenvio)
        self.db_errors = 0
        self._coll_cache: dict[int | None, tuple[float, list]] = {}

    # ------------------------------------------------------------------ trabalhadores
    def _ensure_workers(self):
        if self.threads:
            return
        with self.lock:
            if self.threads:
                return
            s = ajustes.get()
            n = int(s.get("workers") or max(2, min(8, (os.cpu_count() or 2) // 2)))
            self.stop_flag = False
            for i in range(n):
                t = threading.Thread(target=self._loop, name=f"face-{i}", daemon=True)
                t.start()
                self.threads.append(t)

    def stop(self):
        self.stop_flag = True
        for _ in self.threads:
            self.ready.put(None)
        self.threads = []

    def reset(self):
        self.stop()
        self.states.clear()
        self.pending.clear()
        self.ready = queue.Queue()

    # ------------------------------------------------------------------ entrada (thread da câmera)
    def submit(self, camera_id: int, name: str, frame: np.ndarray, tracks, face_cfg: dict | None,
               company_id: int | None = None, hd_source=None) -> bool:
        cfg = ajustes.camera_cfg(face_cfg)
        if not cfg["enabled"]:
            return False
        now = time.time()
        st = self.states.get(camera_id)
        if st is None:
            st = self.states.setdefault(camera_id, CamState(camera_id))
        st.name, st.cfg = name, cfg
        if now - st.last_submit < 1.0 / max(0.2, cfg["fps"]):
            return False
        st.last_submit = now
        st.company_id = company_id if company_id is not None else events.camera_company(camera_id)
        if not face_lic.feature_ok("DETECTION", st.company_id):
            st.blocked = "Vision Face não licenciado ou licença vencida"
            return False
        if not face_lic.camera_allowed(camera_id):
            st.blocked = "fora do limite de câmeras da licença"
            return False
        st.blocked = ""
        people = [(t.id, t.box.copy()) for t in tracks if t.label == "pessoa"] if cfg["mode"] == "pessoas" else None
        # Rosto pequeno não compara: como na leitura de placas, usa o fluxo principal quando há alguém para ver
        hd = None
        if hd_source and cfg["hd"] and people != []:
            try:
                hd = hd_source()
            except Exception:  # noqa: BLE001 - sem o fluxo principal, analisa a imagem normal
                hd = None
        size = int(ajustes.get()["queue_per_camera"])
        with st.lock:
            if st.q.maxlen != size:
                st.q = deque(st.q, maxlen=size)
            if len(st.q) == st.q.maxlen:
                st.stats["dropped"] += 1
            st.q.append((now, frame, people, hd))
            st.stats["received"] += 1
            schedule = not st.scheduled and not st.busy
            if schedule:
                st.scheduled = True
        self._ensure_workers()
        if schedule:
            self.ready.put(camera_id)
        return True

    def _loop(self):
        while not self.stop_flag:
            try:
                cid = self.ready.get(timeout=2)
            except queue.Empty:
                self._sweep()
                continue
            if cid is None:
                break
            st = self.states.get(cid)
            if st is None:
                continue
            with st.lock:
                st.scheduled = False
                if st.busy or not st.q:
                    continue
                item = st.q.pop()          # o mais novo; os mais antigos são descartados
                st.stats["dropped"] += len(st.q)
                st.q.clear()
                st.busy = True
            try:
                self._flush_pending()
                self._process(st, *item)
            except FaceUnavailable as e:
                st.last_error, st.last_error_ts = str(e), time.time()
                time.sleep(1)
            except Exception as e:  # noqa: BLE001 - uma câmera com problema não para as outras
                st.last_error, st.last_error_ts = f"{type(e).__name__}: {e}", time.time()
                st.stats["errors"] += 1
                log.warning("Vision Face câmera %s: %s", cid, st.last_error)
            finally:
                self._release(st)

    def _release(self, st: CamState):
        with st.lock:
            st.busy = False
            again = bool(st.q) and not st.scheduled
            if again:
                st.scheduled = True
        if again:
            self.ready.put(st.camera_id)

    def _sweep(self):
        """Cena parada não gera análise: fecha as passagens que terminaram (e grava a foto que faltava)."""
        for st in list(self.states.values()):
            with st.lock:
                if st.busy or st.q or not st.tracks:
                    continue
                st.busy = True
            try:
                self._finish_tracks(st, time.time())
            except Exception:  # noqa: BLE001
                log.exception("Vision Face: fechamento das passagens da câmera %s", st.camera_id)
            finally:
                self._release(st)

    # ------------------------------------------------------------------ processamento
    def _collections(self, camera_id: int, company_id: int | None, cfg: dict) -> list[int] | None:
        """Coleções em que a câmera busca. None = toda a base da empresa (sem coleções cadastradas);
        [] = há coleções, mas nenhuma autorizada para esta câmera (não identifica)."""
        hit = self._coll_cache.get(company_id)
        if not hit or time.time() - hit[0] > 15:
            rows = db.query("SELECT id, cameras, name, priority, alert FROM face_collections WHERE active = 1 AND "
                            "(company_id IS ? OR company_id = ?)", (company_id, company_id))
            hit = (time.time(), rows)
            self._coll_cache[company_id] = hit
        rows = hit[1]
        if not rows:
            return None
        ids = [r["id"] for r in rows if not json.loads(r["cameras"] or "[]") or camera_id in json.loads(r["cameras"])]
        if cfg["collections"]:
            ids = [i for i in ids if i in cfg["collections"]]
        return ids

    def invalidate_collections(self):
        self._coll_cache.clear()

    def _regions(self, st: CamState, frame: np.ndarray, people, now: float, scale: np.ndarray):
        """`frame` é a imagem usada (fluxo principal ou analisado); `scale` leva as caixas das pessoas até ela."""
        h, w = frame.shape[:2]
        if people is None:
            return [(None, frame, 0, 0)]
        out = []
        max_att = int(ajustes.get()["max_attempts"])
        for tid, box in people:
            info = st.tracks.setdefault(("p", tid), TrackInfo())
            info.last_seen = now
            if info.resolved or info.attempts >= max_att:
                continue
            x1, y1, x2, y2 = (box * scale).astype(int)
            bh = y2 - y1
            if bh < 60:
                continue
            # O rosto fica na metade de cima da pessoa (mais rápido e preciso que no quadro inteiro)
            # (folga maior no fluxo principal: ele e o analisado não chegam exatamente no mesmo instante)
            m = max(10, (x2 - x1) // 8) if scale[0] != 1 else 10
            cx1, cy1 = max(0, x1 - m), max(0, y1 - m)
            crop = frame[cy1: min(h, y1 + bh // 2 + m), cx1: min(w, x2 + m)]
            if crop.size:
                out.append((("p", tid), crop, cx1, cy1))
        return out

    def _face_key(self, st: CamState, box: np.ndarray, now: float):
        """Modo direto: associa o rosto a um rastro pelo IoU com os rostos dos quadros anteriores."""
        best, best_iou = None, 0.25
        for ft in st.face_tracks:
            xa, ya = max(box[0], ft.box[0]), max(box[1], ft.box[1])
            xb, yb = min(box[2], ft.box[2]), min(box[3], ft.box[3])
            inter = max(0.0, xb - xa) * max(0.0, yb - ya)
            union = (box[2] - box[0]) * (box[3] - box[1]) + (ft.box[2] - ft.box[0]) * (ft.box[3] - ft.box[1]) - inter
            iou = inter / union if union > 0 else 0
            if iou > best_iou:
                best, best_iou = ft, iou
        if best is None:
            best = FaceTrack(st.next_face_id, box, now)
            st.next_face_id += 1
            st.face_tracks.append(best)
        best.box, best.last_seen = box, now
        return ("f", best.id)

    def _process(self, st: CamState, ts: float, frame: np.ndarray, people, hd: np.ndarray | None = None):
        now = time.time()
        if now - ts > LATE_S:
            st.stats["late"] += 1
            return
        t0 = time.monotonic()
        cfg = st.cfg
        s = ajustes.get()
        max_att = int(s["max_attempts"])
        identify = face_lic.feature_ok("IDENTIFICATION", st.company_id)
        boxes = []
        src = hd if hd is not None else frame
        sx, sy = src.shape[1] / frame.shape[1], src.shape[0] / frame.shape[0]
        scale = np.array([sx, sy, sx, sy], np.float32)
        if hd is not None:
            st.stats["hd"] += 1
        for key, crop, ox, oy in self._regions(st, src, people, now, scale):
            analyses = service.analyze(crop, min_face_px=cfg["min_face_px"], embed=False, only_best=key is not None)
            for a in analyses:
                sbox = a.face.box + np.array([ox, oy, ox, oy], np.float32)   # na imagem usada
                fbox = sbox / scale                                          # na imagem analisada (tela)
                k = key or self._face_key(st, fbox, now)
                info = st.tracks.setdefault(k, TrackInfo())
                info.last_seen = now
                st.stats["faces"] += 1
                if info.resolved:
                    boxes.append((fbox, info.color, info.label))
                    continue
                if info.attempts >= max_att:
                    continue
                info.attempts += 1
                if not a.quality.ok:
                    for r in a.quality.reasons:
                        st.rejected[r.split(" (")[0]] += 1
                    self._capture_low(st, info, a, sbox, src, ts)
                    boxes.append((fbox, GRAY, "qualidade insuficiente"))
                    continue
                st.stats["quality_ok"] += 1
                if not identify:
                    self._capture(st, info, a, None, sbox, src, ts)
                    boxes.append((fbox, YELLOW, "rosto"))
                    continue
                emb = service.embed(a.aligned)
                self._identify(st, k, info, a, emb, sbox, src)
                self._capture(st, info, a, emb, sbox, src, ts)
                boxes.append((fbox, info.color, info.label or "analisando"))
        st.boxes = [(now, b, c, t) for b, c, t in boxes]
        self._finish_tracks(st, now)
        st.face_tracks = [f for f in st.face_tracks if now - f.last_seen < 3]
        ms = (time.monotonic() - t0) * 1000
        st.lat.append(ms)
        st.done_ts.append(now)
        st.stats["analyzed"] += 1
        st.last_frame_ts = ts

    # ------------------------------------------------------------------ foto de cada passagem
    def _capture(self, st: CamState, info: TrackInfo, a, emb, box, frame, ts: float):
        """Rosto com qualidade: grava a captura já na primeira vez e troca a foto se aparecer uma melhor."""
        if not st.cfg["capture"] or info.cap_wait:
            return
        info.cap_low = None
        score, model, ver = float(a.quality.score), service.model, service.model_version
        if info.cap_id is None and emb is not None:
            st.recent_caps = [c for c in st.recent_caps if ts - c[2] < CAPTURE_MERGE_S]
            thr = ajustes.threshold(model) + CAPTURE_MERGE_MARGIN
            hit = max((c for c in st.recent_caps if c[0] is not None), key=lambda c: float(c[0] @ emb), default=None)
            if hit is not None and float(hit[0] @ emb) >= thr:
                info.cap_id, info.cap_score = hit[1], hit[3]
                self._write(st, lambda: capturas.seen_again(info.cap_id, ts), event=False)
        new = info.cap_id is None
        better = not new and score >= info.cap_score + CAPTURE_BETTER and info.cap_swaps < CAPTURE_SWAPS
        if new or better:
            jpeg = capturas.crop(frame, box)
            if jpeg is None:
                return
            q = a.quality.as_dict()
            if new:
                def write():
                    info.cap_id = capturas.create(ts, st.camera_id, st.company_id, jpeg, q, emb, model, ver,
                                                  info.person_id, info.similarity, info.match_id)
                    info.cap_wait = False
                    if emb is not None:
                        st.recent_caps.append([emb, info.cap_id, ts, score, box])
                info.cap_wait = True
                self._write(st, write, event=False)
                st.stats["captures"] += 1
            else:
                info.cap_swaps += 1
                cid = info.cap_id
                self._write(st, lambda: capturas.improve(cid, ts, jpeg, q, emb, model, ver), event=False)
            info.cap_score = score
        if not new and info.person_id is not None and info.cap_id is not None:
            self._write(st, lambda: capturas.identified(info.cap_id, info.person_id, info.similarity, info.match_id),
                        event=False)
        for c in st.recent_caps:
            if c[1] == info.cap_id:
                c[2], c[3], c[4] = ts, max(c[3], info.cap_score), box

    @staticmethod
    def _capture_low(st: CamState, info: TrackInfo, a, box, frame, ts: float):
        """Rosto sem qualidade para comparar: guarda o melhor na memória; só vira captura se não vier outro."""
        q = a.quality
        limits = ajustes.get()["quality"]
        if not st.cfg["capture"] or info.cap_id is not None or q.metrics["det_score"] < limits["min_det_score"] \
                or q.metrics["face_px"] < 20 or (info.cap_low and info.cap_low["score"] >= q.score):
            return
        jpeg = capturas.crop(frame, box)
        if jpeg:
            info.cap_low = {"score": float(q.score), "jpeg": jpeg, "quality": q.as_dict(), "ts": ts, "box": box}

    @staticmethod
    def _same_passage(st: CamState, low: dict) -> bool:
        """Foto ruim no mesmo lugar e momento de outra captura: é a mesma pessoa (virou o rosto, perdeu o rastro)."""
        b = low["box"]
        for c in st.recent_caps:
            o, size = c[4], max(low["box"][2] - low["box"][0], c[4][2] - c[4][0])
            if abs(low["ts"] - c[2]) < GONE_S and abs(b[0] + b[2] - o[0] - o[2]) < 1.5 * size \
                    and abs(b[1] + b[3] - o[1] - o[3]) < 1.5 * size:
                return True
        return False

    def _finish_tracks(self, st: CamState, now: float):
        """Passagens encerradas: grava a melhor foto das que não tiveram nenhum quadro bom e esquece as antigas."""
        for k, info in list(st.tracks.items()):
            idle = now - info.last_seen
            if idle > GONE_S and info.cap_low is not None:
                low, info.cap_low = info.cap_low, None
                if self._same_passage(st, low):
                    continue

                def write(low=low):
                    cid = capturas.create(low["ts"], st.camera_id, st.company_id, low["jpeg"], low["quality"], None,
                                          service.model, service.model_version)
                    st.recent_caps.append([None, cid, low["ts"], low["score"], low["box"]])
                self._write(st, write, event=False)
                st.stats["captures"] += 1
            if idle > TRACK_TTL:
                del st.tracks[k]

    def _identify(self, st: CamState, key, info: TrackInfo, a, emb: np.ndarray, fbox, frame):
        s = ajustes.get()
        colls = self._collections(st.camera_id, st.company_id, st.cfg)
        model = service.model
        thr = st.cfg["threshold"] or ajustes.threshold(model)
        cands = []
        if colls != []:
            cands = service.gallery().identify(emb, st.company_id, colls or None, k=int(s["candidates"]))
        else:
            st.stats["no_collection"] += 1
        best = cands[0] if cands else None
        qd = a.quality.as_dict()
        if best and best.similarity >= thr:
            person = db.one("SELECT * FROM persons WHERE id = ?", (best.person_id,))
            if not person or person.get("status", "ativo") != "ativo" or \
                    (person.get("expires_at") and person["expires_at"] < time.time()):
                return
            pcolls = service.gallery().person_collections(person["id"])
            coll = None
            if pcolls:
                rows = [r for r in self._coll_cache.get(st.company_id, (0, []))[1] if r["id"] in pcolls]
                if colls:
                    rows = [r for r in rows if r["id"] in colls] or rows
                coll = max(rows, key=lambda r: eventos.PRIORITY_RANK.get(r["priority"], 1), default=None)
            info.resolved = True
            watch = person.get("list") == "bloqueado" or (coll and eventos.PRIORITY_RANK.get(coll["priority"], 1) >= 2)
            info.color = RED if watch else GREEN
            info.label = f"{eventos.display_name(person)} ({best.similarity:.0%}?) — candidata"
            others = [{"person_id": c.person_id, "similarity": round(c.similarity, 3)} for c in cands]
            info.person_id, info.similarity = person["id"], float(best.similarity)

            def write():
                info.match_id = eventos.create(
                    st.camera_id, st.company_id, "correspondencia", person, coll, best.similarity, thr, qd, others,
                    model, service.model_version, s["detector"], frame, fbox, emb)["match_id"]
            self._write(st, write)
            st.stats["matches"] += 1
        elif st.cfg["alert_unknown"] and info.attempts >= 4 and not info.unknown_reported:
            info.unknown_reported = True
            now = time.time()
            ttl = float(s["unknown_dedup_s"])
            st.recent_unknown = [(e, t) for e, t in st.recent_unknown if now - t < ttl]
            if any(float(e @ emb) >= thr for e, _ in st.recent_unknown):
                return
            st.recent_unknown.append((emb, now))
            sim = best.similarity if best else None
            self._write(st, lambda: eventos.create(
                st.camera_id, st.company_id, "desconhecido", None, None, sim, thr, qd, [], model,
                service.model_version, s["detector"], frame, fbox, emb))
            st.stats["unknown"] += 1

    def _write(self, st: CamState, fn, event: bool = True):
        try:
            fn()
            if event:
                st.last_event_ts = time.time()
        except Exception as e:  # noqa: BLE001 - banco indisponível/travado: guarda para reenviar
            self.db_errors += 1
            st.stats["db_errors"] += 1
            self.pending.append((time.time(), st.camera_id, fn, event))
            log.warning("Vision Face: evento guardado para reenvio (%s: %s)", type(e).__name__, str(e)[:200])

    def _flush_pending(self):
        for _ in range(len(self.pending)):
            try:
                ts, cid, fn, event = self.pending.popleft()
            except IndexError:
                return
            try:
                fn()
                st = self.states.get(cid)
                if st and event:
                    st.last_event_ts = time.time()
            except Exception:  # noqa: BLE001
                self.pending.appendleft((ts, cid, fn, event))
                return

    # ------------------------------------------------------------------ saída para a interface
    def overlay(self, camera_id: int) -> list[dict]:
        st = self.states.get(camera_id)
        if not st:
            return []
        now = time.time()
        return [{"box": b.tolist(), "text": t, "color": c} for ts, b, c, t in st.boxes if now - ts < 1.5]

    def track_label(self, camera_id: int, track_id: int) -> tuple[str, tuple] | None:
        st = self.states.get(camera_id)
        info = st.tracks.get(("p", track_id)) if st else None
        return (info.label, info.color) if info and info.resolved else None

    @staticmethod
    def _pct(values: list[float], p: float) -> float:
        return round(float(np.percentile(values, p)), 1) if values else 0.0

    def camera_status(self, camera_id: int) -> dict:
        st = self.states.get(camera_id)
        now = time.time()
        if st is None:
            return {"camera_id": camera_id, "status": "sem_imagem", "analyzed_fps": 0}
        status = "ativo"
        if st.blocked:
            status = "bloqueado_licenca"
        elif now - st.last_submit > max(10.0, 3.0 / max(0.2, st.cfg.get("fps", 1))):
            status = "sem_imagem"
        elif st.last_error and now - st.last_error_ts < 30:
            status = "erro"
        lat = list(st.lat)
        recent = [t for t in st.done_ts if now - t <= 10]
        return {"camera_id": camera_id, "name": st.name, "status": status, "blocked": st.blocked,
                "fps_config": st.cfg.get("fps"), "mode": st.cfg.get("mode"),
                "analyzed_fps": round(len(recent) / 10, 2), "lat_p50": self._pct(lat, 50),
                "lat_p95": self._pct(lat, 95), "lat_p99": self._pct(lat, 99), "queue": len(st.q),
                "last_event_ts": st.last_event_ts, "last_error": st.last_error if now - st.last_error_ts < 300 else "",
                "stats": dict(st.stats), "rejected": dict(st.rejected.most_common(6)),
                "tracks": sum(1 for t in st.tracks.values() if now - t.last_seen < 5)}

    def summary(self) -> dict:
        now = time.time()
        lat = [x for st in self.states.values() for x in st.lat]
        recent = sum(1 for st in self.states.values() for t in st.done_ts if now - t <= 10)
        tot = Counter()
        for st in self.states.values():
            tot.update(st.stats)
        return {"cameras": len(self.states), "analyzed_per_s": round(recent / 10, 2),
                "lat_p50": self._pct(lat, 50), "lat_p95": self._pct(lat, 95), "lat_p99": self._pct(lat, 99),
                "workers": len(self.threads), "pending_writes": len(self.pending), "db_errors": self.db_errors,
                "totals": dict(tot)}


pipeline = FacePipeline()
