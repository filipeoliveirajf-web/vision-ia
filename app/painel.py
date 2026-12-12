"""Painel (Dashboard 2.0): indicadores, séries de 24 h / 7 / 30 dias, câmeras em destaque, últimos eventos,
saúde do servidor e a configuração do painel guardada no servidor (valendo para todas as estações).

Tudo vem do banco e das medições reais do servidor. O que o perfil não pode ver não é enviado:
números técnicos (CPU, memória, GPU, disco, serviços) só vão para quem tem "servers.view".
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import acesso, auditoria, config, db, events, stats
from . import saude as _saude
from .acesso import need

log = logging.getLogger("vms.painel")
router = APIRouter()

CARDS = {
    "cameras": "Câmeras ativas",
    "offline": "Câmeras offline",
    "eventos": "Eventos detectados hoje",
    "alarmes": "Alarmes pendentes",
    "movimentos": "Movimentações detectadas",
    "veiculos": "Veículos identificados",
}
PANELS = {
    "grafico": "Gráfico de eventos",
    "distribuicao": "Distribuição dos eventos",
    "destaque": "Câmeras em destaque",
    "eventos": "Últimos eventos",
    "saude": "Saúde do sistema",
}
REFRESH_OPTIONS = [5, 10, 15, 30, 60, 120, 300]
PERIODS = [1, 7, 30]
DEFAULT_CONFIG = {"cards": list(CARDS), "panels": list(PANELS), "refresh": 30, "period": 1, "featured": []}
CONFIG_KEY = "painel:config"


# ------------------------------------------------------------------ configuração (do servidor, vale para todas as estações)
def get_config() -> dict:
    row = db.one("SELECT value FROM settings WHERE key = ?", (CONFIG_KEY,))
    cfg = dict(DEFAULT_CONFIG)
    if row:
        try:
            cfg.update(json.loads(row["value"]))
        except (ValueError, TypeError):
            log.warning("configuração do painel ilegível; usando o padrão")
    return _clean(cfg)


def _clean(c: dict) -> dict:
    cards = [k for k in dict.fromkeys(c.get("cards") or []) if k in CARDS]
    panels = [k for k in dict.fromkeys(c.get("panels") or []) if k in PANELS]
    refresh = c.get("refresh") if c.get("refresh") in REFRESH_OPTIONS else 30
    period = c.get("period") if c.get("period") in PERIODS else 1
    featured = [int(x) for x in dict.fromkeys(c.get("featured") or []) if str(x).isdigit()][:12]
    return {"cards": cards, "panels": panels, "refresh": refresh, "period": period, "featured": featured}


class ConfigIn(BaseModel):
    cards: list[str]
    panels: list[str]
    refresh: int = 30
    period: int = 1
    featured: list[int] = []


@router.get("/api/painel/config")
def read_config(ctx=need("dashboard.view")):
    return {**get_config(), "all_cards": CARDS, "all_panels": PANELS, "refresh_options": REFRESH_OPTIONS,
            "can_edit": ctx.can("settings.manage")}


@router.put("/api/painel/config")
def write_config(body: ConfigIn, ctx=need("settings.manage")):
    bad = [k for k in body.cards if k not in CARDS] + [k for k in body.panels if k not in PANELS]
    if bad:
        raise HTTPException(400, f"Item desconhecido: {', '.join(bad)}")
    if body.refresh not in REFRESH_OPTIONS:
        raise HTTPException(400, "Intervalo de atualização inválido")
    if body.period not in PERIODS:
        raise HTTPException(400, "Período inválido")
    if not body.cards:
        raise HTTPException(400, "Mantenha ao menos um indicador visível")
    ids = {r["id"] for r in db.query("SELECT id FROM cameras")}
    cfg = _clean({**body.model_dump(), "featured": [i for i in body.featured if i in ids]})
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (CONFIG_KEY, json.dumps(cfg)))
    auditoria.log_action(ctx, "configuracao", "painel principal", cfg)
    return cfg


@router.get("/api/painel/ping")
def ping(ctx=need("dashboard.view")):
    """Resposta mínima para a estação medir a latência até o servidor e a diferença de relógio."""
    return {"t": time.time()}


# ------------------------------------------------------------------ medidas
def _day_start(ts: float) -> float:
    return datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _day_starts(n: int, now: float) -> list[float]:
    d0 = datetime.fromtimestamp(_day_start(now))
    return [(d0 - timedelta(days=i)).timestamp() for i in range(n - 1, -1, -1)]


def _motion_starts(cam_ids, start: float, end: float) -> list[float]:
    """Início de cada episódio de movimento (registro de atividade da IA) entre start e end."""
    from . import atividade

    atividade.flush()
    sql = ("SELECT a.bucket FROM atividade_ia a WHERE a.motion > 0 AND a.bucket >= ? AND a.bucket < ? "
           "AND NOT EXISTS (SELECT 1 FROM atividade_ia p WHERE p.camera_id = a.camera_id AND p.motion > 0 "
           "AND p.bucket < a.bucket AND p.bucket >= a.bucket - ?)")
    args: list = [start, end, atividade.MERGE_GAP + atividade.BUCKET]
    if cam_ids is not None:
        ids = sorted(cam_ids) or [-1]
        sql += f" AND a.camera_id IN ({','.join('?' * len(ids))})"
        args += ids
    return [r["bucket"] for r in db.query(sql + " ORDER BY a.bucket", tuple(args))]


def _bucketize(times: list[float], edges: list[float]) -> list[int]:
    """Conta quantos instantes caem em cada faixa [edges[i], edges[i+1])."""
    out = [0] * (len(edges) - 1)
    j = 0
    for t in sorted(times):
        while j < len(out) and t >= edges[j + 1]:
            j += 1
        if j >= len(out):
            break
        if t >= edges[j]:
            out[j] += 1
    return out


def _pct(now_v: float, before: float):
    return None if not before else round((now_v - before) / before * 100)


def _vehicles_hourly(day: str, cam_ids) -> list[int]:
    from .ai.detector import VEHICLES

    act = stats.activity_by_hour(day, cameras=cam_ids)
    return [sum(act.get(lb, [0] * 24)[h] for lb in VEHICLES) for h in range(24)]


def _series(ctx, cam_ids, days: int, now: float) -> dict:
    """Movimento, alarmes, veículos e total de eventos por hora (hoje) ou por dia (7 / 30 dias)."""
    from .ai.detector import VEHICLES

    es, ea = acesso.event_scope(ctx)
    if days == 1:
        d0 = _day_start(now)
        edges = [d0 + h * 3600 for h in range(25)]
        labels = [f"{h:02d}h" for h in range(24)]
    else:
        ds = _day_starts(days, now)
        edges = ds + [ds[-1] + 86400]
        labels = [datetime.fromtimestamp(t).strftime("%d/%m") for t in ds]
    a, b = edges[0], edges[-1]
    ev = db.query("SELECT ts, type FROM events WHERE ts >= ? AND ts < ?" + es, (a, b, *ea))
    total = _bucketize([r["ts"] for r in ev], edges)
    alarms = _bucketize([r["ts"] for r in ev if r["type"] in events.ALERT_TYPES], edges)
    motion = _bucketize(_motion_starts(cam_ids, a, b), edges)
    if days == 1:
        veh = _vehicles_hourly(datetime.fromtimestamp(now).strftime("%Y-%m-%d"), cam_ids)
    else:
        tot = stats.activity_totals(datetime.fromtimestamp(edges[0]).strftime("%Y-%m-%d"),
                                    datetime.fromtimestamp(edges[-2]).strftime("%Y-%m-%d"), cameras=cam_ids)
        veh = [sum(tot.get(datetime.fromtimestamp(t).strftime("%Y-%m-%d"), {}).get(lb, 0) for lb in VEHICLES)
               for t in edges[:-1]]
    return {"labels": labels, "eventos": total, "alarmes": alarms, "movimento": motion, "veiculos": veh,
            "start": a, "end": b, "granularity": "hora" if days == 1 else "dia"}


def _distribution(ctx, start: float, end: float) -> dict:
    es, ea = acesso.event_scope(ctx)
    rows = db.query("SELECT category, COUNT(*) AS n FROM events WHERE ts >= ? AND ts < ?" + es + " GROUP BY category",
                    (start, end, *ea))
    items = [{"key": r["category"] or "sistema", "name": events.CATEGORIES.get(r["category"] or "sistema", r["category"]),
              "n": r["n"]} for r in rows]
    items.sort(key=lambda x: -x["n"])
    return {"total": sum(i["n"] for i in items), "items": items}


def _location(c: dict) -> str:
    parts = [c.get("building"), c.get("floor"), c.get("sector") or c.get("area"), c.get("location")]
    return " · ".join(str(p) for p in dict.fromkeys(p for p in parts if p))


def _recorded(cid: int, ts: float) -> bool:
    return bool(db.one("SELECT 1 FROM recordings WHERE camera_id = ? AND start_ts <= ? "
                       "AND COALESCE(end_ts, start_ts + ?) >= ? LIMIT 1", (cid, ts, config.SEGMENT_SECONDS, ts)))


def _ffmpeg_state() -> dict:
    import psutil

    out = {"installed": bool(config.FFMPEG), "processes": 0, "cpu": 0.0}
    try:
        procs = [p for p in psutil.Process().children(recursive=True) if "ffmpeg" in (p.name() or "").lower()]
        out["processes"] = len(procs)
        out["cpu"] = round(sum(p.cpu_percent(interval=None) for p in procs), 1)
    except Exception:  # noqa: BLE001
        pass
    return out


def _health(ctx, cams_online: int, cams_enabled: int) -> dict:
    """Estado do servidor. Operadores recebem só o veredito; quem tem servers.view recebe as medições."""
    from . import main as m

    s = _saude.last() or {}
    reasons, crit = [], False
    cpu, ram = s.get("cpu"), s.get("ram_percent")
    disk = (s.get("disk") or {}).get("percent")
    for label, v in (("CPU", cpu), ("Memória", ram), ("Disco de gravação", disk)):
        if v is not None and v >= 90:
            reasons.append(f"{label} em {v:.0f}%")
            crit = crit or v >= 95
    off = cams_enabled - cams_online
    if cams_enabled and off:
        reasons.append(f"{off} câmera(s) sem sinal")
        crit = crit or off == cams_enabled
    ai = {}
    try:
        ai = m.ai_status()
    except Exception:  # noqa: BLE001
        log.exception("estado da IA")
    if ai.get("behind"):
        reasons.append(f"IA atrasada em {ai['behind']} câmera(s)")
    out = {"status": "critico" if crit else "atencao" if reasons else "ok", "reasons": reasons,
           "version": config.VERSION, "uptime": s.get("uptime"), "sampled": s.get("ts")}
    if ctx.can("servers.view"):
        du = s.get("disk") or {}
        out.update({
            "cpu": cpu, "ram": ram, "ram_used": s.get("ram_used"), "ram_total": s.get("ram_total"), "disk": disk,
            "disk_free": du.get("free"), "disk_total": du.get("total"),
            "gpus": s.get("gpus") or [], "temp": s.get("temp"), "fps": s.get("fps"), "ai_queue": s.get("ai_queue"),
            "api_ms": (s.get("api") or {}).get("avg_ms"),
            "services": {"ffmpeg": _ffmpeg_state(),
                         "ia": {"cameras": ai.get("cameras"), "wanted_fps": ai.get("wanted_fps"),
                                "done_fps": ai.get("done_fps"), "behind": ai.get("behind"),
                                "accelerator": (ai.get("plan") or {}).get("accelerator")}},
        })
    return out


# ------------------------------------------------------------------ painel
@router.get("/api/painel")
def painel(days: int = 0, ctx=need("dashboard.view")):
    from . import main as m

    now = time.time()
    cfg = get_config()
    days = days if days in PERIODS else cfg["period"]
    d0 = _day_start(now)
    cs_, ca_ = ctx.camera_sql("id")
    cams = db.query("SELECT * FROM cameras WHERE 1=1" + cs_ + " ORDER BY name", tuple(ca_))
    cam_ids = [c["id"] for c in cams] if ctx.camera_ids() is not None else None
    status = {c["id"]: (m.manager.get(c["id"]).status() if m.manager.get(c["id"]) else {}) for c in cams}
    online_of = {cid: bool(st.get("online")) for cid, st in status.items()}
    enabled = [c for c in cams if c["enabled"]]
    online = sum(1 for c in enabled if online_of[c["id"]])
    recording = sum(1 for c in enabled if status[c["id"]].get("recording"))
    with_ai = sum(1 for c in enabled if json.loads(c["analytics"] or "{}").get("enabled"))

    es, ea = acesso.event_scope(ctx)
    alert_in = f"type IN ({','.join('?' * len(events.ALERT_TYPES))})"
    q1 = lambda sql, a=(): (db.one(sql, a) or {}).get("n") or 0  # noqa: E731
    ev_today = q1("SELECT COUNT(*) AS n FROM events WHERE ts >= ?" + es, (d0, *ea))
    ev_yday = q1("SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND ts < ?" + es, (d0 - 86400, now - 86400, *ea))
    al_total = q1(f"SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND {alert_in}" + es, (d0, *events.ALERT_TYPES, *ea))
    al_open = q1(f"SELECT COUNT(*) AS n FROM events WHERE acknowledged = 0 AND {alert_in}" + es,
                 (*events.ALERT_TYPES, *ea))
    al_yday = q1(f"SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND ts < ? AND {alert_in}" + es,
                 (d0 - 86400, now - 86400, *events.ALERT_TYPES, *ea))

    week = _series(ctx, cam_ids, 7, now)           # os cartões usam a semana no minigráfico
    chart = week if days == 7 else _series(ctx, cam_ids, days, now)
    mov_today = len(_motion_starts(cam_ids, d0, now + 1))
    mov_yday = len(_motion_starts(cam_ids, d0 - 86400, now - 86400 + 1))
    veh_today = week["veiculos"][-1]
    hour_now = datetime.fromtimestamp(now).hour
    yv = _vehicles_hourly(datetime.fromtimestamp(now - 86400).strftime("%Y-%m-%d"), cam_ids)
    tv = _vehicles_hourly(datetime.fromtimestamp(now).strftime("%Y-%m-%d"), cam_ids)

    kpis = {
        "cameras": {"value": online, "of": len(enabled), "foot": f"{recording} gravando · {with_ai} com IA",
                    "pct": 100 if not enabled else round(online / len(enabled) * 100)},
        "offline": {"value": len(enabled) - online, "of": len(enabled),
                    "names": [c["name"] for c in enabled if not online_of[c["id"]]][:5]},
        "eventos": {"value": ev_today, "spark": week["eventos"], "delta": _pct(ev_today, ev_yday)},
        "alarmes": {"value": al_open, "total_today": al_total, "spark": week["alarmes"], "delta": _pct(al_total, al_yday)},
        "movimentos": {"value": mov_today, "spark": week["movimento"], "delta": _pct(mov_today, mov_yday),
                       "ai_cameras": with_ai},
        "veiculos": {"value": veh_today, "spark": week["veiculos"],
                     "delta": _pct(sum(tv[: hour_now + 1]), sum(yv[: hour_now + 1]))},
    }

    # câmeras em destaque: as escolhidas pelo administrador (dentro do que o usuário pode ver) ou as primeiras online
    by_id = {c["id"]: c for c in enabled}
    chosen = [by_id[i] for i in cfg["featured"] if i in by_id]
    if not chosen:
        chosen = sorted(enabled, key=lambda c: (not online_of[c["id"]], c["name"]))[:5]
    featured = [{"id": c["id"], "name": c["name"], "online": online_of[c["id"]], "location": _location(c),
                 "group": c.get("group_name")} for c in chosen]

    latest = db.query("SELECT id, ts, camera_id, type, title, snapshot, acknowledged, priority, category, data "
                      "FROM events WHERE 1=1" + es + " ORDER BY ts DESC LIMIT 12", tuple(ea))
    names = {c["id"]: c["name"] for c in cams}
    for r in latest:
        r["camera"] = names.get(r["camera_id"]) or ("Sistema" if r["camera_id"] is None else "Câmera excluída")
        r["type_name"] = events.EVENT_TYPES.get(r["type"], r["type"])
        r["alert"] = r["type"] in events.ALERT_TYPES
        r["recorded"] = bool(r["camera_id"]) and _recorded(r["camera_id"], r["ts"])
        r["data"] = json.loads(r["data"] or "{}")

    return {
        "now": now, "days": days, "config": cfg, "kpis": kpis, "chart": chart,
        "distribution": _distribution(ctx, chart["start"], now + 1), "featured": featured, "latest": latest,
        "health": _health(ctx, online, len(enabled)),
        "cameras": [{"id": c["id"], "name": c["name"], "online": online_of[c["id"]], "enabled": bool(c["enabled"])}
                    for c in cams],
        "notes": {"movimento": "Movimentações e veículos vêm do registro de atividade da IA: só existem para câmeras "
                               "com análise ligada.", "ai_cameras": with_ai},
    }
