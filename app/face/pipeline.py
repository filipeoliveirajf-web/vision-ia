"""Face Capture, Face Tracking e Face Performance Monitor: o caminho câmera → evento.

Câmera RTSP → decodificação (camera.py, independente da gravação) → seleção de quadros (FPS de análise
por câmera, movimento) → [este módulo] fila limitada por câmera → detecção → qualidade → alinhamento →
assinatura → busca 1:N → correspondência → evento → revisão humana.

Garantias:
- a gravação e o ao vivo nunca esperam pelo reconhecimento: `submit()` só enfileira e volta;
- cada câmera tem fila própria de no máximo N quadros; chegando mais, o mais antigo é descartado
  (backpressure) e quadros com mais de 3 s são descartados sem processar (descarte de atrasados);
- uma câmera nunca é processada por dois trabalhadores ao mesmo tempo (sem tarefa duplicada);
- captura: cada pessoa deixa uma foto (a melhor) por câmera e período, mesmo quem não está no cadastro (capturas.py);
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
CAPTURE_BETTER = 0.05    # quanto a nota precisa melhorar para trocar a foto
CAPTURE_SWAPS = 10       # trocas de foto por passagem
CAPTURE_EMBS = 6         # assinaturas (ângulos diferentes) guardadas na memória por captura recente
CAPTURE_OTHER = 0.25     # abaixo disto, com qualidade, o rosto no mesmo rastro já é de outra pessoa
PASSAGE_OTHER = 0.10     # o mesmo para foto ruim, em que a assinatura vale pouco
PASSAGE_SURE = 0.85      # do limiar: no mesmo lugar e momento, já é a mesma pessoa com certeza
PHOTO_TRIES = 12         # depois de identificar: até tantas olhadas em busca de uma foto melhor,
PHOTO_EVERY_S = 1.0      # com este intervalo,
PHOTO_GOOD = 0.8         # e só enquanto a nota da foto não chegar aqui
GREEN, YELLOW, GRAY, RED = (0, 200, 0), (0, 200, 255), (160, 160, 160), (0, 0, 255)


def _iou(a, b) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    inter = max(0.0, w) * max(0.0, h)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / union) if union > 0 else 0.0


def _near(a, b, dist: float = 1.5, ratio: float = 2.0) -> bool:
    """Rostos no mesmo lugar da imagem (até `dist` larguras de distância) e de tamanho parecido."""
    if a is None or b is None:
        return False
    wa, wb = max(1.0, a[2] - a[0]), max(1.0, b[2] - b[0])
    lim = 2 * dist * max(wa, wb)
    return max(wa, wb) / min(wa, wb) <= ratio and abs(a[0] + a[2] - b[0] - b[2]) < lim \
        and abs(a[1] + a[3] - b[1] - b[3]) < lim


@dataclass(eq=False)
class Capture:
    """Captura recente de uma câmera, na memória: serve para juntar as passagens da mesma pessoa."""
    key: tuple                        # rastro que a viu por último
    ts: float                         # última vez vista
    box: np.ndarray                   # onde (na imagem analisada)
    visit_ts: float                   # começo da última passagem
    visit_box: np.ndarray
    score: float
    ok: bool                          # a foto tem qualidade para comparar
    embs: list = field(default_factory=list)
    id: int | None = None             # None = gravação esperando o banco
    first_ts: float = 0.0
    frame: float = 0.0                # último quadro em que apareceu

    def __post_init__(self):
        self.first_ts, self.frame = self.ts, self.ts

    def similarity(self, emb) -> float:
        return max((float(e @ emb) for e in self.embs), default=-1.0)

    def touch(self, ts: float, box):
        self.ts, self.frame = max(self.ts, ts), ts
        if box is not None:
            self.box = box

    def learn(self, emb, threshold: float):
        """Guarda outro ângulo da mesma pessoa (só com certeza e se for diferente dos que já tem)."""
        if emb is not None and (not self.embs or threshold <= self.similarity(emb) < 0.9):
            self.embs = [*self.embs, emb][-CAPTURE_EMBS:]


@dataclass
class TrackInfo:
    attempts: int = 0
    resolved: bool = False
    label: str = ""
    color: tuple = YELLOW
    last_seen: float = 0.0
    unknown_reported: bool = False
    # captura desta passagem
    cap: Capture | None = None
    cap_swaps: int = 0
    cap_low: dict | None = None       # melhor foto que ainda não serve para comparar
    person_id: int | None = None
    similarity: float | None = None
    match_id: int | None = None
    first_ts: float = 0.0             # primeiro e último rosto vistos neste rastro, e onde
    first_box: np.ndarray | None = None
    last_ts: float = 0.0
    box: np.ndarray | None = None
    closed: bool = False              # fim da passagem já gravado
    photo_tries: int = 0
    photo_ts: float = 0.0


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
    recent_caps: list = field(default_factory=list)   # Capture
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
            if info.cap is not None:
                info.last_ts, info.closed = now, False
                info.cap.ts = max(info.cap.ts, now)
            if (info.resolved or info.attempts >= max_att) and not self._photo_due(st, info, now):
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
        """Modo direto: associa o rosto a um rastro pela posição dos rostos dos quadros anteriores."""
        best, best_iou = None, 0.25
        for ft in st.face_tracks:
            iou = _iou(box, ft.box)
            if iou > best_iou:
                best, best_iou = ft, iou
        if best is None:                 # andou mais que o próprio rosto entre dois quadros
            near = [ft for ft in st.face_tracks if 0 < now - ft.last_seen < 1.5 and _near(box, ft.box, 1.0, 1.6)]
            best = min(near, key=lambda ft: abs(box[0] + box[2] - ft.box[0] - ft.box[2])
                       + abs(box[1] + box[3] - ft.box[1] - ft.box[3]), default=None)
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
                info.last_seen, info.last_ts, info.box, info.closed = now, ts, fbox, False
                if info.first_box is None:
                    info.first_ts, info.first_box = ts, fbox
                if info.cap is not None:
                    info.cap.touch(ts, fbox)
                st.stats["faces"] += 1
                if info.resolved or info.attempts >= max_att:
                    if info.resolved:
                        boxes.append((fbox, info.color, info.label))
                    if self._photo_due(st, info, now):
                        info.photo_tries += 1
                        info.photo_ts = now
                        if a.quality.ok and service.confirm(src, sbox):
                            emb = service.embed(a.aligned) if identify else None
                            self._capture(st, k, info, a, emb, sbox, src, ts, photo_only=True)
                        elif not a.quality.ok:
                            self._capture_low(st, info, a, sbox, src, ts)
                    continue
                # só gasta tentativa com rosto bom: quem vem de longe ou de lado continua sendo olhado até dar para ver
                if not a.quality.ok:
                    for r in a.quality.reasons:
                        st.rejected[r.split(" (")[0]] += 1
                    self._capture_low(st, info, a, sbox, src, ts)
                    boxes.append((fbox, GRAY, "qualidade insuficiente"))
                    continue
                if not service.confirm(src, sbox):
                    st.rejected["não parece um rosto"] += 1
                    continue
                info.attempts += 1
                st.stats["quality_ok"] += 1
                if not identify:
                    self._capture(st, k, info, a, None, sbox, src, ts)
                    boxes.append((fbox, YELLOW, "rosto"))
                    continue
                emb = service.embed(a.aligned)
                self._identify(st, k, info, a, emb, sbox, src)
                self._capture(st, k, info, a, emb, sbox, src, ts)
                boxes.append((fbox, info.color, info.label or "analisando"))
        st.boxes = [(now, b, c, t) for b, c, t in boxes]
        self._finish_tracks(st, now)
        st.face_tracks = [f for f in st.face_tracks if now - f.last_seen < 3]
        ms = (time.monotonic() - t0) * 1000
        st.lat.append(ms)
        st.done_ts.append(now)
        st.stats["analyzed"] += 1
        st.last_frame_ts = ts

    # ------------------------------------------------------------------ a melhor foto de cada pessoa
    def _photo_due(self, st: CamState, info: TrackInfo, now: float) -> bool:
        """Já identificada (ou sem mais tentativas), mas a foto ainda pode melhorar: olha de novo de vez em quando."""
        if not st.cfg["capture"] or info.photo_tries >= PHOTO_TRIES or now - info.photo_ts < PHOTO_EVERY_S:
            return False
        return info.cap is None or not info.cap.ok or info.cap.score < PHOTO_GOOD

    @staticmethod
    def _prune(st: CamState, ts: float):
        window = int(ajustes.get()["capture_merge_min"]) * 60
        day = time.localtime(ts)[:3]
        st.recent_caps = [c for c in st.recent_caps
                          if ts - c.ts < window and time.localtime(c.first_ts)[:3] == day]

    def _find(self, st: CamState, key, emb, box, ts: float, margin: float, ignore: Capture | None = None):
        """Captura recente desta mesma pessoa, pela assinatura."""
        self._prune(st, ts)
        if emb is None:
            return None
        base = ajustes.threshold(service.model)
        found = []
        for c in st.recent_caps:
            if c is ignore or c.id is None:
                continue
            # dois rostos em lugares diferentes do mesmo quadro são duas pessoas
            if c.key != key and c.frame == ts and _iou(c.box, box) < 0.2:
                continue
            sim = c.similarity(emb)
            if sim >= base + (margin if c.ok else capturas.SAME_MARGIN_LOW):
                found.append((sim, c))
        for _, c in sorted(found, key=lambda x: -x[0]):
            status = capturas.status(c.id)
            if status is None:                   # apagada pelo operador
                st.recent_caps.remove(c)
            elif status != "descartado":
                return c
        return None

    def _attach(self, st: CamState, key, info: TrackInfo, cap: Capture, ts: float):
        back = info.first_ts - cap.ts > GONE_S
        info.cap, cap.key = cap, key
        if back:
            cap.visit_ts, cap.visit_box = info.first_ts, info.first_box
            self._write(st, lambda: capturas.seen_again(cap.id, ts), event=False)
        cap.touch(ts, info.box)

    def _join(self, st: CamState, cap: Capture, other: Capture):
        """As duas capturas eram da mesma pessoa (só deu para ver agora): fica uma, com a melhor foto."""
        try:
            kept = capturas.merge(cap.id, other.id)
        except Exception as e:  # noqa: BLE001 - banco ocupado: tenta de novo no próximo quadro bom
            log.warning("Vision Face: capturas %s e %s não juntadas (%s)", cap.id, other.id, e)
            return
        if kept is None:
            return
        cap.id = kept
        if capturas.better_photo(other.ok, other.score, cap.ok, cap.score):
            cap.score = other.score
        cap.ok = cap.ok or other.ok
        cap.first_ts = min(cap.first_ts, other.first_ts)
        cap.embs = [*other.embs, *cap.embs][-CAPTURE_EMBS:]
        st.recent_caps = [c for c in st.recent_caps if c is not other]
        for t in st.tracks.values():
            if t.cap is other:
                t.cap = cap

    def _capture(self, st: CamState, key, info: TrackInfo, a, emb, sbox, frame, ts: float, photo_only: bool = False):
        """Rosto com qualidade: grava a captura já na primeira vez e troca a foto se aparecer uma melhor."""
        cap = info.cap
        if not st.cfg["capture"] or (cap is not None and cap.id is None):     # gravação esperando o banco
            return
        if cap is not None and emb is not None and cap.ok and cap.embs and cap.similarity(emb) < CAPTURE_OTHER:
            # o rastro passou de uma pessoa para outra (cruzaram na imagem)
            if photo_only:
                st.tracks[key] = TrackInfo(last_seen=info.last_seen, first_ts=ts, first_box=info.box, box=info.box)
                return
            info.cap = cap = None
            info.cap_swaps, info.first_ts, info.first_box = 0, ts, info.box
        low, info.cap_low = info.cap_low, None
        found = self._find(st, key, emb, info.box, ts, capturas.SAME_MARGIN, ignore=cap)
        if cap is None and found is not None:
            self._attach(st, key, info, found, ts)
            cap = found
        elif found is not None:
            self._join(st, cap, found)
        score = capturas.photo_score(a.quality.metrics, capturas.inside_frame(sbox, frame.shape), st.cfg["min_face_px"])
        model, ver = service.model, service.model_version
        new = cap is None
        if new or not cap.ok or (score >= cap.score + CAPTURE_BETTER and info.cap_swaps < CAPTURE_SWAPS):
            # primeira assinatura de uma captura que só tinha foto ruim de comparar, mas muito melhor de ver
            keep = not new and not cap.ok and not capturas.better_photo(True, score, False, cap.score)
            jpeg = None if keep else capturas.crop(frame, sbox)
            if jpeg is None and not keep:
                return
            q = {**a.quality.as_dict(), "score": round(score, 3)}
            if new:
                photo_ts = ts
                if low and emb is not None and capturas.better_photo(False, low["score"], True, score):
                    # o rosto só deu para comparar de lado ou cortado: a assinatura é deste quadro, a foto é a melhor
                    score, jpeg, q, photo_ts = low["score"], low["jpeg"], low["quality"], low["ts"]
                self._new_capture(st, key, info, ts, jpeg, q, emb, True, score, photo_ts)
            else:
                info.cap_swaps += 1
                if not cap.ok:
                    cap.embs = []                # as da foto ruim não servem mais de referência
                self._write(st, lambda: capturas.improve(cap.id, ts, jpeg, q, emb, model, ver, comparable=True), event=False)
                self._announce(st)
                cap.ok, cap.score = True, cap.score if keep else score
        if not new:
            cap.learn(emb, ajustes.threshold(model))
            if info.person_id is not None:
                self._write(st, lambda: capturas.identified(cap.id, info.person_id, info.similarity, info.match_id),
                            event=False)

    def _new_capture(self, st: CamState, key, info: TrackInfo, ts: float, jpeg: bytes, quality: dict, emb, ok: bool,
                     score: float, photo_ts: float | None = None):
        cap = Capture(key, ts, info.box, info.first_ts or ts, info.first_box if info.first_box is not None else info.box,
                      score, ok, [] if emb is None else [emb])
        cap.ts = max(ts, info.last_ts)
        info.cap = cap
        st.recent_caps.append(cap)
        model, ver = service.model, service.model_version

        def write():
            cap.id = capturas.create(ts, st.camera_id, st.company_id, jpeg, quality, emb if ok else None, model, ver,
                                     info.person_id, info.similarity, info.match_id, photo_ts)
            self._announce(st)
        self._write(st, write, event=False)
        st.stats["captures"] += 1

    @staticmethod
    def _announce(st: CamState):
        """Avisa as telas abertas: a foto aparece na hora, sem esperar a próxima atualização da lista."""
        events.bus.publish({"kind": "face", "camera_id": st.camera_id, "company_id": st.company_id})

    @staticmethod
    def _capture_low(st: CamState, info: TrackInfo, a, box, frame, ts: float):
        """Rosto sem qualidade para comparar: por padrão não é salvo. Com "capture_low_quality", guarda o melhor na
        memória, e ele só vira captura se não vier outro."""
        q = a.quality
        conf = ajustes.get()
        limits = conf["quality"]
        if not conf["capture_low_quality"] or not st.cfg["capture"] or info.cap is not None or q.metrics["det_score"] < limits["min_det_score"] \
                or q.metrics["face_px"] < 20:
            return
        score = capturas.photo_score(q.metrics, capturas.inside_frame(box, frame.shape), st.cfg["min_face_px"])
        if info.cap_low and info.cap_low["score"] >= score:
            return
        jpeg = capturas.crop(frame, box)
        if jpeg:
            info.cap_low = {"score": score, "jpeg": jpeg, "quality": {**q.as_dict(), "score": round(score, 3)}, "ts": ts,
                            "aligned": a.aligned}

    @staticmethod
    def _same_passage(st: CamState, info: TrackInfo, emb) -> Capture | None:
        """Rastro que começa onde e quando outra captura parou (ou o contrário): é a mesma pessoa (virou o rosto,
        borrou, perdeu o rastro), a não ser que as assinaturas digam claramente que não."""
        for c in st.recent_caps:
            if c.id is None or (emb is not None and c.embs and c.similarity(emb) < PASSAGE_OTHER):
                continue
            if (abs(info.first_ts - c.ts) < GONE_S and _near(info.first_box, c.box)) or \
                    (abs(c.visit_ts - info.last_ts) < GONE_S and _near(c.visit_box, info.box)):
                return c
        return None

    def _finish_low(self, st: CamState, key, info: TrackInfo):
        """A passagem acabou sem nenhum quadro bom: a foto entra na captura da mesma pessoa ou vira uma nova."""
        low, info.cap_low = info.cap_low, None
        emb = None
        if face_lic.feature_ok("IDENTIFICATION", st.company_id):
            emb = service.embed(low["aligned"])
        cap = self._find(st, key, emb, info.box, low["ts"], capturas.SAME_MARGIN_LOW)
        known = cap is not None
        if cap is None:
            cap = self._same_passage(st, info, emb)
            # mesmo lugar e momento: uma semelhança menor já confirma
            known = cap is not None and emb is not None and \
                cap.similarity(emb) >= PASSAGE_SURE * ajustes.threshold(service.model)
        if cap is None:
            self._new_capture(st, key, info, low["ts"], low["jpeg"], low["quality"], emb, False, low["score"])
            return
        self._attach(st, key, info, cap, max(cap.ts, info.last_ts))
        # pela posição apenas (sem a assinatura confirmar), não troca uma foto que serve para comparar
        if (known or not cap.ok) and capturas.better_photo(False, low["score"], cap.ok, cap.score):
            cap.score = low["score"]
            if not cap.ok:
                cap.embs = [] if emb is None else [emb]
            model, ver = service.model, service.model_version
            self._write(st, lambda: capturas.improve(cap.id, low["ts"], low["jpeg"], low["quality"], None, model, ver),
                        event=False)

    def _finish_tracks(self, st: CamState, now: float):
        """Passagens encerradas: grava a melhor foto das que não tiveram nenhum quadro bom e esquece as antigas."""
        for k, info in list(st.tracks.items()):
            idle = now - info.last_seen
            if idle > GONE_S and info.cap_low is not None:
                self._finish_low(st, k, info)
            if idle > GONE_S and info.cap is not None and info.cap.id is not None and not info.closed:
                info.closed, cap, end = True, info.cap, info.last_ts
                self._write(st, lambda cap=cap, end=end: capturas.last_seen(cap.id, end), event=False)
            if idle > TRACK_TTL:
                del st.tracks[k]

    def live_captures(self) -> set[int]:
        return {c.id for st in list(self.states.values()) for c in list(st.recent_caps) if c.id is not None}

    def forget_captures(self, ids: set[int]):
        """Eliminação de cadastro: não guarda na memória as assinaturas destas capturas."""
        for st in list(self.states.values()):
            for t in list(st.tracks.values()):
                if t.cap is not None and t.cap.id in ids:
                    t.cap = None
            st.recent_caps = [c for c in st.recent_caps if c.id not in ids]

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
            watch = person.get("list") in eventos.WATCH_LISTS or (coll and eventos.PRIORITY_RANK.get(coll["priority"], 1) >= 2)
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
