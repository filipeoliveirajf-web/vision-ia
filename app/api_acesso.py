"""API de acesso: login, perfil, verificação em duas etapas, usuários, empresas, unidades, licença e auditoria."""
from __future__ import annotations

import csv
import io
import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import acesso, auditoria, auth, config, contratos, db, empresas, licenca, seguranca
from . import perfis
from .acesso import need

router = APIRouter()


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


# ====================================================================== login
class LoginIn(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)
    remember: bool = False
    code: str = Field("", max_length=20)


@router.post("/api/login")
def login(body: LoginIn, request: Request):
    ip = _ip(request)
    u = auth.login(body.username.strip(), body.password, body.code.strip(), ip)
    if u.get("mfa_required"):
        return {"mfa_required": True}
    seconds = auth.REMEMBER_SECONDS if body.remember else auth.SESSION_SECONDS
    token = auth.create_session(u, seconds, ip, request.headers.get("user-agent", ""))
    auditoria.log_action(u, "login", u["username"], {"agente": request.headers.get("user-agent", "")[:120]}, ip=ip,
                         company_id=u["company_id"])
    resp = JSONResponse({"username": u["username"], "role": u["role"], "must_change": bool(u["must_change"])})
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="strict", max_age=seconds,
                    secure=request.url.scheme == "https")
    return resp


@router.post("/api/logout")
def logout(request: Request):
    user = auth.read_token(request.cookies.get(auth.COOKIE))
    if user:
        auth.revoke(user["session_id"])
        auditoria.log_action(user, "logout", user["username"], ip=_ip(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


def _me(ctx: acesso.Ctx) -> dict:
    u = ctx.user
    lic = licenca.state()
    company = empresas.get(ctx.company_id) if ctx.company_id else None
    perms = sorted(p for p in ctx.perms if ctx.can(p))
    blocked = sorted(p for p in ctx.perms if not ctx.can(p))
    return {
        "id": u["id"], "username": u["username"], "full_name": u.get("full_name") or "", "role": u["role"],
        "role_name": _role_name(u["role"]), "perms": perms, "perms_unlicensed": blocked,
        "company": {"id": company["id"], "name": company["name"]} if company else None,
        "superadmin": ctx.superadmin, "must_change": bool(u.get("must_change")),
        "multiempresa": empresas.multi_company(),
        "interface": acesso.user_interface(u, ctx.perms),
        "mfa_enabled": bool(u.get("mfa_enabled")), "app_name": config.APP_NAME, "version": config.VERSION,
        "license": {"status": lic["status"], "dias": lic.get("dias"), "plano": lic.get("plano"),
                    "modulos": {m: i["ativo"] for m, i in lic["modulos"].items()},
                    "avisos": licenca.expiring_alerts() if ("license.view" in ctx.perms) else []},
    }


@router.get("/api/me")
def me(request: Request):
    user = auth.current_user(request)
    ctx = acesso.build(request, user, request.headers.get("x-empresa"))
    return _me(ctx)


class PasswordIn(BaseModel):
    current: str
    new: str = Field(max_length=200)


@router.post("/api/me/password")
def change_password(body: PasswordIn, request: Request):
    user = auth.current_user(request)
    u = db.one("SELECT * FROM users WHERE id = ?", (user["id"],))
    if not auth.verify_password(body.current, u["password_hash"]):
        raise HTTPException(400, "Senha atual incorreta")
    problem = seguranca.password_problem(body.new, u["username"])
    if problem:
        raise HTTPException(400, problem)
    if auth.verify_password(body.new, u["password_hash"]):
        raise HTTPException(400, "A nova senha precisa ser diferente da atual")
    db.execute("UPDATE users SET password_hash = ?, must_change = 0, password_changed_at = ? WHERE id = ?",
               (auth.hash_password(body.new), time.time(), user["id"]))
    auth.revoke_user(user["id"], except_session=user["session_id"])
    auditoria.log_action(user, "senha_alterada", user["username"], ip=_ip(request))
    return {"ok": True}


# ---------------------------------------------------------------------- sessões do próprio usuário
@router.get("/api/me/sessions")
def my_sessions(request: Request):
    user = auth.current_user(request)
    rows = db.query("SELECT id, created_at, last_seen, expires, ip, agent FROM sessions WHERE user_id = ? AND revoked = 0 "
                    "AND expires > ? ORDER BY last_seen DESC", (user["id"], time.time()))
    for r in rows:
        r["current"] = r["id"] == user["session_id"]
        r["id"] = r["id"][:8]
    return rows


@router.delete("/api/me/sessions/{prefix}")
def end_my_session(prefix: str, request: Request):
    user = auth.current_user(request)
    for s in db.query("SELECT id FROM sessions WHERE user_id = ? AND revoked = 0", (user["id"],)):
        if s["id"].startswith(prefix) and len(prefix) >= 8:
            auth.revoke(s["id"])
            auditoria.log_action(user, "sessao_encerrada", user["username"], ip=_ip(request))
    return {"ok": True}


# ---------------------------------------------------------------------- verificação em duas etapas
@router.post("/api/me/mfa/setup")
def mfa_setup(request: Request):
    user = auth.current_user(request)
    if user["mfa_enabled"]:
        raise HTTPException(400, "A verificação em duas etapas já está ativa")
    secret = seguranca.new_totp_secret()
    db.execute("UPDATE users SET mfa_secret = ? WHERE id = ?", (seguranca.encrypt(secret), user["id"]))
    uri = seguranca.otpauth_uri(secret, user["username"], config.APP_NAME)
    return {"secret": secret, "uri": uri, "qr_svg": seguranca.qr_svg(uri)}


class CodeIn(BaseModel):
    code: str = ""
    password: str = ""


@router.post("/api/me/mfa/enable")
def mfa_enable(body: CodeIn, request: Request):
    user = auth.current_user(request)
    u = db.one("SELECT mfa_secret FROM users WHERE id = ?", (user["id"],))
    if not u["mfa_secret"] or not seguranca.verify_totp(seguranca.decrypt(u["mfa_secret"]), body.code):
        raise HTTPException(400, "Código inválido. Confira a hora do celular e tente de novo.")
    codes = seguranca.new_recovery_codes()
    db.execute("UPDATE users SET mfa_enabled = 1, recovery_codes = ? WHERE id = ?",
               (json.dumps([seguranca.hash_code(c) for c in codes]), user["id"]))
    auditoria.log_action(user, "mfa_ativado", user["username"], ip=_ip(request))
    return {"ok": True, "recovery_codes": codes}


@router.post("/api/me/mfa/disable")
def mfa_disable(body: CodeIn, request: Request):
    user = auth.current_user(request)
    u = db.one("SELECT password_hash FROM users WHERE id = ?", (user["id"],))
    if not auth.verify_password(body.password, u["password_hash"]):
        raise HTTPException(400, "Senha incorreta")
    db.execute("UPDATE users SET mfa_enabled = 0, mfa_secret = NULL, recovery_codes = NULL WHERE id = ?", (user["id"],))
    auditoria.log_action(user, "mfa_desativado", user["username"], ip=_ip(request))
    return {"ok": True}


# ====================================================================== perfis e usuários
def _role_name(role_id: str) -> str:
    r = acesso.get_role(role_id)
    return r["name"] if r else role_id


def _json_list(raw) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except ValueError:
        return []


def _user_out(u: dict) -> dict:
    out = {k: u.get(k) for k in ("id", "username", "role", "company_id", "full_name", "email", "active",
                                  "mfa_enabled", "must_change", "last_login", "created_at")}
    out["role_name"] = _role_name(u["role"])
    out["scope"] = json.loads(u.get("scope") or "{}")
    out["perm_grant"] = _json_list(u.get("perm_grant"))
    out["perm_deny"] = _json_list(u.get("perm_deny"))
    out["interface"] = acesso.clean_interface(u.get("interface"))      # "" = segue o perfil
    out["interface_efetiva"] = acesso.user_interface(u)
    return out


class ScopeIn(BaseModel):
    cameras: list[int] | None = None
    sectors: list[str] | None = None
    units: list[int] | None = None


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=60, pattern=r"^[A-Za-z0-9._@-]+$")
    password: str = ""
    role: str = "operador"
    full_name: str = Field("", max_length=120)
    email: str = Field("", max_length=160)
    company_id: int | None = None
    scope: ScopeIn = ScopeIn()
    active: bool = True
    must_change: bool = True
    perm_grant: list[str] = []
    perm_deny: list[str] = []
    interface: str = Field("", pattern=r"^(|simples|completa)$")


def _check_role(ctx: acesso.Ctx, role: str):
    perfis.check_assignable(ctx, role)


def _target_user(ctx: acesso.Ctx, uid: int, manage: bool = True) -> dict:
    u = db.one("SELECT * FROM users WHERE id = ?", (uid,))
    if not u:
        raise HTTPException(404, "Usuário não encontrado")
    if not ctx.superadmin:
        if u["role"] == "superadmin" or u["company_id"] != ctx.company_id:
            raise HTTPException(404, "Usuário não encontrado")
        # Redefinir senha, zerar MFA, excluir ou encerrar sessões de alguém com mais poder seria um atalho para
        # tomar a conta dele: só quem tem todas as permissões e o acesso a todas as câmeras do alvo pode fazer isso.
        if manage and uid != ctx.user["id"]:
            if acesso.user_perms(u) - ctx.perms:
                raise HTTPException(403, "Este usuário tem permissões que você não possui")
            _check_scope(ctx, json.loads(u.get("scope") or "{}"))
    return u


def _check_scope(ctx: acesso.Ctx, scope: dict):
    """Quem tem acesso só a algumas câmeras não cria nem edita usuário com acesso mais amplo que o seu."""
    mine = ctx.camera_ids()
    if ctx.superadmin or mine is None or not (ctx.scope.get("cameras") or ctx.scope.get("sectors") or ctx.scope.get("units")):
        return
    target = acesso.Ctx(user={"role": "-", "username": "-"}, perms=set(), company_id=ctx.company_id,
                        scope=scope).camera_ids()
    if target is None or not target <= mine:
        raise HTTPException(403, "O acesso pedido inclui câmeras às quais você não tem acesso")


def _scope_json(scope: ScopeIn) -> str:
    d = {k: v for k, v in scope.model_dump().items() if v}
    return json.dumps(d)


@router.get("/api/users")
def list_users(ctx=need("users.view")):
    sql, args = "SELECT * FROM users WHERE 1=1", []
    if ctx.company_id is not None:
        sql += " AND company_id = ?"
        args.append(ctx.company_id)
        if not ctx.superadmin:
            sql += " AND role != 'superadmin'"
    return [_user_out(u) for u in db.query(sql + " ORDER BY username", tuple(args))]


@router.post("/api/users")
def create_user(body: UserIn, ctx=need("users.manage")):
    _check_role(ctx, body.role)
    _check_scope(ctx, json.loads(_scope_json(body.scope)))
    try:
        licenca.check_users(1)
    except licenca.LicenseError as e:
        raise HTTPException(402, str(e))
    temp = ""
    password = body.password
    if not password:
        temp = password = "Vi" + seguranca.new_recovery_codes(1)[0].replace("-", "") + "7"
    problem = seguranca.password_problem(password, body.username)
    if problem:
        raise HTTPException(400, problem)
    company = None if body.role == "superadmin" else (
        body.company_id if ctx.superadmin and body.company_id else ctx.new_company_id())
    if company and not db.one("SELECT id FROM companies WHERE id = ?", (company,)):
        raise HTTPException(400, "Empresa inválida")
    if db.one("SELECT id FROM users WHERE username = ?", (body.username,)):
        raise HTTPException(400, "Usuário já existe")
    uid = db.execute(
        "INSERT INTO users (username, password_hash, role, created_at, company_id, full_name, email, scope, active, "
        "must_change, password_changed_at, perm_grant, perm_deny, interface) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.username, auth.hash_password(password), body.role, time.time(), company, body.full_name.strip(),
         body.email.strip(), _scope_json(body.scope), int(body.active), int(body.must_change or bool(temp)),
         time.time(), *_overrides(ctx, body.role, body.perm_grant, body.perm_deny), body.interface or None))
    auditoria.log_action(ctx, "usuario_criado", body.username, {"perfil": body.role, "empresa": company})
    return {"id": uid, "temporary_password": temp}


class UserUpdate(BaseModel):
    role: str
    full_name: str = Field("", max_length=120)
    email: str = Field("", max_length=160)
    company_id: int | None = None
    scope: ScopeIn = ScopeIn()
    active: bool = True
    perm_grant: list[str] = []
    perm_deny: list[str] = []
    interface: str | None = Field(None, pattern=r"^(|simples|completa)$")    # None = não mexe


def _overrides(ctx: acesso.Ctx, role: str, grant: list[str], deny: list[str]) -> tuple[str, str]:
    """Exceções individuais: liberar (só o que quem edita possui) e bloquear permissões do perfil."""
    if role == "superadmin":
        return "[]", "[]"
    bad = (set(grant) | set(deny)) - set(acesso.PERMISSIONS)
    if bad:
        raise HTTPException(400, f"Permissão desconhecida: {sorted(bad)[0]}")
    if set(grant) & perfis.SUPER_ONLY:
        raise HTTPException(400, "A permissão de empresas é exclusiva do superadministrador")
    if not ctx.superadmin and (set(grant) - ctx.perms):
        raise HTTPException(403, "Você não pode liberar uma permissão que não possui")
    grant = sorted(set(grant) - set(deny))
    return json.dumps(grant), json.dumps(sorted(set(deny)))


@router.put("/api/users/{uid}")
def update_user(uid: int, body: UserUpdate, ctx=need("users.manage")):
    u = _target_user(ctx, uid)
    _check_role(ctx, body.role)
    if uid == ctx.user["id"] and (body.role != u["role"] or not body.active):
        raise HTTPException(400, "Você não pode mudar o próprio perfil nem se desativar")
    company = None if body.role == "superadmin" else (
        body.company_id if ctx.superadmin and body.company_id else (u["company_id"] or ctx.new_company_id()))
    _check_scope(ctx, json.loads(_scope_json(body.scope)))
    grant, deny = _overrides(ctx, body.role, body.perm_grant, body.perm_deny)
    interface = acesso.clean_interface(u.get("interface")) if body.interface is None else body.interface
    db.execute("UPDATE users SET role=?, full_name=?, email=?, company_id=?, scope=?, active=?, perm_grant=?, "
               "perm_deny=?, interface=? WHERE id=?",
               (body.role, body.full_name.strip(), body.email.strip(), company, _scope_json(body.scope),
                int(body.active), grant, deny, interface or None, uid))
    if not body.active:
        auth.revoke_user(uid)
    auditoria.log_action(ctx, "usuario_alterado", u["username"],
                         {"perfil": [u["role"], body.role], "ativo": body.active, "escopo": body.scope.model_dump(),
                          "liberadas": json.loads(grant), "bloqueadas": json.loads(deny),
                          "interface": interface or "do perfil"})
    return _user_out(db.one("SELECT * FROM users WHERE id = ?", (uid,)))


class ResetIn(BaseModel):
    password: str = Field("", max_length=200)      # vazia = o servidor gera uma temporária
    must_change: bool = True


@router.post("/api/users/{uid}/reset")
def reset_user_password(uid: int, body: ResetIn = ResetIn(), ctx=need("users.manage")):
    """O administrador define a senha de outro usuário (ou gera uma temporária, com troca obrigatória no acesso)."""
    u = _target_user(ctx, uid)
    temp = "" if body.password else "Vi" + seguranca.new_recovery_codes(1)[0].replace("-", "") + "7"
    if body.password and (problem := seguranca.password_problem(body.password, u["username"])):
        raise HTTPException(400, problem)
    must = body.must_change or bool(temp)
    db.execute("UPDATE users SET password_hash = ?, must_change = ?, password_changed_at = ? WHERE id = ?",
               (auth.hash_password(body.password or temp), int(must), time.time(), uid))
    auth.revoke_user(uid)
    auditoria.log_action(ctx, "senha_redefinida", u["username"], {"troca_no_acesso": must})
    return {"temporary_password": temp}


@router.post("/api/users/{uid}/mfa-reset")
def reset_user_mfa(uid: int, ctx=need("users.manage")):
    u = _target_user(ctx, uid)
    db.execute("UPDATE users SET mfa_enabled = 0, mfa_secret = NULL, recovery_codes = NULL WHERE id = ?", (uid,))
    auditoria.log_action(ctx, "mfa_desativado", u["username"], {"por": "administrador"})
    return {"ok": True}


@router.delete("/api/users/{uid}/sessions")
def end_user_sessions(uid: int, ctx=need("users.manage")):
    u = _target_user(ctx, uid)
    auth.revoke_user(uid)
    auditoria.log_action(ctx, "sessao_encerrada", u["username"], {"todas": True})
    return {"ok": True}


@router.get("/api/users/{uid}/sessions")
def user_sessions(uid: int, ctx=need("users.manage")):
    _target_user(ctx, uid)
    return db.query("SELECT created_at, last_seen, expires, ip, agent FROM sessions WHERE user_id = ? AND revoked = 0 "
                    "AND expires > ? ORDER BY last_seen DESC", (uid, time.time()))


@router.delete("/api/users/{uid}")
def delete_user(uid: int, ctx=need("users.manage")):
    if uid == ctx.user["id"]:
        raise HTTPException(400, "Você não pode excluir o próprio usuário")
    u = _target_user(ctx, uid)
    if u["role"] == "superadmin" and (db.one("SELECT COUNT(*) AS n FROM users WHERE role = 'superadmin' AND active = 1")
                                       or {"n": 0})["n"] <= 1:
        raise HTTPException(400, "Precisa existir ao menos um superadministrador")
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    db.execute("DELETE FROM user_mosaics WHERE user_id = ?", (uid,))   # mosaicos e favoritos do usuário
    db.execute("DELETE FROM views WHERE user_id = ?", (uid,))
    auditoria.log_action(ctx, "usuario_excluido", u["username"])
    return {"ok": True}


# ====================================================================== empresas e unidades
class CompanyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    document: str = Field("", max_length=40)
    contact: str = Field("", max_length=200)
    modules: list[str] | None = None
    max_cameras: int | None = None
    retention_days: int | None = None
    active: bool = True


@router.get("/api/companies")
def list_companies(request: Request):
    user = auth.current_user(request)
    ctx = acesso.build(request, user)
    sql, args = "SELECT * FROM companies", ()
    if not ctx.superadmin:
        sql, args = "SELECT * FROM companies WHERE id = ?", (ctx.company_id,)
    out = []
    for c in db.query(sql + (" ORDER BY name" if ctx.superadmin else ""), args):
        c["modules"] = json.loads(c["modules"]) if c["modules"] else None
        c["face_policy"] = json.loads(c["face_policy"] or "{}")
        c["cameras"] = (db.one("SELECT COUNT(*) AS n FROM cameras WHERE company_id = ?", (c["id"],)) or {})["n"]
        c["users"] = (db.one("SELECT COUNT(*) AS n FROM users WHERE company_id = ?", (c["id"],)) or {})["n"]
        c.pop("contract_sig", None)
        c["state"] = contratos.state(c["id"])
        out.append(c)
    return out


def _company_values(body: CompanyIn):
    mods = [m for m in (body.modules or []) if m in licenca.MODULES] if body.modules is not None else None
    if mods is not None and "CORE" not in mods:
        mods.insert(0, "CORE")
    return (body.name.strip(), body.document.strip(), body.contact.strip(),
            json.dumps(mods) if mods is not None else None, body.max_cameras or None, body.retention_days or None,
            int(body.active))


@router.post("/api/companies")
def create_company(body: CompanyIn, ctx=need("companies.manage")):
    lic = licenca.state()
    count = (db.one("SELECT COUNT(*) AS n FROM companies") or {"n": 0})["n"]
    if lic.get("max_empresas") and count >= lic["max_empresas"]:
        raise HTTPException(402, f"Limite da licença: {lic['max_empresas']} empresa(s)")
    if db.one("SELECT id FROM companies WHERE name = ?", (body.name.strip(),)):
        raise HTTPException(400, "Já existe uma empresa com esse nome")
    cid = db.execute("INSERT INTO companies (name, document, contact, modules, max_cameras, retention_days, active, "
                     "created_at) VALUES (?,?,?,?,?,?,?,?)", (*_company_values(body), time.time()))
    contratos.sign(cid)
    contratos.history(cid, "criacao", "Cliente criado", ctx.user)
    auditoria.log_action(ctx, "empresa_criada", body.name, body.model_dump(), company_id=cid)
    return empresas.get(cid)


@router.put("/api/companies/{cid}")
def update_company(cid: int, body: CompanyIn, ctx=need("companies.manage")):
    if not db.one("SELECT id FROM companies WHERE id = ?", (cid,)):
        raise HTTPException(404)
    db.execute("UPDATE companies SET name=?, document=?, contact=?, modules=?, max_cameras=?, retention_days=?, active=? "
               "WHERE id=?", (*_company_values(body), cid))
    contratos.sign(cid)
    contratos.history(cid, "contrato", "Dados básicos alterados", ctx.user, body.model_dump())
    auditoria.log_action(ctx, "empresa_alterada", body.name, body.model_dump(), company_id=cid)
    return empresas.get(cid)


@router.delete("/api/companies/{cid}")
def delete_company(cid: int, ctx=need("companies.manage")):
    c = db.one("SELECT * FROM companies WHERE id = ?", (cid,))
    if not c:
        raise HTTPException(404)
    used = {t: (db.one(f"SELECT COUNT(*) AS n FROM {t} WHERE company_id = ?", (cid,)) or {"n": 0})["n"]
            for t in ("cameras", "users", "recorders")}
    if any(used.values()):
        raise HTTPException(400, f"A empresa ainda tem cadastros: {used['cameras']} câmera(s), {used['users']} usuário(s), "
                                 f"{used['recorders']} gravador(es)")
    if (db.one("SELECT COUNT(*) AS n FROM companies") or {"n": 0})["n"] <= 1:
        raise HTTPException(400, "Precisa existir ao menos uma empresa")
    db.execute("DELETE FROM companies WHERE id = ?", (cid,))
    auditoria.log_action(ctx, "empresa_excluida", c["name"], company_id=cid)
    return {"ok": True}


class UnitIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    address: str = Field("", max_length=300)
    company_id: int | None = None


@router.get("/api/units")
def list_units(ctx=need("cameras.view")):
    sql, args = "SELECT u.*, c.name AS company_name, (SELECT COUNT(*) FROM cameras WHERE unit_id = u.id) AS cameras " \
                "FROM units u JOIN companies c ON c.id = u.company_id WHERE 1=1", []
    if ctx.company_id is not None:
        sql += " AND u.company_id = ?"
        args.append(ctx.company_id)
    return db.query(sql + " ORDER BY c.name, u.name", tuple(args))


@router.post("/api/units")
def create_unit(body: UnitIn, ctx=need("cameras.manage")):
    company = body.company_id if ctx.superadmin and body.company_id else ctx.new_company_id()
    try:
        uid = db.execute("INSERT INTO units (company_id, name, address, created_at) VALUES (?,?,?,?)",
                         (company, body.name.strip(), body.address.strip(), time.time()))
    except Exception:
        raise HTTPException(400, "Já existe uma unidade com esse nome")
    auditoria.log_action(ctx, "unidade_criada", body.name, company_id=company)
    return db.one("SELECT * FROM units WHERE id = ?", (uid,))


@router.put("/api/units/{uid}")
def update_unit(uid: int, body: UnitIn, ctx=need("cameras.manage")):
    u = db.one("SELECT * FROM units WHERE id = ?", (uid,))
    if not u:
        raise HTTPException(404)
    ctx.own_company(u["company_id"])
    db.execute("UPDATE units SET name = ?, address = ? WHERE id = ?", (body.name.strip(), body.address.strip(), uid))
    auditoria.log_action(ctx, "unidade_alterada", body.name, company_id=u["company_id"])
    return db.one("SELECT * FROM units WHERE id = ?", (uid,))


@router.delete("/api/units/{uid}")
def delete_unit(uid: int, ctx=need("cameras.manage")):
    u = db.one("SELECT * FROM units WHERE id = ?", (uid,))
    if not u:
        raise HTTPException(404)
    ctx.own_company(u["company_id"])
    db.execute("UPDATE cameras SET unit_id = NULL WHERE unit_id = ?", (uid,))
    db.execute("DELETE FROM units WHERE id = ?", (uid,))
    auditoria.log_action(ctx, "unidade_excluida", u["name"], company_id=u["company_id"])
    return {"ok": True}


@router.get("/api/organization")
def organization(ctx=need("cameras.view")):
    """Valores já usados (para filtros e sugestões): unidades, prédios, pavimentos, setores, áreas, finalidades."""
    sql, args = "SELECT DISTINCT building, floor, sector, area, purpose, group_name FROM cameras WHERE 1=1", []
    s, a = ctx.camera_sql("id")
    rows = db.query(sql + s, tuple(args + a))
    pick = lambda k: sorted({r[k] for r in rows if r[k]})  # noqa: E731
    return {"units": list_units(ctx), "buildings": pick("building"), "floors": pick("floor"),
            "sectors": pick("sector"), "areas": pick("area"), "purposes": pick("purpose"), "groups": pick("group_name")}


# ====================================================================== licença
@router.get("/api/license")
def get_license(ctx=need("license.view")):
    return {**licenca.state(force=True), "uso": licenca.usage(), "avisos": licenca.expiring_alerts()}


class LicenseIn(BaseModel):
    content: str = Field(max_length=200_000)


@router.post("/api/license")
def put_license(body: LicenseIn, ctx=need("license.manage")):
    if not ctx.superadmin:
        raise HTTPException(403, "Apenas o superadministrador instala licenças")
    try:
        st = licenca.install(body.content, ctx.user)
    except licenca.LicenseError as e:
        auditoria.log_action(ctx, "licenca_recusada", "", {"erro": str(e)}, ok=False)
        raise HTTPException(400, str(e))
    auditoria.log_action(ctx, "licenca_instalada", st.get("id") or "", {"plano": st.get("plano"),
                                                                        "modulos": list(st["modulos"])})
    return st


@router.get("/api/license/history")
def license_history(ctx=need("license.view")):
    return licenca.history_list()


# ====================================================================== auditoria
@router.get("/api/audit")
def audit(since: float | None = None, until: float | None = None, user: str = "", action: str = "", q: str = "",
          limit: int = 300, offset: int = 0, ctx=need("audit.view")):
    return {"rows": auditoria.search(ctx.company_id, since, until, user, action, q, limit, offset),
            "actions": auditoria.ACTIONS}


@router.get("/api/audit.csv")
def audit_csv(since: float | None = None, until: float | None = None, user: str = "", action: str = "", q: str = "",
              ctx=need("audit.view")):
    from datetime import datetime

    buf = io.StringIO()
    wr = csv.writer(buf, delimiter=";")
    wr.writerow(["Data e hora", "Usuário", "IP", "Ação", "Alvo", "Resultado", "Detalhes"])
    for r in auditoria.search(ctx.company_id, since, until, user, action, q, 5000):
        wr.writerow([datetime.fromtimestamp(r["ts"]).strftime("%d/%m/%Y %H:%M:%S"), r["username"] or "", r["ip"] or "",
                     r["action_name"], r["target"] or "", "ok" if r["ok"] else "recusado",
                     json.dumps(r["details"], ensure_ascii=False)])
    auditoria.log_action(ctx, "relatorio_exportado", "auditoria", {"formato": "csv"})
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="auditoria.csv"'})
