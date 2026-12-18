"""D6 — buscas pedidas pela Central para o operador multi-servidor (comandos ``busca.*`` pelo canal mTLS).

A Central manda o mesmo pedido a todos os servidores das instalações que o operador pode ver e junta as
respostas. Cada servidor responde só com as câmeras que a Central autorizou (identificador global) e registra a
busca na própria auditoria, com o operador e o motivo. As fotos não vão no resultado: a tela da Central as
carrega direto daqui com a credencial de acesso (app/credencial_central.py).

* ``busca.placas``: registro diário de placas (``plates_log``).
* ``busca.faces``: busca forense por foto no histórico de correspondências (exige o módulo FACE com o recurso de
  busca forense nesta licença e o reconhecimento facial funcionando aqui).
* ``credenciais.revogar``: operador desativado ou alterado na Central — credenciais emitidas antes deixam de valer.
"""
from __future__ import annotations

import base64
import binascii
import logging
from datetime import datetime

from . import db

log = logging.getLogger("busca_central")

LIMITE_PLACAS = 300
LIMITE_FACES = 50
FOTO_MAX = 4 * 1024 * 1024


class ErroBusca(Exception):
    pass


def _contexto(dados: dict, perms: set):
    """Contexto de leitura com as câmeras que a Central autorizou para o operador."""
    from . import acesso, empresas

    uids = [str(u) for u in (dados.get("cameras") or [])[:5000] if isinstance(u, str)]
    ids = [r["id"] for r in db.query(f"SELECT id FROM cameras WHERE uid IN ({','.join('?' * len(uids)) or 'NULL'})",
                                     tuple(uids))] if uids else []
    usuario = {"id": None, "username": f"{str(dados.get('usuario') or '')[:100]} (Central)", "role": "central",
               "company_id": None, "must_change": 0, "active": 1, "scope": "{}"}
    return acesso.Ctx(user=usuario, perms=perms, company_id=empresas.default_company_id(),
                      scope={"cameras": ids or [-1]})


def _dia(v) -> str | None:
    v = str(v or "").strip()[:10]
    if not v:
        return None
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ErroBusca("data inválida (use AAAA-MM-DD)") from None
    return v


def _cameras() -> dict[int, dict]:
    return {r["id"]: r for r in db.query("SELECT id, uid, name FROM cameras")}


def placas(dados: dict) -> dict:
    from . import auditoria, licenca, plates_log

    if not licenca.module_ok("LPR"):
        raise ErroBusca("módulo de placas (LPR) não licenciado neste servidor")
    ctx = _contexto(dados, {"lpr.view"})
    ids = ctx.camera_ids() or set()
    q = str(dados.get("q") or "")[:20]
    desde, ate = _dia(dados.get("desde")), _dia(dados.get("ate"))
    cams = _cameras()
    rows = [r for r in plates_log.search(q, desde, ate, None, LIMITE_PLACAS * 3) if set(r["cameras"]) & ids]
    listas = {r["plate"]: r for r in db.query("SELECT plate, list, owner FROM plates")}
    out = []
    for r in rows[:LIMITE_PLACAS]:
        visiveis = [c for c in r["cameras"] if c in ids]
        melhor = r.get("best_camera") if r.get("best_camera") in ids else (visiveis[0] if visiveis else None)
        info = listas.get(r["plate"]) or {}
        out.append({"placa": r["plate"], "dia": r["day"], "primeira": r["first_ts"], "ultima": r["last_ts"],
                    "leituras": r["count"], "confianca": round(float(r.get("best_conf") or 0), 3),
                    "exata": bool(r.get("exact")), "lista": info.get("list"),
                    "cameras": [{"uid": cams[c]["uid"], "nome": cams[c]["name"], "id_local": c}
                                for c in visiveis if c in cams],
                    "camera_uid": cams[melhor]["uid"] if melhor in cams else "",
                    "foto": r.get("snapshot") if melhor is not None and r.get("snapshot") else ""})
    auditoria.log_action(ctx, "central_busca_placas", q or "(todas)",
                         {"desde": desde, "ate": ate, "resultados": len(out), "cameras": len(ids)})
    return {"resultados": out, "total": len(rows)}


def faces(dados: dict) -> dict:
    import cv2
    import numpy as np

    from . import auditoria, licenca
    from .face import ajustes
    from .face import api as face_api
    from .face import licenca as face_lic
    from .face.servico import FaceUnavailable, service

    motivo = str(dados.get("motivo") or "").strip()
    if len(motivo) < 10:
        raise ErroBusca("justificativa da busca obrigatória (mínimo 10 caracteres)")
    if not licenca.module_ok("FACE") or "FORENSICS" not in face_lic.features():
        raise ErroBusca("busca forense facial não licenciada neste servidor")
    try:
        foto = base64.b64decode(str(dados.get("foto") or ""), validate=True)
    except (ValueError, binascii.Error):
        raise ErroBusca("foto inválida") from None
    if not foto or len(foto) > FOTO_MAX:
        raise ErroBusca("foto vazia ou grande demais")
    img = cv2.imdecode(np.frombuffer(foto, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ErroBusca("arquivo de imagem inválido")
    try:
        service.ensure()
    except FaceUnavailable as e:
        raise ErroBusca(f"reconhecimento facial indisponível neste servidor: {e}") from None
    res = service.analyze(img, min_face_px=32, only_best=True, embed=False)
    if not res:
        raise ErroBusca("nenhum rosto encontrado na foto")
    if not res[0].quality.ok:
        raise ErroBusca("foto recusada pela avaliação de qualidade: " + "; ".join(res[0].quality.reasons))
    emb = service.embed(res[0].aligned)
    ctx = _contexto(dados, {"face.view", "face.forensics"})
    desde, ate = _dia(dados.get("desde")) or "", _dia(dados.get("ate")) or ""
    analisados, achados = face_api.buscar_no_historico(ctx, service.model, emb, desde, ate, None, LIMITE_FACES)
    cams = _cameras()
    out = [{"id": m["id"], "quando": m["ts"], "camera_uid": (cams.get(m["camera_id"]) or {}).get("uid", ""),
            "camera": m.get("camera") or "", "pessoa": m.get("person"), "lista": m.get("person_list"),
            "similaridade": m["search_similarity"], "acima_do_limiar": bool(m["above_threshold"]),
            "situacao": m.get("status_name") or m.get("status"), "foto": m.get("snapshot") or ""} for m in achados]
    auditoria.log_action(ctx, "face_busca_forense", "histórico (pedido pela Central)",
                         {"motivo": motivo[:300], "operador": str(dados.get("usuario") or "")[:120],
                          "analisados": len(analisados), "resultados": len(out), "inicio": desde, "fim": ate})
    return {"resultados": out, "analisados": len(analisados), "limiar": ajustes.threshold()}


def executar(tipo: str, dados: dict) -> tuple[bool, str, dict]:
    from . import credencial_central

    try:
        if tipo == "busca.placas":
            r = placas(dados)
            return True, f"{len(r['resultados'])} placa(s)", r
        if tipo == "busca.faces":
            r = faces(dados)
            return True, f"{len(r['resultados'])} resultado(s)", r
        if tipo == "credenciais.revogar":
            r = credencial_central.revogar(dados.get("usuario", ""), dados.get("ate"))
            r["acesso_local_desativado"] = credencial_central.desativar_locais(r["usuario"])   # D7: painel
            return True, f"credenciais de {r['usuario']} revogadas", r
    except (ErroBusca, credencial_central.CredencialInvalida) as e:
        return False, str(e), {}
    except Exception as e:  # noqa: BLE001 — a resposta volta para a Central com o erro
        log.exception("comando %s", tipo)
        return False, f"erro neste servidor: {e}", {}
    return False, "comando desconhecido", {}
