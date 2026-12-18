"""Perfis, permissões, isolamento por empresa e escopo de câmeras.

Cada requisição autenticada vira um `Ctx`: usuário, permissões efetivas, empresa e as câmeras que ele
pode ver. Todas as rotas da API usam `need("permissao")`, que também confere a licença do módulo
correspondente (FACE, LPR, FLOW, HEATMAP ou CORE).

Superadministrador: vê todas as empresas (pode filtrar uma com o cabeçalho X-Empresa).
Demais perfis: sempre presos à própria empresa e, se configurado, a câmeras/setores/unidades.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException, Request

from . import db

log = logging.getLogger("vms.acesso")

# ------------------------------------------------------------------ permissões
PERMISSIONS = {
    "dashboard.view": "Ver o painel",
    "live.view": "Assistir ao vivo",
    "ptz.control": "Mover câmeras PTZ",
    "ptz.manage": "Gravar presets de PTZ",
    "playback.view": "Assistir gravações",
    "recordings.export": "Exportar vídeos",
    "snapshots.export": "Exportar capturas de imagem (JPG)",
    "exports.history": "Ver o histórico de exportações de todos os usuários",
    "markers.manage": "Editar e excluir marcadores de outros operadores",
    "cameras.view": "Ver câmeras e gravadores",
    "cameras.manage": "Cadastrar e alterar câmeras e gravadores",
    "analytics.manage": "Configurar analíticos (zonas, linhas, sensibilidade)",
    "events.view": "Ver eventos",
    "events.handle": "Atender eventos (reconhecer, comentar, encerrar)",
    "events.assign": "Encaminhar eventos para outra pessoa",
    "face.view": "Ver o monitoramento e as correspondências faciais das suas câmeras",
    "face.database": "Consultar a base de pessoas cadastradas (biometria)",
    "face.manage": "Cadastrar, alterar, desativar e excluir pessoas e coleções (biometria)",
    "face.validate": "Revisar correspondências faciais (confirmar ou descartar)",
    "face.verify": "Verificação facial 1:1 (comparar foto com um cadastro)",
    "face.forensics": "Busca forense por foto (1:N no cadastro e no histórico)",
    "face.config": "Configurar o Vision Face e a política LGPD (finalidade, base legal, retenção)",
    "lpr.view": "Ver leituras de placas e veículos",
    "lpr.manage": "Cadastrar veículos, listas e regras",
    "lpr.review": "Revisar e corrigir leituras",
    "vehicles.view": "Ver a identificação visual de veículos (marca, modelo, cor)",
    "vehicles.review": "Conferir e corrigir identificações de veículos",
    "vehicles.reid": "Buscar o mesmo veículo em outras câmeras",
    "vehicles.manage": "Administrar o módulo Vision Vehicle (modelos, limiares, consulta externa)",
    "flow.view": "Ver contagens e fluxo",
    "heatmap.view": "Ver mapas de calor",
    "reports.view": "Ver relatórios",
    "reports.export": "Exportar relatórios (PDF, Excel, CSV)",
    "users.view": "Ver usuários",
    "users.manage": "Cadastrar usuários e permissões",
    "roles.manage": "Criar e editar perfis de acesso",
    "companies.manage": "Cadastrar empresas e unidades",
    "license.view": "Ver licença",
    "license.manage": "Instalar e renovar licenças",
    "audit.view": "Ver auditoria",
    "servers.view": "Ver saúde dos servidores",
    "settings.manage": "Configurações do servidor, desempenho e backup",
}

# Módulo licenciado que cada permissão exige
PERM_MODULE = {p: ("FACE" if p.startswith("face.") else "LPR" if p.startswith(("lpr.", "vehicles.")) else
                   "FLOW" if p.startswith("flow.") else "HEATMAP" if p.startswith("heatmap.") else "CORE")
               for p in PERMISSIONS}
# Leitura não exige licença em dia (o ao vivo e as gravações nunca param por causa da licença)
READ_ONLY_CORE = {"dashboard.view", "live.view", "ptz.control", "playback.view", "recordings.export", "markers.manage",
                  "snapshots.export", "exports.history",
                  "cameras.view",
                  "events.view", "events.handle", "events.assign", "vehicles.view", "users.view", "license.view", "license.manage",
                  "audit.view", "servers.view", "reports.view", "reports.export", "roles.manage"}

ALL = set(PERMISSIONS)
ROLES = {
    "superadmin": {"name": "Superadministrador", "perms": ALL},
    "admin_empresa": {"name": "Administrador da empresa", "perms": ALL - {"companies.manage", "license.manage",
                                                                          "settings.manage"}},
    "supervisor": {"name": "Supervisor de segurança", "perms": {
        "dashboard.view", "live.view", "ptz.control", "ptz.manage", "playback.view", "recordings.export",
        "snapshots.export", "exports.history", "markers.manage", "cameras.view", "analytics.manage", "events.view", "events.handle", "events.assign", "face.view",
        "face.validate", "face.database", "face.verify", "lpr.view", "lpr.manage", "lpr.review", "vehicles.view", "vehicles.review", "vehicles.reid",
        "flow.view", "heatmap.view", "reports.view",
        "reports.export", "users.view", "servers.view"}},
    "operador": {"name": "Operador de CFTV", "interface": "simples", "perms": {
        "dashboard.view", "live.view", "ptz.control", "playback.view", "cameras.view", "events.view",
        "events.handle", "face.view", "face.database", "face.manage", "face.forensics", "lpr.view", "lpr.review",
        "flow.view", "heatmap.view", "vehicles.view"}},
    "analista": {"name": "Analista", "perms": {
        "dashboard.view", "playback.view", "cameras.view", "events.view", "lpr.view", "vehicles.view", "flow.view",
        "heatmap.view", "reports.view", "reports.export", "servers.view"}},
    "auditor": {"name": "Auditor", "perms": {
        "dashboard.view", "cameras.view", "events.view", "reports.view", "reports.export", "users.view",
        "license.view", "audit.view", "servers.view"}},
    "leitura": {"name": "Somente leitura", "perms": {"dashboard.view", "live.view", "cameras.view", "events.view"}},
}


# ------------------------------------------------------------------ perfis personalizados
# Um perfil próprio fica na tabela `perfis` e é gravado em users.role como "perfil:<id>".
CUSTOM_PREFIX = "perfil:"
_custom_cache: dict = {"t": 0.0, "roles": {}}


def invalidate_roles():
    _custom_cache["t"] = 0.0


def _custom_roles() -> dict:
    if time.time() - _custom_cache["t"] > 5:
        roles = {}
        try:
            for r in db.query("SELECT id, name, description, perms, company_id, interface FROM perfis"):
                try:
                    perms = set(json.loads(r["perms"] or "[]")) & ALL
                except ValueError:
                    perms = set()
                perms.discard("companies.manage")   # nunca por perfil próprio: só o superadministrador
                roles[CUSTOM_PREFIX + str(r["id"])] = {"name": r["name"], "perms": perms, "custom": True,
                                                       "description": r["description"] or "",
                                                       "company_id": r["company_id"],
                                                       "interface": r["interface"] or ""}
        except Exception:  # noqa: BLE001  (banco ainda sem a tabela)
            pass
        _custom_cache.update(t=time.time(), roles=roles)
    return _custom_cache["roles"]


def get_role(role_id: str) -> dict | None:
    """Perfil padrão do sistema ou perfil próprio; None se não existir."""
    if role_id in ROLES:
        return ROLES[role_id]
    return _custom_roles().get(role_id)


def all_roles() -> dict:
    return {**ROLES, **_custom_roles()}


def role_visible(role: dict, company_id: int | None, superadmin: bool) -> bool:
    """Perfil próprio de uma empresa só existe para ela; os do servidor (sem empresa) valem para todas."""
    return superadmin or not role.get("custom") or role.get("company_id") in (None, company_id)


def user_perms(user: dict) -> set:
    """Permissões efetivas: as do perfil, mais as exceções individuais (liberar / bloquear)."""
    role = get_role(user.get("role") or "") or ROLES["leitura"]
    perms = set(role["perms"])
    if user.get("role") == "superadmin":
        return perms
    for key, op in (("perm_grant", "add"), ("perm_deny", "sub")):
        try:
            extra = set(json.loads(user.get(key) or "[]")) & ALL
        except ValueError:
            extra = set()
        perms = perms | extra if op == "add" else perms - extra
    return perms


# ------------------------------------------------------------------ interface de cada usuário
# "simples" é a tela do operador: só Monitoramento (com os alertas ao lado), Eventos e Reprodução, sem telas
# de configuração. Não muda as permissões (a API continua valendo pelo perfil): muda só o que a tela mostra.
# O perfil define o padrão e o cadastro do usuário pode fixar uma ou outra.
INTERFACES = ("simples", "completa")
# Quem administra usuários, perfis, licença ou o servidor nunca fica na tela simples (não teria como voltar)
ADMIN_PERMS = {"users.manage", "roles.manage", "settings.manage", "companies.manage", "license.manage"}


def clean_interface(value: str | None) -> str:
    """"simples", "completa" ou "" (segue o perfil)."""
    value = (value or "").strip().lower()
    return value if value in INTERFACES else ""


def user_interface(user: dict, perms: set | None = None) -> str:
    """Interface efetiva do usuário: a do cadastro dele, senão a do perfil, senão a completa."""
    perms = user_perms(user) if perms is None else perms
    if user.get("role") == "superadmin" or perms & ADMIN_PERMS:
        return "completa"
    own = clean_interface(user.get("interface"))
    if own:
        return own
    role = get_role(user.get("role") or "") or {}
    return "simples" if role.get("interface") == "simples" else "completa"


# ------------------------------------------------------------------ contexto da requisição
@dataclass
class Ctx:
    user: dict
    perms: set
    company_id: int | None          # None = superadministrador vendo todas as empresas
    scope: dict = field(default_factory=dict)
    ip: str = ""
    _cams: set | None = None
    _loaded: bool = False
    credencial: dict | None = None   # D6: acesso com credencial emitida pela Central (credencial_central.py)
    chave_central: str = ""

    @property
    def superadmin(self) -> bool:
        return self.user["role"] == "superadmin"

    @property
    def username(self) -> str:
        return self.user["username"]

    def can(self, perm: str) -> bool:
        if perm not in self.perms:
            return False
        from . import licenca

        mod = PERM_MODULE.get(perm, "CORE")
        if mod == "CORE":
            return perm in READ_ONLY_CORE or licenca.core_writable()
        ok = licenca.module_ok(mod, self.company_id or self.user.get("company_id"))
        if ok and mod == "FACE":
            from .face import licenca as face_lic

            feat = face_lic.PERM_FEATURE.get(perm)
            ok = feat is None or feat in face_lic.features()
        return ok

    def require(self, perm: str):
        if perm not in self.perms:
            raise HTTPException(403, f"Sem permissão: {PERMISSIONS.get(perm, perm)}")
        if not self.can(perm):
            mod = PERM_MODULE.get(perm, "CORE")
            raise HTTPException(402, f"Recurso não licenciado ou licença vencida (módulo {mod}). "
                                     "Veja Configurações → Licenciamento.")

    # ---------------------------------------------------------- câmeras visíveis
    def camera_ids(self) -> set | None:
        """Ids das câmeras que o usuário pode ver (None = todas, só para superadmin sem filtro)."""
        if self._loaded:
            return self._cams
        self._loaded = True
        cams = self.scope.get("cameras")
        sectors = self.scope.get("sectors")
        units = self.scope.get("units")
        if self.company_id is None and not (cams or sectors or units):
            self._cams = None
            return None
        sql, args = "SELECT id FROM cameras WHERE 1=1", []
        if self.company_id is not None:
            sql += " AND company_id = ?"
            args.append(self.company_id)
        rows = db.query(sql, tuple(args))
        ids = {r["id"] for r in rows}
        if cams or sectors or units:
            allowed = set(cams or [])
            if sectors or units:
                q, a = "SELECT id FROM cameras WHERE 0", []
                if sectors:
                    q += f" OR sector IN ({','.join('?' * len(sectors))})"
                    a += list(sectors)
                if units:
                    q += f" OR unit_id IN ({','.join('?' * len(units))})"
                    a += list(units)
                allowed |= {r["id"] for r in db.query(q, tuple(a))}
            ids &= allowed
        self._cams = ids
        return ids

    def check_camera(self, cid: int):
        ids = self.camera_ids()
        if ids is not None and cid not in ids:
            raise HTTPException(404, "Câmera não encontrada")
        if not db.one("SELECT id FROM cameras WHERE id = ?", (cid,)):
            raise HTTPException(404, "Câmera não encontrada")

    def camera_sql(self, column: str = "camera_id") -> tuple[str, list]:
        """Trecho SQL para filtrar por câmeras visíveis (ex.: em eventos)."""
        ids = self.camera_ids()
        if ids is None:
            return "", []
        if not ids:
            return f" AND {column} IN (-1)", []
        return f" AND {column} IN ({','.join('?' * len(ids))})", sorted(ids)

    def company_sql(self, column: str = "company_id") -> tuple[str, list]:
        """Trecho SQL para cadastros da empresa (pessoas, placas, gravadores...)."""
        if self.company_id is None:
            return "", []
        return f" AND ({column} = ?)", [self.company_id]

    def own_company(self, company_id: int | None):
        """Confere se o registro pertence à empresa do usuário."""
        if self.company_id is not None and company_id not in (self.company_id,):
            raise HTTPException(404, "Registro não encontrado")

    def new_company_id(self) -> int | None:
        """Empresa para novos cadastros."""
        if self.company_id is not None:
            return self.company_id
        from . import empresas

        return empresas.default_company_id()

    def event_type_ok(self, type_: str) -> bool:
        if type_.startswith("rosto"):
            return self.can("face.view")
        if type_.startswith("placa"):
            return self.can("lpr.view")
        return True


def build(request: Request | None, user: dict, company_header: str | None = None) -> Ctx:
    scope = {}
    try:
        scope = json.loads(user.get("scope") or "{}")
    except ValueError:
        pass
    company = user.get("company_id")
    if user["role"] == "superadmin":
        company = None
        if company_header and str(company_header).isdigit():
            company = int(company_header)
    elif company is None:
        from . import empresas

        company = empresas.default_company_id()
    ip = request.client.host if request is not None and request.client else ""
    return Ctx(user=user, perms=user_perms(user), company_id=company, scope=scope, ip=ip)


def _ctx_credencial(token: str, ip: str) -> Ctx:
    from . import credencial_central

    try:
        return credencial_central.contexto(token, ip)
    except credencial_central.CredencialInvalida as e:
        raise HTTPException(401, f"Credencial da Central recusada ({e})") from None


def ctx_from_request(request: Request) -> Ctx:
    from . import auth

    cred = request.query_params.get("credencial")
    if cred:
        # D6: operador da Central. Só leitura: a credencial vale para GET (vídeo, imagens, linha do tempo).
        if request.method not in ("GET", "HEAD"):
            raise HTTPException(403, "A credencial da Central só permite consultar")
        return _ctx_credencial(cred, request.client.host if request.client else "")
    user = auth.current_user(request)
    return build(request, user, request.headers.get("x-empresa") or request.query_params.get("empresa"))


def ctx_ws(ws) -> tuple[Ctx | None, object]:
    """Contexto de uma conexão WebSocket (vídeo): sessão do próprio servidor ou credencial da Central.
    Devolve (ctx, vigia) — ctx None = recusar (código 4401)."""
    from . import auth

    cred = ws.query_params.get("credencial")
    ip = ws.client.host if ws.client else ""
    if cred:
        from . import credencial_central

        try:
            ctx = credencial_central.contexto(cred, ip)
        except credencial_central.CredencialInvalida as e:
            log.info("credencial da Central recusada (%s) de %s", e, ip)
            return None, None
        return ctx, credencial_central.Vigia(ctx)
    token = ws.cookies.get(auth.COOKIE)
    user = auth.read_token(token)
    if not user or user["must_change"]:
        return None, None
    return build(None, user, ws.headers.get("x-empresa")), auth.SessionWatch(token)


def vigia(request: Request, ctx: Ctx):
    """Vigia de uma conexão longa (HTTP) já autorizada: sessão ou credencial."""
    from . import auth, credencial_central

    if ctx.credencial is not None:
        return credencial_central.Vigia(ctx)
    return auth.SessionWatch(request.cookies.get(auth.COOKIE))


def need(*perms: str):
    """Dependência FastAPI: exige login e todas as permissões indicadas (e a licença do módulo)."""

    def dep(request: Request) -> Ctx:
        ctx = ctx_from_request(request)
        for p in perms:
            ctx.require(p)
        return ctx

    return Depends(dep)


def need_any(*perms: str):
    """Exige ao menos uma das permissões."""

    def dep(request: Request) -> Ctx:
        ctx = ctx_from_request(request)
        if not any(ctx.can(p) for p in perms):
            for p in perms:
                if p in ctx.perms:
                    ctx.require(p)
            raise HTTPException(403, "Sem permissão")
        return ctx

    return Depends(dep)


def event_scope(ctx) -> tuple[str, list]:
    """Eventos visíveis: câmeras permitidas, empresa e módulos licenciados (rostos e placas)."""
    sql, args = "", []
    ids = ctx.camera_ids()
    if ids is not None:
        cams = sorted(ids) or [-1]
        sql += f" AND (camera_id IN ({','.join('?' * len(cams))})"
        args += cams
        if ctx.company_id is not None:
            sql += " OR (camera_id IS NULL AND (company_id = ? OR company_id IS NULL))"
            args.append(ctx.company_id)
        sql += ")"
    if not ctx.can("face.view"):
        sql += " AND type NOT LIKE 'rosto%'"
    if not ctx.can("lpr.view"):
        sql += " AND type NOT LIKE 'placa%'"
    return sql, args
