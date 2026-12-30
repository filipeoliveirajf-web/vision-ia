"""Face API: rotas do Vision Face.

Toda rota exige login, permissão e o recurso da licença; toda consulta é filtrada pela empresa do
usuário e, em correspondências, pelas câmeras que ele pode ver. Consultas à base e buscas são auditadas.
Nenhuma rota devolve assinatura facial (template).
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import time
import zipfile
from datetime import datetime
from typing import List

import cv2
import numpy as np
import psutil
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from .. import auditoria, config, db, empresas
from ..acesso import need, need_any
from . import ajustes, capturas, cripto, eventos, hardware, lgpd, modelos
from . import licenca as face_lic
from .pipeline import pipeline
from .servico import FaceUnavailable, service

log = logging.getLogger("vms.face")
router = APIRouter()
MAX_PHOTO = 8 * 1024 * 1024


def _lic_error(e: Exception):
    raise HTTPException(402, str(e))


def _cam_names() -> dict[int, str]:
    return {c["id"]: c["name"] for c in db.query("SELECT id, name FROM cameras")}


def _decode(data: bytes) -> np.ndarray:
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "Foto grande demais (máximo 8 MB)")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Arquivo de imagem inválido")
    return img


def _svc():
    try:
        service.ensure()
    except FaceUnavailable as e:
        raise HTTPException(503, f"Reconhecimento facial indisponível: {e}")
    return service


# ====================================================================== painel
@router.get("/api/face/status")
def face_status(ctx=need("face.view")):
    from ..camera import manager

    cams = db.query("SELECT id, name, analytics, company_id FROM cameras WHERE enabled = 1")
    s_, a_ = ctx.camera_sql("id")
    visible = {r["id"] for r in db.query("SELECT id FROM cameras WHERE 1=1" + s_, tuple(a_))}
    enabled = []
    for c in cams:
        a = json.loads(c["analytics"] or "{}")
        if c["id"] in visible and a.get("enabled") and (a.get("face") or {}).get("enabled"):
            enabled.append(c)
    online = sum(1 for c in enabled if (w := manager.get(c["id"])) and w.online)
    day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    ms_, ma_ = ctx.camera_sql()
    cnt = {r["status"]: r["n"] for r in db.query(
        "SELECT status, COUNT(*) AS n FROM face_matches WHERE ts >= ?" + ms_ + " GROUP BY status", (day, *ma_))}
    pend = db.one("SELECT COUNT(*) AS n FROM face_matches WHERE status IN ('pendente','em_analise') AND ts > ?" + ms_,
                  (time.time() - 30 * 86400, *ma_))["n"]
    cs_, ca_ = ctx.company_sql()
    persons = db.one("SELECT COUNT(*) AS n FROM persons WHERE COALESCE(status,'ativo') = 'ativo'" + cs_, tuple(ca_))["n"]
    vm = psutil.virtual_memory()
    caps = db.one("SELECT COUNT(*) AS n FROM face_captures WHERE ts >= ?" + ms_, (day, *ma_))["n"]
    out = {"captures_today": caps, "cameras_enabled": len(enabled), "cameras_online": online, "cameras_offline": len(enabled) - online,
           "persons": persons, "events_today": sum(cnt.values()), "pending": pend,
           "reviewed_today": sum(v for k, v in cnt.items() if k not in ("pendente", "em_analise")),
           "by_status_today": cnt, "pipeline": pipeline.summary(), "service": service.status(),
           "cpu": psutil.cpu_percent(interval=None), "ram_percent": vm.percent,
           "ram_used_mb": round((vm.total - vm.available) / 1048576), "process_mb": round(
               psutil.Process().memory_info().rss / 1048576), "gpu": hardware.gpu_usage(),
           "license": face_lic.usage(), "reprocess": _reprocess_state}
    return out


@router.get("/api/face/cameras")
def face_cameras(ctx=need("face.view")):
    from ..camera import manager

    s_, a_ = ctx.camera_sql("id")
    out = []
    for c in db.query("SELECT id, name, analytics, enabled FROM cameras WHERE 1=1" + s_ + " ORDER BY name", tuple(a_)):
        a = json.loads(c["analytics"] or "{}")
        f = ajustes.camera_cfg(a.get("face"))
        w = manager.get(c["id"])
        st = pipeline.camera_status(c["id"]) if f["enabled"] and a.get("enabled") else {"status": "desligado"}
        out.append({"id": c["id"], "name": c["name"], "online": bool(w and w.online),
                    "resolution": list(w.frame.shape[1::-1]) if w is not None and w.frame is not None else None,
                    "fps": round(w.fps, 1) if w else 0, "codec": getattr(w, "codec", None) if w else None,
                    "analytics": bool(a.get("enabled")), "face": f, "licensed": face_lic.camera_allowed(c["id"]),
                    "backend": service.choice.backend if service.choice else None, **{"analysis": st}})
    return out


@router.get("/api/face/live/{cid}")
def face_live(cid: int, ctx=need("face.view")):
    ctx.check_camera(cid)
    return {"boxes": pipeline.overlay(cid), "status": pipeline.camera_status(cid)}


# ====================================================================== configurações e hardware
class SettingsIn(BaseModel):
    data: dict


@router.get("/api/face/settings")
def settings_get(ctx=need("face.config")):
    return {"settings": ajustes.get(force=True), "defaults": ajustes.DEFAULTS, "threshold": ajustes.threshold(),
            "models": modelos.listing(), "families": modelos.FAMILIES, "backends": hardware.backends(),
            "editable": ctx.superadmin or ctx.can("settings.manage")}


@router.put("/api/face/settings")
def settings_put(body: SettingsIn, ctx=need("face.config", "settings.manage")):
    old = ajustes.get(force=True)
    try:
        new = ajustes.save({**old, **body.data})
    except (ValueError, modelos.ModelError) as e:
        raise HTTPException(400, str(e))
    changed = {k: new[k] for k in new if new[k] != old.get(k)}
    auditoria.log_action(ctx, "face_configuracao", "servidor", changed)
    if new["recognizer"] != old["recognizer"]:
        start_reprocess(ctx.username)
    pipeline.invalidate_collections()
    return {"settings": new}


@router.get("/api/face/hardware")
def face_hardware(ctx=need("face.config")):
    return {**hardware.diagnose(), "service": service.status()}


@router.post("/api/face/service/reload")
def face_reload(ctx=need("face.config", "settings.manage")):
    service.reset()
    try:
        service.ensure()
    except FaceUnavailable as e:
        raise HTTPException(503, str(e))
    auditoria.log_action(ctx, "face_servico_recarregado", "", {"backend": service.choice.backend})
    return service.status()


# ------------------------------------------------------------------ modelos
@router.get("/api/face/models")
def models_list(ctx=need("face.config")):
    return {"models": modelos.listing(), "active": {"detector": ajustes.get()["detector"],
                                                     "recognizer": ajustes.get()["recognizer"]},
            "reprocess": _reprocess_state}


class ModelIn(BaseModel):
    file: str
    kind: str
    family: str
    name: str = ""
    version: str = ""
    license: str
    origin: str
    commercial_declared: bool = False
    threshold: float | None = None
    notes: str = ""


@router.post("/api/face/models")
def models_register(body: ModelIn, ctx=need("face.config", "settings.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador registra modelos")
    try:
        spec = modelos.register(body.file, body.kind, body.family, body.name, body.version, body.license, body.origin,
                                body.commercial_declared, ctx.username, body.threshold, body.notes)
    except modelos.ModelError as e:
        raise HTTPException(400, str(e))
    auditoria.log_action(ctx, "face_modelo_registrado", body.file,
                         {"licenca": body.license, "origem": body.origin, "sha256": spec["sha256"],
                          "declarou_licenca_comercial": body.commercial_declared})
    return spec


_reprocess_state: dict = {"running": False, "done": 0, "total": 0, "errors": 0, "model": "", "finished": None}


def reprocess_templates(username: str | None = None) -> dict:
    """Gera os templates do modelo atual a partir das fotos de referência (troca de modelo/atualização)."""
    st = _reprocess_state
    model = ajustes.get()["recognizer"]
    st.update(running=True, done=0, errors=0, model=model, finished=None)
    try:
        svc = service
        svc.ensure()
        persons = db.query("SELECT DISTINCT person_id FROM face_embeddings WHERE photo IS NOT NULL")
        st["total"] = len(persons)
        for p in persons:
            pid = p["person_id"]
            have = db.one("SELECT COUNT(*) AS n FROM face_embeddings WHERE person_id = ? AND model = ?", (pid, model))["n"]
            if have:
                db.execute("DELETE FROM face_embeddings WHERE person_id = ? AND model != ?", (pid, model))
                st["done"] += 1
                continue
            ok = False
            for r in db.query("SELECT DISTINCT photo FROM face_embeddings WHERE person_id = ? AND photo IS NOT NULL",
                              (pid,)):
                try:
                    blob = (config.FACES_DIR / r["photo"]).read_bytes()
                    img = cv2.imdecode(np.frombuffer(cripto.open_image(blob), np.uint8), cv2.IMREAD_COLOR)
                    res = svc.analyze(img, min_face_px=24, only_best=True, embed=False)
                    if not res:
                        continue
                    a = res[0]
                    emb = svc.embed(a.aligned)
                    db.execute("INSERT INTO face_embeddings (person_id, model, embedding, photo, created_at, model_version, "
                               "quality, key_version) VALUES (?,?,?,?,?,?,?,?)",
                               (pid, model, cripto.seal_template(emb, model), r["photo"], time.time(),
                                svc.model_version, a.quality.score, cripto.current_version()))
                    ok = True
                except Exception:  # noqa: BLE001
                    log.exception("reprocessamento facial: pessoa %s", pid)
            if ok:
                db.execute("DELETE FROM face_embeddings WHERE person_id = ? AND model != ?", (pid, model))
                lgpd.history(pid, None, username, "reprocessado", {"modelo": model})
            else:
                st["errors"] += 1
            st["done"] += 1
        svc.reload_gallery()
    except FaceUnavailable as e:
        st["error"] = str(e)
    finally:
        st.update(running=False, finished=time.time())
    return dict(st)


def start_reprocess(username: str | None = None):
    if _reprocess_state["running"]:
        return
    threading.Thread(target=reprocess_templates, args=(username,), daemon=True, name="face-reprocessar").start()


@router.post("/api/face/models/reprocess")
def models_reprocess(ctx=need("face.config", "settings.manage")):
    start_reprocess(ctx.username)
    auditoria.log_action(ctx, "face_reprocessamento", ajustes.get()["recognizer"])
    return _reprocess_state


# ------------------------------------------------------------------ chaves
def _reencrypt_all() -> dict:
    n_t = n_m = n_p = 0
    for r in db.query("SELECT id, model, embedding FROM face_embeddings"):
        v = cripto.open_template(r["embedding"], r["model"])
        db.execute("UPDATE face_embeddings SET embedding = ?, key_version = ? WHERE id = ?",
                   (cripto.seal_template(v, r["model"]), cripto.current_version(), r["id"]))
        n_t += 1
    for r in db.query("SELECT id, model, template FROM face_matches WHERE template IS NOT NULL"):
        try:
            v = cripto.open_template(r["template"], r["model"])
        except cripto.CryptoError:
            db.execute("UPDATE face_matches SET template = NULL WHERE id = ?", (r["id"],))
            continue
        db.execute("UPDATE face_matches SET template = ? WHERE id = ?", (cripto.seal_template(v, r["model"]), r["id"]))
        n_m += 1
    for f in config.FACES_DIR.glob("*.jpg"):
        blob = f.read_bytes()
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(cripto.seal_image(cripto.open_image(blob)))
        tmp.replace(f)
        n_p += 1
    return {"templates": n_t, "correspondencias": n_m, "fotos": n_p, "capturas": capturas.reencrypt()}


@router.post("/api/face/keys/rotate")
def keys_rotate(ctx=need("face.config", "settings.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador troca as chaves")
    res = cripto.rotate(_reencrypt_all)
    service.reload_gallery()
    auditoria.log_action(ctx, "face_chave_rotacionada", f"versão {res['version']}", res)
    return res


@router.get("/api/face/keys")
def keys_info(ctx=need("face.config")):
    return {"current": cripto.current_version(), "versions": cripto.key_versions(),
            "algorithm": "AES-256-GCM (chave facial cifrada pela chave mestra da instalação)"}


# ====================================================================== pessoas
def _person_out(p: dict, with_photos: bool = True) -> dict:
    p = dict(p)
    p["collections"] = [r["collection_id"] for r in db.query(
        "SELECT collection_id FROM face_collection_members WHERE person_id = ?", (p["id"],))]
    if with_photos:
        p["photos"] = [{"id": r["id"], "quality": r["quality"], "created_at": r["created_at"], "model": r["model"]}
                       for r in db.query("SELECT id, quality, created_at, model FROM face_embeddings WHERE person_id = ? "
                                         "AND photo IS NOT NULL ORDER BY id", (p["id"],))]
    p["display"] = eventos.display_name(p)
    return p


def _person(ctx, pid: int) -> dict:
    p = db.one("SELECT * FROM persons WHERE id = ?", (pid,))
    if not p:
        raise HTTPException(404, "Cadastro não encontrado")
    ctx.own_company(p["company_id"])
    return p


@router.get("/api/persons")
def persons_list(q: str = "", collection: int | None = None, status: str = "", list_: str = "",
                 ctx=need("face.database")):
    s_, a_ = ctx.company_sql()
    sql, args = "SELECT * FROM persons WHERE 1=1" + s_, list(a_)
    if q:
        sql += " AND (name LIKE ? OR code LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    if status:
        sql += " AND COALESCE(status,'ativo') = ?"
        args.append(status)
    if list_:
        sql += " AND list = ?"
        args.append(list_)
    if collection:
        sql += " AND id IN (SELECT person_id FROM face_collection_members WHERE collection_id = ?)"
        args.append(collection)
    rows = db.query(sql + " ORDER BY COALESCE(name, code) LIMIT 2000", tuple(args))
    auditoria.log_action(ctx, "face_consulta", "cadastro de pessoas", {"filtro": q, "itens": len(rows)})
    return [_person_out(p) for p in rows]


@router.get("/api/persons/{pid}")
def person_get(pid: int, ctx=need("face.database")):
    p = _person(ctx, pid)
    auditoria.log_action(ctx, "face_consulta", f"cadastro {pid}")
    out = _person_out(p)
    out["history"] = db.query("SELECT ts, username, action, details FROM face_person_history WHERE person_id = ? "
                              "ORDER BY ts DESC LIMIT 200", (pid,))
    return out


def _check_list(value: str) -> str:
    if value not in eventos.LISTS:
        raise HTTPException(400, "Categoria inválida: use liberado, suspeito ou bloqueado")
    return value


def _enroll(person_id: int, image: np.ndarray, username: str | None) -> dict:
    svc = _svc()
    res = svc.analyze(image, min_face_px=48, only_best=True, embed=False)
    if not res:
        raise HTTPException(400, "Nenhum rosto encontrado na foto")
    a = res[0]
    if not a.quality.ok:
        raise HTTPException(400, "Foto recusada pela avaliação de qualidade: " + "; ".join(a.quality.reasons))
    emb = svc.embed(a.aligned)
    name = f"{person_id}_{int(time.time() * 1000)}.jpg"
    x1, y1, x2, y2 = a.face.box.astype(int)
    m = int((x2 - x1) * 0.35)
    crop = image[max(0, y1 - m): y2 + m, max(0, x1 - m): x2 + m]
    ok, jpg = cv2.imencode(".jpg", crop if crop.size else a.aligned, [cv2.IMWRITE_JPEG_QUALITY, 90])
    (config.FACES_DIR / name).write_bytes(cripto.seal_image(jpg.tobytes()))
    tid = db.execute("INSERT INTO face_embeddings (person_id, model, embedding, photo, created_at, model_version, quality, "
                     "key_version) VALUES (?,?,?,?,?,?,?,?)",
                     (person_id, svc.model, cripto.seal_template(emb, svc.model), name, time.time(), svc.model_version,
                      a.quality.score, cripto.current_version()))
    return {"id": tid, "quality": a.quality.as_dict()}


def _day(s: str) -> float:
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").timestamp()
    except ValueError:
        raise HTTPException(400, "Data inválida (use AAAA-MM-DD)")


def _parse_date(s: str) -> float | None:
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(hour=23, minute=59).timestamp()
    except ValueError:
        raise HTTPException(400, "Data de validade inválida (use AAAA-MM-DD)")


def _set_collections(ctx, pid: int, ids: list[int], company: int | None):
    valid = {r["id"] for r in db.query("SELECT id FROM face_collections WHERE company_id IS ? OR company_id = ?",
                                       (company, company))}
    bad = [i for i in ids if i not in valid]
    if bad:
        raise HTTPException(400, "Coleção inválida para esta empresa")
    with db.transaction() as c:
        c.execute("DELETE FROM face_collection_members WHERE person_id = ?", (pid,))
        for i in ids:
            c.execute("INSERT INTO face_collection_members (collection_id, person_id) VALUES (?,?)", (i, pid))


def _ids(raw: str) -> list[int]:
    try:
        return [int(x) for x in raw.split(",") if x.strip()] if raw else []
    except ValueError:
        raise HTTPException(400, "Lista de coleções inválida")


@router.post("/api/persons")
async def person_create(name: str = Form(""), code: str = Form(""), list: str = Form("conhecido"),
                        notes: str = Form(""), legal_basis: str = Form(""), purpose: str = Form(""),
                        consent: bool = Form(False), consent_ref: str = Form(""), responsible: str = Form(""),
                        expires: str = Form(""), collections: str = Form(""),
                        photos: list[UploadFile] = File(...), ctx=need("face.manage")):
    try:
        face_lic.check_enroll()
    except face_lic.FaceLicenseError as e:
        _lic_error(e)
    if not (name.strip() or code.strip()):
        raise HTTPException(400, "Informe o nome ou um código autorizado")
    _check_list(list)
    company = ctx.new_company_id()
    pol = empresas.face_policy(company)
    if not (pol.get("finalidade") and pol.get("base_legal")):
        raise HTTPException(400, "Registre antes a finalidade e a base legal do reconhecimento facial "
                                 "(Reconhecimento Facial → LGPD)")
    purpose, legal_basis = purpose.strip() or pol.get("finalidade"), legal_basis.strip() or pol.get("base_legal")
    if not purpose or not legal_basis:
        raise HTTPException(400, "Cadastro sem finalidade e base legal documentadas não é permitido")
    exp = _parse_date(expires)
    days = int(pol.get("retencao_cadastro_dias") or 0)
    if exp is None and days:
        exp = time.time() + days * 86400
    coll_ids = _ids(collections)
    images = [_decode(await f.read()) for f in photos[:10]]
    now = time.time()
    pid = db.execute("INSERT INTO persons (name, code, list, notes, created_at, company_id, legal_basis, purpose, consent, "
                     "consent_ref, responsible, expires_at, status, created_by, updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'ativo', ?, ?)",
                     (name.strip() or None, code.strip() or None, list, notes, now, company, legal_basis, purpose,
                      int(consent), consent_ref or None, responsible or ctx.username, exp, ctx.username, now))
    errors, ok = [], 0
    for i, img in enumerate(images):
        try:
            await asyncio.to_thread(_enroll, pid, img, ctx.username)
            ok += 1
        except HTTPException as e:
            errors.append(f"foto {i + 1}: {e.detail}")
    if not ok:
        db.execute("DELETE FROM persons WHERE id = ?", (pid,))
        raise HTTPException(400, "; ".join(errors) or "Nenhuma foto válida")
    if coll_ids:
        _set_collections(ctx, pid, coll_ids, company)
    lgpd.history(pid, company, ctx.username, "criado", {"lista": list, "fotos": ok, "colecoes": coll_ids,
                                                        "finalidade": purpose, "base_legal": legal_basis})
    auditoria.log_action(ctx, "pessoa_criada", name or code, {"id": pid, "lista": list, "fotos": ok})
    service.reload_gallery()
    return {**_person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,))), "errors": errors}


class PersonUpdate(BaseModel):
    name: str | None = None
    code: str | None = None
    list: str = "conhecido"
    notes: str = ""
    purpose: str | None = None
    legal_basis: str | None = None
    responsible: str | None = None
    consent: bool | None = None
    consent_ref: str | None = None
    expires: str | None = None
    status: str | None = None
    collections: List[int] | None = None


@router.put("/api/persons/{pid}")
def person_update(pid: int, body: PersonUpdate, ctx=need("face.manage")):
    p = _person(ctx, pid)
    changes = {}
    _check_list(body.list)
    fields = {"name": body.name, "code": body.code, "list": body.list, "notes": body.notes, "purpose": body.purpose,
              "legal_basis": body.legal_basis, "responsible": body.responsible, "consent_ref": body.consent_ref}
    for k, v in fields.items():
        if v is not None and v != p.get(k):
            changes[k] = v
    if body.consent is not None and int(body.consent) != p.get("consent"):
        changes["consent"] = int(body.consent)
    if body.expires is not None:
        exp = _parse_date(body.expires)
        if exp != p.get("expires_at"):
            changes["expires_at"] = exp
    if body.status is not None:
        if body.status not in ("ativo", "inativo"):
            raise HTTPException(400, "Status inválido")
        if body.status != p.get("status"):
            changes["status"] = body.status
    name = changes.get("name", p.get("name"))
    code = changes.get("code", p.get("code"))
    if not ((name or "").strip() or (code or "").strip()):
        raise HTTPException(400, "Informe o nome ou um código autorizado")
    if not (changes.get("purpose", p.get("purpose")) and changes.get("legal_basis", p.get("legal_basis"))):
        raise HTTPException(400, "Finalidade e base legal são obrigatórias")
    if changes:
        changes["updated_at"] = time.time()
        db.execute(f"UPDATE persons SET {', '.join(k + ' = ?' for k in changes)} WHERE id = ?", (*changes.values(), pid))
    if body.collections is not None:
        _set_collections(ctx, pid, body.collections, p["company_id"])
        changes["colecoes"] = body.collections
    lgpd.history(pid, p["company_id"], ctx.username, "alterado",
                 {k: v for k, v in changes.items() if k != "updated_at"})
    auditoria.log_action(ctx, "pessoa_alterada", name or code, {"id": pid, "campos": sorted(changes)})
    service.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@router.post("/api/persons/{pid}/photos")
async def person_photo_add(pid: int, photo: UploadFile = File(...), replace: int | None = Form(None),
                           ctx=need("face.manage")):
    p = _person(ctx, pid)
    res = await asyncio.to_thread(_enroll, pid, _decode(await photo.read()), ctx.username)
    if replace:
        old = db.one("SELECT id, photo FROM face_embeddings WHERE id = ? AND person_id = ?", (replace, pid))
        if old:
            lgpd._unlink(old["photo"])
            db.execute("DELETE FROM face_embeddings WHERE id = ?", (old["id"],))
    lgpd.history(pid, p["company_id"], ctx.username, "foto_substituida" if replace else "foto_adicionada",
                 {"qualidade": res["quality"]["score"]})
    auditoria.log_action(ctx, "pessoa_alterada", str(pid), {"foto": "substituída" if replace else "adicionada"})
    service.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@router.delete("/api/persons/{pid}/photos/{tid}")
def person_photo_delete(pid: int, tid: int, ctx=need("face.manage")):
    p = _person(ctx, pid)
    n = db.one("SELECT COUNT(*) AS n FROM face_embeddings WHERE person_id = ?", (pid,))["n"]
    old = db.one("SELECT id, photo FROM face_embeddings WHERE id = ? AND person_id = ?", (tid, pid))
    if not old:
        raise HTTPException(404)
    if n <= 1:
        raise HTTPException(400, "O cadastro precisa de ao menos uma foto (para remover tudo, exclua o cadastro)")
    lgpd._unlink(old["photo"])
    db.execute("DELETE FROM face_embeddings WHERE id = ?", (tid,))
    lgpd.history(pid, p["company_id"], ctx.username, "foto_removida", {})
    auditoria.log_action(ctx, "pessoa_alterada", str(pid), {"foto": "removida"})
    service.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@router.post("/api/persons/from-event/{eid}")
async def person_from_event(eid: int, name: str = Form(...), list: str = Form("conhecido"), purpose: str = Form(""),
                            ctx=need("face.manage")):
    """Cadastro manual a partir da foto de UM evento (nunca importação automática das gravações)."""
    from ..acesso import event_scope

    try:
        face_lic.check_enroll()
    except face_lic.FaceLicenseError as e:
        _lic_error(e)
    s_, a_ = event_scope(ctx)
    e = db.one("SELECT * FROM events WHERE id = ?" + s_, (eid, *a_))
    if not e or not e["snapshot"]:
        raise HTTPException(404, "Evento sem foto")
    company = e.get("company_id") or ctx.new_company_id()
    pol = empresas.face_policy(company)
    if not (pol.get("finalidade") and pol.get("base_legal")):
        raise HTTPException(400, "Registre antes a finalidade e a base legal (Reconhecimento Facial → LGPD)")
    img = cv2.imread(str(config.SNAPSHOTS_DIR / e["snapshot"]))
    if img is None:
        raise HTTPException(404, "Foto do evento indisponível")
    p = await _person_from_image(ctx, img, company, pol, name, list, purpose, f"evento {eid}")
    auditoria.log_action(ctx, "pessoa_criada", name, {"id": p["id"], "evento": eid})
    return p


async def _person_from_image(ctx, img: np.ndarray, company: int, pol: dict, name: str, list_: str, purpose: str,
                             origin: str) -> dict:
    """Cadastra uma pessoa com uma foto escolhida pelo operador (evento ou captura)."""
    _check_list(list_)
    now = time.time()
    days = int(pol.get("retencao_cadastro_dias") or 0)
    pid = db.execute("INSERT INTO persons (name, list, notes, created_at, company_id, legal_basis, purpose, status, "
                     "created_by, responsible, updated_at, expires_at) VALUES (?,?,?,?,?,?,?, 'ativo', ?, ?, ?, ?)",
                     (name, list_, f"Cadastrado a partir de: {origin}", now, company, pol.get("base_legal"),
                      purpose or pol.get("finalidade"), ctx.username, ctx.username, now,
                      now + days * 86400 if days else None))
    try:
        await asyncio.to_thread(_enroll, pid, img, ctx.username)
    except HTTPException:
        db.execute("DELETE FROM persons WHERE id = ?", (pid,))
        raise
    lgpd.history(pid, company, ctx.username, "criado", {"origem": origin})
    service.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@router.delete("/api/persons/{pid}")
def person_delete(pid: int, ocorrencias: bool = False, ctx=need("face.manage")):
    p = _person(ctx, pid)
    res = lgpd.delete_person(pid, ocorrencias)
    lgpd.history(pid, p["company_id"], ctx.username, "excluido", res)
    auditoria.log_action(ctx, "pessoa_excluida", p["name"] or p["code"] or str(pid), {"id": pid, **res})
    return {"ok": True, **res}


_photo_seen: dict[tuple, float] = {}


def _photo_response(ctx, tid: int) -> Response:
    r = db.one("SELECT e.photo, e.person_id, p.company_id FROM face_embeddings e JOIN persons p ON p.id = e.person_id "
               "WHERE e.id = ?", (tid,))
    if not r or not r["photo"]:
        raise HTTPException(404)
    ctx.own_company(r["company_id"])
    try:
        data = cripto.open_image((config.FACES_DIR / r["photo"]).read_bytes())
    except (OSError, cripto.CryptoError):
        raise HTTPException(404)
    # Acesso à foto biométrica fica na auditoria (uma linha por usuário e foto a cada 10 min)
    now, key = time.time(), (ctx.username, tid)
    if now - _photo_seen.get(key, 0) > 600:
        if len(_photo_seen) > 5000:
            _photo_seen.clear()
        _photo_seen[key] = now
        auditoria.log_action(ctx, "face_foto_vista", f"cadastro {r['person_id']}", {"foto": tid})
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.get("/api/face/photos/{tid}")
def face_photo(tid: int, ctx=need("face.database")):
    return _photo_response(ctx, tid)


@router.get("/api/face/matches/{mid}/reference")
def match_reference(mid: int, ctx=need_any("face.validate", "face.database")):
    """Foto de referência da pessoa da correspondência (para o revisor comparar com a evidência)."""
    m = _match(ctx, mid)
    if not m["person_id"]:
        raise HTTPException(404)
    r = db.one("SELECT id FROM face_embeddings WHERE person_id = ? AND photo IS NOT NULL ORDER BY quality DESC LIMIT 1",
               (m["person_id"],))
    if not r:
        raise HTTPException(404)
    return _photo_response(ctx, r["id"])


@router.get("/media/faces/{name}")
def face_file_legacy(name: str, ctx=need("face.database")):
    r = db.one("SELECT id FROM face_embeddings WHERE photo = ?", (name,))
    if not r:
        raise HTTPException(404)
    return _photo_response(ctx, r["id"])


@router.get("/api/persons/{pid}/export")
def person_export(pid: int, ctx=need("face.manage")):
    """Dados do titular (LGPD, art. 18): cadastro, histórico, fotos e ocorrências em um ZIP."""
    p = _person(ctx, pid)
    buf = io.BytesIO()
    names = _cam_names()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("cadastro.json", json.dumps(_person_out(p, with_photos=False), ensure_ascii=False, indent=2,
                                               default=str))
        z.writestr("historico.json", json.dumps(db.query(
            "SELECT ts, username, action, details FROM face_person_history WHERE person_id = ? ORDER BY ts", (pid,)),
            ensure_ascii=False, indent=2))
        for r in db.query("SELECT photo FROM face_embeddings WHERE person_id = ? AND photo IS NOT NULL", (pid,)):
            f = config.FACES_DIR / r["photo"]
            if f.exists():
                try:
                    z.writestr(f"fotos/{r['photo']}", cripto.open_image(f.read_bytes()))
                except cripto.CryptoError:
                    pass
        occ = db.query("SELECT id, ts, camera_id, kind, similarity, status, operator, reviewed_ts, model, model_version "
                       "FROM face_matches WHERE person_id = ? ORDER BY ts", (pid,))
        z.writestr("ocorrencias.json", json.dumps(
            [{**o, "hora": datetime.fromtimestamp(o["ts"]).strftime("%d/%m/%Y %H:%M:%S"),
              "camera": names.get(o["camera_id"])} for o in occ], ensure_ascii=False, indent=2, default=str))
        caps = db.query("SELECT id, ts, last_ts, camera_id, similarity, status, photo FROM face_captures "
                        "WHERE person_id = ? AND status != 'descartado' ORDER BY ts", (pid,))
        z.writestr("capturas.json", json.dumps(
            [{**{k: v for k, v in c.items() if k != "photo"},
              "hora": datetime.fromtimestamp(c["ts"]).strftime("%d/%m/%Y %H:%M:%S"),
              "camera": names.get(c["camera_id"])} for c in caps], ensure_ascii=False, indent=2, default=str))
        for c in caps:
            if data := capturas.read_photo(c["photo"]):
                z.writestr(f"capturas/{c['id']}.jpg", data)
        z.writestr("LEIA-ME.txt", "Exportação de dados pessoais do titular gerada pelo Vision IA.\r\n"
                                  "A assinatura facial (vetor numérico) não é exportada: ela só tem uso dentro do sistema.\r\n"
                                  f"Gerado em {datetime.now():%d/%m/%Y %H:%M} por {ctx.username}.\r\n")
    lgpd.history(pid, p["company_id"], ctx.username, "exportado", {})
    auditoria.log_action(ctx, "face_exportacao", p["name"] or p["code"] or str(pid), {"id": pid})
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="titular_{pid}.zip"'})


@router.get("/api/persons/{pid}/timeline")
def person_timeline(pid: int, days: int = 30, ctx=need("face.database")):
    """Trajeto da pessoa pelas câmeras (correspondências não descartadas), recurso Face Tracking."""
    if not face_lic.feature_ok("TRACKING", ctx.company_id):
        raise HTTPException(402, "Recurso Face Tracking não licenciado")
    _person(ctx, pid)
    s_, a_ = ctx.camera_sql()
    rows = db.query("SELECT id, ts, camera_id, similarity, status FROM face_matches WHERE person_id = ? AND ts > ? "
                    "AND status != 'nao_correspondente'" + s_ + " ORDER BY ts DESC LIMIT 500",
                    (pid, time.time() - max(1, min(days, 365)) * 86400, *a_))
    names = _cam_names()
    for r in rows:
        r["camera"] = names.get(r["camera_id"], "")
    auditoria.log_action(ctx, "face_consulta", f"trajeto do cadastro {pid}", {"itens": len(rows)})
    return rows


# ====================================================================== coleções
class CollectionIn(BaseModel):
    name: str
    purpose: str
    legal_basis: str
    priority: str = "media"
    alert: bool = True
    cameras: list[int] = []
    retention_days: int | None = None
    active: bool = True


@router.get("/api/face/collections")
def collections_list(ctx=need_any("face.database", "face.config", "face.validate")):
    s_, a_ = ctx.company_sql()
    rows = db.query("SELECT c.*, (SELECT COUNT(*) FROM face_collection_members m WHERE m.collection_id = c.id) AS persons "
                    "FROM face_collections c WHERE 1=1" + s_ + " ORDER BY name", tuple(a_))
    for r in rows:
        r["cameras"] = json.loads(r["cameras"] or "[]")
    return rows


def _coll_check(body: CollectionIn, ctx):
    if not body.name.strip() or not body.purpose.strip() or not body.legal_basis.strip():
        raise HTTPException(400, "Nome, finalidade e base legal são obrigatórios")
    if body.priority not in eventos.PRIORITY_RANK:
        raise HTTPException(400, "Prioridade inválida")
    for cid in body.cameras:
        ctx.check_camera(cid)


@router.post("/api/face/collections")
def collection_create(body: CollectionIn, ctx=need("face.manage")):
    _coll_check(body, ctx)
    cid = db.execute("INSERT INTO face_collections (company_id, name, purpose, legal_basis, priority, alert, cameras, "
                     "retention_days, active, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (ctx.new_company_id(), body.name.strip(), body.purpose.strip(), body.legal_basis.strip(),
                      body.priority, int(body.alert), json.dumps(body.cameras), body.retention_days, int(body.active),
                      ctx.username, time.time()))
    auditoria.log_action(ctx, "face_colecao_criada", body.name, body.model_dump())
    pipeline.invalidate_collections()
    service.reload_gallery()
    return {"id": cid}


def _collection(ctx, cid: int) -> dict:
    c = db.one("SELECT * FROM face_collections WHERE id = ?", (cid,))
    if not c:
        raise HTTPException(404, "Coleção não encontrada")
    ctx.own_company(c["company_id"])
    return c


@router.put("/api/face/collections/{cid}")
def collection_update(cid: int, body: CollectionIn, ctx=need("face.manage")):
    _collection(ctx, cid)
    _coll_check(body, ctx)
    db.execute("UPDATE face_collections SET name=?, purpose=?, legal_basis=?, priority=?, alert=?, cameras=?, "
               "retention_days=?, active=? WHERE id=?",
               (body.name.strip(), body.purpose.strip(), body.legal_basis.strip(), body.priority, int(body.alert),
                json.dumps(body.cameras), body.retention_days, int(body.active), cid))
    auditoria.log_action(ctx, "face_colecao_alterada", body.name, body.model_dump())
    pipeline.invalidate_collections()
    service.reload_gallery()
    return {"ok": True}


@router.delete("/api/face/collections/{cid}")
def collection_delete(cid: int, ctx=need("face.manage")):
    c = _collection(ctx, cid)
    db.execute("DELETE FROM face_collection_members WHERE collection_id = ?", (cid,))
    db.execute("DELETE FROM face_collections WHERE id = ?", (cid,))
    auditoria.log_action(ctx, "face_colecao_excluida", c["name"], {"id": cid})
    pipeline.invalidate_collections()
    service.reload_gallery()
    return {"ok": True}


# ====================================================================== correspondências e revisão
def _match(ctx, mid: int) -> dict:
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    m = db.one("SELECT * FROM face_matches WHERE id = ?" + s_ + cs_, (mid, *a_, *ca_))
    if not m:
        raise HTTPException(404, "Correspondência não encontrada")
    return m


def _match_out(m: dict, names: dict, persons: dict) -> dict:
    m = {k: v for k, v in m.items() if k != "template"}
    m["camera"] = names.get(m["camera_id"], "")
    p = persons.get(m["person_id"])
    m["person"] = eventos.display_name(p) if p else (None if m["kind"] == "desconhecido" else "(cadastro eliminado)")
    m["person_list"] = p.get("list") if p else None
    m["quality"] = json.loads(m["quality"] or "{}")
    m["candidates"] = [{**c, "person": eventos.display_name(persons.get(c["person_id"]))}
                       for c in json.loads(m["candidates"] or "[]")]
    m["status_name"] = eventos.STATUSES.get(m["status"], m["status"])
    return m


@router.get("/api/face/matches")
def matches_list(start: str = "", end: str = "", camera: int | None = None, person: int | None = None,
                 status: str = "", operator: str = "", collection: int | None = None, kind: str = "",
                 limit: int = 200, offset: int = 0, ctx=need("face.view")):
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    sql, args = "SELECT * FROM face_matches WHERE 1=1" + s_ + cs_, [*a_, *ca_]
    if start:
        sql += " AND ts >= ?"
        args.append(_day(start))
    if end:
        sql += " AND ts < ?"
        args.append(_day(end) + 86400)
    for col, val in (("camera_id", camera), ("person_id", person), ("collection_id", collection)):
        if val:
            sql += f" AND {col} = ?"
            args.append(val)
    if status:
        sts = [x for x in status.split(",") if x in eventos.STATUSES]
        if sts:
            sql += f" AND status IN ({','.join('?' * len(sts))})"
            args += sts
    if operator:
        sql += " AND operator = ?"
        args.append(operator)
    if kind in ("correspondencia", "desconhecido"):
        sql += " AND kind = ?"
        args.append(kind)
    total = db.one(sql.replace("SELECT *", "SELECT COUNT(*) AS n", 1), tuple(args))["n"]
    rows = db.query(sql + " ORDER BY ts DESC LIMIT ? OFFSET ?", (*args, max(1, min(limit, 1000)), max(0, offset)))
    pids = {r["person_id"] for r in rows if r["person_id"]} | {
        c["person_id"] for r in rows for c in json.loads(r["candidates"] or "[]")}
    persons = {p["id"]: p for p in db.query(
        f"SELECT id, name, code, list FROM persons WHERE id IN ({','.join('?' * len(pids)) or 'NULL'})", tuple(pids))}
    names = _cam_names()
    auditoria.log_action(ctx, "face_consulta", "correspondências", {"filtro": {
        "inicio": start, "fim": end, "camera": camera, "pessoa": person, "status": status}, "itens": len(rows)})
    return {"total": total, "rows": [_match_out(r, names, persons) for r in rows]}


@router.get("/api/face/matches/{mid}")
def match_get(mid: int, ctx=need("face.view")):
    m = _match(ctx, mid)
    ids = {m["person_id"]} | {c["person_id"] for c in json.loads(m["candidates"] or "[]")}
    persons = {p["id"]: p for p in db.query(
        f"SELECT id, name, code, list FROM persons WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
    out = _match_out(m, _cam_names(), persons)
    if m["event_id"]:
        out["notes"] = db.query("SELECT ts, username, action, text FROM event_notes WHERE event_id = ? ORDER BY ts",
                                (m["event_id"],))
    auditoria.log_action(ctx, "face_consulta", f"correspondência {mid}")
    return out


class ReviewIn(BaseModel):
    status: str
    notes: str = ""


@router.post("/api/face/matches/{mid}/review")
def match_review(mid: int, body: ReviewIn, ctx=need("face.validate")):
    _match(ctx, mid)
    try:
        eventos.review(mid, body.status, ctx, body.notes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    return match_get(mid, ctx)


# ====================================================================== 1:1, 1:N e busca forense
def _probe(svc, img: np.ndarray):
    res = svc.analyze(img, min_face_px=32, only_best=True, embed=False)
    if not res:
        raise HTTPException(400, "Nenhum rosto encontrado na foto")
    a = res[0]
    if not a.quality.ok:
        raise HTTPException(400, "Foto recusada pela avaliação de qualidade: " + "; ".join(a.quality.reasons))
    return a, svc.embed(a.aligned)


@router.post("/api/face/verify")
async def face_verify(person_id: int = Form(...), photo: UploadFile = File(...), reason: str = Form(""),
                      ctx=need("face.verify")):
    if len(reason.strip()) < 10:
        raise HTTPException(400, "Informe o motivo da verificação (mínimo 10 caracteres)")
    p = _person(ctx, person_id)
    svc = _svc()
    a, emb = await asyncio.to_thread(_probe, svc, _decode(await photo.read()))
    sim = svc.gallery().verify(emb, person_id)
    sim = float(sim) if sim is not None else None
    if sim is None:
        raise HTTPException(400, "O cadastro não tem assinatura facial do modelo atual (reprocesse os cadastros)")
    thr = ajustes.threshold()
    auditoria.log_action(ctx, "face_verificacao", f"cadastro {person_id}", {"motivo": reason[:300],
                                                                            "similaridade": round(sim, 3)})
    return {"person_id": person_id, "person": eventos.display_name(p), "similarity": round(sim, 4),
            "threshold": thr, "result": "compativel" if sim >= thr else "nao_compativel",
            "note": "Resultado algorítmico: indica compatibilidade, não confirma identidade.",
            "quality": a.quality.as_dict(), "model": svc.model, "model_version": svc.model_version}


@router.post("/api/face/identify")
async def face_identify(photo: UploadFile = File(...), reason: str = Form(...), collections: str = Form(""),
                        k: int = Form(5), ctx=need("face.forensics")):
    if len(reason.strip()) < 10:
        raise HTTPException(400, "Informe a justificativa da busca (mínimo 10 caracteres)")
    svc = _svc()
    a, emb = await asyncio.to_thread(_probe, svc, _decode(await photo.read()))
    company = ctx.company_id
    cands = svc.gallery().identify(emb, company, _ids(collections) or None, k=max(1, min(k, 20)))
    thr = ajustes.threshold()
    persons = {p["id"]: p for p in db.query(
        f"SELECT * FROM persons WHERE id IN ({','.join('?' * len(cands)) or 'NULL'})", tuple(c.person_id for c in cands))}
    out = [{"person_id": c.person_id, "person": eventos.display_name(persons.get(c.person_id)),
            "list": (persons.get(c.person_id) or {}).get("list"), "similarity": round(float(c.similarity), 4),
            "above_threshold": bool(c.similarity >= thr), "photo": c.template_id} for c in cands]
    auditoria.log_action(ctx, "face_busca_1n", "cadastro", {"motivo": reason[:300], "candidatas": len(out),
                                                            "acima_do_limiar": sum(o["above_threshold"] for o in out)})
    return {"threshold": thr, "candidates": out, "no_match": not any(o["above_threshold"] for o in out),
            "quality": a.quality.as_dict(), "model": svc.model, "model_version": svc.model_version,
            "note": "Candidatas por similaridade. Nenhum resultado confirma identidade sem análise humana."}


def buscar_no_historico(ctx, model: str, emb, start: str = "", end: str = "", camera: int | None = None,
                        limite: int = 100) -> tuple[list[dict], list[dict]]:
    """Busca forense nas correspondências guardadas, nas câmeras que o contexto pode ver. Devolve (analisados,
    resultados). Usada aqui e na busca pedida pela Central (app/busca_central.py)."""
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    sql, args = "SELECT * FROM face_matches WHERE template IS NOT NULL AND model = ?" + s_ + cs_, [model, *a_, *ca_]
    if start:
        sql += " AND ts >= ?"
        args.append(_day(start))
    if end:
        sql += " AND ts < ?"
        args.append(_day(end) + 86400)
    if camera:
        sql += " AND camera_id = ?"
        args.append(camera)
    rows = db.query(sql + " ORDER BY ts DESC LIMIT 20000", tuple(args))
    thr = ajustes.threshold()
    hits = []
    for r in rows:
        try:
            v = cripto.open_template(r["template"], r["model"])
        except cripto.CryptoError:
            continue
        sim = float(v @ emb)
        if sim >= thr * 0.9:
            hits.append((sim, r))
    hits.sort(key=lambda x: -x[0])
    names = _cam_names()
    pids = {r["person_id"] for _, r in hits[:limite] if r["person_id"]}
    persons = {p["id"]: p for p in db.query(
        f"SELECT id, name, code, list FROM persons WHERE id IN ({','.join('?' * len(pids)) or 'NULL'})", tuple(pids))}
    out = [{**_match_out(r, names, persons), "search_similarity": round(sim, 4), "above_threshold": sim >= thr}
           for sim, r in hits[:limite]]
    return rows, out


@router.post("/api/face/forensics")
async def face_forensics(photo: UploadFile = File(...), reason: str = Form(...), start: str = Form(""),
                         end: str = Form(""), camera: int | None = Form(None), ctx=need("face.forensics")):
    """Procura a pessoa da foto nas correspondências e alertas guardados (assinaturas cifradas)."""
    if len(reason.strip()) < 10:
        raise HTTPException(400, "Informe a justificativa da busca (mínimo 10 caracteres)")
    svc = _svc()
    a, emb = await asyncio.to_thread(_probe, svc, _decode(await photo.read()))
    thr = ajustes.threshold()
    rows, out = await asyncio.to_thread(buscar_no_historico, ctx, svc.model, emb, start, end, camera)
    n_caps, caps = await asyncio.to_thread(buscar_nas_capturas, ctx, svc.model, emb, start, end, camera)
    auditoria.log_action(ctx, "face_busca_forense", "histórico", {
        "motivo": reason[:300], "analisados": len(rows), "resultados": len(out), "capturas_analisadas": n_caps,
        "capturas_encontradas": len(caps), "inicio": start, "fim": end, "camera": camera})
    return {"threshold": thr, "searched": len(rows), "results": out, "captures_searched": n_caps, "captures": caps, "quality": a.quality.as_dict(),
            "note": "Resultados por similaridade; confirme cada um pela evidência antes de qualquer conclusão."}


# ====================================================================== capturas (a foto de cada passagem)
def _capture(ctx, cid: int) -> dict:
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    c = db.one("SELECT * FROM face_captures WHERE id = ?" + s_ + cs_, (cid, *a_, *ca_))
    if not c:
        raise HTTPException(404, "Captura não encontrada")
    return c


def _captures_out(rows: list[dict]) -> list[dict]:
    names = _cam_names()
    ids = sorted({r["person_id"] for r in rows if r["person_id"]})
    mids = sorted({r["match_id"] for r in rows if r["match_id"]})
    persons = {p["id"]: p for p in db.query(
        f"SELECT id, name, code, list FROM persons WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", tuple(ids))}
    reviews = {m["id"]: m["status"] for m in db.query(
        f"SELECT id, status FROM face_matches WHERE id IN ({','.join('?' * len(mids)) or 'NULL'})", tuple(mids))}
    out = []
    for r in rows:
        r = {k: v for k, v in r.items() if k not in ("template", "photo", "bytes")}
        r["quality"] = json.loads(r["quality"] or "{}")
        r["photo_ts"] = r["photo_ts"] or r["ts"]
        r["camera"] = names.get(r["camera_id"], "")
        # a conclusão da revisão da ocorrência vale para a captura da mesma passagem
        r["status"] = r["status"] or {"confirmado": "confirmado", "nao_correspondente": "descartado"}.get(
            reviews.get(r["match_id"]), "")
        p = persons.get(r["person_id"]) if r["status"] != "descartado" else None
        r["person"], r["person_list"] = (eventos.display_name(p), p["list"]) if p else (None, None)
        r["status_name"] = capturas.STATUSES[r["status"]]
        out.append(r)
    return out


_CAPTURE_REJECTED = ("(status = 'descartado' OR (status = '' AND COALESCE(match_id, -1) IN "
                     "(SELECT id FROM face_matches WHERE status = 'nao_correspondente')))")
_CAPTURE_KINDS = {"reconhecidas": f" AND person_id IS NOT NULL AND NOT {_CAPTURE_REJECTED}",
                  "sem_cadastro": f" AND comparable = 1 AND (person_id IS NULL OR {_CAPTURE_REJECTED})",
                  "baixa_qualidade": " AND comparable = 0"}


def _low_quality(ctx) -> tuple[str, tuple]:
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    return capturas.LOW_QUALITY + s_ + cs_, (*a_, *ca_)


@router.get("/api/face/captures")
def captures_list(start: str = "", end: str = "", camera: int | None = None, person: int | None = None, kind: str = "",
                  limit: int = 60, offset: int = 0, quiet: bool = False, ctx=need("face.view")):
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    where, args = "WHERE 1=1" + s_ + cs_ + _CAPTURE_KINDS.get(kind, ""), [*a_, *ca_]
    if start:
        where += " AND last_ts >= ?"
        args.append(_day(start))
    if end:
        where += " AND ts < ?"
        args.append(_day(end) + 86400)
    if camera:
        where += " AND camera_id = ?"
        args.append(camera)
    if person:
        where += " AND person_id = ?"
        args.append(person)
    total = db.one(f"SELECT COUNT(*) AS n FROM face_captures {where}", tuple(args))["n"]
    rows = db.query(f"SELECT * FROM face_captures {where} ORDER BY last_ts DESC, id DESC LIMIT ? OFFSET ?",
                    (*args, max(1, min(limit, 200)), max(0, offset)))
    if not quiet:       # quiet: a tela aberta se atualizando sozinha (a consulta já foi registrada)
        auditoria.log_action(ctx, "face_consulta", "capturas", {"filtro": {
            "inicio": start, "fim": end, "camera": camera, "pessoa": person, "tipo": kind}, "itens": len(rows)})
    low_where, low_args = _low_quality(ctx)
    return {"total": total, "rows": _captures_out(rows), "retention_days": capturas.retention_days(
        ctx.company_id or empresas.default_company_id()),
        "low_quality": db.one(f"SELECT COUNT(*) AS n FROM face_captures WHERE {low_where}", low_args)["n"]}


@router.delete("/api/face/captures/low-quality")
def captures_delete_low(ctx=need("face.config")):
    """Apaga as capturas guardadas que não servem para comparar (menos as já conferidas por um operador)."""
    n = capturas.delete(*_low_quality(ctx))
    auditoria.log_action(ctx, "face_captura_excluida", f"{n} capturas sem qualidade para comparar", {"removidas": n})
    return {"removed": n}


@router.get("/api/face/captures/merge")
def captures_merge_status(ctx=need("face.config")):
    return capturas.job


@router.post("/api/face/captures/merge")
def captures_merge(ctx=need("face.config")):
    """Junta as capturas repetidas que já estavam guardadas: fica a melhor foto de cada pessoa por câmera e período."""
    _svc()
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()

    def end(job):
        auditoria.log_action(ctx, "face_capturas_juntadas", f"{job['removed']} de {job['total']} capturas", {
            "analisadas": job["done"], "repetidas_removidas": job["removed"], "erro": job["error"]})
    if not capturas.start_merge("1=1" + s_ + cs_, (*a_, *ca_), end):
        raise HTTPException(409, "As capturas repetidas já estão sendo juntadas")
    return capturas.job


@router.get("/api/face/captures/{cid}")
def capture_get(cid: int, ctx=need("face.view")):
    c = _capture(ctx, cid)
    auditoria.log_action(ctx, "face_captura_vista", f"captura {cid}")
    return _captures_out([c])[0]


@router.get("/api/face/captures/{cid}/photo")
def capture_photo(cid: int, ctx=need("face.view")):
    data = capturas.read_photo(_capture(ctx, cid)["photo"])
    if not data:
        raise HTTPException(404, "Foto da captura indisponível")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


def _capture_image(c: dict) -> np.ndarray:
    data = capturas.read_photo(c["photo"])
    if not data:
        raise HTTPException(404, "Foto da captura indisponível")
    return _decode(data)


def _capture_embedding(svc, c: dict) -> np.ndarray:
    """Assinatura guardada na captura; sem ela (ou de outro modelo), calcula pela foto."""
    if not c["comparable"]:
        raise HTTPException(400, "A qualidade desta foto não permite comparar")
    if c["template"] and c["model"] == svc.model:
        try:
            return cripto.open_template(c["template"], c["model"])
        except cripto.CryptoError:
            pass
    return _probe(svc, _capture_image(c))[1]


class CaptureSearchIn(BaseModel):
    reason: str
    start: str = ""
    end: str = ""
    camera: int | None = None


def _reason(text: str) -> str:
    if len(text.strip()) < 10:
        raise HTTPException(400, "Informe a justificativa da busca (mínimo 10 caracteres)")
    return text.strip()[:300]


@router.post("/api/face/captures/{cid}/compare")
def capture_compare(cid: int, body: CaptureSearchIn, ctx=need("face.forensics")):
    """Compara a captura com as fotos do cadastro (1:N) e devolve as pessoas mais parecidas."""
    reason = _reason(body.reason)
    c = _capture(ctx, cid)
    svc = _svc()
    emb = _capture_embedding(svc, c)
    cands = svc.gallery().identify(emb, c["company_id"] or ctx.company_id, None, k=5)
    thr = ajustes.threshold()
    persons = {p["id"]: p for p in db.query(
        f"SELECT id, name, code, list FROM persons WHERE id IN ({','.join('?' * len(cands)) or 'NULL'})",
        tuple(x.person_id for x in cands))}
    out = [{"person_id": x.person_id, "person": eventos.display_name(persons.get(x.person_id)),
            "list": (persons.get(x.person_id) or {}).get("list"), "similarity": round(float(x.similarity), 4),
            "above_threshold": bool(x.similarity >= thr), "photo": x.template_id} for x in cands]
    auditoria.log_action(ctx, "face_captura_comparada", f"captura {cid}", {
        "motivo": reason, "candidatas": len(out), "acima_do_limiar": sum(o["above_threshold"] for o in out)})
    return {"threshold": thr, "candidates": out, "no_match": not any(o["above_threshold"] for o in out)}


def buscar_nas_capturas(ctx, model: str, emb, start: str = "", end: str = "", camera: int | None = None,
                        ignore: int | None = None, limite: int = 100) -> tuple[int, list[dict]]:
    """Capturas parecidas com o rosto, nas câmeras que o usuário pode ver. Devolve (analisadas, resultados)."""
    s_, a_ = ctx.camera_sql()
    cs_, ca_ = ctx.company_sql()
    where, args = "WHERE template IS NOT NULL AND model = ?" + s_ + cs_, [model, *a_, *ca_]
    if start:
        where += " AND ts >= ?"
        args.append(_day(start))
    if end:
        where += " AND ts < ?"
        args.append(_day(end) + 86400)
    if camera:
        where += " AND camera_id = ?"
        args.append(camera)
    rows = db.query(f"SELECT id, template FROM face_captures {where} ORDER BY ts DESC LIMIT 50000", tuple(args))
    thr = ajustes.threshold()
    hits = {}
    for r in rows:
        if r["id"] == ignore:
            continue
        try:
            sim = float(cripto.open_template(r["template"], model) @ emb)
        except cripto.CryptoError:
            continue
        if sim >= thr * 0.9:
            hits[r["id"]] = sim
    ids = sorted(hits, key=lambda i: -hits[i])[:limite]
    full = {r["id"]: r for r in _captures_out(db.query(
        f"SELECT * FROM face_captures WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", tuple(ids)))}
    return len(rows), [{**full[i], "search_similarity": round(hits[i], 4), "above_threshold": hits[i] >= thr}
                       for i in ids if i in full]


@router.post("/api/face/captures/{cid}/similar")
def capture_similar(cid: int, body: CaptureSearchIn, ctx=need("face.forensics")):
    """Outras passagens da mesma pessoa: compara esta captura com as demais guardadas."""
    reason = _reason(body.reason)
    c = _capture(ctx, cid)
    svc = _svc()
    n, out = buscar_nas_capturas(ctx, svc.model, _capture_embedding(svc, c), body.start, body.end, body.camera, cid)
    auditoria.log_action(ctx, "face_captura_busca", f"captura {cid}", {
        "motivo": reason, "analisados": n, "resultados": len(out), "inicio": body.start, "fim": body.end})
    return {"threshold": ajustes.threshold(), "searched": n, "results": out}


class CaptureReviewIn(BaseModel):
    person_id: int | None = None       # None = não é a pessoa sugerida


@router.post("/api/face/captures/{cid}/review")
def capture_review(cid: int, body: CaptureReviewIn, ctx=need("face.validate")):
    """Decisão do operador: a captura é (ou não é) de alguém do cadastro."""
    c = _capture(ctx, cid)
    if body.person_id is not None:
        p = _person(ctx, body.person_id)
        if c["company_id"] is not None and p["company_id"] != c["company_id"]:
            raise HTTPException(400, "O cadastro é de outra empresa")
        status = "confirmado"
    elif c["person_id"]:
        status = "descartado"
    else:
        raise HTTPException(400, "Esta captura não tem pessoa sugerida")
    db.execute("UPDATE face_captures SET person_id = ?, similarity = CASE WHEN person_id IS ? THEN similarity END, "
               "status = ?, operator = ?, reviewed_ts = ? WHERE id = ?",
               (body.person_id or c["person_id"], body.person_id or c["person_id"], status, ctx.username, time.time(), cid))
    auditoria.log_action(ctx, "face_captura_revisao", f"captura {cid}", {
        "pessoa": body.person_id or c["person_id"], "para": status})
    return _captures_out([_capture(ctx, cid)])[0]


@router.post("/api/face/captures/{cid}/person")
async def capture_enroll(cid: int, name: str = Form(...), list: str = Form("conhecido"), purpose: str = Form(""),
                         ctx=need("face.manage")):
    """Cadastra uma pessoa com a foto desta captura (uma por vez, por decisão do operador)."""
    c = _capture(ctx, cid)
    try:
        face_lic.check_enroll()
    except face_lic.FaceLicenseError as e:
        _lic_error(e)
    if not name.strip():
        raise HTTPException(400, "Informe o nome ou código")
    company = c["company_id"] or ctx.new_company_id()
    pol = empresas.face_policy(company)
    if not (pol.get("finalidade") and pol.get("base_legal")):
        raise HTTPException(400, "Registre antes a finalidade e a base legal (Reconhecimento Facial → LGPD)")
    p = await _person_from_image(ctx, _capture_image(c), company, pol, name.strip(), list, purpose, f"captura {cid}")
    db.execute("UPDATE face_captures SET person_id = ?, similarity = NULL, status = 'confirmado', operator = ?, "
               "reviewed_ts = ? WHERE id = ?", (p["id"], ctx.username, time.time(), cid))
    auditoria.log_action(ctx, "pessoa_criada", name, {"id": p["id"], "captura": cid})
    return p


@router.delete("/api/face/captures/{cid}")
def capture_delete(cid: int, ctx=need("face.manage")):
    c = _capture(ctx, cid)
    capturas.delete("id = ?", (cid,))
    auditoria.log_action(ctx, "face_captura_excluida", f"captura {cid}", {"camera": c["camera_id"]})
    return {"ok": True}


# ====================================================================== licença
@router.get("/api/face/license")
def face_license(ctx=need("face.view")):
    return face_lic.usage()


# ====================================================================== LGPD
@router.get("/api/face/lgpd/report")
def lgpd_report(ctx=need("face.config")):
    auditoria.log_action(ctx, "face_relatorio", "tratamento")
    return lgpd.report(ctx.company_id)


@router.get("/api/face/lgpd/ripd")
def lgpd_ripd(ctx=need("face.config")):
    md = lgpd.ripd(ctx.company_id, ctx.username)
    auditoria.log_action(ctx, "face_relatorio", "RIPD (rascunho)")
    return Response(md, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="RIPD_reconhecimento_facial_'
                                                    f'{datetime.now():%Y%m%d}.md"'})


@router.get("/api/face/lgpd/audit")
def lgpd_audit(days: int = 30, ctx=need_any("face.config", "audit.view")):
    since = time.time() - max(1, min(days, 365)) * 86400
    s_, a_ = ctx.company_sql()
    return db.query("SELECT ts, username, ip, action, target, details, ok FROM audit WHERE ts > ? AND "
                    "(action LIKE 'face_%' OR action LIKE 'pessoa_%')" + s_ + " ORDER BY ts DESC LIMIT 1000",
                    (since, *a_))


class RequestIn(BaseModel):
    titular: str
    kind: str
    description: str = ""
    person_id: int | None = None


class RequestUpdate(BaseModel):
    status: str
    response: str = ""


@router.get("/api/face/lgpd/requests")
def lgpd_requests(ctx=need("face.config")):
    s_, a_ = ctx.company_sql()
    return {"rows": db.query("SELECT * FROM face_requests WHERE 1=1" + s_ + " ORDER BY created_at DESC LIMIT 500",
                             tuple(a_)),
            "kinds": lgpd.REQUEST_KINDS, "statuses": lgpd.REQUEST_STATUS, "due_days": lgpd.DUE_DAYS}


@router.post("/api/face/lgpd/requests")
def lgpd_request_create(body: RequestIn, ctx=need("face.config")):
    if body.kind not in lgpd.REQUEST_KINDS or not body.titular.strip():
        raise HTTPException(400, "Informe o titular e o tipo da solicitação")
    if body.person_id:
        _person(ctx, body.person_id)
    now = time.time()
    rid = db.execute("INSERT INTO face_requests (company_id, person_id, titular, kind, description, status, created_by, "
                     "created_at, due_at) VALUES (?,?,?,?,?, 'aberta', ?, ?, ?)",
                     (ctx.new_company_id(), body.person_id, body.titular.strip(), body.kind, body.description,
                      ctx.username, now, now + lgpd.DUE_DAYS * 86400))
    auditoria.log_action(ctx, "face_titular_solicitacao", body.titular, {"tipo": body.kind, "id": rid})
    return {"id": rid}


@router.put("/api/face/lgpd/requests/{rid}")
def lgpd_request_update(rid: int, body: RequestUpdate, ctx=need("face.config")):
    r = db.one("SELECT * FROM face_requests WHERE id = ?", (rid,))
    if not r:
        raise HTTPException(404)
    ctx.own_company(r["company_id"])
    if body.status not in lgpd.REQUEST_STATUS:
        raise HTTPException(400, "Status inválido")
    if body.status == "indeferida" and not body.response.strip():
        raise HTTPException(400, "Indeferimento exige justificativa")
    closed = body.status in ("atendida", "indeferida")
    db.execute("UPDATE face_requests SET status=?, response=?, closed_by=?, closed_at=? WHERE id=?",
               (body.status, body.response, ctx.username if closed else None, time.time() if closed else None, rid))
    auditoria.log_action(ctx, "face_titular_solicitacao", r["titular"], {"id": rid, "status": body.status})
    return {"ok": True}


# ====================================================================== manutenção (início do servidor)
def startup_migration():
    """Atualização para a 1.2: cifra fotos/templates antigos e gera templates do modelo atual (SFace)."""
    n_photos = 0
    for f in config.FACES_DIR.glob("*.jpg"):
        try:
            blob = f.read_bytes()
            if blob[:2] == b"\xff\xd8":
                tmp = f.with_suffix(".tmp")
                tmp.write_bytes(cripto.seal_image(blob))
                tmp.replace(f)
                n_photos += 1
        except OSError:
            log.exception("cifragem da foto %s", f.name)
    model = ajustes.get()["recognizer"]
    plain = db.query("SELECT id, model, embedding FROM face_embeddings WHERE substr(embedding, 1, 3) != X'564654'")
    for r in plain:
        v = np.frombuffer(r["embedding"], np.float32)
        db.execute("UPDATE face_embeddings SET embedding = ?, key_version = ? WHERE id = ?",
                   (cripto.seal_template(v, r["model"]), cripto.current_version(), r["id"]))
    if n_photos or plain:
        log.warning("Vision Face: %d foto(s) e %d template(s) cifrados", n_photos, len(plain))
    other = db.one("SELECT COUNT(*) AS n FROM face_embeddings WHERE model != ?", (model,))["n"]
    if other:
        log.warning("Vision Face: %d template(s) de outro modelo; reprocessando com %s", other, model)
        start_reprocess("sistema")
