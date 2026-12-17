"""Perfis de acesso personalizados.

Os perfis padrão (superadmin, admin_empresa, supervisor, operador, analista, auditor, leitura) ficam no
código e não mudam; para personalizar, o administrador duplica um deles ou cria um do zero e escolhe, uma a
uma, as permissões. As permissões são validadas no servidor a cada requisição, então a mudança vale na hora
para quem já está conectado.

Regras de segurança:
- só quem tem `roles.manage` mexe nos perfis;
- ninguém concede uma permissão que não possui (evita escalada de privilégio);
- perfil próprio nunca vira superadministrador nem recebe `companies.manage`;
- perfil em uso não é excluído.
"""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import acesso, auditoria, db
from .acesso import need

router = APIRouter()

# Permissões que só o superadministrador possui (não entram em perfil próprio)
SUPER_ONLY = {"companies.manage"}

GROUPS = [  # (prefixo, título) na ordem de exibição
    ("dashboard", "Painel"), ("live", "Ao vivo"), ("ptz", "PTZ"), ("playback", "Reprodução"),
    ("recordings", "Gravações"), ("snapshots", "Capturas"), ("exports", "Exportações"), ("markers", "Marcadores"),
    ("cameras", "Câmeras"), ("analytics", "Analíticos"), ("events", "Eventos"), ("face", "Reconhecimento facial"),
    ("lpr", "Placas e veículos"), ("vehicles", "Identificação visual de veículos"), ("flow", "Fluxo e contagem"), ("heatmap", "Mapa de calor"),
    ("reports", "Relatórios"), ("users", "Usuários"), ("roles", "Perfis"), ("companies", "Empresas"),
    ("license", "Licença"), ("audit", "Auditoria"), ("servers", "Servidores"), ("settings", "Configurações"),
]


def groups() -> list[dict]:
    out = {g: {"id": g, "name": n, "perms": []} for g, n in GROUPS}
    for perm in acesso.PERMISSIONS:
        g = perm.split(".")[0]
        out.setdefault(g, {"id": g, "name": g.title(), "perms": []})["perms"].append(perm)
    return [g for g in out.values() if g["perms"]]


def _users_using(role_id: str) -> int:
    return db.one("SELECT COUNT(*) AS n FROM users WHERE role = ?", (role_id,))["n"]


def _out(role_id: str, r: dict) -> dict:
    custom = bool(r.get("custom"))
    extra = {}
    if custom:
        row = db.one("SELECT base, created_by, created_at, updated_at FROM perfis WHERE id = ?",
                     (int(role_id.split(":")[1]),)) or {}
        extra = {"base": row.get("base"), "created_by": row.get("created_by"), "updated_at": row.get("updated_at")}
    return {"id": role_id, "name": r["name"], "perms": sorted(r["perms"]), "builtin": not custom,
            "description": r.get("description") or BUILTIN_DESC.get(role_id, ""), "users": _users_using(role_id),
            "interface": "simples" if r.get("interface") == "simples" else "completa", **extra}


BUILTIN_DESC = {
    "superadmin": "Acesso total, todas as empresas, licenças e configurações.",
    "admin_empresa": "Administra usuários, câmeras e eventos da empresa.",
    "supervisor": "Coordena a operação: atende eventos, cadastra veículos, exporta e vê relatórios.",
    "operador": "Opera o dia a dia: ao vivo, reprodução e atendimento de eventos.",
    "analista": "Consulta gravações, eventos e relatórios, sem operar câmeras.",
    "auditor": "Consulta auditoria, relatórios e licença, sem mexer na operação.",
    "leitura": "Só visualiza: painel, ao vivo, câmeras e eventos.",
}


def _clean_perms(ctx: acesso.Ctx, perms: list[str]) -> set:
    wanted = set(perms)
    unknown = wanted - set(acesso.PERMISSIONS)
    if unknown:
        raise HTTPException(400, f"Permissão desconhecida: {sorted(unknown)[0]}")
    if wanted & SUPER_ONLY:
        raise HTTPException(400, "A permissão de empresas é exclusiva do superadministrador")
    if not ctx.superadmin:
        above = wanted - ctx.perms
        if above:
            raise HTTPException(403, "Você não pode conceder uma permissão que não possui: "
                                     + acesso.PERMISSIONS[sorted(above)[0]])
    return wanted


def check_assignable(ctx: acesso.Ctx, role_id: str):
    """Quem atribui um perfil não pode entregar mais poder do que tem."""
    role = acesso.get_role(role_id)
    if not role or not acesso.role_visible(role, ctx.company_id, ctx.superadmin):
        raise HTTPException(400, "Perfil inválido")
    if role_id == "superadmin" and not ctx.superadmin:
        raise HTTPException(403, "Só um superadministrador cria outro superadministrador")
    if not ctx.superadmin and (set(role["perms"]) - ctx.perms):
        raise HTTPException(403, "Este perfil tem permissões que você não possui")


@router.get("/api/roles")
def list_roles(ctx=need("users.view")):
    roles = {k: v for k, v in acesso.all_roles().items() if acesso.role_visible(v, ctx.company_id, ctx.superadmin)}
    return {"roles": [_out(k, v) for k, v in roles.items()],
            "permissions": acesso.PERMISSIONS, "modules": acesso.PERM_MODULE, "groups": groups(),
            "can_manage": ctx.can("roles.manage"), "mine": sorted(ctx.perms)}


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    description: str = Field("", max_length=240)
    perms: list[str] = []
    base: str | None = None
    interface: str = Field("", pattern=r"^(|simples|completa)$")     # "simples" = tela do operador


def _name_free(name: str, exclude: int | None = None):
    clash = db.one("SELECT id FROM perfis WHERE name = ? COLLATE NOCASE AND id != ?", (name, exclude or 0))
    builtin = any(v["name"].lower() == name.lower() for v in acesso.ROLES.values())
    if clash or builtin:
        raise HTTPException(409, "Já existe um perfil com esse nome")


@router.post("/api/roles")
def create_role(body: RoleIn, ctx=need("roles.manage")):
    name = body.name.strip()
    _name_free(name)
    perms = _clean_perms(ctx, body.perms)
    company = None if ctx.superadmin else ctx.company_id     # perfil da empresa de quem cria
    rid = db.execute("INSERT INTO perfis (name, description, perms, base, created_at, created_by, company_id, "
                     "interface) VALUES (?,?,?,?,?,?,?,?)",
                     (name, body.description.strip(), json.dumps(sorted(perms)), body.base, time.time(),
                      ctx.username, company, "simples" if body.interface == "simples" else None))
    acesso.invalidate_roles()
    auditoria.log_action(ctx, "perfil_criado", name, {"permissoes": len(perms), "base": body.base})
    return _out(acesso.CUSTOM_PREFIX + str(rid), acesso.get_role(acesso.CUSTOM_PREFIX + str(rid)))


def _custom_id(role_id: str, ctx: acesso.Ctx) -> int:
    if not role_id.startswith(acesso.CUSTOM_PREFIX):
        raise HTTPException(400, "Perfis padrão não podem ser alterados. Duplique para personalizar.")
    try:
        rid = int(role_id.split(":", 1)[1])
    except ValueError:
        raise HTTPException(404, "Perfil não encontrado") from None
    row = db.one("SELECT id, company_id FROM perfis WHERE id = ?", (rid,))
    if not row or (not ctx.superadmin and row["company_id"] != ctx.company_id):
        # perfil de outra empresa (não existe para quem pede) ou perfil do servidor (só o superadministrador muda)
        if row and row["company_id"] is None:
            raise HTTPException(403, "Perfil do servidor: só o superadministrador altera. Duplique para personalizar.")
        raise HTTPException(404, "Perfil não encontrado")
    return rid


@router.put("/api/roles/{role_id}")
def update_role(role_id: str, body: RoleIn, ctx=need("roles.manage")):
    rid = _custom_id(role_id, ctx)
    name = body.name.strip()
    _name_free(name, rid)
    old = acesso.get_role(role_id)
    new = _clean_perms(ctx, body.perms)
    if not ctx.superadmin:
        # mexer num perfil que tem permissões acima das suas também seria escalada
        if set(old["perms"]) - ctx.perms:
            raise HTTPException(403, "Este perfil tem permissões que você não possui")
    db.execute("UPDATE perfis SET name=?, description=?, perms=?, updated_at=?, updated_by=?, interface=? WHERE id=?",
               (name, body.description.strip(), json.dumps(sorted(new)), time.time(), ctx.username,
                "simples" if body.interface == "simples" else None, rid))
    acesso.invalidate_roles()
    auditoria.log_action(ctx, "perfil_alterado", name, {
        "liberadas": sorted(new - old["perms"]), "removidas": sorted(old["perms"] - new),
        "interface": "simples" if body.interface == "simples" else "completa",
        "usuarios_afetados": _users_using(role_id)})
    return _out(role_id, acesso.get_role(role_id))


@router.delete("/api/roles/{role_id}")
def delete_role(role_id: str, ctx=need("roles.manage")):
    rid = _custom_id(role_id, ctx)
    n = _users_using(role_id)
    if n:
        raise HTTPException(409, f"{n} usuário(s) usam este perfil. Troque o perfil deles antes de excluir.")
    name = acesso.get_role(role_id)["name"]
    db.execute("DELETE FROM perfis WHERE id = ?", (rid,))
    acesso.invalidate_roles()
    auditoria.log_action(ctx, "perfil_excluido", name)
    return {"ok": True}


@router.post("/api/roles/{role_id}/duplicate")
def duplicate_role(role_id: str, ctx=need("roles.manage")):
    src = acesso.get_role(role_id)
    if not src:
        raise HTTPException(404, "Perfil não encontrado")
    perms = set(src["perms"]) - SUPER_ONLY
    if not ctx.superadmin:
        perms &= ctx.perms          # a cópia só leva o que quem copia também tem
    base = f"{src['name']} (cópia)"
    name, n = base, 2
    while db.one("SELECT id FROM perfis WHERE name = ? COLLATE NOCASE", (name,)) or \
            any(v["name"].lower() == name.lower() for v in acesso.ROLES.values()):
        name, n = f"{base} {n}", n + 1
    return create_role(RoleIn(name=name, description=src.get("description") or BUILTIN_DESC.get(role_id, ""),
                              perms=sorted(perms), base=role_id,
                              interface="simples" if src.get("interface") == "simples" else ""), ctx)
