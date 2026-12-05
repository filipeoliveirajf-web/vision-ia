"""Registro de eventos (com foto) e envio em tempo real para a interface."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime

import cv2
import numpy as np

from . import config, db

EVENT_TYPES = {
    "intrusao": "Intrusão em área",
    "permanencia": "Permanência em área",
    "linha": "Cruzamento de linha",
    "placa": "Placa lida",
    "placa_bloqueada": "Placa bloqueada",
    "rosto_conhecido": "Rosto reconhecido",
    "rosto_bloqueado": "Pessoa bloqueada",
    "rosto_desconhecido": "Rosto desconhecido",
    "lotacao": "Lotação excedida",
    "camera_offline": "Câmera sem sinal",
    "camera_online": "Câmera reconectada",
}

# Gravidade (a mesma usada na interface): "alta" conta como alerta no Painel Principal
SEVERITY = {
    "intrusao": "alta", "placa_bloqueada": "alta", "rosto_bloqueado": "alta", "camera_offline": "alta",
    "lotacao": "media", "permanencia": "media", "rosto_desconhecido": "media",
    "linha": "baixa", "placa": "baixa", "rosto_conhecido": "baixa", "camera_online": "baixa",
}
ALERT_TYPES = [k for k, v in SEVERITY.items() if v == "alta"]


class EventBus:
    """Fila de eventos para os navegadores conectados (Server-Sent Events)."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.subscribers: set[asyncio.Queue] = set()
        self.lock = threading.Lock()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        with self.lock:
            self.subscribers.discard(q)

    def publish(self, payload: dict):
        if not self.loop:
            return
        with self.lock:
            subs = list(self.subscribers)
        for q in subs:
            self.loop.call_soon_threadsafe(_put_nowait, q, payload)


def _put_nowait(q: asyncio.Queue, payload: dict):
    try:
        q.put_nowait(payload)
    except asyncio.QueueFull:
        pass


bus = EventBus()


def save_snapshot(frame: np.ndarray, camera_id: int, box: np.ndarray | None = None, tag: str = "evt") -> str:
    img = frame.copy()
    if box is not None:
        x1, y1, x2, y2 = box.astype(int)
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 255), 2)
    day = datetime.now().strftime("%Y%m%d")
    folder = config.SNAPSHOTS_DIR / day
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{camera_id}_{tag}_{int(time.time() * 1000)}.jpg"
    cv2.imwrite(str(folder / name), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return f"{day}/{name}"


def record(camera_id: int | None, type_: str, title: str, data: dict | None = None,
           frame: np.ndarray | None = None, box: np.ndarray | None = None) -> dict:
    snapshot = save_snapshot(frame, camera_id or 0, box, type_) if frame is not None else None
    ts = time.time()
    data = data or {}
    eid = db.execute(
        "INSERT INTO events (ts, camera_id, type, title, data, snapshot) VALUES (?,?,?,?,?,?)",
        (ts, camera_id, type_, title, json.dumps(data, ensure_ascii=False), snapshot),
    )
    evt = {"id": eid, "ts": ts, "camera_id": camera_id, "type": type_, "title": title,
           "data": data, "snapshot": snapshot}
    bus.publish({"kind": "event", "event": evt})
    return evt


def add_count(camera_id: int, rule_id: str, label: str, direction: str, n: int = 1):
    bucket = int(time.time() // 60 * 60)
    db.execute(
        """INSERT INTO counts (camera_id, rule_id, bucket, label, direction, value) VALUES (?,?,?,?,?,?)
           ON CONFLICT(camera_id, rule_id, bucket, label, direction) DO UPDATE SET value = value + excluded.value""",
        (camera_id, rule_id, bucket, label, direction, n),
    )
    bus.publish({"kind": "count", "camera_id": camera_id, "rule_id": rule_id, "label": label,
                 "direction": direction})
