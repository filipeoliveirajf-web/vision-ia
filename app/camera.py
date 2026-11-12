"""Gerencia cada câmera: leitura do vídeo, imagem ao vivo, analíticos e gravação."""
from __future__ import annotations

import json
import logging
import os
import threading
import time

import cv2
import numpy as np

from . import db, events
from .analytics import CameraAnalytics
from .recorder import Recorder

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;10000000")
log = logging.getLogger("vms.camera")

OFFLINE_AFTER = 10  # segundos sem imagem para considerar a câmera offline


class CameraWorker:
    def __init__(self, cam: dict):
        self.id = cam["id"]
        self.name = cam["name"]
        self.main_url = cam["main_url"]
        # Usa o fluxo secundário (menor) para ao vivo e analíticos, quando existir
        self.view_url = cam.get("sub_url") or cam["main_url"]
        self.record_enabled = bool(cam["record"])
        self.analytics = CameraAnalytics(self.id, self.name, json.loads(cam["analytics"] or "{}"))

        self.frame: np.ndarray | None = None
        self.frame_ts = 0.0
        self.frame_seq = 0
        self.online = False
        self.offline_reported = False
        self.fps = 0.0
        self.resolution = (0, 0)
        self.stop_event = threading.Event()
        self.cond = threading.Condition()
        self._jpeg_cache: dict[bool, tuple[int, bytes]] = {}
        self._jpeg_lock = threading.Lock()

        self.reader = threading.Thread(target=self._read_loop, name=f"cam-{self.id}", daemon=True)
        self.ai_thread = threading.Thread(target=self._ai_loop, name=f"ai-{self.id}", daemon=True)
        self.recorder = Recorder(self.id, self.main_url) if self.record_enabled else None

    # ------------------------------------------------------------------ ciclo de vida
    def start(self):
        self.reader.start()
        self.ai_thread.start()
        if self.recorder:
            self.recorder.start()

    def stop(self):
        self.stop_event.set()
        if self.recorder:
            self.recorder.stop()
        with self.cond:
            self.cond.notify_all()

    # ------------------------------------------------------------------ leitura
    def _open(self):
        url = self.view_url
        if not url.startswith(("rtsp", "http", "rtmp")) and os.path.exists(url):
            return cv2.VideoCapture(url)  # arquivo local (demonstração)
        return cv2.VideoCapture(url, cv2.CAP_FFMPEG)

    def _read_loop(self):
        backoff = 1
        is_file = not self.view_url.startswith(("rtsp", "http", "rtmp"))
        while not self.stop_event.is_set():
            cap = self._open()
            if not cap.isOpened():
                self._mark_offline()
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, 30)
                continue
            backoff = 1
            file_fps = cap.get(cv2.CAP_PROP_FPS) or 15
            count, t_count = 0, time.time()
            while not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    if is_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    break
                with self.cond:
                    self.frame = frame
                    self.frame_ts = time.time()
                    self.frame_seq += 1
                    self.cond.notify_all()
                self.resolution = (frame.shape[1], frame.shape[0])
                self._mark_online()
                count += 1
                if time.time() - t_count >= 2:
                    self.fps = count / (time.time() - t_count)
                    count, t_count = 0, time.time()
                if is_file:
                    time.sleep(1 / file_fps)
            cap.release()
            self._mark_offline()

    def _mark_online(self):
        if not self.online:
            self.online = True
            if self.offline_reported:
                self.offline_reported = False
                events.record(self.id, "camera_online", f"{self.name}: sinal restabelecido")

    def _mark_offline(self):
        self.online = False
        if not self.offline_reported and time.time() - self.frame_ts > OFFLINE_AFTER:
            self.offline_reported = True
            events.record(self.id, "camera_offline", f"{self.name}: sem sinal")

    # ------------------------------------------------------------------ analíticos
    def _ai_loop(self):
        last_seq = -1
        while not self.stop_event.is_set():
            cfg = self.analytics.cfg
            if not cfg.get("enabled"):
                self.analytics.overlay = []
                self.stop_event.wait(1)
                continue
            interval = 1.0 / max(0.5, float(cfg.get("fps", 5)))
            t0 = time.time()
            with self.cond:
                self.cond.wait_for(lambda: self.frame_seq != last_seq or self.stop_event.is_set(), timeout=2)
                frame, last_seq = self.frame, self.frame_seq
            if frame is None or time.time() - self.frame_ts > 3:
                continue
            try:
                self.analytics.process(frame)
            except Exception:
                log.exception("câmera %s: erro nos analíticos", self.id)
                self.stop_event.wait(2)
            self.stop_event.wait(max(0.0, interval - (time.time() - t0)))

    # ------------------------------------------------------------------ ao vivo
    def jpeg(self, overlay: bool = True, quality: int = 75) -> bytes | None:
        with self._jpeg_lock:
            cached = self._jpeg_cache.get(overlay)
            if cached and cached[0] == self.frame_seq:
                return cached[1]
            frame, seq = self.frame, self.frame_seq
            if frame is None:
                return None
            img = self._draw(frame) if overlay else frame
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if not ok:
                return None
            data = buf.tobytes()
            self._jpeg_cache[overlay] = (seq, data)
            return data

    def _draw(self, frame: np.ndarray) -> np.ndarray:
        img = frame.copy()
        h, w = img.shape[:2]
        cfg = self.analytics.cfg
        if not cfg.get("enabled"):
            return img
        for z in cfg.get("zones", []):
            pts = (np.array(z["points"]) * [w, h]).astype(np.int32)
            if len(pts) >= 3:
                layer = img.copy()
                cv2.fillPoly(layer, [pts], (0, 0, 255))
                img = cv2.addWeighted(layer, 0.15, img, 0.85, 0)
                cv2.polylines(img, [pts], True, (0, 0, 255), 2)
                n = self.analytics.zone_counts.get(z["id"], 0)
                cv2.putText(img, f"{z['name']} ({n})", tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                            (255, 255, 255), 2)
        for ln in cfg.get("lines", []):
            a = (int(ln["a"][0] * w), int(ln["a"][1] * h))
            b = (int(ln["b"][0] * w), int(ln["b"][1] * h))
            cv2.line(img, a, b, (255, 0, 255), 2)
            cv2.putText(img, ln["name"], a, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 2)
        for o in self.analytics.overlay:
            x1, y1, x2, y2 = (int(v) for v in o["box"])
            cv2.rectangle(img, (x1, y1), (x2, y2), o["color"], 2)
            cv2.putText(img, o["text"], (x1, max(12, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, o["color"], 1)
        return img

    def status(self) -> dict:
        return {
            "id": self.id, "online": self.online, "fps": round(self.fps, 1),
            "resolution": list(self.resolution), "last_frame": self.frame_ts,
            "recording": bool(self.recorder and self.recorder.running),
            "record_error": self.recorder.last_error if self.recorder else "",
            "analytics_ms": round(self.analytics.stats["last_ms"], 1),
            "zone_counts": self.analytics.zone_counts,
        }


class CameraManager:
    def __init__(self):
        self.workers: dict[int, CameraWorker] = {}
        self.lock = threading.Lock()

    def start_all(self):
        for cam in db.query("SELECT * FROM cameras WHERE enabled = 1"):
            self.start(cam)

    def start(self, cam: dict):
        with self.lock:
            old = self.workers.pop(cam["id"], None)
        if old:
            old.stop()
        if not cam["enabled"]:
            return
        w = CameraWorker(cam)
        with self.lock:
            self.workers[cam["id"]] = w
        w.start()

    def restart(self, cam_id: int):
        cam = db.one("SELECT * FROM cameras WHERE id = ?", (cam_id,))
        if cam:
            self.start(cam)
        else:
            self.remove(cam_id)

    def remove(self, cam_id: int):
        with self.lock:
            w = self.workers.pop(cam_id, None)
        if w:
            w.stop()

    def get(self, cam_id: int) -> CameraWorker | None:
        return self.workers.get(cam_id)

    def stop_all(self):
        for w in list(self.workers.values()):
            w.stop()


manager = CameraManager()
