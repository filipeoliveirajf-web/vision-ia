"""Empresas (clientes) e unidades. Toda instalação tem ao menos uma empresa: os cadastros antigos
(antes da versão multiempresa) passam para a "Empresa principal"."""
from __future__ import annotations

import json
import time

from . import db

DEFAULT_NAME = "Empresa principal"
_default: int | None = None
TABLES = ("cameras", "persons", "plates", "recorders", "lpr_rules")


def ensure_default() -> int:
    """Cria a empresa principal (se preciso) e atribui a ela os registros sem empresa."""
    global _default
    row = db.one("SELECT id FROM companies ORDER BY id LIMIT 1")
    cid = row["id"] if row else db.execute(
        "INSERT INTO companies (name, created_at) VALUES (?, ?)", (DEFAULT_NAME, time.time()))
    with db.transaction() as c:
        for t in TABLES:
            c.execute(f"UPDATE {t} SET company_id = ? WHERE company_id IS NULL", (cid,))
        c.execute("UPDATE users SET company_id = ? WHERE company_id IS NULL AND role != 'superadmin'", (cid,))
        c.execute("UPDATE events SET company_id = (SELECT company_id FROM cameras WHERE cameras.id = events.camera_id) "
                  "WHERE company_id IS NULL AND camera_id IS NOT NULL")
    _default = cid
    return cid


def multi_company() -> bool:
    """A interface mostra a gestão de clientes (várias empresas)? Ver config.MULTI_COMPANY."""
    from . import config

    mode = config.MULTI_COMPANY
    if mode in ("1", "sim", "true", "yes"):
        return True
    if mode in ("0", "nao", "não", "false", "no"):
        return False
    row = db.one("SELECT COUNT(*) AS n FROM companies")
    return bool(row and row["n"] > 1)


def default_company_id() -> int:
    global _default
    if _default is None or not db.one("SELECT id FROM companies WHERE id = ?", (_default,)):
        _default = ensure_default()
    return _default


def get(cid: int) -> dict | None:
    r = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if r:
        r["modules"] = json.loads(r["modules"]) if r.get("modules") else None
        r["face_policy"] = json.loads(r.get("face_policy") or "{}")
    return r


def modules(cid: int) -> list | None:
    r = db.one("SELECT modules FROM companies WHERE id = ?", (cid,))
    return json.loads(r["modules"]) if r and r["modules"] else None


def max_cameras(cid: int) -> int | None:
    r = db.one("SELECT max_cameras FROM companies WHERE id = ?", (cid,))
    return r["max_cameras"] if r else None


def camera_company(camera_id: int | None) -> int | None:
    if not camera_id:
        return None
    r = db.one("SELECT company_id FROM cameras WHERE id = ?", (camera_id,))
    return r["company_id"] if r else None


def face_policy(cid: int | None) -> dict:
    r = db.one("SELECT face_policy FROM companies WHERE id = ?", (cid or default_company_id(),))
    return json.loads((r or {}).get("face_policy") or "{}")
