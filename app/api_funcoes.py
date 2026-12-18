"""API das funções do servidor e da IA pela rede (D3): Manutenção > Funções deste servidor."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import auditoria, db, funcoes
from .acesso import need

router = APIRouter()


def _superadmin(ctx):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador")


def _situacao() -> dict:
    from . import agente
    from .ai import processo, rede

    out = funcoes.situacao()
    out["registrado"] = agente.registrado()
    out["servidor_ia"] = rede.situacao_servidor()
    out["autorizados"] = [{"uid": u} | v for u, v in rede.autorizados().items()]
    out["pedidos"] = sorted(({"uid": u} | v for u, v in rede.pedidos().items()),
                            key=lambda x: x.get("ultimo", 0), reverse=True)
    out["ia_remota"] = processo.process().status() if processo.origem() == "remota" else None
    r = db.one("SELECT value FROM settings WHERE key = 'funcoes:ia_remota_uid'")
    out["ia_remota_uid"] = r["value"] if r else ""
    return out


class FuncoesIn(BaseModel):
    ativas: list[str] = Field(default_factory=list, max_length=10)
    ia_remota: str = Field("", max_length=300)
    porta: int = funcoes.PORTA_IA_PADRAO


class TesteIn(BaseModel):
    endereco: str = Field(..., min_length=1, max_length=300)


@router.get("/api/funcoes")
def ver(ctx=need("settings.manage")):
    _superadmin(ctx)
    return _situacao()


@router.put("/api/funcoes")
def salvar(body: FuncoesIn, ctx=need("settings.manage")):
    _superadmin(ctx)
    antes = funcoes.salvas()
    try:
        depois = funcoes.salvar(body.ativas, body.ia_remota, body.porta)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if depois["ia_remota"] != antes["ia_remota"]:
        # Endereço novo: o servidor de IA de lá é conhecido de novo na próxima conexão
        db.execute("DELETE FROM settings WHERE key = 'funcoes:ia_remota_uid'")
    auditoria.log_action(ctx, "funcoes_alteradas", ",".join(depois["ativas"]),
                         {"antes": antes, "depois": depois})
    return _situacao()


@router.post("/api/funcoes/testar-ia-remota")
def testar(body: TesteIn, ctx=need("settings.manage")):
    _superadmin(ctx)
    from .ai import rede

    return rede.testar(body.endereco)


@router.post("/api/ia-rede/pedidos/{uid}/autorizar")
def autorizar(uid: str, ctx=need("settings.manage")):
    _superadmin(ctx)
    from .ai import rede

    try:
        item = rede.autorizar(uid, ctx.username)
    except KeyError:
        raise HTTPException(404, "Pedido não encontrado") from None
    auditoria.log_action(ctx, "ia_rede_autorizado", item.get("nome") or uid, {"uid": uid, "ip": item.get("ip")})
    return _situacao()


@router.delete("/api/ia-rede/pedidos/{uid}")
def recusar(uid: str, ctx=need("settings.manage")):
    _superadmin(ctx)
    from .ai import rede

    if not rede.recusar(uid):
        raise HTTPException(404, "Pedido não encontrado")
    auditoria.log_action(ctx, "ia_rede_recusado", uid, {"uid": uid})
    return _situacao()


@router.delete("/api/ia-rede/autorizados/{uid}")
def revogar(uid: str, ctx=need("settings.manage")):
    _superadmin(ctx)
    from .ai import rede

    if not rede.revogar(uid):
        raise HTTPException(404, "Servidor não autorizado")
    auditoria.log_action(ctx, "ia_rede_revogado", uid, {"uid": uid})
    return _situacao()
