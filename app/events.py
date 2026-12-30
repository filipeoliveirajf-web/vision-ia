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
    "placa_monitorada": "Placa suspeita",
    "placa_nao_autorizada": "Veículo não autorizado",
    "rosto_conhecido": "Correspondência facial candidata",
    "rosto_bloqueado": "Correspondência facial candidata (lista de atenção)",
    "rosto_desconhecido": "Rosto não cadastrado",
    "lotacao": "Lotação excedida",
    "camera_offline": "Câmera sem sinal",
    "camera_online": "Câmera reconectada",
    "gravacao_falha": "Falha de gravação",
    "disco_cheio": "Disco quase cheio",
    "servidor_sobrecarga": "Servidor sobrecarregado",
    "processamento_atraso": "Atraso no processamento da IA",
    "licenca_vencendo": "Licença perto do vencimento",
    "veiculo_divergencia": "Veículo diferente do cadastro (conferir)",
    "servico_falhou": "Serviço interno do servidor com problema",
    "servico_recuperado": "Serviço interno do servidor recuperado",
    "backup_falhou": "Backup não concluído",
    "restauracao_falhou": "Teste de restauração do backup falhou",
    "atualizacao_revertida": "Atualização revertida automaticamente",
}

# Gravidade (a mesma usada na interface): "alta" conta como alerta no Painel Principal
SEVERITY = {
    "intrusao": "alta", "placa_bloqueada": "alta", "rosto_bloqueado": "alta", "camera_offline": "alta",
    "gravacao_falha": "alta", "disco_cheio": "alta", "placa_nao_autorizada": "alta",
    "lotacao": "media", "permanencia": "media", "rosto_desconhecido": "media", "placa_monitorada": "media",
    "servidor_sobrecarga": "media", "processamento_atraso": "media", "licenca_vencendo": "media",
    "veiculo_divergencia": "media", "servico_falhou": "alta", "backup_falhou": "alta", "atualizacao_revertida": "alta",
    "restauracao_falhou": "alta", "servico_recuperado": "baixa",
    "linha": "baixa", "placa": "baixa", "rosto_conhecido": "baixa", "camera_online": "baixa",
}
ALERT_TYPES = [k for k, v in SEVERITY.items() if v == "alta"]

# Central de eventos: categoria e prioridade padrão de cada tipo
CATEGORY = {
    "intrusao": "seguranca", "permanencia": "seguranca", "lotacao": "seguranca", "linha": "fluxo",
    "placa": "lpr", "veiculo_divergencia": "lpr", "placa_bloqueada": "lpr", "placa_monitorada": "lpr", "placa_nao_autorizada": "lpr",
    "rosto_conhecido": "face", "rosto_bloqueado": "face", "rosto_desconhecido": "face",
    "camera_offline": "dispositivo", "camera_online": "dispositivo", "gravacao_falha": "dispositivo",
    "disco_cheio": "sistema", "servidor_sobrecarga": "sistema", "processamento_atraso": "sistema",
    "licenca_vencendo": "sistema", "servico_falhou": "sistema", "servico_recuperado": "sistema",
    "backup_falhou": "sistema", "atualizacao_revertida": "sistema", "restauracao_falhou": "sistema",
}
CATEGORIES = {"seguranca": "Segurança", "lpr": "Vision LPR", "face": "Vision Face", "fluxo": "Vision Flow",
              "dispositivo": "Dispositivos", "sistema": "Sistema"}
PRIORITY = {"alta": "alta", "media": "media", "baixa": "baixa"}
PRIORITIES = {"critica": "Crítica", "alta": "Alta", "media": "Média", "baixa": "Baixa"}
STATUSES = {"novo": "Novo", "em_atendimento": "Em atendimento", "encaminhado": "Encaminhado",
            "resolvido": "Resolvido", "falso_positivo": "Falso positivo", "encerrado": "Encerrado"}
CLOSED = ("resolvido", "falso_positivo", "encerrado")
# Eventos informativos já nascem encerrados (não poluem a fila de atendimento)
INFORMATIVE = {"placa", "linha", "camera_online", "rosto_conhecido", "servico_recuperado"}

_company_cache: dict[int, tuple[float, int | None]] = {}


def camera_company(camera_id: int | None) -> int | None:
    if not camera_id:
        return None
    hit = _company_cache.get(camera_id)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    r = db.one("SELECT company_id FROM cameras WHERE id = ?", (camera_id,))
    comp = r["company_id"] if r else None
    _company_cache[camera_id] = (time.time(), comp)
    return comp


class EventBus:
    """Fila de eventos para os navegadores conectados (Server-Sent Events)."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.subscribers: set[asyncio.Queue] = set()
        self.lock = threading.Lock()
        self.closing = False

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        with self.lock:
            self.subscribers.discard(q)

    def close(self):
        """Servidor parando: avisa cada atualização em tempo real aberta para terminar (senão a parada esperaria a
        estação do operador fechar a tela)."""
        self.closing = True
        if not self.loop:
            return
        with self.lock:
            subs = list(self.subscribers)
        for q in subs:
            self.loop.call_soon_threadsafe(_put_nowait, q, None)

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


def close_offline(camera_id: int) -> int:
    """O sinal voltou (ou caiu de novo): encerra os alertas "sem sinal" desta câmera que ninguém começou a atender.
    Sem ack_ts: não conta no tempo de resposta dos operadores."""
    rows = db.query("SELECT id FROM events WHERE camera_id = ? AND type = 'camera_offline' AND status = 'novo'",
                    (camera_id,))
    now = time.time()
    for r in rows:
        db.execute("UPDATE events SET status = 'encerrado', acknowledged = 1, closed_ts = ?, closed_by = 'sistema' "
                   "WHERE id = ? AND status = 'novo'", (now, r["id"]))
    return len(rows)


def save_snapshot(frame: np.ndarray, camera_id: int, box: np.ndarray | None = None, tag: str = "evt",
                  priority: bool = False, first: bool = False) -> str | None:
    """Foto do evento (evidência), sob a política de captura. Devolve o caminho, ou None se o limite barrou."""
    from . import capturas

    img = frame.copy()
    if box is not None:
        x1, y1, x2, y2 = box.astype(int)
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 255), 2)
    day = datetime.now().strftime("%Y%m%d")
    name = f"{camera_id}_{tag}_{int(time.time() * 1000)}.jpg"
    origin = "placa" if tag == "placa" else "evento"
    if not capturas.write_jpeg(config.SNAPSHOTS_DIR / day / name, img, camera_id, origin, 85, priority=priority, first=first):
        return None
    return f"{day}/{name}"


def record(camera_id: int | None, type_: str, title: str, data: dict | None = None,
           frame: np.ndarray | None = None, box: np.ndarray | None = None, company_id: int | None = None,
           priority: str | None = None) -> dict:
    high = (priority or PRIORITY.get(SEVERITY.get(type_, "baixa"), "baixa")) == "alta"
    snapshot = save_snapshot(frame, camera_id or 0, box, type_, priority=high) if frame is not None else None
    ts = time.time()
    data = data or {}
    company = company_id if company_id is not None else camera_company(camera_id)
    category = CATEGORY.get(type_, "seguranca")
    priority = priority or PRIORITY.get(SEVERITY.get(type_, "baixa"), "baixa")
    status = "encerrado" if type_ in INFORMATIVE else "novo"
    eid = db.execute(
        "INSERT INTO events (ts, camera_id, type, title, data, snapshot, company_id, category, priority, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (ts, camera_id, type_, title, json.dumps(data, ensure_ascii=False), snapshot, company, category, priority,
         status),
    )
    evt = {"id": eid, "ts": ts, "camera_id": camera_id, "type": type_, "title": title,
           "data": data, "snapshot": snapshot, "company_id": company, "category": category, "priority": priority,
           "status": status}
    bus.publish({"kind": "event", "event": evt})
    return evt


_line_lock = threading.Lock()
_line_totals: dict[tuple[int, str], list] = {}     # (câmera, linha) -> [dia, entradas, saídas]


def line_today(camera_id: int, rule_id: str) -> tuple[int, int]:
    """Entradas e saídas de hoje numa linha de contagem."""
    with _line_lock:
        t = _line_row(camera_id, rule_id)
        return t[1], t[2]


def _line_row(camera_id: int, rule_id: str) -> list:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    t = _line_totals.get((camera_id, rule_id))
    if t is None or t[0] != today:
        rows = db.query("SELECT direction, SUM(value) AS n FROM counts WHERE camera_id = ? AND rule_id = ? "
                        "AND bucket >= ? GROUP BY direction", (camera_id, rule_id, int(today.timestamp())))
        n = {r["direction"]: r["n"] for r in rows}
        t = _line_totals[(camera_id, rule_id)] = [today, n.get("entrada", 0), n.get("saida", 0)]
    return t


def add_count(camera_id: int, rule_id: str, label: str, direction: str, n: int = 1):
    bucket = int(time.time() // 60 * 60)
    with _line_lock:
        t = _line_row(camera_id, rule_id)
        db.execute(
            """INSERT INTO counts (camera_id, rule_id, bucket, label, direction, value) VALUES (?,?,?,?,?,?)
               ON CONFLICT(camera_id, rule_id, bucket, label, direction)
               DO UPDATE SET value = value + excluded.value""",
            (camera_id, rule_id, bucket, label, direction, n),
        )
        t[1 if direction == "entrada" else 2] += n
    bus.publish({"kind": "count", "camera_id": camera_id, "rule_id": rule_id, "label": label,
                 "direction": direction})
