"""Marcadores de gravação: o operador marca um instante de uma câmera (título, descrição, categoria) e
volta a ele depois, em qualquer computador, mesmo depois de reiniciar o sistema.

O marcador guarda o instante exato da gravação (e o trecho que o cobria) e, por padrão, protege essa gravação
da limpeza automática por dias.
"""
from __future__ import annotations

import math
import time
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import auditoria, db
from .acesso import need

router = APIRouter()

CATEGORIES = {
    "ocorrencia": "Ocorrência",
    "suspeita": "Atitude suspeita",
    "furto": "Furto ou roubo",
    "acidente": "Acidente",
    "acesso": "Acesso indevido",
    "vandalismo": "Dano ou vandalismo",
    "evidencia": "Evidência",
    "manutencao": "Manutenção",
    "outro": "Outro",
}
MAX_PAGE = 500


def _check_ts(ts: float):
    now = time.time()
    if not math.isfinite(ts) or ts < now - 3 * 366 * 86400 or ts > now + 3600:
        raise HTTPException(400, "Horário fora do período permitido")


def _out(row: dict, ctx) -> dict:
    r = dict(row)
    r["category_name"] = CATEGORIES.get(r["category"], r["category"])
    r["keep"] = bool(r["keep"])
    r["can_edit"] = r["user_id"] == ctx.user.get("id") or ctx.can("markers.manage")
    return r


def _scope(ctx) -> tuple[str, list]:
    """Marcadores das câmeras que o usuário pode ver (e da empresa dele; as de câmeras apagadas só do superadmin)."""
    sql, args = ctx.camera_sql("camera_id")
    s2, a2 = ctx.company_sql("company_id")
    return sql + s2, args + a2


def _get(mid: str, ctx) -> dict:
    sql, args = _scope(ctx)
    row = db.one("SELECT * FROM markers WHERE id = ?" + sql, (mid, *args))
    if not row:
        raise HTTPException(404, "Marcador não encontrado")
    return row


class MarkerIn(BaseModel):
    camera_id: int
    ts: float
    title: str
    description: str = ""
    category: str = "ocorrencia"
    source: str = "local"
    keep: bool = True


class MarkerEdit(BaseModel):
    title: str | None = None
    description: str | None = None
    category: str | None = None
    keep: bool | None = None


def _clean(title: str | None, description: str | None, category: str | None):
    if title is not None:
        title = " ".join(title.split())[:120]
        if not title:
            raise HTTPException(400, "Informe um título para o marcador")
    if description is not None:
        description = description.strip()[:2000]
    if category is not None and category not in CATEGORIES:
        raise HTTPException(400, "Categoria inválida")
    return title, description, category


@router.get("/api/markers/categories")
def categories(ctx=need("playback.view")):
    return [{"id": k, "name": v} for k, v in CATEGORIES.items()]


@router.post("/api/markers")
def create_marker(body: MarkerIn, ctx=need("playback.view")):
    ctx.check_camera(body.camera_id)
    _check_ts(body.ts)
    title, description, category = _clean(body.title, body.description, body.category)
    source = body.source if body.source in ("local", "dvr") else "local"
    cam = db.one("SELECT id, name, company_id FROM cameras WHERE id = ?", (body.camera_id,))
    seg = db.one("SELECT path FROM recordings WHERE camera_id = ? AND start_ts <= ? AND COALESCE(end_ts, start_ts + 600) >= ? "
                 "ORDER BY start_ts DESC LIMIT 1", (body.camera_id, body.ts, body.ts - 2))
    user = ctx.user
    mid = uuid.uuid4().hex
    now = time.time()
    db.execute(
        "INSERT INTO markers (id, camera_id, camera_name, company_id, ts, source, recording_path, user_id, username, "
        "operator_name, title, description, category, keep, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (mid, cam["id"], cam["name"], cam["company_id"], body.ts, source, seg["path"] if seg else None, user.get("id"),
         user.get("username"), user.get("full_name") or user.get("username"), title, description, category,
         int(body.keep and source == "local"), now))
    auditoria.log_action(ctx, "marcador_criado", cam["name"], {"id": mid, "titulo": title, "ts": body.ts,
                                                              "categoria": category})
    return _out(db.one("SELECT * FROM markers WHERE id = ?", (mid,)), ctx)


@router.get("/api/markers")
def list_markers(camera_id: int | None = None, cameras: str = "", since: float | None = None, until: float | None = None,
                 category: str = "", user: str = "", q: str = "", limit: int = 200, offset: int = 0,
                 ctx=need("playback.view")):
    scope, args = _scope(ctx)
    sql = "FROM markers WHERE 1=1" + scope
    if camera_id:
        sql += " AND camera_id = ?"
        args.append(camera_id)
    ids = [int(x) for x in cameras.split(",") if x.strip().isdigit()][:200]
    if ids:
        sql += f" AND camera_id IN ({','.join('?' * len(ids))})"
        args += ids
    if since is not None:
        sql += " AND ts >= ?"
        args.append(since)
    if until is not None:
        sql += " AND ts <= ?"
        args.append(until)
    if category:
        sql += " AND category = ?"
        args.append(category)
    if user:
        sql += " AND username = ?"
        args.append(user)
    if q.strip():
        sql += " AND (title LIKE ? OR description LIKE ? OR camera_name LIKE ?)"
        args += [f"%{q.strip()}%"] * 3
    total = db.one("SELECT COUNT(*) AS n " + sql, tuple(args))["n"]
    rows = db.query("SELECT * " + sql + " ORDER BY ts DESC LIMIT ? OFFSET ?",
                    (*args, max(1, min(limit, MAX_PAGE)), max(0, offset)))
    ops = db.query("SELECT DISTINCT username, operator_name FROM markers WHERE 1=1" + scope + " ORDER BY username",
                   tuple(_scope(ctx)[1]))
    return {"rows": [_out(r, ctx) for r in rows], "total": total, "operators": ops,
            "categories": [{"id": k, "name": v} for k, v in CATEGORIES.items()]}


@router.get("/api/markers/{mid}")
def get_marker(mid: str, ctx=need("playback.view")):
    return _out(_get(mid, ctx), ctx)


def _may_edit(row: dict, ctx):
    if row["user_id"] != ctx.user.get("id") and not ctx.can("markers.manage"):
        raise HTTPException(403, "Só quem criou o marcador (ou um supervisor) pode alterá-lo")


@router.patch("/api/markers/{mid}")
def edit_marker(mid: str, body: MarkerEdit, ctx=need("playback.view")):
    row = _get(mid, ctx)
    _may_edit(row, ctx)
    title, description, category = _clean(body.title, body.description, body.category)
    sets, args = ["updated_at = ?"], [time.time()]
    for col, val in (("title", title), ("description", description), ("category", category)):
        if val is not None:
            sets.append(f"{col} = ?")
            args.append(val)
    if body.keep is not None and row["source"] == "local":
        sets.append("keep = ?")
        args.append(int(body.keep))
    db.execute(f"UPDATE markers SET {', '.join(sets)} WHERE id = ?", (*args, mid))
    auditoria.log_action(ctx, "marcador_alterado", row["camera_name"], {"id": mid})
    return _out(db.one("SELECT * FROM markers WHERE id = ?", (mid,)), ctx)


@router.delete("/api/markers/{mid}")
def delete_marker(mid: str, ctx=need("playback.view")):
    row = _get(mid, ctx)
    _may_edit(row, ctx)
    db.execute("DELETE FROM markers WHERE id = ?", (mid,))
    auditoria.log_action(ctx, "marcador_excluido", row["camera_name"], {"id": mid, "titulo": row["title"]})
    return {"ok": True}
