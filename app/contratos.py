"""Contrato comercial de cada cliente (empresa): plano, vigência, limites e situação.

O fornecedor emite a licença da instalação (assinada, offline). Dentro dela, o administrador master define aqui o
que cada cliente contratou: câmeras, módulos de IA, servidores, armazenamento e validade. Os limites valem no
servidor (cadastro de câmeras, módulos, entrada de usuários), nunca só na tela, e nunca passam do que a licença
da instalação permite.

Integridade: os campos do contrato são assinados (HMAC com a chave secreta do servidor). Se alguém alterar o banco
por fora do sistema, a assinatura não confere: os cadastros daquele cliente ficam bloqueados e o fato é registrado.
Gravação e imagem ao vivo nunca são interrompidas por questão comercial.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import date, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import auditoria, auth, db, licenca
from .acesso import need

log = logging.getLogger("vms.contratos")
router = APIRouter()

GRACE_DAYS = 7
STATUSES = {"ativo": "Ativo", "suspenso": "Suspenso", "cancelado": "Cancelado"}
SIGNED = ("name", "plan", "contract_start", "contract_end", "status", "max_cameras", "max_servers", "storage_limit_gb",
          "retention_days", "modules")
LABELS = {"name": "Nome", "document": "CNPJ", "plan": "Plano", "price": "Valor", "contract_start": "Ativação",
          "contract_end": "Vencimento", "status": "Situação", "max_cameras": "Câmeras contratadas",
          "max_servers": "Servidores autorizados", "max_cameras_ia": "Câmeras com IA", "storage_limit_gb": "Armazenamento (GB)",
          "retention_days": "Retenção (dias)", "modules": "Módulos de IA", "responsible": "Responsável",
          "email": "E-mail", "phone": "Telefone", "address": "Endereço", "notes": "Observações", "contact": "Contato"}


# ------------------------------------------------------------------ assinatura de integridade
def _sig(row: dict, secret: bytes | None = None) -> str:
    data = {k: row.get(k) for k in SIGNED}
    if isinstance(data["modules"], list):
        data["modules"] = json.dumps(sorted(data["modules"]))
    if row.get("max_cameras_ia") is not None:   # campo novo: só entra quando definido (assinaturas antigas continuam válidas)
        data["max_cameras_ia"] = row["max_cameras_ia"]
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    return hmac.new(secret or auth.SECRET, b"contrato:" + str(row["id"]).encode() + raw, hashlib.sha256).hexdigest()


def sign(cid: int):
    row = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if row:
        db.execute("UPDATE companies SET contract_sig = ? WHERE id = ?", (_sig(row), cid))


def sign_all():
    """Assina os contratos que ainda não têm assinatura (instalações atualizadas)."""
    for r in db.query("SELECT id FROM companies WHERE contract_sig IS NULL"):
        sign(r["id"])


def _date(s: str | None) -> date | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date() if s else None
    except ValueError:
        return None


# ------------------------------------------------------------------ situação efetiva
def state(cid: int | None) -> dict:
    """Situação efetiva do contrato: ativo, carencia, vencido, suspenso, cancelado ou violacao."""
    if not cid:
        return {"state": "ativo", "ok": True, "days": None}
    row = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if not row:
        return {"state": "ativo", "ok": True, "days": None}
    if row.get("contract_sig") and not hmac.compare_digest(row["contract_sig"], _sig(row)):
        log.error("contrato da empresa %s alterado fora do sistema (assinatura não confere)", cid)
        return {"state": "violacao", "ok": False, "days": None}
    st = row.get("status") or "ativo"
    if st != "ativo":
        return {"state": st, "ok": False, "days": None}
    end = _date(row.get("contract_end"))
    if not end:
        return {"state": "ativo", "ok": True, "days": None}
    days = (end - date.today()).days
    if days >= 0:
        return {"state": "ativo", "ok": True, "days": days}
    if days >= -GRACE_DAYS:
        return {"state": "carencia", "ok": True, "days": days}
    return {"state": "vencido", "ok": False, "days": days}


def ok(cid: int | None) -> bool:
    return state(cid)["ok"]


def block_reason(cid: int | None) -> str:
    return {"suspenso": "Empresa suspensa. Fale com o fornecedor.",
            "cancelado": "Contrato cancelado. Fale com o fornecedor.",
            "vencido": "Contrato vencido: cadastros bloqueados até a renovação (gravação e ao vivo continuam).",
            "violacao": "Contrato inconsistente (alterado fora do sistema): cadastros bloqueados. Fale com o fornecedor."
            }.get(state(cid)["state"], "")


def alerts() -> list[str]:
    out = []
    for c in db.query("SELECT id, name FROM companies"):
        s = state(c["id"])
        if s["state"] == "carencia":
            out.append(f"Contrato de {c['name']} vencido: carência por mais {GRACE_DAYS + s['days']} dia(s).")
        elif s["state"] in ("vencido", "violacao"):
            out.append(f"Contrato de {c['name']}: {block_reason(c['id'])}")
        elif s["state"] == "ativo" and s["days"] is not None and s["days"] <= 15:
            out.append(f"Contrato de {c['name']} vence em {s['days']} dia(s).")
    return out


# ------------------------------------------------------------------ histórico
def history(cid: int, action: str, text: str, user: dict | None, details: dict | None = None):
    db.execute("INSERT INTO company_history (company_id, ts, username, action, text, details) VALUES (?,?,?,?,?,?)",
               (cid, time.time(), (user or {}).get("username"), action, text, db.dumps(details or {})))


def _fmt(k: str, v) -> str:
    if k == "modules":
        return "todos os da licença" if v is None else ", ".join(v)
    if k == "status":
        return STATUSES.get(v, str(v))
    return "—" if v in (None, "") else str(v)


# ------------------------------------------------------------------ API
class ContractIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    document: str = Field("", max_length=40)
    responsible: str = Field("", max_length=120)
    email: str = Field("", max_length=160)
    phone: str = Field("", max_length=40)
    address: str = Field("", max_length=300)
    plan: str = Field("", max_length=60)
    price: float | None = None
    contract_start: str | None = None
    contract_end: str | None = None
    max_cameras: int | None = Field(None, ge=0)
    max_servers: int | None = Field(None, ge=0)
    max_cameras_ia: int | None = Field(None, ge=0)
    storage_limit_gb: float | None = Field(None, ge=0)
    retention_days: int | None = Field(None, ge=0)
    modules: list[str] | None = None
    notes: str = Field("", max_length=2000)


class StatusIn(BaseModel):
    status: str
    reason: str = Field("", max_length=300)


def _view(cid: int) -> dict:
    c = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if not c:
        raise HTTPException(404, "Cliente não encontrado")
    c["modules"] = json.loads(c["modules"]) if c["modules"] else None
    c.pop("face_policy", None)
    c.pop("contract_sig", None)
    lic = licenca.state()
    used = (db.one("SELECT COUNT(*) AS n FROM cameras WHERE company_id = ?", (cid,)) or {"n": 0})["n"]
    all_used = (db.one("SELECT COUNT(*) AS n FROM cameras") or {"n": 0})["n"]
    lic_max = lic.get("max_cameras") or None
    eff = min([x for x in (c["max_cameras"], lic_max) if x] or [0]) or None
    warnings = []
    if c["max_cameras"] and lic_max and c["max_cameras"] > lic_max:
        warnings.append(f"O limite deste cliente ({c['max_cameras']}) passa do que a licença da instalação permite "
                        f"({lic_max}). Peça ao fornecedor uma licença ampliada.")
    if lic_max and all_used >= lic_max:
        warnings.append("A licença da instalação já está com todas as câmeras em uso.")
    for m in c["modules"] or []:
        if m != "CORE" and not (lic["modulos"].get(m) or {}).get("ativo"):
            warnings.append(f"O módulo {m} está contratado pelo cliente, mas não está liberado na licença da instalação.")
    cams = db.query("SELECT id, name, enabled, record, group_name, analytics FROM cameras WHERE company_id = ? "
                    "ORDER BY name", (cid,))
    for x in cams:
        x["ia"] = _ia_on(x.pop("analytics"))
    lic_ia = lic.get("max_cameras_ia") or None
    if c.get("max_cameras_ia") and lic_ia and c["max_cameras_ia"] > lic_ia:
        warnings.append(f"O limite de câmeras com IA deste cliente ({c['max_cameras_ia']}) passa do que a licença da "
                        f"instalação permite ({lic_ia}).")
    return {**c, "state": state(cid), "cameras_used": used, "cameras_ia_used": sum(1 for x in cams if x["ia"]),
            "license_max_cameras_ia": lic_ia, "cameras_effective_limit": eff, "license_max_cameras": lic_max,
            "license_modules": [m for m, i in lic["modulos"].items() if i.get("ativo")], "warnings": warnings,
            "cameras": cams, "users": (db.one("SELECT COUNT(*) AS n FROM users WHERE company_id = ?", (cid,)) or {})["n"],
            "history": history_list(cid, 100)}


def history_list(cid: int, limit: int = 200) -> list[dict]:
    rows = db.query("SELECT * FROM company_history WHERE company_id = ? ORDER BY ts DESC, id DESC LIMIT ?", (cid, limit))
    for r in rows:
        r["details"] = json.loads(r["details"] or "{}")
    return rows


# ------------------------------------------------------------------ distribuição da licença entre os clientes
ALLOCATED = (("max_cameras", "max_cameras", "câmeras"), ("max_cameras_ia", "max_cameras_ia", "câmeras com IA"))


def _ia_on(analytics: str | None) -> bool:
    try:
        return bool(json.loads(analytics or "{}").get("enabled"))
    except ValueError:
        return False


def _check_distribution(cid: int, new: dict, old: dict, old_mods: list | None):
    """O que se distribui aos clientes não passa do que a licença da instalação permite.

    Só barra o que aumenta: um contrato antigo que já passava do total continua podendo ser salvo sem ampliar.
    """
    lic = licenca.state()
    for key, lic_key, label in ALLOCATED:
        total, val, before = int(lic.get(lic_key) or 0), new.get(key), old.get(key)
        if not total or not val or (before and val <= before):
            continue
        others = (db.one(f"SELECT COALESCE(SUM({key}), 0) AS n FROM companies WHERE id != ?", (cid,)) or {"n": 0})["n"]
        if val + others > total:
            free = max(total - others, 0)
            raise HTTPException(400, f"A licença desta instalação permite {total} {label}; os outros clientes já têm "
                                     f"{others} contratada(s). Disponível para este cliente: {free}. "
                                     "Peça ao fornecedor uma licença ampliada.")
    if new["modules"] is not None:
        had = set(old_mods or [])
        for m in new["modules"]:
            if m != "CORE" and m not in had and not (lic["modulos"].get(m) or {}).get("ativo"):
                raise HTTPException(400, f"O módulo {licenca.MODULES.get(m, m).split(' — ')[0]} não está liberado na "
                                         "licença desta instalação: não pode ser contratado para o cliente.")


def distribution() -> dict:
    """Quanto da licença está distribuído entre os clientes, quanto está livre e quanto cada um usa."""
    lic = licenca.state()
    cams = db.query("SELECT company_id, analytics FROM cameras")
    rows = []
    for c in db.query("SELECT id, name, status, max_cameras, max_cameras_ia, modules FROM companies ORDER BY name"):
        mine = [x for x in cams if x["company_id"] == c["id"]]
        rows.append({"id": c["id"], "name": c["name"], "state": state(c["id"])["state"],
                     "max_cameras": c["max_cameras"], "max_cameras_ia": c["max_cameras_ia"],
                     "modules": json.loads(c["modules"]) if c["modules"] else None,
                     "cameras": len(mine), "cameras_ia": sum(1 for x in mine if _ia_on(x["analytics"]))})
    out = {"companies": rows}
    for key, lic_key, _ in ALLOCATED:
        total = int(lic.get(lic_key) or 0)
        allocated = sum(r[key] or 0 for r in rows)
        used = len(cams) if key == "max_cameras" else sum(1 for x in cams if _ia_on(x["analytics"]))
        out[key] = {"license": total or None, "allocated": allocated, "free": max(total - allocated, 0) if total else None,
                    "unlimited_companies": sum(1 for r in rows if not r[key]), "used": used,
                    "over": bool(total and allocated > total)}
    return out


@router.get("/api/license/distribuicao")
def get_distribution(ctx=need("companies.manage")):
    return distribution()


@router.get("/api/companies/{cid}/contract")
def get_contract(cid: int, ctx=need("companies.manage")):
    return _view(cid)


@router.put("/api/companies/{cid}/contract")
def put_contract(cid: int, body: ContractIn, ctx=need("companies.manage")):
    old = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if not old:
        raise HTTPException(404, "Cliente não encontrado")
    for k in ("contract_start", "contract_end"):
        v = getattr(body, k)
        if v and not _date(v):
            raise HTTPException(400, "Data inválida (use AAAA-MM-DD)")
    start, end = _date(body.contract_start), _date(body.contract_end)
    if start and end and end < start:
        raise HTTPException(400, "O vencimento é anterior à data de ativação")
    mods = None
    if body.modules is not None:
        mods = [m for m in body.modules if m in licenca.MODULES]
        if "CORE" not in mods:
            mods.insert(0, "CORE")
    if db.one("SELECT id FROM companies WHERE name = ? AND id != ?", (body.name.strip(), cid)):
        raise HTTPException(400, "Já existe um cliente com esse nome")
    new = {"name": body.name.strip(), "document": body.document.strip(), "responsible": body.responsible.strip(),
           "email": body.email.strip(), "phone": body.phone.strip(), "address": body.address.strip(),
           "plan": body.plan.strip(), "price": body.price, "contract_start": body.contract_start or None,
           "contract_end": body.contract_end or None, "max_cameras": body.max_cameras or None,
           "max_servers": body.max_servers or None, "max_cameras_ia": body.max_cameras_ia or None,
           "storage_limit_gb": body.storage_limit_gb or None,
           "retention_days": body.retention_days or None, "modules": mods, "notes": body.notes.strip()}
    old_mods = json.loads(old["modules"]) if old["modules"] else None
    _check_distribution(cid, new, old, old_mods)
    changes = {}
    for k, v in new.items():
        before = old_mods if k == "modules" else old.get(k)
        if (before or None) != (v or None) and not (k == "modules" and sorted(before or []) == sorted(v or []) and
                                                    (before is None) == (v is None)):
            changes[k] = [before, v]
    if not changes:
        return _view(cid)
    sets = ", ".join(f"{k} = ?" for k in new)
    args = [json.dumps(v) if k == "modules" and v is not None else v for k, v in new.items()]
    db.execute(f"UPDATE companies SET {sets} WHERE id = ?", (*args, cid))
    sign(cid)
    action = "contrato"
    if "max_cameras" in changes:
        b, a = changes["max_cameras"]
        action = "ampliacao" if (a or 10 ** 9) > (b or 10 ** 9) else "reducao"
    elif "contract_end" in changes and (changes["contract_end"][1] or "9999") > (changes["contract_end"][0] or ""):
        action = "renovacao"
    elif "modules" in changes:
        action = "modulos"
    text = "; ".join(f"{LABELS.get(k, k)}: {_fmt(k, b)} → {_fmt(k, a)}" for k, (b, a) in changes.items())
    history(cid, action, text, ctx.user, {"alteracoes": changes})
    auditoria.log_action(ctx, "contrato_alterado", new["name"], {k: v for k, v in changes.items()}, company_id=cid)
    return _view(cid)


@router.post("/api/companies/{cid}/status")
def set_status(cid: int, body: StatusIn, ctx=need("companies.manage")):
    if body.status not in STATUSES:
        raise HTTPException(400, "Situação inválida")
    c = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if not c:
        raise HTTPException(404, "Cliente não encontrado")
    if (c.get("status") or "ativo") == body.status:
        return _view(cid)
    db.execute("UPDATE companies SET status = ?, active = ? WHERE id = ?", (body.status, int(body.status == "ativo"), cid))
    sign(cid)
    if body.status != "ativo":      # derruba as sessões dos usuários do cliente (o servidor continua gravando)
        for u in db.query("SELECT id FROM users WHERE company_id = ? AND role != 'superadmin'", (cid,)):
            auth.revoke_user(u["id"])
    act = {"suspenso": "suspensao", "cancelado": "cancelamento", "ativo": "reativacao"}[body.status]
    history(cid, act, f"Situação: {STATUSES.get(c.get('status') or 'ativo')} → {STATUSES[body.status]}"
            + (f" ({body.reason})" if body.reason else ""), ctx.user, {"motivo": body.reason})
    auditoria.log_action(ctx, "contrato_situacao", c["name"], {"situacao": body.status, "motivo": body.reason},
                         company_id=cid)
    return _view(cid)


@router.get("/api/companies/{cid}/history")
def get_history(cid: int, ctx=need("companies.manage")):
    return history_list(cid)
