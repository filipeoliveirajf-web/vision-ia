"""Cercas e Analíticos 2.0: regras de áreas (cercas virtuais) e linhas por câmera, geridas no servidor.

As regras continuam guardadas na configuração de analíticos da câmera (`cameras.analytics`), que é o que o motor
de análise lê. Este módulo acrescenta, sem duplicar nada:

- validação e normalização de cada regra (coordenadas de 0 a 1, limites, valores aceitos);
- gravação única (`apply`), usada pelo editor e por todas as operações em lote, com controle de versão
  (duas pessoas editando a mesma câmera não se sobrescrevem em silêncio), licenciamento e auditoria;
- visão geral das regras de todas as câmeras, ações em lote, cópia para outras câmeras, importação e exportação;
- histórico de disparos (eventos reais) com foto e ligação para a gravação.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import auditoria, db, empresas, events, licenca
from .acesso import need
from .analytics import merged_config
from .camera import manager

router = APIRouter()

CLASSES = ("pessoa", "carro", "moto", "onibus", "caminhao", "bicicleta")
ZONE_TYPES = {"intrusao": "Intrusão", "permanencia": "Permanência", "lotacao": "Lotação"}
DIRECTIONS = ("ambos", "entrada", "saida")
PRIORITIES = ("baixa", "media", "alta")
SENSITIVITY = {"baixa": 0.60, "media": 0.45, "alta": 0.30}   # confiança mínima sugerida por sensibilidade
RULE_EVENTS = ("intrusao", "permanencia", "lotacao", "linha")
MAX_RULES = 60          # por câmera
MAX_POINTS = 64
MAX_IMPORT_BYTES = 1_000_000
FORMAT = "vision-ia-regras"
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ------------------------------------------------------------------ validação
def _num(v, lo, hi, default, name):
    if v is None or v == "":
        return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{name}: valor inválido") from None
    if x != x:
        raise HTTPException(422, f"{name}: valor inválido")
    return min(hi, max(lo, x))


def _point(p, name):
    try:
        x, y = float(p[0]), float(p[1])
    except (TypeError, ValueError, IndexError, KeyError):
        raise HTTPException(422, f"{name}: ponto inválido") from None
    if x != x or y != y:
        raise HTTPException(422, f"{name}: ponto inválido")
    return [round(min(1.0, max(0.0, x)), 5), round(min(1.0, max(0.0, y)), 5)]


def _area(pts) -> float:
    s = 0.0
    for i, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def _schedule(sch, name):
    if not sch:
        return None
    start, end = str(sch.get("start") or ""), str(sch.get("end") or "")
    days = sch.get("days")
    out = {}
    if start or end:
        if not (_HHMM.match(start) and _HHMM.match(end)):
            raise HTTPException(422, f"{name}: horário deve ser HH:MM")
        out["start"], out["end"] = start, end
    if isinstance(days, list):
        d = sorted({int(x) for x in days if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 6})
        if d and len(d) < 7:
            out["days"] = d
    return out or None


def _classes(v, default):
    if v is None:
        return list(default)
    if not isinstance(v, list):
        raise HTTPException(422, "Classes inválidas")
    out = [c for c in CLASSES if c in v]
    if not out:
        raise HTTPException(422, "Escolha pelo menos um tipo de objeto")
    return out


def _common(r: dict, kind: str, used: set, fallback_name: str) -> dict:
    rid = str(r.get("id") or "")[:24]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,24}", rid) or rid in used:
        rid = uuid.uuid4().hex[:8]
    used.add(rid)
    name = str(r.get("name") or fallback_name).strip()[:60] or fallback_name
    prio = r.get("priority")
    conf = r.get("min_confidence")
    sens = r.get("sensitivity")
    return {
        "id": rid, "name": name,
        "enabled": bool(r.get("enabled", True)),
        "classes": _classes(r.get("classes"), ["pessoa"]),
        "min_confidence": None if conf in (None, "") else round(_num(conf, 0.1, 0.95, None, "Confiança mínima"), 3),
        "sensitivity": sens if sens in SENSITIVITY else None,
        "priority": prio if prio in PRIORITIES else None,
        "popup": bool(r.get("popup", True)),
        "schedule": _schedule(r.get("schedule"), name),
    }


def sanitize_zone(z: dict, used: set, n: int) -> dict:
    if not isinstance(z, dict):
        raise HTTPException(422, "Área inválida")
    name = str(z.get("name") or f"Área {n}")
    pts = z.get("points")
    if not isinstance(pts, list) or not 3 <= len(pts) <= MAX_POINTS:
        raise HTTPException(422, f"{name}: a área precisa de 3 a {MAX_POINTS} pontos")
    pts = [_point(p, name) for p in pts]
    if _area(pts) < 0.0003:
        raise HTTPException(422, f"{name}: área pequena demais")
    out = _common(z, "zona", used, f"Área {n}")
    mode = z.get("mode") if z.get("mode") in ZONE_TYPES else "intrusao"
    out.update({
        "points": pts, "mode": mode,
        "dwell_seconds": int(_num(z.get("dwell_seconds"), 1, 86400, 10, "Permanência")),
        "max_objects": int(_num(z.get("max_objects"), 0, 999, 0, "Lotação")),
    })
    if mode == "lotacao" and out["max_objects"] < 1:
        raise HTTPException(422, f"{out['name']}: informe a lotação máxima (1 ou mais)")
    return out


def sanitize_line(ln: dict, used: set, n: int) -> dict:
    if not isinstance(ln, dict):
        raise HTTPException(422, "Linha inválida")
    name = str(ln.get("name") or f"Linha {n}")
    a, b = _point(ln.get("a"), name), _point(ln.get("b"), name)
    if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.01:
        raise HTTPException(422, f"{name}: linha curta demais")
    out = _common(ln, "linha", used, f"Linha {n}")
    out.update({
        "a": a, "b": b,
        "direction": ln.get("direction") if ln.get("direction") in DIRECTIONS else "ambos",
        "count": bool(ln.get("count", True)),
        "alert": bool(ln.get("alert", False)),
    })
    return out


def _face_cfg(f: dict) -> dict:
    """Configuração facial da câmera, só com campos conhecidos e dentro dos limites."""
    out = {"enabled": bool(f.get("enabled")), "alert_unknown": bool(f.get("alert_unknown")),
           "capture": bool(f.get("capture", True)), "hd": bool(f.get("hd", True))}
    try:
        if f.get("fps"):
            out["fps"] = min(25.0, max(0.2, float(f["fps"])))
        if f.get("mode") in ("pessoas", "direto"):
            out["mode"] = f["mode"]
        if f.get("threshold"):
            out["threshold"] = min(0.95, max(0.2, float(f["threshold"])))
        if f.get("min_face_px"):
            out["min_face_px"] = min(400, max(16, int(f["min_face_px"])))
        if f.get("collections"):
            out["collections"] = [int(x) for x in f["collections"]][:50]
    except (TypeError, ValueError):
        raise HTTPException(400, "Configuração do reconhecimento facial inválida")
    return out


def sanitize(cfg: dict) -> dict:
    """Normaliza áreas e linhas de uma configuração de analíticos (o resto da configuração não é tocado)."""
    zones, lines = cfg.get("zones") or [], cfg.get("lines") or []
    if not isinstance(zones, list) or not isinstance(lines, list):
        raise HTTPException(422, "Áreas e linhas devem ser listas")
    if len(zones) + len(lines) > MAX_RULES:
        raise HTTPException(422, f"Limite de {MAX_RULES} regras por câmera")
    used: set = set()
    cfg["zones"] = [sanitize_zone(z, used, i + 1) for i, z in enumerate(zones)]
    cfg["lines"] = [sanitize_line(ln, used, i + 1) for i, ln in enumerate(lines)]
    return cfg


# ------------------------------------------------------------------ gravação única
def _camera(cid: int) -> dict:
    cam = db.one("SELECT id, name, company_id, analytics FROM cameras WHERE id = ?", (cid,))
    if not cam:
        raise HTTPException(404, "Câmera não encontrada")
    return cam


def _names(cfg: dict) -> dict:
    return {r["id"]: r["name"] for k in ("zones", "lines") for r in (cfg.get(k) or [])}


def apply(ctx, cid: int, cfg: dict, *, source: str = "editor") -> dict:
    """Valida, confere licença, grava, aplica na câmera em execução, audita e avisa as outras estações."""
    from .analytics import merged_config as mc

    cam = _camera(cid)
    old = mc(json.loads(cam["analytics"] or "{}"))
    old_rev = int(old.get("rev") or 0)
    if "rev" in cfg and cfg["rev"] is not None and int(cfg["rev"]) != old_rev:
        raise HTTPException(409, "Estas regras foram alteradas por outra pessoa. Recarregue a câmera e refaça a alteração.")
    cfg = mc(cfg)
    sanitize(cfg)
    company = cam["company_id"]
    for key, mod in (("lpr", "LPR"), ("face", "FACE")):
        if cfg[key].get("enabled") and not old[key].get("enabled") and not licenca.module_ok(mod, company):
            raise HTTPException(402, f"Módulo {mod} não licenciado para esta empresa")
    if (cfg["lines"] != old["lines"]) and cfg["lines"] and not licenca.module_ok("FLOW", company):
        raise HTTPException(402, "Linhas de contagem exigem o módulo FLOW")
    if cfg.get("enabled") and not old.get("enabled"):
        limit = int(licenca.state().get("max_cameras_ia") or 0)
        if limit:
            using = sum(1 for r in db.query("SELECT id, analytics FROM cameras WHERE id != ?", (cid,))
                        if json.loads(r["analytics"] or "{}").get("enabled"))
            if using >= limit:
                raise HTTPException(402, f"Limite da licença: {limit} câmera(s) com analíticos")
        own = (db.one("SELECT max_cameras_ia FROM companies WHERE id = ?", (company,)) or {}).get("max_cameras_ia") \
            if company else None
        if own:
            using = sum(1 for r in db.query("SELECT analytics FROM cameras WHERE company_id = ? AND id != ?",
                                            (company, cid)) if json.loads(r["analytics"] or "{}").get("enabled"))
            if using >= own:
                raise HTTPException(402, f"Limite contratado pela empresa: {own} câmera(s) com analíticos "
                                         f"(hoje: {using})")
    if cfg["face"].get("enabled") and not old["face"].get("enabled"):
        pol = empresas.face_policy(company)
        if not (pol.get("finalidade") and pol.get("base_legal")):
            raise HTTPException(400, "Antes de ligar o reconhecimento facial, registre a finalidade e a base legal "
                                     "(LGPD) em Reconhecimento Facial → LGPD")
    if cfg["face"].get("enabled"):
        from .face import licenca as face_lic

        try:
            face_lic.check_camera_enable(cid)
        except face_lic.FaceLicenseError as e:
            raise HTTPException(402, str(e))
    cfg["face"] = _face_cfg(cfg["face"])
    cfg["rev"] = old_rev + 1
    db.execute("UPDATE cameras SET analytics = ? WHERE id = ?", (db.dumps(cfg), cid))
    before, after = _names(old), _names(cfg)
    auditoria.log_action(ctx, "analiticos_alterados", str(cid), {
        "origem": source, "ligado": cfg.get("enabled"), "placas": cfg["lpr"].get("enabled"),
        "rostos": cfg["face"].get("enabled"), "linhas": len(cfg["lines"]), "zonas": len(cfg["zones"]),
        "regras_novas": [n for i, n in after.items() if i not in before],
        "regras_removidas": [n for i, n in before.items() if i not in after],
    }, company_id=company)
    w = manager.get(cid)
    if w:
        w.analytics.update_config(cfg)
        w.ensure_threads()
    events.bus.publish({"kind": "analytics", "camera_id": cid, "company_id": company, "rev": cfg["rev"],
                        "by": getattr(ctx, "username", None)})
    return cfg


def _load(cid: int) -> dict:
    return merged_config(json.loads(_camera(cid)["analytics"] or "{}"))


# ------------------------------------------------------------------ modelos de entrada
class RuleRef(BaseModel):
    camera_id: int
    id: str


class BatchIn(BaseModel):
    action: str            # ligar / desligar / excluir
    items: list[RuleRef]


class CopyIn(BaseModel):
    camera_id: int
    rule_ids: list[str]
    targets: list[int]
    replace: bool = False
    enable_analytics: bool = False


class ImportIn(BaseModel):
    camera_id: int
    documento: dict
    modo: str = "adicionar"     # adicionar / substituir


# ------------------------------------------------------------------ visão geral
@router.get("/api/cercas/modulos")
def modules(ctx=need("analytics.manage")):
    """Quais módulos cada câmera pode usar (licença da instalação e contrato da empresa)."""
    out = {}
    cache: dict = {}
    for c in db.query("SELECT id, company_id FROM cameras"):
        if ctx.camera_ids() is not None and c["id"] not in ctx.camera_ids():
            continue
        comp = c["company_id"]
        if comp not in cache:
            cache[comp] = {m: licenca.module_ok(m, comp) for m in ("LPR", "FACE", "FLOW")}
        out[c["id"]] = cache[comp]
    return out


@router.get("/api/cercas/regras")
def rules(camera_id: int | None = None, tipo: str | None = None, q: str | None = None,
          estado: str | None = None, ctx=need("analytics.manage")):
    """Todas as regras (áreas e linhas) das câmeras visíveis, com o que aconteceu nas últimas 24 h."""
    sql, args = "SELECT c.id, c.name, c.company_id, c.analytics, c.group_name FROM cameras c WHERE 1=1", []
    s_, a_ = ctx.camera_sql("c.id")
    sql += s_
    args += a_
    if camera_id:
        sql += " AND c.id = ?"
        args.append(camera_id)
    cams = db.query(sql + " ORDER BY c.name", tuple(args))
    ids = [c["id"] for c in cams]
    since = time.time() - 86400
    hits: dict = {}
    counts: dict = {}
    if ids:
        ph = ",".join("?" * len(ids))
        for r in db.query(
                f"SELECT camera_id, COALESCE(json_extract(data,'$.zone'), json_extract(data,'$.line')) AS rid, "
                f"COUNT(*) n, MAX(ts) last FROM events WHERE ts >= ? AND camera_id IN ({ph}) "
                f"AND type IN ('intrusao','permanencia','lotacao','linha') GROUP BY camera_id, rid",
                (since, *ids)):
            hits[(r["camera_id"], r["rid"])] = (r["n"], r["last"])
        for r in db.query(
                f"SELECT camera_id, rule_id, direction, SUM(value) v FROM counts WHERE bucket >= ? "
                f"AND camera_id IN ({ph}) GROUP BY camera_id, rule_id, direction", (since, *ids)):
            counts.setdefault((r["camera_id"], r["rule_id"]), {})[r["direction"]] = r["v"]
    out = []
    ql = (q or "").strip().lower()
    for c in cams:
        cfg = merged_config(json.loads(c["analytics"] or "{}"))
        w = manager.get(c["id"])
        live = dict(w.analytics.zone_counts) if w else {}
        items = [("zona", z) for z in cfg["zones"]] + [("linha", ln) for ln in cfg["lines"]]
        for kind, r in items:
            if tipo and tipo not in (kind, r.get("mode")):
                continue
            if ql and ql not in f"{r['name']} {c['name']} {c['group_name'] or ''}".lower():
                continue
            on = r.get("enabled", True) and cfg.get("enabled")
            if estado == "ativas" and not on:
                continue
            if estado == "inativas" and on:
                continue
            n, last = hits.get((c["id"], r["id"]), (0, None))
            out.append({
                "camera_id": c["id"], "camera": c["name"], "grupo": c["group_name"] or "Grupo Padrão",
                "id": r["id"], "kind": kind, "name": r["name"], "type": r.get("mode") if kind == "zona" else "linha",
                "classes": r.get("classes"), "enabled": r.get("enabled", True), "camera_enabled": bool(cfg.get("enabled")),
                "active": bool(on), "priority": r.get("priority"), "schedule": r.get("schedule"),
                "min_confidence": r.get("min_confidence"), "direction": r.get("direction"),
                "events_24h": n, "last_ts": last,
                "inside_now": live.get(r["id"]) if kind == "zona" else None,
                "flow_24h": counts.get((c["id"], r["id"])) if kind == "linha" else None,
            })
    return out


# ------------------------------------------------------------------ lote, cópia, importação, exportação
@router.post("/api/cercas/lote")
def batch(body: BatchIn, ctx=need("analytics.manage")):
    if body.action not in ("ligar", "desligar", "excluir"):
        raise HTTPException(422, "Ação inválida")
    if not body.items:
        raise HTTPException(422, "Nenhuma regra selecionada")
    if len(body.items) > 500:
        raise HTTPException(422, "Selecione no máximo 500 regras por vez")
    by_cam: dict[int, set] = {}
    for it in body.items:
        by_cam.setdefault(it.camera_id, set()).add(it.id)
    done, skipped = 0, []
    for cid, rids in by_cam.items():
        ctx.check_camera(cid)
        cfg = _load(cid)
        changed = 0
        for key in ("zones", "lines"):
            if body.action == "excluir":
                keep = [r for r in cfg[key] if r["id"] not in rids]
                changed += len(cfg[key]) - len(keep)
                cfg[key] = keep
            else:
                for r in cfg[key]:
                    if r["id"] in rids:
                        r["enabled"] = body.action == "ligar"
                        changed += 1
        if not changed:
            continue
        try:
            apply(ctx, cid, {**cfg, "rev": cfg.get("rev")}, source=f"lote:{body.action}")
            done += changed
        except HTTPException as e:
            skipped.append({"camera_id": cid, "motivo": e.detail})
    return {"alteradas": done, "puladas": skipped}


def _clone(r: dict, kind: str, suffix: str = "") -> dict:
    c = json.loads(json.dumps(r))
    c.pop("id", None)
    if suffix:
        c["name"] = f"{c['name']} {suffix}".strip()[:60]
    return c


@router.post("/api/cercas/copiar")
def copy_rules(body: CopyIn, ctx=need("analytics.manage")):
    """Copia regras de uma câmera para outras (as coordenadas são relativas à imagem, então valem em qualquer resolução)."""
    ctx.check_camera(body.camera_id)
    src = _load(body.camera_id)
    wanted = set(body.rule_ids)
    zones = [z for z in src["zones"] if z["id"] in wanted]
    lines = [ln for ln in src["lines"] if ln["id"] in wanted]
    if not zones and not lines:
        raise HTTPException(404, "Regras não encontradas")
    if not body.targets or len(body.targets) > 200:
        raise HTTPException(422, "Escolha de 1 a 200 câmeras de destino")
    ok, failed = [], []
    for tid in dict.fromkeys(body.targets):
        try:
            ctx.check_camera(tid)
            cfg = _load(tid)
            if body.replace:
                cfg["zones"], cfg["lines"] = [], []
            same = tid == body.camera_id and not body.replace    # duplicar na mesma câmera: nome com "(cópia)"
            cfg["zones"] += [_clone(z, "zona", "(cópia)" if same else "") for z in zones]
            cfg["lines"] += [_clone(ln, "linha", "(cópia)" if same else "") for ln in lines]
            if body.enable_analytics:
                cfg["enabled"] = True
            apply(ctx, tid, {**cfg, "rev": cfg.get("rev")}, source=f"copia de {body.camera_id}")
            ok.append({"camera_id": tid, "analiticos_ligados": bool(cfg.get("enabled"))})
        except HTTPException as e:
            failed.append({"camera_id": tid, "motivo": e.detail})
    return {"copiadas": ok, "falhas": failed, "regras": len(zones) + len(lines)}


@router.get("/api/cercas/exportar")
def export_rules(camera_id: int, ids: str | None = None, ctx=need("analytics.manage")):
    ctx.check_camera(camera_id)
    cam = _camera(camera_id)
    cfg = _load(camera_id)
    wanted = set(ids.split(",")) if ids else None
    zones = [z for z in cfg["zones"] if not wanted or z["id"] in wanted]
    lines = [ln for ln in cfg["lines"] if not wanted or ln["id"] in wanted]
    doc = {"formato": FORMAT, "versao": 1, "exportado_em": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "camera": cam["name"], "coordenadas": "normalizadas (0 a 1) em relação à imagem",
           "regras": {"zonas": zones, "linhas": lines}}
    auditoria.log_action(ctx, "regras_exportadas", str(camera_id), {"zonas": len(zones), "linhas": len(lines)},
                         company_id=cam["company_id"])
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", cam["name"]) or "camera"
    return Response(json.dumps(doc, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="regras_{name}.json"'})


@router.post("/api/cercas/importar")
def import_rules(body: ImportIn, ctx=need("analytics.manage")):
    ctx.check_camera(body.camera_id)
    if body.modo not in ("adicionar", "substituir"):
        raise HTTPException(422, "Modo inválido")
    doc = body.documento
    if len(json.dumps(doc)) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "Arquivo grande demais")
    if doc.get("formato") != FORMAT or int(doc.get("versao") or 0) != 1:
        raise HTTPException(422, "Arquivo não é uma exportação de regras do Vision IA")
    regras = doc.get("regras") or {}
    zones, lines = regras.get("zonas") or [], regras.get("linhas") or []
    if not isinstance(zones, list) or not isinstance(lines, list):
        raise HTTPException(422, "Formato de regras inválido")
    cfg = _load(body.camera_id)
    if body.modo == "substituir":
        cfg["zones"], cfg["lines"] = [], []
    cfg["zones"] += [_clone(z, "zona") for z in zones if isinstance(z, dict)]
    cfg["lines"] += [_clone(ln, "linha") for ln in lines if isinstance(ln, dict)]
    out = apply(ctx, body.camera_id, {**cfg, "rev": cfg.get("rev")}, source="importacao")
    return {"importadas": len(zones) + len(lines), "config": out}


# ------------------------------------------------------------------ histórico
@router.get("/api/cercas/historico")
def history(camera_id: int | None = None, regra: str | None = None, tipo: str | None = None,
            since: float | None = None, until: float | None = None, limit: int = 50, offset: int = 0,
            ctx=need("events.view")):
    """Disparos de regras (eventos reais), mais recentes primeiro, com foto e o momento para abrir a gravação."""
    types = [t for t in (tipo.split(",") if tipo else RULE_EVENTS) if t in RULE_EVENTS] or list(RULE_EVENTS)
    sql = f"SELECT id, ts, camera_id, type, title, data, snapshot, priority FROM events " \
          f"WHERE type IN ({','.join('?' * len(types))})"
    args: list = list(types)
    s_, a_ = ctx.camera_sql("camera_id")
    sql += s_
    args += a_
    if ctx.company_id is not None:
        sql += " AND (company_id = ? OR company_id IS NULL)"
        args.append(ctx.company_id)
    if camera_id:
        sql += " AND camera_id = ?"
        args.append(camera_id)
    if regra:
        sql += " AND (json_extract(data,'$.zone') = ? OR json_extract(data,'$.line') = ?)"
        args += [regra, regra]
    if since:
        sql += " AND ts >= ?"
        args.append(since)
    if until:
        sql += " AND ts <= ?"
        args.append(until)
    total = db.one(sql.replace("SELECT id, ts, camera_id, type, title, data, snapshot, priority", "SELECT COUNT(*) n", 1),
                   tuple(args))["n"]
    rows = db.query(sql + " ORDER BY ts DESC LIMIT ? OFFSET ?", (*args, min(max(limit, 1), 200), max(offset, 0)))
    items = []
    for r in rows:
        d = json.loads(r["data"] or "{}")
        items.append({"id": r["id"], "ts": r["ts"], "camera_id": r["camera_id"], "type": r["type"], "title": r["title"],
                      "snapshot": r["snapshot"], "priority": r["priority"],
                      "rule_id": d.get("zone") or d.get("line"), "rule_name": d.get("zone_name") or d.get("line_name"),
                      "label": d.get("label"), "direction": d.get("direction"), "seconds": d.get("seconds")})
    return {"total": total, "items": items}
