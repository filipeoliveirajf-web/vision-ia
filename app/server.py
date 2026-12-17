"""Vision IA Servidor: identificação para os computadores com o Vision IA Cliente.

- nome e código do servidor (o código não muda, mesmo se o nome ou o IP mudarem);
- busca automática na rede: o Cliente manda um pacote UDP de difusão e cada servidor responde;
- estações conectadas: cada janela aberta avisa o servidor periodicamente (quem, de onde, desde quando).
"""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import uuid

from . import config

log = logging.getLogger("vms.server")

DISCOVERY_PORT = int(os.environ.get("VMS_DISCOVERY_PORT", "37020"))
MAGIC = b"VISIONIA-DESCOBRIR"
IDENTITY_FILE = config.DATA_DIR / "servidor.json"
STATION_TTL = 90  # segundos sem aviso para considerar a estação desconectada

_lock = threading.Lock()
_stations: dict[tuple[str, str, str], dict] = {}
_identity: dict | None = None


# ------------------------------------------------------------------ identificação
def identity() -> dict:
    global _identity
    if _identity is None:
        data = {}
        try:
            data = json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if not data.get("id"):
            data["id"] = uuid.uuid4().hex[:12]
        if not data.get("uid"):  # identificador global (Central de Infraestrutura); o "id" curto continua igual
            data["uid"] = str(uuid.uuid4())
        if not (data.get("name") or "").strip():
            data["name"] = socket.gethostname() or "Servidor"
        _identity = data
        _save()
    return dict(_identity)


def _save():
    try:
        IDENTITY_FILE.write_text(json.dumps(_identity, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("não foi possível salvar a identificação do servidor: %s", e)


def set_name(name: str) -> dict:
    identity()
    _identity["name"] = name.strip()[:60] or socket.gethostname() or "Servidor"
    _save()
    return identity()


def addresses() -> list[str]:
    """Endereços IPv4 deste computador na rede (para informar nos clientes)."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # endereço usado para sair para a rede (mesmo sem acesso à internet, não envia nada)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    ips = {ip for ip in ips if not ip.startswith(("127.", "169.254.", "0."))}
    return sorted(ips, key=lambda ip: tuple(int(p) for p in ip.split(".")))


def public_info() -> dict:
    ident = identity()
    from . import tls

    return {"app_name": config.APP_NAME, "version": config.VERSION, "server_name": ident["name"],
            "server_id": ident["id"], "port": config.PORT, **tls.advertised()}


# ------------------------------------------------------------------ busca automática na rede
def _announce_loop():
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", DISCOVERY_PORT))
    except OSError as e:
        log.warning("busca automática pelos clientes indisponível (porta UDP %s): %s", DISCOVERY_PORT, e)
        return
    log.info("respondendo à busca dos clientes na porta UDP %s", DISCOVERY_PORT)
    while True:
        try:
            data, addr = sock.recvfrom(512)
            if not data.startswith(MAGIC):
                continue
            reply = {**public_info(), "addresses": addresses()}
            sock.sendto(json.dumps(reply, ensure_ascii=False).encode("utf-8"), addr)
        except OSError:
            time.sleep(1)


def start():
    identity()  # a resposta à busca na rede roda como serviço vigiado (manutencao.start)


# ------------------------------------------------------------------ estações conectadas
def ping(user: dict, ip: str, station: str, agent: str, window: str):
    now = time.time()
    station = (station or "").strip()[:60]
    key = (station or ip, user["username"], window or "")
    with _lock:
        st = _stations.get(key)
        if not st:
            st = _stations[key] = {"since": now}
        st.update(station=station, ip=ip, user=user["username"], role=user["role"], last=now,
                  company_id=None if user["role"] == "superadmin" else user.get("company_id"),
                  window=window or "", client=_client(agent, station),
                  local=ip in ("127.0.0.1", "::1") or ip in addresses())
        for k in [k for k, v in _stations.items() if now - v["last"] > STATION_TTL * 10]:
            del _stations[k]


def _client(agent: str, station: str) -> str:
    if "visionia-app" in (agent or "").lower():
        return "Vision IA (programa)"
    return "Vision IA Cliente" if station else _browser(agent)


def _browser(agent: str) -> str:
    a = (agent or "").lower()
    if "edg/" in a:
        return "Navegador (Edge)"
    if "chrome/" in a:
        return "Navegador (Chrome)"
    if "firefox/" in a:
        return "Navegador (Firefox)"
    if "safari/" in a:
        return "Navegador (Safari)"
    return "Navegador"


def stations(company_id: int | None = None) -> list[dict]:
    """Estações conectadas; com `company_id`, só as dos usuários daquela empresa."""
    now = time.time()
    with _lock:
        out = [dict(v, online=now - v["last"] < STATION_TTL) for v in _stations.values()
               if company_id is None or v.get("company_id") == company_id]
    return sorted(out, key=lambda v: (not v["online"], v["station"] or v["ip"], v["user"]))
