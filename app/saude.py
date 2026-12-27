"""Observabilidade: saúde do servidor e das câmeras, tempo da API, métricas Prometheus e alertas de infraestrutura."""
from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from . import tls as _tls, webcam
from . import config, db, events

log = logging.getLogger("vms.saude")

SAMPLE_EVERY = 30          # segundos entre amostras do servidor
STORE_EVERY = 60           # amostras gravadas no banco (histórico)
LATENCY_EVERY = 120        # medição de latência das câmeras
KEEP_DAYS = 30

_provider = None           # função do main.py: estado das câmeras e da IA
_last: dict = {}
_samples: deque = deque(maxlen=240)        # ~2 h em memória (para gráficos rápidos)
latency: dict[int, tuple[float, float | None, str | None]] = {}   # câmera -> (quando, ms, erro)
_api: dict[str, list] = defaultdict(lambda: [0, 0.0, 0.0, 0])      # rota -> [qtd, soma ms, máx ms, erros]
_api_lock = threading.Lock()
_alerted: dict[str, float] = {}
_started = time.time()


def set_provider(fn):
    global _provider
    _provider = fn


# ------------------------------------------------------------------ middleware: tempo da API, limites e cabeçalhos
_SKIP_RATE = ("/api/live/", "/api/snapshot", "/api/recordings/file", "/api/cameras/", "/api/snapshots/",
              "/api/faces/", "/api/events/stream", "/api/heatmap/")


def install_middleware(app):
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    from .seguranca import RateLimiter

    general = RateLimiter(int(os.environ.get("VISIONIA_LIMITE_REQUISICOES", "900")))
    login = RateLimiter(int(os.environ.get("VISIONIA_LIMITE_LOGIN", "20")))

    class Observe(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            path = request.url.path
            ip = request.client.host if request.client else "?"
            if path.startswith("/api/"):
                if path == "/api/login" and request.method == "POST" and not login.allow(ip):
                    return JSONResponse({"detail": "Muitas tentativas de login. Aguarde um minuto."}, 429)
                if not path.startswith(_SKIP_RATE) and not general.allow(ip):
                    return JSONResponse({"detail": "Muitas requisições. Aguarde alguns segundos."}, 429)
            t0 = time.perf_counter()
            status = 500
            try:
                resp = await call_next(request)
                status = resp.status_code
            finally:
                if path.startswith("/api/") and not path.startswith(("/api/live/", "/api/events/stream")):
                    route = request.scope.get("route")
                    key = f"{request.method} {getattr(route, 'path', None) or 'outras'}"
                    ms = (time.perf_counter() - t0) * 1000
                    with _api_lock:
                        a = _api[key]
                        a[0] += 1
                        a[1] += ms
                        a[2] = max(a[2], ms)
                        if status >= 500:
                            a[3] += 1
            if "credencial" in request.query_params:
                # D6: tela de operação da Central (outra origem) lendo o vídeo e as imagens daqui. A credencial vai
                # no endereço (nunca em cookie), então liberar a leitura para outra origem não expõe sessões daqui.
                resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
            resp.headers.setdefault("Referrer-Policy", "same-origin")
            # HSTS vale para o host em todas as portas: só quando o servidor é só HTTPS (VMS_HTTPS=1). No modo
            # duplo (HTTP 8080 + HTTPS 8443) o navegador passaria a pedir https://host:8080 e quebraria o HTTP.
            if request.url.scheme == "https" and _tls.mode() == "https":
                resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
            return resp

    app.add_middleware(Observe)


def api_summary() -> dict:
    with _api_lock:
        items = {k: list(v) for k, v in _api.items()}
    total = sum(v[0] for v in items.values())
    errors = sum(v[3] for v in items.values())
    avg = sum(v[1] for v in items.values()) / total if total else 0.0
    slow = sorted(((k, v[1] / v[0], v[2], v[0]) for k, v in items.items() if v[0]), key=lambda x: -x[1])[:8]
    return {"requests": total, "errors": errors, "avg_ms": round(avg, 1),
            "slowest": [{"route": k, "avg_ms": round(a, 1), "max_ms": round(m, 1), "count": n} for k, a, m, n in slow]}


# ------------------------------------------------------------------ amostras do servidor
_gpu_cmd = shutil.which("nvidia-smi")
_WINDOWS = os.name == "nt"


def _gpus() -> list[dict]:
    """Placas de vídeo com uso e memória. No Windows, todas (NVIDIA, AMD, Intel) pelos contadores do próprio
    Windows, a de mais memória primeiro; o nvidia-smi completa a temperatura. Fora do Windows, só o nvidia-smi."""
    smi = _smi_gpus()
    if _WINDOWS:
        from . import dxgi

        found = dxgi.adapters_with_usage()
        if found:
            out = []
            for a in found:
                s = dxgi.nvidia_match(a, found, smi)
                out.append({"name": a["name"], "vendor": a["vendor"],
                            "util": a["util"] if a["util"] is not None else s.get("util"),
                            "vram_used_mb": a["mem_used_mb"] if a["mem_used_mb"] is not None else s.get("vram_used_mb"),
                            "vram_total_mb": a["vram_mb"] or s.get("vram_total_mb"), "temp": s.get("temp")})
            out.sort(key=lambda g: -(g["vram_total_mb"] or 0))
            return out
    return smi


def _smi_gpus() -> list[dict]:
    if not _gpu_cmd:
        return []
    try:
        out = subprocess.run([_gpu_cmd, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 5:
            def num(x):
                try:
                    return float(x)
                except ValueError:
                    return None
            gpus.append({"name": p[0], "util": num(p[1]), "vram_used_mb": num(p[2]), "vram_total_mb": num(p[3]),
                         "temp": num(p[4])})
    return gpus


def _temps() -> float | None:
    try:
        import psutil

        t = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
        vals = [s.current for lst in t.values() for s in lst if s.current]
        return round(max(vals), 1) if vals else None
    except Exception:  # noqa: BLE001
        return None


def sample() -> dict:
    import psutil

    from . import recorder

    vm = psutil.virtual_memory()
    storage = {}
    try:
        storage = recorder.storage_info()
    except Exception:  # noqa: BLE001
        pass
    try:
        du = psutil.disk_usage(str(config.RECORDINGS_DIR))
        disk = {"total": du.total, "used": du.used, "free": du.free, "percent": du.percent}
    except OSError:
        disk = {}
    proc = psutil.Process()
    s = {
        "ts": time.time(),
        "cpu": psutil.cpu_percent(interval=None),
        "cpu_count": os.cpu_count(),
        "ram_percent": vm.percent,
        "ram_used": vm.used,
        "ram_total": vm.total,
        "process_ram": proc.memory_info().rss,
        "disk": disk,
        "storage": storage,
        "temp": _temps(),
        "gpus": _gpus(),
        "uptime": time.time() - _started,
        "api": {k: v for k, v in api_summary().items() if k != "slowest"},
    }
    if _provider:
        try:
            s.update(_provider())
        except Exception:  # noqa: BLE001
            log.exception("estado das câmeras/IA")
    return s


def last() -> dict:
    return _last


def dashboard_summary() -> dict:
    s = _last or {}
    return {"cpu": s.get("cpu"), "ram": s.get("ram_percent"), "disk": (s.get("disk") or {}).get("percent"),
            "gpu": [g.get("util") for g in s.get("gpus") or []], "temp": s.get("temp"),
            "cameras_online": s.get("cameras_online"), "cameras_total": s.get("cameras_total"),
            "fps": s.get("fps"), "ai_queue": s.get("ai_queue"), "api_ms": (s.get("api") or {}).get("avg_ms")}


def history(hours: float = 24) -> list[dict]:
    since = int(time.time() - hours * 3600)
    rows = db.query("SELECT ts, data FROM system_metrics WHERE ts >= ? ORDER BY ts", (since,))
    step = max(1, len(rows) // 400)
    out = []
    for r in rows[::step]:
        d = json.loads(r["data"])
        out.append({"ts": r["ts"], "cpu": d.get("cpu"), "ram": d.get("ram_percent"),
                    "disk": (d.get("disk") or {}).get("percent"), "fps": d.get("fps"),
                    "gpu": max([g.get("util") or 0 for g in d.get("gpus") or []] or [None], key=lambda x: x or 0),
                    "online": d.get("cameras_online"), "queue": d.get("ai_queue"),
                    "api_ms": (d.get("api") or {}).get("avg_ms")})
    return out


# ------------------------------------------------------------------ câmeras: latência e disponibilidade
def _host_port(url: str | None) -> tuple[str | None, int]:
    from .seguranca import open_url

    try:
        u = urlsplit(open_url(url) or "")
        return u.hostname, u.port or (554 if u.scheme.startswith("rtsp") else 80)
    except ValueError:
        return None, 0


def measure_latency(cid: int, url: str) -> tuple[float | None, str | None]:
    host, port = _host_port(url)
    if not host:
        return None, "webcam" if webcam.is_webcam(url) else "arquivo local"
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return ms, None
    except OSError as e:
        return None, str(e)[:120]


def _latency_round():
    rows = db.query("SELECT id, main_url, enabled FROM cameras WHERE enabled = 1")
    if not rows:
        return
    # Medição em paralelo: uma a uma, 100 câmeras fora do ar levariam 5 minutos (3 s de espera cada)
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(16, len(rows)), thread_name_prefix="latencia") as pool:
        results = list(pool.map(lambda c: measure_latency(c["id"], c["main_url"]), rows))
    now = time.time()
    states = (_last.get("camera_states") or {}) if _provider else {}
    with db.transaction() as tx:
        for c, (ms, err) in zip(rows, results):
            latency[c["id"]] = (now, ms, err)
            online = states.get(c["id"])
            tx.execute("INSERT INTO camera_health (camera_id, ts, online, error, latency_ms) VALUES (?,?,?,?,?)",
                       (c["id"], now, int(bool(online if online is not None else ms is not None)),
                        "amostra" if not err else err, ms))


def availability(cid: int, since: float, until: float | None = None) -> dict:
    """Percentual do tempo com imagem, quedas e latência média no período."""
    until = until or time.time()
    prev = db.one("SELECT online FROM camera_health WHERE camera_id = ? AND ts < ? ORDER BY ts DESC LIMIT 1",
                  (cid, since))
    rows = db.query("SELECT ts, online, error, latency_ms FROM camera_health WHERE camera_id = ? AND ts >= ? "
                    "AND ts < ? ORDER BY ts", (cid, since, until))
    state = prev["online"] if prev else (rows[0]["online"] if rows else None)
    t = since
    up = down = 0.0
    drops = 0
    outages = []
    out_start = None if state else since
    for r in rows:
        if state is not None:
            if state:
                up += r["ts"] - t
            else:
                down += r["ts"] - t
        if state and not r["online"]:
            drops += 1
            out_start = r["ts"]
        if not state and r["online"] and out_start is not None:
            outages.append({"start": out_start, "end": r["ts"], "seconds": round(r["ts"] - out_start)})
            out_start = None
        state, t = r["online"], r["ts"]
    if state is not None:
        if state:
            up += until - t
        else:
            down += until - t
            if out_start is not None:
                outages.append({"start": out_start, "end": None, "seconds": round(until - out_start)})
    lat = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    total = up + down
    return {"camera_id": cid, "availability": round(up / total * 100, 2) if total else None,
            "offline_seconds": round(down), "drops": drops, "outages": outages[-50:],
            "latency_avg_ms": round(sum(lat) / len(lat), 1) if lat else None,
            "latency_max_ms": max(lat) if lat else None,
            "latency_now": latency.get(cid, (0, None, None))[1],
            "latency_error": latency.get(cid, (0, None, None))[2]}


# ------------------------------------------------------------------ alertas de infraestrutura e retenção
def _once(key: str, every: float) -> bool:
    if time.time() - _alerted.get(key, 0) < every:
        return False
    _alerted[key] = time.time()
    return True


def _check_alerts(s: dict):
    disk = (s.get("disk") or {}).get("percent")
    if disk and disk >= 95 and _once("disco", 6 * 3600):
        events.record(None, "disco_cheio", f"Disco das gravações com {disk:.0f}% de uso", {"percent": disk})
    recent = [x.get("cpu") or 0 for x in list(_samples)[-10:]]
    if len(recent) >= 10 and min(recent) >= 95 and _once("cpu", 3600):
        events.record(None, "servidor_sobrecarga", "Processador acima de 95% há mais de 5 minutos",
                      {"cpu": recent[-1]})
    behind = s.get("ai_behind") or 0
    if behind and s.get("ai_cameras") and behind >= max(1, s["ai_cameras"] // 4) and _once("ia", 3600):
        events.record(None, "processamento_atraso",
                      f"IA abaixo do ritmo configurado em {behind} câmera(s)", {"cameras": behind})
    if _once("licenca", 86400):
        try:
            from . import licenca

            for a in licenca.expiring_alerts():
                # Uma vez por dia, mesmo que o serviço seja reiniciado
                if not db.one("SELECT id FROM events WHERE type = 'licenca_vencendo' AND title = ? AND ts > ?",
                              (a, time.time() - 86400)):
                    events.record(None, "licenca_vencendo", a, {})
        except Exception:  # noqa: BLE001
            log.exception("alerta de licença")


def _delete_events(where: str, args: tuple) -> int:
    """Apaga eventos (e as imagens deles) em lotes, para não segurar o banco parado por muito tempo."""
    total = 0
    while True:
        rows = db.query(f"SELECT id, snapshot FROM events WHERE {where} LIMIT 2000", args)
        if not rows:
            return total
        for e in rows:
            if e["snapshot"]:
                try:
                    (config.SNAPSHOTS_DIR / e["snapshot"]).unlink(missing_ok=True)
                except OSError:
                    pass
        db.execute(f"DELETE FROM events WHERE id IN ({','.join('?' * len(rows))})", tuple(e["id"] for e in rows))
        total += len(rows)
        if len(rows) < 2000:
            return total


def _batched(sql_where: str, table: str, args: tuple):
    """DELETE em lotes de 5.000 linhas (tabela e filtro vêm do código, nunca do usuário)."""
    while True:
        db.execute(f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {sql_where} LIMIT 5000)", args)
        if not db.one(f"SELECT 1 AS x FROM {table} WHERE {sql_where} LIMIT 1", args):
            return


def prune_operational(now: float | None = None) -> dict:
    """Retenção dos dados operacionais: eventos (com notas e imagens) e marcadores sem "manter" pelo prazo de cada
    empresa (ou o padrão do servidor), passagens e correções de placas, contagens, auditoria e histórico de
    exportações."""
    now = now or time.time()
    out = {"eventos": 0}
    default = config.EVENT_RETENTION_DAYS
    custom = {c["id"]: c["retention_days"] for c in db.query("SELECT id, retention_days FROM companies")
              if c["retention_days"]}
    if default > 0:
        cut = now - default * 86400
        skip = tuple(custom)
        out["eventos"] += _delete_events(
            "ts < ?" + (f" AND (company_id IS NULL OR company_id NOT IN ({','.join('?' * len(skip))}))" if skip else ""),
            (cut, *skip))
        _batched("ts < ?" + (f" AND (company_id IS NULL OR company_id NOT IN ({','.join('?' * len(skip))}))" if skip else ""),
                 "plate_passages", (cut, *skip))
        _batched("ts < ?", "plate_corrections", (cut,))
        # Marcadores sem "manter gravação": seguem o prazo dos eventos. Os marcados para manter são evidência
        # guardada de propósito e só saem quando alguém os exclui (ver docs/LGPD_MAPA_DE_DADOS.md).
        _batched("keep = 0 AND ts < ?" + (f" AND (company_id IS NULL OR company_id NOT IN ({','.join('?' * len(skip))}))"
                                          if skip else ""), "markers", (cut, *skip))
    for cid, days in custom.items():
        cut = now - int(days) * 86400
        out["eventos"] += _delete_events("company_id = ? AND ts < ?", (cid, cut))
        _batched("company_id = ? AND ts < ?", "plate_passages", (cid, cut))
        _batched("company_id = ? AND keep = 0 AND ts < ?", "markers", (cid, cut))
    if config.COUNT_RETENTION_DAYS > 0:
        _batched("bucket < ?", "counts", (int(now - config.COUNT_RETENTION_DAYS * 86400),))
    if config.AUDIT_RETENTION_DAYS > 0:
        _batched("ts < ?", "audit", (now - config.AUDIT_RETENTION_DAYS * 86400,))
        # Histórico de exportações (quem exportou o quê, de qual IP): cadeia de custódia, mesmo prazo da auditoria
        _batched("ts < ?", "exports", (now - config.AUDIT_RETENTION_DAYS * 86400,))
    out.update(prune_personal(now))
    return out


def prune_personal(now: float | None = None) -> dict:
    """LGPD: cadastros de placa vencidos há mais de VMS_PLATE_EXPIRED_RETENTION_DAYS (sai o dono, a unidade e o
    veículo) e pedidos de titular encerrados há mais de VMS_SUBJECT_REQUEST_RETENTION_DAYS. Cadastros sem validade e
    pedidos em aberto nunca saem sozinhos. A auditoria registra só a quantidade (sem placa nem nome)."""
    from . import auditoria

    now = now or time.time()
    out = {"placas_vencidas": 0, "pedidos_titular": 0}
    if config.PLATE_EXPIRED_RETENTION_DAYS > 0:
        cut = now - config.PLATE_EXPIRED_RETENTION_DAYS * 86400
        por_empresa = db.query("SELECT company_id, COUNT(*) AS n FROM plates WHERE valid_until IS NOT NULL "
                               "AND valid_until < ? GROUP BY company_id", (cut,))
        if por_empresa:
            db.execute("DELETE FROM plates WHERE valid_until IS NOT NULL AND valid_until < ?", (cut,))
            for r in por_empresa:
                out["placas_vencidas"] += r["n"]
                auditoria.log_action(None, "retencao_lgpd", "cadastros de placa vencidos",
                                     {"quantidade": r["n"], "prazo_dias": config.PLATE_EXPIRED_RETENTION_DAYS},
                                     company_id=r["company_id"])
    if config.SUBJECT_REQUEST_RETENTION_DAYS > 0:
        cut = now - config.SUBJECT_REQUEST_RETENTION_DAYS * 86400
        where = "status IN ('atendida', 'indeferida') AND closed_at IS NOT NULL AND closed_at < ?"
        por_empresa = db.query(f"SELECT company_id, COUNT(*) AS n FROM face_requests WHERE {where} "
                               "GROUP BY company_id", (cut,))
        if por_empresa:
            db.execute(f"DELETE FROM face_requests WHERE {where}", (cut,))
            for r in por_empresa:
                out["pedidos_titular"] += r["n"]
                auditoria.log_action(None, "retencao_lgpd", "pedidos de titular encerrados",
                                     {"quantidade": r["n"], "prazo_dias": config.SUBJECT_REQUEST_RETENTION_DAYS},
                                     company_id=r["company_id"])
    return out


def retention():
    """Limpeza diária: métricas antigas, histórico de saúde, dados operacionais vencidos e cadastros
    faciais vencidos (LGPD)."""
    now = time.time()
    try:
        prune_operational(now)
    except Exception:  # noqa: BLE001
        log.exception("retenção dos dados operacionais")
    db.execute("DELETE FROM system_metrics WHERE ts < ?", (int(now - KEEP_DAYS * 86400),))
    db.execute("DELETE FROM camera_health WHERE ts < ? AND error = 'amostra'", (now - KEEP_DAYS * 86400,))
    db.execute("DELETE FROM camera_health WHERE ts < ?", (now - 365 * 86400,))
    try:
        from .face import lgpd as face_lgpd

        face_lgpd.retention(now)
    except Exception:  # noqa: BLE001
        log.exception("retenção do Vision Face")


def _loop(stop: threading.Event):
    global _last
    import psutil

    psutil.cpu_percent(interval=None)
    last_store = last_lat = last_ret = 0.0
    from . import servicos

    while not stop.wait(5 if not _last else SAMPLE_EVERY):
        servicos.beat("saude")
        try:
            s = sample()
            _last = s
            _samples.append({"ts": s["ts"], "cpu": s["cpu"], "ram": s["ram_percent"]})
            now = time.time()
            if now - last_store >= STORE_EVERY:
                last_store = now
                keep = {k: v for k, v in s.items() if k != "camera_states"}
                db.execute("INSERT OR REPLACE INTO system_metrics (ts, data) VALUES (?, ?)",
                           (int(now), json.dumps(keep, default=str)))
            _check_alerts(s)
            if now - last_lat >= LATENCY_EVERY:
                last_lat = now
                _latency_round()
            if now - last_ret >= 86400:
                last_ret = now
                retention()
        except Exception:  # noqa: BLE001
            log.exception("amostra de saúde")


def start(stop: threading.Event):
    """Liga a coleta fora do supervisor (ferramentas e testes). No servidor, manutencao.start registra o laço."""
    threading.Thread(target=_loop, args=(stop,), daemon=True, name="saude").start()


# ------------------------------------------------------------------ Prometheus
def prometheus() -> str:
    s = _last or sample()
    lines = []

    def g(name, value, help_, labels=""):
        if value is None:
            return
        lines.append(f"# HELP visionia_{name} {help_}")
        lines.append(f"# TYPE visionia_{name} gauge")
        lines.append(f"visionia_{name}{labels} {value}")

    g("cpu_percent", s.get("cpu"), "Uso do processador (%)")
    g("ram_percent", s.get("ram_percent"), "Uso de memória (%)")
    g("process_memory_bytes", s.get("process_ram"), "Memória do serviço")
    g("disk_percent", (s.get("disk") or {}).get("percent"), "Uso do disco das gravações (%)")
    g("disk_free_bytes", (s.get("disk") or {}).get("free"), "Espaço livre para gravações")
    g("temperature_celsius", s.get("temp"), "Maior temperatura informada pelos sensores")
    g("cameras_total", s.get("cameras_total"), "Câmeras ativas")
    g("cameras_online", s.get("cameras_online"), "Câmeras com imagem")
    g("frames_per_second", s.get("fps"), "Quadros analisados por segundo (todas as câmeras)")
    g("ai_queue", s.get("ai_queue"), "Itens na fila da IA")
    g("ai_cameras_behind", s.get("ai_behind"), "Câmeras com IA abaixo do ritmo")
    g("uptime_seconds", round(s.get("uptime") or 0), "Tempo desde o início do serviço")
    for i, gp in enumerate(s.get("gpus") or []):
        lb = f'{{gpu="{i}"}}'
        g("gpu_percent", gp.get("util"), "Uso da GPU (%)", lb)
        g("gpu_memory_used_mb", gp.get("vram_used_mb"), "VRAM em uso (MB)", lb)
        g("gpu_temperature_celsius", gp.get("temp"), "Temperatura da GPU", lb)
    for cid, (_, ms, _err) in sorted(latency.items()):
        g("camera_latency_ms", ms, "Latência de conexão da câmera (ms)", f'{{camera="{cid}"}}')
    for cid, up in sorted((s.get("camera_states") or {}).items()):
        g("camera_up", int(bool(up)), "Câmera com imagem (1) ou sem sinal (0)", f'{{camera="{cid}"}}')
    with _api_lock:
        items = {k: list(v) for k, v in _api.items()}
    if items:
        lines.append("# HELP visionia_api_requests_total Requisições à API")
        lines.append("# TYPE visionia_api_requests_total counter")
        for k, v in items.items():
            lines.append(f'visionia_api_requests_total{{route="{k}"}} {v[0]}')
        lines.append("# HELP visionia_api_errors_total Respostas com erro do servidor (5xx)")
        lines.append("# TYPE visionia_api_errors_total counter")
        for k, v in items.items():
            lines.append(f'visionia_api_errors_total{{route="{k}"}} {v[3]}')
        lines.append("# HELP visionia_api_duration_ms_sum Soma do tempo de resposta (ms)")
        lines.append("# TYPE visionia_api_duration_ms_sum counter")
        for k, v in items.items():
            lines.append(f'visionia_api_duration_ms_sum{{route="{k}"}} {round(v[1], 1)}')
    # Remove HELP/TYPE repetidos (métricas com vários rótulos)
    seen, out = set(), []
    for ln in lines:
        if ln.startswith("#"):
            if ln in seen:
                continue
            seen.add(ln)
        out.append(ln)
    return "\n".join(out) + "\n"
