"""Rotas de operação: central de eventos, dispositivos, servidores, Vision LPR/Face/Flow/Heatmap, relatórios e backup."""
from __future__ import annotations

import json
import logging
import os
import time
import zipfile
from pathlib import Path
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import acesso, auditoria, auth, capturas, config, db, desempenho, empresas, events, hardware, relatorios, saude
from .acesso import need, need_any

router = APIRouter()


def _dt(ts) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S") if ts else ""


def _period(start: str | None, end: str | None, default_days: int = 7) -> tuple[float, float, str, str]:
    try:
        d2 = datetime.strptime(end, "%Y-%m-%d") if end else datetime.now()
        d1 = datetime.strptime(start, "%Y-%m-%d") if start else d2 - timedelta(days=default_days - 1)
    except ValueError:
        raise HTTPException(400, "Datas inválidas (use AAAA-MM-DD)")
    if d2 < d1:
        d1, d2 = d2, d1
    if (d2 - d1).days > 366:
        raise HTTPException(400, "Período máximo: 1 ano")
    d1 = d1.replace(hour=0, minute=0, second=0, microsecond=0)
    d2 = d2.replace(hour=0, minute=0, second=0, microsecond=0)
    return d1.timestamp(), (d2 + timedelta(days=1)).timestamp(), d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")


def _camera_names() -> dict[int, str]:
    return {c["id"]: c["name"] for c in db.query("SELECT id, name FROM cameras")}


# ====================================================================== central de eventos
@router.get("/api/event-meta")
def event_meta(_=need("events.view")):
    return {"types": events.EVENT_TYPES, "categories": events.CATEGORIES, "priorities": events.PRIORITIES,
            "statuses": events.STATUSES, "closed": list(events.CLOSED), "severity": events.SEVERITY}


def _event(ctx, eid: int) -> dict:
    s_, a_ = acesso.event_scope(ctx)
    e = db.one("SELECT * FROM events WHERE id = ?" + s_, (eid, *a_))
    if not e:
        raise HTTPException(404, "Evento não encontrado")
    e["data"] = json.loads(e["data"] or "{}")
    return e


@router.get("/api/events/{eid}")
def event_detail(eid: int, ctx=need("events.view")):
    e = _event(ctx, eid)
    e["notes"] = db.query("SELECT ts, username, action, text FROM event_notes WHERE event_id = ? ORDER BY ts", (eid,))
    e["camera_name"] = _camera_names().get(e["camera_id"])
    if e["type"].startswith("rosto"):
        auditoria.log_action(ctx, "face_consulta", f"evento {eid}")
    return e


class EventAction(BaseModel):
    action: str                       # status / assign / comment / forward / validate / priority
    status: str | None = None
    username: str | None = None
    text: str = ""
    result: str | None = None         # validação: confirmado / falso_positivo
    priority: str | None = None


def _note(eid: int, user: str, action: str, text: str):
    db.execute("INSERT INTO event_notes (event_id, ts, username, action, text) VALUES (?,?,?,?,?)",
               (eid, time.time(), user, action, text[:2000]))


def _same_company_user(ctx, username: str) -> dict:
    u = db.one("SELECT id, username, company_id, role, active FROM users WHERE username = ?", (username,))
    if not u or not u["active"]:
        raise HTTPException(400, "Usuário não encontrado")
    if ctx.company_id is not None and u["role"] != "superadmin" and u["company_id"] != ctx.company_id:
        raise HTTPException(400, "Usuário de outra empresa")
    return u


@router.post("/api/events/{eid}/action")
def event_action(eid: int, body: EventAction, ctx=need("events.handle")):
    e = _event(ctx, eid)
    now = time.time()
    a = body.action
    if a == "status":
        if body.status not in events.STATUSES:
            raise HTTPException(400, "Status inválido")
        closed = body.status in events.CLOSED
        db.execute("UPDATE events SET status = ?, acknowledged = 1, ack_ts = COALESCE(ack_ts, ?), "
                   "ack_by = COALESCE(ack_by, ?), assigned_to = COALESCE(assigned_to, ?), closed_ts = ?, closed_by = ? "
                   "WHERE id = ?", (body.status, now, ctx.username, ctx.username, now if closed else None,
                                    ctx.username if closed else None, eid))
        _note(eid, ctx.username, "status", f"{events.STATUSES[body.status]}" + (f": {body.text}" if body.text else ""))
        auditoria.log_action(ctx, "evento_status", str(eid), {"status": body.status})
    elif a == "priority":
        if body.priority not in events.PRIORITIES:
            raise HTTPException(400, "Prioridade inválida")
        db.execute("UPDATE events SET priority = ? WHERE id = ?", (body.priority, eid))
        _note(eid, ctx.username, "prioridade", events.PRIORITIES[body.priority])
    elif a == "comment":
        if not body.text.strip():
            raise HTTPException(400, "Escreva o comentário")
        _note(eid, ctx.username, "comentario", body.text.strip())
    elif a in ("assign", "forward"):
        ctx.require("events.assign")
        u = _same_company_user(ctx, body.username or "")
        db.execute("UPDATE events SET assigned_to = ?, status = ? WHERE id = ?",
                   (u["username"], "encaminhado" if a == "forward" else
                    ("em_atendimento" if e["status"] == "novo" else e["status"]), eid))
        _note(eid, ctx.username, "encaminhado" if a == "forward" else "responsavel",
              f"Para {u['username']}" + (f": {body.text}" if body.text else ""))
        events.bus.publish({"kind": "notify", "user": u["username"],
                            "title": f"Evento encaminhado por {ctx.username}", "text": e["title"], "event_id": eid})
        auditoria.log_action(ctx, "evento_encaminhado", str(eid), {"para": u["username"]})
    elif a == "validate":
        if body.result not in ("confirmado", "falso_positivo"):
            raise HTTPException(400, "Resultado inválido")
        if e["type"].startswith("rosto"):
            ctx.require("face.validate")
            auditoria.log_action(ctx, "face_validacao", str(eid), {"resultado": body.result,
                                                                    "pessoa": e["data"].get("name")})
            from .face.eventos import sync_from_event

            sync_from_event(eid, body.result, ctx.username)
        elif e["type"].startswith("placa"):
            ctx.require("lpr.review")
        data = {**e["data"], "validation": body.result, "validated_by": ctx.username, "validated_ts": now}
        status = "falso_positivo" if body.result == "falso_positivo" else e["status"]
        db.execute("UPDATE events SET validation = ?, data = ?, status = ? WHERE id = ?",
                   (body.result, json.dumps(data, ensure_ascii=False), status, eid))
        _note(eid, ctx.username, "validacao", ("Confirmado por operador" if body.result == "confirmado"
                                               else "Marcado como falso positivo") + (f": {body.text}" if body.text else ""))
    else:
        raise HTTPException(400, "Ação inválida")
    return event_detail(eid, ctx)


QUEUE_DAYS = 30


class CloseAll(BaseModel):
    until: float                 # só o que já estava na tela: alerta que chegou depois continua aberto
    type: str | None = None


@router.post("/api/events/close-all")
def close_all(body: CloseAll, ctx=need("events.handle")):
    """Encerra de uma vez os alertas abertos que este usuário vê (continuam no histórico)."""
    if body.type is not None and body.type not in events.EVENT_TYPES:
        raise HTTPException(400, "Tipo de evento inválido")
    s_, a_ = acesso.event_scope(ctx)
    now = time.time()
    where = (f"status NOT IN ({','.join('?' * len(events.CLOSED))}) AND ts > ? AND ts <= ?"
             + (" AND type = ?" if body.type else "") + s_)
    args = (*events.CLOSED, now - QUEUE_DAYS * 86400, body.until, *((body.type,) if body.type else ()), *a_)
    with db.transaction() as c:
        c.execute("INSERT INTO event_notes (event_id, ts, username, action, text) "
                  "SELECT id, ?, ?, 'status', 'Encerrado (todos de uma vez)' FROM events WHERE " + where,
                  (now, ctx.username, *args))
        n = c.execute("UPDATE events SET status = 'encerrado', acknowledged = 1, ack_ts = COALESCE(ack_ts, ?), "
                      "ack_by = COALESCE(ack_by, ?), closed_ts = ?, closed_by = ? WHERE " + where,
                      (now, ctx.username, now, ctx.username, *args)).rowcount
    auditoria.log_action(ctx, "eventos_encerrados", "todos", {"quantidade": n, "tipo": body.type})
    return {"closed": n}


@router.get("/api/events-queue")
def events_queue(ctx=need("events.view")):
    """Fila de atendimento: eventos abertos por prioridade e meus eventos."""
    s_, a_ = acesso.event_scope(ctx)
    closed = ",".join("?" * len(events.CLOSED))
    rows = db.query(f"SELECT id, ts, camera_id, type, title, snapshot, priority, status, assigned_to, category "
                    f"FROM events WHERE status NOT IN ({closed}) AND ts > ?" + s_ +
                    " ORDER BY CASE priority WHEN 'critica' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END, "
                    "ts DESC LIMIT 300", (*events.CLOSED, time.time() - QUEUE_DAYS * 86400, *a_))
    # contagens da fila inteira (a lista vai até 300)
    by, total, offline = {}, 0, 0
    for r in db.query(f"SELECT COALESCE(priority, 'baixa') AS p, type = 'camera_offline' AS off, COUNT(*) AS n "
                      f"FROM events WHERE status NOT IN ({closed}) AND ts > ?" + s_ + " GROUP BY 1, 2",
                      (*events.CLOSED, time.time() - QUEUE_DAYS * 86400, *a_)):
        by[r["p"]] = by.get(r["p"], 0) + r["n"]
        total += r["n"]
        offline += r["n"] if r["off"] else 0
    return {"open": rows, "counts": by, "total": total, "offline": offline, "now": time.time(), "mine": [r for r in rows if r["assigned_to"] == ctx.username]}


# ====================================================================== dispositivos e saúde
@router.get("/api/devices")
def devices(ctx=need("cameras.view")):
    s_, a_ = ctx.camera_sql("c.id")
    states = (saude.last().get("camera_states") or {})
    units = {u["id"]: u["name"] for u in db.query("SELECT id, name FROM units")}
    since = time.time() - 86400
    from .camera import manager as camera_manager

    cams = []
    for c in db.query("SELECT c.id, c.name, c.enabled, c.record, c.group_name, c.recorder_id, c.company_id, "
                      "c.unit_id, c.building, c.floor, c.sector, c.area, c.purpose, c.location FROM cameras c "
                      "WHERE 1=1" + s_ + " ORDER BY c.name", tuple(a_)):
        av = saude.availability(c["id"], since)
        c.update({"online": states.get(c["id"]), "unit_name": units.get(c["unit_id"]),
                  "availability_24h": av["availability"], "drops_24h": av["drops"],
                  "latency_ms": av["latency_now"], "latency_avg_ms": av["latency_avg_ms"],
                  "latency_error": av["latency_error"]})
        w = camera_manager.get(c["id"])
        st = w.status() if w else {}
        c.update({k: st.get(k) for k in ("drops_1h", "drop_reason", "live_note", "audio_off")})
        cams.append(c)
    rs, ra = ctx.company_sql("company_id")
    recs = db.query("SELECT id, name, brand, host, model FROM recorders WHERE 1=1" + rs, tuple(ra))
    return {"cameras": cams, "recorders": recs,
            "summary": {"total": len(cams), "online": sum(1 for c in cams if c["online"]),
                        "offline": sum(1 for c in cams if c["enabled"] and c["online"] is False),
                        "disabled": sum(1 for c in cams if not c["enabled"])}}


@router.get("/api/cameras/{cid}/health")
def camera_health(cid: int, days: int = 7, ctx=need("cameras.view")):
    ctx.check_camera(cid)
    days = max(1, min(days, 90))
    since = time.time() - days * 86400
    av = saude.availability(cid, since)
    daily = []
    for i in range(min(days, 31)):
        d0 = (datetime.now() - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        x = saude.availability(cid, d0, min(time.time(), d0 + 86400))
        daily.append({"day": datetime.fromtimestamp(d0).strftime("%Y-%m-%d"), "availability": x["availability"],
                      "drops": x["drops"], "latency_avg_ms": x["latency_avg_ms"]})
    lat = db.query("SELECT ts, latency_ms FROM camera_health WHERE camera_id = ? AND ts > ? AND latency_ms IS NOT NULL "
                   "ORDER BY ts", (cid, time.time() - 86400))
    return {**av, "days": days, "daily": daily[::-1], "latency_24h": lat}


# ====================================================================== servidores e métricas
@router.get("/api/servers")
def servers(hours: float = 24, ctx=need("servers.view")):
    from . import licenca, server

    s = saude.last() or saude.sample()
    info = server.identity()
    return {
        "servers": [{"id": info.get("id"), "name": info.get("name"), "version": config.VERSION,
                     "role": "principal", "online": True, "sample": {k: v for k, v in s.items()
                                                                      if k != "camera_states"}}],
        "history": saude.history(min(hours, 24 * 30)),
        "api": saude.api_summary(),
        "license": {k: licenca.state().get(k) for k in ("status", "mensagem", "vencimento")},
        "note": "Instalação com um servidor. Servidores de processamento adicionais aparecem aqui quando conectados.",
    }


# ====================================================================== hardware e capturas (Server Core 2.0)
@router.get("/api/hardware")
def hardware_info(ctx=need("servers.view")):
    """Inventário do servidor + resultado do último teste de aceleração (não roda testes)."""
    hw = hardware.detect()
    last = hardware.last_result()
    return {**hw, "teste": {k: v for k, v in (last or {}).items() if k != "hardware"} or None,
            "testando": hardware.testing(), "hwaccel_em_uso": hardware.hwaccel(),
            "configurado": config.HWACCEL, "decode_threads": config.DECODE_THREADS}


@router.post("/api/hardware/test")
def hardware_test(ctx=need("settings.manage")):
    """Testa de verdade (decodifica/gera um vídeo de amostra) cada aceleração disponível. Leva alguns segundos."""
    if hardware.testing():
        raise HTTPException(409, "Já existe um teste em andamento")
    r = hardware.run_tests()
    auditoria.log_action(ctx, "configuracao", "teste de hardware", {"recomendado": r.get("recomendado")})
    return {k: v for k, v in r.items() if k != "hardware"}


@router.post("/api/hardware/disk-test")
def hardware_disk_test(ctx=need("settings.manage")):
    r = hardware.disk_speed()
    auditoria.log_action(ctx, "configuracao", "teste de velocidade do disco", {"ok": r.get("ok")})
    return r


@router.get("/api/captures/stats")
def captures_stats(hours: int = 24, ctx=need("servers.view")):
    return capturas.stats(max(1, min(hours, 24 * 30)))


class CapturePolicyIn(BaseModel):
    capture_per_min: int


@router.put("/api/captures/policy")
def captures_policy(body: CapturePolicyIn, ctx=need("settings.manage")):
    if not 0 <= body.capture_per_min <= 600:
        raise HTTPException(400, "Use de 0 (sem limite) a 600 fotos por minuto")
    before = desempenho.get()["capture_per_min"]
    desempenho.update(capture_per_min=body.capture_per_min)
    auditoria.log_action(ctx, "configuracao", "política de capturas",
                         {"de": before, "para": body.capture_per_min})
    return capturas.policy()


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    """Formato Prometheus. Use o token de VISIONIA_METRICS_TOKEN (Authorization: Bearer) ou uma sessão com acesso."""
    token = os.environ.get("VISIONIA_METRICS_TOKEN", "")
    got = request.headers.get("authorization", "")
    if not (token and got == f"Bearer {token}"):
        ctx = acesso.ctx_from_request(request)
        ctx.require("servers.view")
    return Response(saude.prometheus(), media_type="text/plain; version=0.0.4")


# ====================================================================== Vision LPR
class RuleIn(BaseModel):
    name: str
    lists: list[str] = ["bloqueada"]
    cameras: list[int] | None = None
    sector: str = ""
    direction: str = "ambos"
    priority: str = "alta"
    active: bool = True


RULE_LISTS = {"bloqueada", "monitorada", "permitida", "visitante", "nao_cadastrada", "vencida"}


def _rule_check(ctx, body: RuleIn):
    if not body.name.strip():
        raise HTTPException(400, "Dê um nome à regra")
    if not set(body.lists) <= RULE_LISTS or not body.lists:
        raise HTTPException(400, "Listas inválidas")
    if body.direction not in ("entrada", "saida", "ambos"):
        raise HTTPException(400, "Sentido inválido")
    if body.priority not in events.PRIORITIES:
        raise HTTPException(400, "Prioridade inválida")
    for cid in body.cameras or []:
        ctx.check_camera(cid)


@router.get("/api/lpr/rules")
def lpr_rules(ctx=need("lpr.view")):
    s_, a_ = ctx.company_sql()
    rows = db.query("SELECT * FROM lpr_rules WHERE 1=1" + s_ + " ORDER BY name", tuple(a_))
    for r in rows:
        r["lists"] = json.loads(r["lists"] or "[]")
        r["cameras"] = json.loads(r["cameras"]) if r["cameras"] else None
    return rows


@router.post("/api/lpr/rules")
def lpr_rule_create(body: RuleIn, ctx=need("lpr.manage")):
    from . import lpr_regras

    _rule_check(ctx, body)
    rid = db.execute("INSERT INTO lpr_rules (company_id, name, lists, cameras, sector, direction, priority, active, "
                     "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (ctx.new_company_id(), body.name.strip(), json.dumps(body.lists),
                      json.dumps(body.cameras) if body.cameras else None, body.sector.strip() or None, body.direction,
                      body.priority, int(body.active), time.time()))
    lpr_regras.invalidate()
    auditoria.log_action(ctx, "regra_lpr", body.name, {"id": rid, "acao": "criada", **body.model_dump()})
    return {"id": rid}


def _rule_own(ctx, rid: int) -> dict:
    r = db.one("SELECT * FROM lpr_rules WHERE id = ?", (rid,))
    if not r:
        raise HTTPException(404)
    ctx.own_company(r["company_id"])
    return r


@router.put("/api/lpr/rules/{rid}")
def lpr_rule_update(rid: int, body: RuleIn, ctx=need("lpr.manage")):
    from . import lpr_regras

    _rule_own(ctx, rid)
    _rule_check(ctx, body)
    db.execute("UPDATE lpr_rules SET name=?, lists=?, cameras=?, sector=?, direction=?, priority=?, active=? WHERE id=?",
               (body.name.strip(), json.dumps(body.lists), json.dumps(body.cameras) if body.cameras else None,
                body.sector.strip() or None, body.direction, body.priority, int(body.active), rid))
    lpr_regras.invalidate()
    auditoria.log_action(ctx, "regra_lpr", body.name, {"id": rid, "acao": "alterada", **body.model_dump()})
    return {"ok": True}


@router.delete("/api/lpr/rules/{rid}")
def lpr_rule_delete(rid: int, ctx=need("lpr.manage")):
    from . import lpr_regras

    r = _rule_own(ctx, rid)
    db.execute("DELETE FROM lpr_rules WHERE id = ?", (rid,))
    lpr_regras.invalidate()
    auditoria.log_action(ctx, "regra_lpr", r["name"], {"id": rid, "acao": "excluida"})
    return {"ok": True}


def _passages(ctx, start, end, plate="", direction="", camera_id=None, limit=2000) -> list[dict]:
    t1, t2, _, _ = _period(start, end, 1)
    sql, args = "SELECT * FROM plate_passages WHERE ts >= ? AND ts < ?", [t1, t2]
    s_, a_ = ctx.camera_sql("camera_id")
    sql += s_
    args += a_
    if plate:
        sql += " AND plate LIKE ?"
        args.append(f"%{plate.upper().replace('-', '')}%")
    if direction:
        sql += " AND direction = ?"
        args.append(direction)
    if camera_id:
        ctx.check_camera(camera_id)
        sql += " AND camera_id = ?"
        args.append(camera_id)
    rows = db.query(sql + " ORDER BY ts DESC LIMIT ?", (*args, min(limit, 20000)))
    names = _camera_names()
    for r in rows:
        r["camera"] = names.get(r["camera_id"], "")
        r["hora"] = _dt(r["ts"])
        r["entrada"] = _dt(r["entry_ts"])
        r["permanencia"] = _dur(r["stay_s"])
    return rows


def _dur(s) -> str:
    if not s:
        return ""
    s = int(s)
    return f"{s // 3600}h{(s % 3600) // 60:02d}min" if s >= 3600 else f"{s // 60}min{s % 60:02d}s"


@router.get("/api/lpr/passages")
def lpr_passages(start: str | None = None, end: str | None = None, plate: str = "", direction: str = "",
                 camera_id: int | None = None, ctx=need("lpr.view")):
    return _passages(ctx, start, end, plate, direction, camera_id, 1000)


@router.get("/api/lpr/inside")
def lpr_inside(ctx=need("lpr.view")):
    from . import lpr_regras

    ids = ctx.camera_ids()
    names = _camera_names()
    rows = [r for r in lpr_regras.inside(ctx.company_id) if ids is None or r["camera_id"] in ids]
    for r in rows:
        r["camera"] = names.get(r["camera_id"], "")
        r["tempo"] = _dur(time.time() - r["ts"])
    return rows


@router.get("/api/lpr/review")
def lpr_review(days: int = 7, max_conf: float = 0.85, ctx=need("lpr.review")):
    """Leituras para conferência humana: baixa confiança ou alertas ainda não validados."""
    s_, a_ = acesso.event_scope(ctx)
    rows = db.query("SELECT id, ts, camera_id, type, title, snapshot, data, validation, status FROM events "
                    "WHERE type LIKE 'placa%' AND ts > ? AND validation IS NULL" + s_ + " ORDER BY ts DESC LIMIT 500",
                    (time.time() - max(1, min(days, 90)) * 86400, *a_))
    out = []
    names = _camera_names()
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
        if r["type"] != "placa" or (r["data"].get("confidence") or 1) < max_conf:
            r["camera"] = names.get(r["camera_id"], "")
            out.append(r)
    return out[:200]


class CorrectionIn(BaseModel):
    event_id: int
    plate: str


@router.post("/api/lpr/corrections")
def lpr_correct(body: CorrectionIn, ctx=need("lpr.review")):
    import re

    from . import lpr_regras

    e = _event(ctx, body.event_id)
    if not e["type"].startswith("placa"):
        raise HTTPException(400, "O evento não é de placa")
    new = "".join(ch for ch in body.plate.upper() if ch.isalnum())
    if not re.fullmatch(r"[A-Z0-9]{5,8}", new):
        raise HTTPException(400, "Placa inválida")
    old = e["data"].get("plate") or ""
    data = lpr_regras.correct(body.event_id, old, new, ctx.username)
    auditoria.log_action(ctx, "placa_corrigida", new, {"evento": body.event_id, "original": old})
    return {"ok": True, "data": data}


@router.get("/api/lpr/corrections")
def lpr_corrections(ctx=need("lpr.view")):
    s_, a_ = ctx.camera_sql("camera_id")
    return db.query("SELECT * FROM plate_corrections WHERE 1=1" + s_ + " ORDER BY ts DESC LIMIT 500", tuple(a_))


# ====================================================================== Vision Face (LGPD)
class FacePolicy(BaseModel):
    finalidade: str = ""
    base_legal: str = ""
    responsavel: str = ""
    contato_titular: str = ""
    retencao_eventos_dias: int = 30
    retencao_cadastro_dias: int = 0
    similaridade_minima: float = 0.45
    exige_validacao: bool = True
    aviso_no_local: bool = False
    observacoes: str = ""


LEGAL_BASES = ["Consentimento do titular (art. 11, I)", "Cumprimento de obrigação legal (art. 11, II, a)",
               "Exercício regular de direitos (art. 11, II, d)", "Prevenção à fraude e segurança do titular (art. 11, II, g)",
               "Proteção da vida ou incolumidade física (art. 11, II, e)", "Outra (descrever nas observações)"]


@router.get("/api/face/policy")
def face_policy_get(ctx=need("face.view")):
    comp = ctx.company_id or empresas.default_company_id()
    return {"company_id": comp, "policy": {**FacePolicy().model_dump(), **empresas.face_policy(comp)},
            "legal_bases": LEGAL_BASES, "ready": bool(empresas.face_policy(comp).get("finalidade")
                                                      and empresas.face_policy(comp).get("base_legal"))}


@router.put("/api/face/policy")
def face_policy_put(body: FacePolicy, ctx=need("face.config")):
    if not body.finalidade.strip() or not body.base_legal.strip():
        raise HTTPException(400, "Finalidade e base legal são obrigatórias")
    if not 0.3 <= body.similaridade_minima <= 0.95:
        raise HTTPException(400, "Similaridade mínima entre 0,30 e 0,95")
    comp = ctx.company_id or empresas.default_company_id()
    data = body.model_dump()
    data.update({"atualizado_por": ctx.username, "atualizado_em": time.time()})
    db.execute("UPDATE companies SET face_policy = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), comp))
    auditoria.log_action(ctx, "face_politica", str(comp), data, company_id=comp)
    return {"ok": True}


# ====================================================================== Vision Flow
GROUPS = {"hour": "%Y-%m-%d %H:00", "day": "%Y-%m-%d", "week": "%Y semana %W", "month": "%Y-%m"}


def _flow_rows(ctx, start, end, group="day", camera_id=None) -> list[dict]:
    if group not in GROUPS:
        raise HTTPException(400, "Agrupamento inválido")
    t1, t2, _, _ = _period(start, end)
    sql, args = "SELECT camera_id, bucket, direction, label, SUM(value) AS n FROM counts WHERE bucket >= ? AND bucket < ?", [t1, t2]
    s_, a_ = ctx.camera_sql("camera_id")
    sql += s_
    args += a_
    if camera_id:
        ctx.check_camera(camera_id)
        sql += " AND camera_id = ?"
        args.append(camera_id)
    sql += " GROUP BY camera_id, bucket, direction, label"
    names = _camera_names()
    agg: dict[tuple, dict] = {}
    for r in db.query(sql, tuple(args)):
        key = (datetime.fromtimestamp(r["bucket"]).strftime(GROUPS[group]), r["camera_id"])
        a = agg.setdefault(key, {"periodo": key[0], "camera_id": r["camera_id"], "camera": names.get(r["camera_id"], ""),
                                 "entradas": 0, "saidas": 0, "pessoas": 0, "veiculos": 0})
        if r["direction"] == "entrada":
            a["entradas"] += r["n"]
        else:
            a["saidas"] += r["n"]
        if r["label"] == "pessoa":
            a["pessoas"] += r["n"]
        else:
            a["veiculos"] += r["n"]
    rows = sorted(agg.values(), key=lambda x: (x["periodo"], x["camera"]))
    for r in rows:
        r["total"] = r["entradas"] + r["saidas"]
        r["saldo"] = r["entradas"] - r["saidas"]
    return rows


@router.get("/api/flow/report")
def flow_report(start: str | None = None, end: str | None = None, group: str = "day", camera_id: int | None = None,
                ctx=need("flow.view")):
    rows = _flow_rows(ctx, start, end, group, camera_id)
    totals: dict[str, dict] = {}
    for r in rows:
        t = totals.setdefault(r["periodo"], {"periodo": r["periodo"], "entradas": 0, "saidas": 0, "total": 0})
        for k in ("entradas", "saidas", "total"):
            t[k] += r[k]
    series = list(totals.values())
    peak = max(series, key=lambda x: x["total"]) if series else None
    return {"rows": rows, "series": series, "peak": peak,
            "total_in": sum(r["entradas"] for r in rows), "total_out": sum(r["saidas"] for r in rows)}


# ====================================================================== Vision Heatmap
@router.get("/api/heatmap/{cid}/stats")
def heatmap_stats(cid: int, start: str | None = None, end: str | None = None, compare_start: str | None = None,
                  compare_end: str | None = None, ctx=need("heatmap.view")):
    from . import stats

    ctx.check_camera(cid)

    def summary(s1, s2):
        _, _, a, b = _period(s1, s2)
        d1 = datetime.strptime(a, "%Y-%m-%d")
        days = [(d1 + timedelta(days=i)).strftime("%Y-%m-%d")
                for i in range((datetime.strptime(b, "%Y-%m-%d") - d1).days + 1)]
        passing = stats.heat_grid(cid, days)
        dwell = stats.heat_grid(cid, days, "permanencia")
        people = sum(v.get("pessoa", 0) for v in stats.activity_totals(a, b, cid).values())
        hot = []
        if dwell.any():
            gh, gw = dwell.shape
            flat = dwell.flatten()
            for i in flat.argsort()[::-1][:5]:
                if flat[i] > 0:
                    hot.append({"x": round((i % gw + 0.5) / gw, 3), "y": round((i // gw + 0.5) / gh, 3),
                                "seconds": round(float(flat[i]))})
        total_dwell = float(dwell.sum())
        return {"start": a, "end": b, "passages": int(passing.sum()), "people": people,
                "dwell_seconds": round(total_dwell), "avg_dwell_seconds": round(total_dwell / people, 1) if people else None,
                "hot_spots": hot}

    out = {"period": summary(start, end)}
    if compare_start and compare_end:
        out["compare"] = summary(compare_start, compare_end)
        a, b = out["period"], out["compare"]
        out["change"] = {k: (round((a[k] - b[k]) / b[k] * 100, 1) if b[k] else None)
                         for k in ("passages", "people", "dwell_seconds")}
    return out


# ====================================================================== relatórios exportáveis
REPORTS = {
    "eventos": ("Eventos", "events.view"),
    "placas": ("Passagens de veículos (LPR)", "lpr.view"),
    "leituras": ("Leituras de placas por dia", "lpr.view"),
    "fluxo": ("Fluxo de pessoas e veículos", "flow.view"),
    "disponibilidade": ("Disponibilidade das câmeras", "cameras.view"),
    "resumo": ("Resumo diário", "reports.view"),
    "auditoria": ("Auditoria", "audit.view"),
    "correcoes": ("Correções de placas", "lpr.view"),
}


@router.get("/api/reports/kinds")
def report_kinds(ctx=need("reports.view")):
    return [{"kind": k, "title": t} for k, (t, p) in REPORTS.items() if ctx.can(p)]


def build_report(ctx, kind: str, start: str | None, end: str | None, group: str = "day"):
    if kind not in REPORTS:
        raise HTTPException(400, "Relatório desconhecido")
    title, perm = REPORTS[kind]
    ctx.require(perm)
    t1, t2, a, b = _period(start, end)
    names = _camera_names()
    if kind == "eventos":
        s_, a_ = acesso.event_scope(ctx)
        rows = db.query("SELECT * FROM events WHERE ts >= ? AND ts < ?" + s_ + " ORDER BY ts DESC LIMIT 20000",
                        (t1, t2, *a_))
        for r in rows:
            r.update({"hora": _dt(r["ts"]), "camera": names.get(r["camera_id"], ""),
                      "tipo": events.EVENT_TYPES.get(r["type"], r["type"]),
                      "categoria": events.CATEGORIES.get(r["category"] or "", r["category"]),
                      "prioridade": events.PRIORITIES.get(r["priority"] or "", r["priority"]),
                      "situacao": events.STATUSES.get(r["status"] or "", r["status"]),
                      "encerrado": _dt(r["closed_ts"])})
        cols = [("hora", "Data/hora"), ("camera", "Câmera"), ("tipo", "Tipo"), ("title", "Descrição"),
                ("categoria", "Categoria"), ("prioridade", "Prioridade"), ("situacao", "Situação"),
                ("assigned_to", "Responsável"), ("validation", "Validação"), ("encerrado", "Encerrado em")]
    elif kind == "placas":
        rows = _passages(ctx, a, b, limit=20000)
        cols = [("hora", "Data/hora"), ("plate", "Placa"), ("direction", "Sentido"), ("camera", "Câmera"),
                ("list", "Lista"), ("owner", "Responsável"), ("entrada", "Entrada"), ("permanencia", "Permanência")]
    elif kind == "leituras":
        from . import plates_log

        ids = ctx.camera_ids()
        rows = [r for r in plates_log.search("", a, b, None, 20000) if ids is None or set(r["cameras"]) & ids]
        for r in rows:
            r["primeira"], r["ultima"] = _dt(r["first_ts"]), _dt(r["last_ts"])
            r["cameras_nomes"] = ", ".join(names.get(c, str(c)) for c in r["cameras"])
        cols = [("day", "Dia"), ("plate", "Placa"), ("count", "Leituras"), ("primeira", "Primeira"),
                ("ultima", "Última"), ("cameras_nomes", "Câmeras"), ("best_conf", "Confiança")]
    elif kind == "fluxo":
        rows = _flow_rows(ctx, a, b, group)
        cols = [("periodo", "Período"), ("camera", "Câmera"), ("entradas", "Entradas"), ("saidas", "Saídas"),
                ("total", "Total"), ("saldo", "Saldo"), ("pessoas", "Pessoas"), ("veiculos", "Veículos")]
    elif kind == "disponibilidade":
        s_, a_ = ctx.camera_sql("id")
        rows = []
        for c in db.query("SELECT id, name, sector, location FROM cameras WHERE 1=1" + s_ + " ORDER BY name", tuple(a_)):
            av = saude.availability(c["id"], t1, min(t2, time.time()))
            rows.append({"camera": c["name"], "setor": c["sector"], "local": c["location"],
                         "disponibilidade": av["availability"], "quedas": av["drops"],
                         "offline": _dur(av["offline_seconds"]), "latencia": av["latency_avg_ms"],
                         "latencia_max": av["latency_max_ms"]})
        cols = [("camera", "Câmera"), ("setor", "Setor"), ("local", "Local"), ("disponibilidade", "Disponibilidade (%)"),
                ("quedas", "Quedas"), ("offline", "Tempo sem sinal"), ("latencia", "Latência média (ms)"),
                ("latencia_max", "Latência máx. (ms)")]
    elif kind == "resumo":
        from .main import _report_rows

        rows = _report_rows(a, b, ctx)
        cols = [(k, k.replace("_", " ").capitalize()) for k in (rows[0].keys() if rows else ["dia"])]
    elif kind == "auditoria":
        rows = auditoria.search(ctx.company_id, t1, t2, limit=20000)
        for r in rows:
            r["hora"] = _dt(r["ts"])
            r["acao"] = auditoria.ACTIONS.get(r["action"], r["action"])
            r["resultado"] = "ok" if r["ok"] else "falha"
        cols = [("hora", "Data/hora"), ("username", "Usuário"), ("ip", "IP"), ("acao", "Ação"), ("target", "Alvo"),
                ("resultado", "Resultado"), ("details", "Detalhes")]
    else:  # correções
        s_, a_ = ctx.camera_sql("camera_id")
        rows = db.query("SELECT * FROM plate_corrections WHERE ts >= ? AND ts < ?" + s_ + " ORDER BY ts DESC",
                        (t1, t2, *a_))
        for r in rows:
            r["hora"], r["camera"] = _dt(r["ts"]), names.get(r["camera_id"], "")
        cols = [("hora", "Data/hora"), ("camera", "Câmera"), ("original", "Lida"), ("corrected", "Corrigida"),
                ("username", "Usuário"), ("event_id", "Evento")]
    subtitle = f"Período: {datetime.strptime(a, '%Y-%m-%d'):%d/%m/%Y} a {datetime.strptime(b, '%Y-%m-%d'):%d/%m/%Y}"
    if ctx.company_id:
        comp = empresas.get(ctx.company_id) or {}
        subtitle += f" · {comp.get('name', '')}"
    return title, cols, rows, subtitle


@router.get("/api/reports/data")
def report_data(kind: str, start: str | None = None, end: str | None = None, group: str = "day",
                ctx=need("reports.view")):
    title, cols, rows, subtitle = build_report(ctx, kind, start, end, group)
    return {"title": title, "subtitle": subtitle, "columns": [{"key": k, "label": lb} for k, lb in cols],
            "rows": [{k: r.get(k) for k, _ in cols} for r in rows[:2000]], "total": len(rows)}


@router.get("/api/reports/export")
def report_export(kind: str, start: str | None = None, end: str | None = None, fmt: str = "csv", group: str = "day",
                  ctx=need("reports.export")):
    if fmt not in ("csv", "xlsx", "pdf"):
        raise HTTPException(400, "Formato inválido (csv, xlsx ou pdf)")
    title, cols, rows, subtitle = build_report(ctx, kind, start, end, group)
    data, mime, ext = relatorios.render(fmt, title, cols, rows, subtitle)
    auditoria.log_action(ctx, "relatorio_exportado", title, {"tipo": kind, "formato": fmt, "inicio": start,
                                                             "fim": end, "linhas": len(rows)})
    name = f"vision-ia_{kind}_{datetime.now():%Y%m%d_%H%M}.{ext}"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ====================================================================== backup
BACKUP_DIR = config.DATA_DIR / "backups"


KEY_ENC_MAGIC = b"VBK1"
EXTRAS = ("licenca.vlic", "server.json", "desempenho.json", "face_keys.json")


TLS_MAGIC = b"VTLS1"


def seal_tls_key(master: bytes, data: bytes) -> bytes:
    """Chave privada do certificado HTTPS no backup: cifrada pela chave mestra (que a senha do backup protege)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from . import seguranca

    nonce = os.urandom(12)
    return TLS_MAGIC + nonce + AESGCM(seguranca._derive(b"backup-tls", master)).encrypt(nonce, data, TLS_MAGIC)


def open_tls_key(master: bytes, blob: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from . import seguranca

    if blob[:5] != TLS_MAGIC:
        raise ValueError("chave do certificado em formato desconhecido")
    return AESGCM(seguranca._derive(b"backup-tls", master)).decrypt(blob[5:17], blob[17:], TLS_MAGIC)


def wrap_key(data: bytes, passphrase: str) -> bytes:
    """Cifra a chave mestra com a senha do backup (scrypt + AES-256-GCM)."""
    import hashlib

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    k = hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return KEY_ENC_MAGIC + salt + nonce + AESGCM(k).encrypt(nonce, data, KEY_ENC_MAGIC)


def unwrap_key(blob: bytes, passphrase: str) -> bytes:
    import hashlib

    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if blob[:4] != KEY_ENC_MAGIC:
        raise ValueError("arquivo de chave desconhecido")
    salt, nonce, ct = blob[4:20], blob[20:32], blob[32:]
    k = hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    try:
        return AESGCM(k).decrypt(nonce, ct, KEY_ENC_MAGIC)
    except InvalidTag:
        raise ValueError("senha do backup incorreta") from None


BANCO_MAGICO = b"VIBD1\n"
BANCO_CIFRADO = "vms.db.cifrado"   # D7: com senha de backup, o banco também vai cifrado


def _chave_banco(master: bytes):
    from . import seguranca

    return lambda sal: seguranca._derive(b"backup-banco:" + sal, master)   # uma chave por arquivo (sal aleatório)


def cifrar_banco(db_file: Path, destino: Path, master: bytes) -> None:
    """Banco do backup cifrado com uma chave derivada da chave mestra (que vai no backup protegida pela senha)."""
    from .protocolo import arquivo_cifrado

    with open(db_file, "rb") as f, open(destino, "wb") as out:
        arquivo_cifrado.cifrar(f, out, _chave_banco(master), BANCO_MAGICO)


def extract_db(z: zipfile.ZipFile, key: bytes | None, db_path: Path) -> None:
    """Grava o banco do backup em db_path (cifrado: precisa da chave mestra já aberta com a senha)."""
    import shutil
    import tempfile

    from .protocolo import arquivo_cifrado

    names = z.namelist()
    if "vms.db" in names:
        with z.open("vms.db") as src, open(db_path, "wb") as dst:   # em partes: o banco pode ter GBs
            shutil.copyfileobj(src, dst, 1 << 20)
        return
    if BANCO_CIFRADO not in names:
        raise ValueError("falta o banco de dados (vms.db)")
    if key is None:
        raise ValueError("o banco do backup é cifrado e a chave não abriu (senha do backup)")
    with tempfile.TemporaryDirectory(dir=db_path.parent) as tmp:
        cifrado = Path(tmp) / BANCO_CIFRADO
        with z.open(BANCO_CIFRADO) as src, open(cifrado, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        try:
            with open(cifrado, "rb") as f, open(db_path, "wb") as out:
                arquivo_cifrado.decifrar(f, out, _chave_banco(key), BANCO_MAGICO, "chave do backup não abre o banco")
        except arquivo_cifrado.ErroArquivoCifrado as e:
            raise ValueError(f"banco do backup: {e}") from None


def has_db(names: list[str]) -> bool:
    return "vms.db" in names or BANCO_CIFRADO in names


def table_counts(db_file: Path) -> dict[str, int]:
    """Linhas de cada tabela (manifesto do backup: o teste de restauração confere se voltou tudo)."""
    import sqlite3

    con = sqlite3.connect(db_file)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                           "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        con.close()


def make_backup(note: str = "", keep: int = 14) -> dict:
    """Cópia consistente do banco + chave de cifragem + licença + chaves e fotos do cadastro facial.

    Com senha de backup configurada, a chave mestra vai cifrada (secret.key.enc): sem a senha, o arquivo não
    revela senhas de câmeras nem os modelos faciais (que já são cifrados por chaves derivadas dela)."""
    import sqlite3

    from . import manutencao

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    name = f"vision-ia-backup_{datetime.now():%Y%m%d_%H%M%S}.zip"
    tmp_db = BACKUP_DIR / f".{name}.db"
    src = sqlite3.connect(config.DB_PATH)
    dst = sqlite3.connect(tmp_db)
    try:
        src.backup(dst)
        # As fotos das capturas de rosto não vão no backup; sem elas, os registros e as assinaturas também não
        dst.execute("PRAGMA secure_delete = ON")
        dst.execute("DELETE FROM face_captures")
        dst.commit()
    finally:
        dst.close()
        src.close()
    path = BACKUP_DIR / name
    manifest = table_counts(tmp_db)
    key = config.DATA_DIR / "secret.key"
    passphrase = manutencao.backup_passphrase()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        if passphrase and key.exists():
            enc_db = BACKUP_DIR / f".{name}.db.cifrado"
            try:
                cifrar_banco(tmp_db, enc_db, key.read_bytes())
                z.write(enc_db, BANCO_CIFRADO, compress_type=zipfile.ZIP_STORED)   # cifrado não comprime
            finally:
                enc_db.unlink(missing_ok=True)
        else:
            z.write(tmp_db, "vms.db")
        if key.exists():
            if passphrase:
                z.writestr("secret.key.enc", wrap_key(key.read_bytes(), passphrase))
            else:
                z.write(key, "secret.key")
        for extra in EXTRAS:
            f = config.DATA_DIR / extra
            if f.exists():
                z.write(f, extra)
        # Certificado HTTPS autoassinado: restaurado, as estações continuam reconhecendo o servidor (impressão
        # digital fixada no Cliente). Certificado da empresa (VMS_TLS_CERT) fica fora: é guardado por quem o emitiu.
        tdir = config.DATA_DIR / "tls"
        if key.exists() and (tdir / "certificado.pem").exists() and (tdir / "chave.pem").exists():
            z.write(tdir / "certificado.pem", "tls/certificado.pem")
            z.writestr("tls/chave.pem.enc", seal_tls_key(key.read_bytes(), (tdir / "chave.pem").read_bytes()))
        for f in config.FACES_DIR.glob("*.jpg"):
            z.write(f, f"faces/{f.name}")
        z.writestr("backup.json", json.dumps({"versao": config.VERSION, "criado": time.time(), "nota": note,
                                              "chave_protegida": bool(passphrase), "tabelas": manifest,
                                              "banco_cifrado": bool(passphrase and key.exists()),
                                              "tls": tls_in_use()},
                                             ensure_ascii=False))
    tmp_db.unlink(missing_ok=True)
    # Mantém os 14 mais recentes
    olds = sorted(BACKUP_DIR.glob("vision-ia-backup_*.zip"))[:-max(1, keep)]
    for f in olds:
        f.unlink(missing_ok=True)
    return {"name": name, "size": path.stat().st_size}


@router.get("/api/backups")
def backups(ctx=need("settings.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return [{"name": f.name, "size": f.stat().st_size, "ts": f.stat().st_mtime}
            for f in sorted(BACKUP_DIR.glob("vision-ia-backup_*.zip"), reverse=True)]


@router.post("/api/backups")
def backup_now(ctx=need("settings.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador")
    r = make_backup(f"manual por {ctx.username}")
    auditoria.log_action(ctx, "backup", r["name"], r)
    return r


@router.get("/api/backups/{name}")
def backup_download(name: str, ctx=need("settings.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador")
    p = (BACKUP_DIR / name).resolve()
    if p.parent != BACKUP_DIR.resolve() or not p.exists():
        raise HTTPException(404)
    auditoria.log_action(ctx, "backup", name, {"acao": "download"})
    return FileResponse(p, media_type="application/zip", filename=name)


def open_key(z: zipfile.ZipFile, passphrase: str | None = None, ask: bool = True) -> bytes | None:
    """Chave de cifragem guardada no backup (abre secret.key.enc com a senha do backup)."""
    names = z.namelist()
    if "secret.key.enc" in names:
        if passphrase is None:
            passphrase = os.environ.get("VISION_BACKUP_SENHA")
        if passphrase is None and ask:
            import getpass

            passphrase = getpass.getpass("Senha do backup: ")
        if passphrase is None:
            raise ValueError("o backup é protegido por senha e nenhuma senha foi informada")
        return unwrap_key(z.read("secret.key.enc"), passphrase)
    if "secret.key" in names:
        return z.read("secret.key")
    return None


def tls_in_use() -> dict | None:
    """Certificado HTTPS em uso, para o backup registrar (o da empresa não vai no backup: só a impressão digital)."""
    from . import tls

    if not tls.ACTIVE:
        return None
    return {"origem": "empresa" if os.environ.get("VMS_TLS_CERT") else "autoassinado", "sha256": tls.ACTIVE["sha256"]}


def company_tls_warning(meta: dict) -> str:
    """Aviso para quem restaura um backup feito com o certificado da empresa (que fica fora do backup)."""
    from . import tls

    info = meta.get("tls") or {}
    if info.get("origem") != "empresa":
        return ""
    return (f"Este backup foi feito com o certificado HTTPS da empresa (SHA-256 {tls.pretty(info.get('sha256'))[:23]}…), "
            "que não vai no backup (fica com quem o emitiu). Num computador novo, configure VMS_TLS_CERT e VMS_TLS_KEY "
            "com os mesmos arquivos antes de ligar o servidor: com outro certificado, as estações com o Vision IA "
            "Cliente bloqueiam a conexão (certificado diferente do fixado).")


def restore_files(z: zipfile.ZipFile, key: bytes | None, data_dir: Path, db_path: Path, faces_dir: Path):
    """Grava o conteúdo do backup nas pastas dadas: as da instalação (restauração) ou temporárias (teste)."""
    names = z.namelist()
    extract_db(z, key, db_path)
    if key is not None:
        (data_dir / "secret.key").write_bytes(key)
    for extra in EXTRAS:
        if extra in names:
            (data_dir / extra).write_bytes(z.read(extra))
    if key is not None and "tls/certificado.pem" in names and "tls/chave.pem.enc" in names:
        try:
            pem = open_tls_key(key, z.read("tls/chave.pem.enc"))
        except Exception:  # noqa: BLE001 — chave mestra que não confere: um certificado novo será criado
            logging.getLogger("vms.backup").warning("chave do certificado HTTPS do backup não abriu; certificado não restaurado")
            pem = None
        if pem:
            tdir = data_dir / "tls"
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "chave.pem").write_bytes(pem)
            try:
                os.chmod(tdir / "chave.pem", 0o600)
            except OSError:
                pass
            (tdir / "certificado.pem").write_bytes(z.read("tls/certificado.pem"))
    faces_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        name = Path(n).name  # só o nome: um zip adulterado não escreve fora da pasta
        if n.startswith("faces/") and name.endswith(".jpg") and name not in ("", ".", ".."):
            (faces_dir / name).write_bytes(z.read(n))


def restore(zip_path: str, passphrase: str | None = None) -> str:
    """Restauração pelo terminal (serviço parado): vision_ia.py --restaurar arquivo.zip.

    Backup com senha: a senha vem de VISION_BACKUP_SENHA ou é pedida no terminal."""
    import shutil

    with zipfile.ZipFile(zip_path) as z:
        if not has_db(z.namelist()):
            raise SystemExit("Arquivo não é um backup do Vision IA (falta vms.db)")
        try:
            key = open_key(z, passphrase)
        except ValueError as e:
            raise SystemExit(f"Não foi possível abrir o backup: {e}") from None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        if config.DB_PATH.exists():
            shutil.copy2(config.DB_PATH, config.DATA_DIR / f"vms.antes-da-restauracao_{stamp}.db")
        for suffix in ("-wal", "-shm"):
            p = config.DB_PATH.with_name(config.DB_PATH.name + suffix)
            p.unlink(missing_ok=True)
        try:
            restore_files(z, key, config.DATA_DIR, config.DB_PATH, config.FACES_DIR)
        except ValueError as e:
            raise SystemExit(f"Não foi possível restaurar: {e}") from None
        meta = json.loads(z.read("backup.json")) if "backup.json" in z.namelist() else {}
    warn = company_tls_warning(meta)
    return (f"Backup restaurado. O banco anterior foi guardado como vms.antes-da-restauracao_{stamp}.db"
            + (f"\n\nATENÇÃO: {warn}" if warn else ""))


def backup_loop(stop):
    """Backup automático no horário configurado (padrão 03:30), conferido e com aviso se falhar."""
    from . import manutencao, servicos

    last_day = None
    while not stop.wait(60):
        servicos.beat("backup")
        cfg = manutencao.backup_settings()
        if not cfg["ativo"]:
            continue
        now = datetime.now()
        hh, mm = (int(x) for x in cfg["hora"].split(":"))
        if (now.hour, now.minute) >= (hh, mm) and last_day != now.date():
            last_day = now.date()
            r = manutencao.run_scheduled_backup("automático")
            auditoria.log_action(None, "backup", r.get("name", "-"), {"automatico": True, "ok": r["ok"]}, ok=r["ok"])


_ = (auth, need_any)  # reexportados para outros módulos
