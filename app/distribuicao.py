"""D4 — câmeras que mudam de servidor e tarefas de IA, do lado do servidor.

A Central decide (manual, assistido ou automático; central/distribuicao.py) e manda comandos pelo canal do agente:

* ``camera.importar``: cadastra (ou religa) aqui uma câmera vinda de outro servidor, com o MESMO identificador
  global. Passa pelas mesmas conferências do cadastro: função de vídeo, licença de câmeras e de analíticos,
  política de reconhecimento facial. Repetir o comando não duplica nada (a Central reenvia se a resposta se perder).
* ``camera.liberar``: a câmera foi para outro servidor: fica desligada aqui (as gravações continuam aqui, para
  consulta) e marcada com o destino. Se a câmera voltar para cá, ``camera.importar`` religa o mesmo cadastro.
* ``camera.ritmo``: ritmo e prioridade de um analítico da câmera (detecção, placas, faces).

As configurações das câmeras sobem para a Central pelo canal mTLS (``configs``) para que ela consiga transferir a
câmera e, no modo automático, redistribuir as câmeras de um servidor que caiu. Nada disso existe sem Central.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from types import SimpleNamespace

from . import auditoria, db, seguranca

log = logging.getLogger("vms.distribuicao")

# Campos que viajam com a câmera (o resto é deste servidor: id local, gravador, empresa, datas)
CAMPOS = ("name", "main_url", "sub_url", "enabled", "record", "analytics", "group_name", "onvif_port",
          "live_stream", "analytics_stream", "building", "floor", "sector", "area", "purpose", "location", "notes")
ANALITICOS = ("deteccao", "placas", "faces")
CENTRAL = {"username": "Central de Infraestrutura", "role": "superadmin"}


class ErroDistribuicao(Exception):
    pass


def _ctx():
    """Quem age nos comandos da Central (auditoria e aviso às estações)."""
    return SimpleNamespace(user=CENTRAL, username=CENTRAL["username"], ip="", company_id=None)


# ------------------------------------------------------------------ configuração (para a Central)
def configuracao(cam: dict) -> dict:
    """Configuração completa e portável de uma câmera (endereços abertos: vai só pelo canal mTLS)."""
    out = {k: cam.get(k) for k in CAMPOS}
    out["main_url"] = seguranca.open_url(cam.get("main_url"))
    out["sub_url"] = seguranca.open_url(cam.get("sub_url"))
    try:
        out["analytics"] = json.loads(cam.get("analytics") or "{}")
    except ValueError:
        out["analytics"] = {}
    out["enabled"], out["record"] = bool(cam.get("enabled")), bool(cam.get("record"))
    out["uid"] = cam.get("uid")
    return out


def configs() -> list[tuple[str, str, str]]:
    """(uid, json, hash) de cada câmera que é deste servidor (as transferidas daqui não contam)."""
    out = []
    for c in db.query("SELECT * FROM cameras WHERE uid IS NOT NULL AND COALESCE(transferida_para, '') = '' "
                      "ORDER BY id"):
        texto = json.dumps(configuracao(c), ensure_ascii=False, sort_keys=True, default=str)
        out.append((c["uid"], texto, hashlib.sha256(texto.encode()).hexdigest()))
    return out


def assinatura_configs() -> str:
    """Muda quando qualquer configuração muda: o agente só reenvia nesse caso."""
    h = hashlib.sha256()
    for uid, _, hs in configs():
        h.update(f"{uid}:{hs};".encode())
    return h.hexdigest()


# ------------------------------------------------------------------ comandos da Central
def _uid(v) -> str:
    try:
        return str(uuid.UUID(str(v)))
    except (TypeError, ValueError):
        raise ErroDistribuicao("identificador de câmera inválido") from None


def importar(dados: dict) -> dict:
    """Cadastra (ou religa) a câmera vinda de outro servidor. Devolve {id, uid, nome, novo}."""
    from fastapi import HTTPException

    from . import cercas, empresas, funcoes, licenca
    from .camera import manager

    cfg = dados.get("config") or {}
    uid = _uid(cfg.get("uid"))
    origem = str(dados.get("origem") or "")[:80]
    if not funcoes.tem("video"):
        raise ErroDistribuicao("este servidor não tem a função de vídeo")
    nome = str(cfg.get("name") or "").strip()[:120]
    main = str(cfg.get("main_url") or "").strip()
    if not nome or not main:
        raise ErroDistribuicao("configuração da câmera incompleta (nome ou endereço)")
    from .main import _check_url   # mesmas regras do cadastro (arquivo de vídeo nunca dentro da pasta de dados)

    try:
        _check_url(main)
        _check_url(str(cfg.get("sub_url") or "").strip() or None)
    except HTTPException as e:
        raise ErroDistribuicao(f"endereço da câmera recusado: {e.detail}") from None
    analiticos = cfg.get("analytics") if isinstance(cfg.get("analytics"), dict) else {}
    valores = {
        "name": nome, "main_url": seguranca.seal_url(main),
        "sub_url": seguranca.seal_url(str(cfg.get("sub_url") or "").strip() or None),
        "record": int(bool(cfg.get("record", True))),
        "group_name": str(cfg.get("group_name") or "").strip()[:80] or "Grupo Padrão",
        "onvif_port": int(cfg.get("onvif_port") or 80),
        "live_stream": cfg.get("live_stream") if cfg.get("live_stream") in ("auto", "main", "sub") else "auto",
        "analytics_stream": cfg.get("analytics_stream") if cfg.get("analytics_stream") in ("sub", "main") else "sub",
        **{k: (str(cfg.get(k))[:200] if cfg.get(k) else None)
           for k in ("building", "floor", "sector", "area", "purpose", "location", "notes")},
    }
    existente = db.one("SELECT * FROM cameras WHERE uid = ?", (uid,))
    novo = existente is None
    if novo or existente["transferida_para"]:   # câmera que tinha ido embora volta a ocupar vaga na licença
        try:
            licenca.check_cameras(1, empresas.default_company_id() if novo else existente["company_id"])
        except licenca.LicenseError as e:
            raise ErroDistribuicao(f"licença deste servidor: {e}") from None
    if novo:
        empresa = empresas.default_company_id()
        cid = db.insert_camera(
            ("uid", "enabled", "analytics", "created_at", "company_id", *valores),
            (uid, 0, "{}", time.time(), empresa, *valores.values()))
    else:
        cid = existente["id"]
        sets = ", ".join(f"{k} = ?" for k in valores)
        db.execute(f"UPDATE cameras SET {sets}, enabled = 0 WHERE id = ?", (*valores.values(), cid))
    # Analíticos pelas mesmas regras do editor (licença de módulos, limite de câmeras com IA, LGPD dos rostos)
    try:
        if analiticos:
            analiticos = dict(analiticos)
            analiticos.pop("rev", None)
            cercas.apply(_ctx(), cid, analiticos, source="central")
    except HTTPException as e:
        if novo:
            db.execute("DELETE FROM cameras WHERE id = ?", (cid,))
        raise ErroDistribuicao(f"analíticos não aceitos aqui: {e.detail}") from None
    ligar = bool(cfg.get("enabled", True))
    db.execute("UPDATE cameras SET enabled = ?, transferida_para = NULL, transferida_em = NULL WHERE id = ?",
               (int(ligar), cid))
    manager.restart(cid)
    auditoria.log_action(_ctx(), "camera_recebida", str(cid), {"uid": uid, "nome": nome, "origem": origem,
                                                               "nova": novo})
    log.info("câmera %s (%s) recebida de %s pela Central", nome, uid, origem or "outro servidor")
    return {"id": cid, "uid": uid, "nome": nome, "novo": novo, "ligada": ligar}


def liberar(dados: dict) -> dict:
    """A câmera foi para outro servidor: desliga aqui e marca o destino. As gravações ficam."""
    from .camera import manager

    uid = _uid(dados.get("uid"))
    destino = str(dados.get("destino") or "")[:80] or "outro servidor"
    cam = db.one("SELECT id, name, enabled FROM cameras WHERE uid = ?", (uid,))
    if cam is None:
        return {"uid": uid, "existia": False}
    db.execute("UPDATE cameras SET enabled = 0, transferida_para = ?, transferida_em = ? WHERE id = ?",
               (destino, time.time(), cam["id"]))
    manager.remove(cam["id"])
    auditoria.log_action(_ctx(), "camera_transferida", str(cam["id"]), {"uid": uid, "nome": cam["name"],
                                                                         "destino": destino})
    log.info("câmera %s (%s) transferida para %s: desligada aqui", cam["name"], uid, destino)
    return {"uid": uid, "existia": True, "id": cam["id"]}


def ritmo(dados: dict) -> dict:
    """Ritmo (análises/s) e prioridade de um analítico da câmera."""
    from fastapi import HTTPException

    from . import cercas
    from .analytics import merged_config

    uid = _uid(dados.get("uid"))
    analitico = dados.get("analitico")
    if analitico not in ANALITICOS:
        raise ErroDistribuicao("analítico desconhecido")
    cam = db.one("SELECT id, analytics FROM cameras WHERE uid = ?", (uid,))
    if cam is None:
        raise ErroDistribuicao("câmera não existe neste servidor")
    cfg = merged_config(json.loads(cam["analytics"] or "{}"))
    alvo = cfg if analitico == "deteccao" else cfg["lpr" if analitico == "placas" else "face"]
    if dados.get("ritmo") is not None:
        r = float(dados["ritmo"])
        minimo = 0.0 if analitico == "placas" else 0.2
        if not minimo <= r <= (25 if analitico == "faces" else 30):
            raise ErroDistribuicao("ritmo fora do permitido (detecção: 0,2 a 30 análises/s; placas: 0 a 30, "
                                   "0 = acompanha a detecção; faces: 0,2 a 25)")
        alvo["fps"] = round(r, 2)
    if dados.get("prioridade") is not None:
        if dados["prioridade"] not in ("alta", "normal", "baixa"):
            raise ErroDistribuicao("prioridade inválida")
        cfg["prioridade"] = dados["prioridade"]
    cfg.pop("rev", None)
    try:
        novo = cercas.apply(_ctx(), cam["id"], cfg, source="central")
    except HTTPException as e:
        raise ErroDistribuicao(str(e.detail)) from None
    return {"uid": uid, "fps": novo.get("fps"), "placas_fps": novo["lpr"].get("fps"),
            "faces_fps": novo["face"].get("fps"), "prioridade": novo.get("prioridade")}


def executar(tipo: str, dados: dict) -> tuple[bool, str, dict]:
    """Comando da Central -> (ok, detalhe, resultado)."""
    try:
        if tipo == "camera.importar":
            r = importar(dados)
            return True, f"câmera {r['nome']} {'cadastrada' if r['novo'] else 'religada'} neste servidor", r
        if tipo == "camera.liberar":
            r = liberar(dados)
            return True, "câmera desligada neste servidor" if r["existia"] else "câmera não existia aqui", r
        if tipo == "camera.ritmo":
            r = ritmo(dados)
            return True, "ritmo do analítico alterado", r
    except ErroDistribuicao as e:
        return False, str(e), {}
    except Exception as e:  # noqa: BLE001 — a resposta chega à Central em vez de derrubar o canal
        log.exception("comando %s da Central", tipo)
        return False, f"erro neste servidor: {e}", {}
    return False, "comando desconhecido", {}


# ------------------------------------------------------------------ tarefas de IA (AI Task Manager da Central)
def tarefas(worker) -> tuple[list[dict], float]:
    """Tarefas de IA de uma câmera em execução e a carga que ela pede ao detector (análises/s)."""
    from . import desempenho
    from .ai import processo
    from .ai.agenda import distribuidor

    a = worker.analytics
    cfg = a.cfg
    if not cfg.get("enabled"):
        return [], 0.0
    sem_imagem = worker.frame is None or time.time() - worker.frame_ts > 5
    erro, erro_ts = getattr(worker, "ai_erro", ""), getattr(worker, "ai_erro_ts", 0.0)
    erro_recente = bool(erro) and time.time() - erro_ts < 30
    origem = processo.origem()
    efetivo = distribuidor.efetivo(worker.id)
    pedido = float(cfg.get("fps", 5))
    feito, _ = a.rates()

    def estado(rodou: float) -> str:
        if sem_imagem:
            return "sem_imagem"
        if origem == "nenhuma":
            return "sem_ia"
        if erro_recente:
            return "sem_ia" if erro.startswith("IA indisponível") else "erro"
        if efetivo is not None and efetivo < pedido * 0.95:
            return "limitada"
        return "rodando" if rodou or time.time() - a.stats.get("ultima", 0) < 10 else "parada"

    ultima = float(a.stats.get("ultima") or 0)
    out = [{"analitico": "deteccao", "modelo": desempenho.detector_model(), "prioridade": cfg.get("prioridade", "normal"),
            "ritmo": pedido, "efetivo": float(efetivo or 0), "conseguido": float(feito), "estado": estado(feito),
            "erro": erro if erro_recente else "", "ultima": ultima, "ms": float(a.stats.get("last_ms") or 0)}]
    lpr = cfg["lpr"]
    if lpr.get("enabled"):
        info = a.lpr_info
        out.append({"analitico": "placas", "modelo": "placas", "prioridade": cfg.get("prioridade", "normal"),
                    "ritmo": float(lpr.get("fps") or 0), "efetivo": 0.0,
                    "conseguido": float(a.lpr_taxa()), "estado": estado(a.lpr_taxa()),
                    "erro": erro if erro_recente else "", "ultima": float(a.lpr_ultima),
                    "ms": float(info.get("last_ms") or 0)})
    face = cfg["face"]
    if face.get("enabled"):
        try:
            from .face.pipeline import pipeline

            st = pipeline.camera_status(worker.id)
        except Exception:  # noqa: BLE001
            st = {}
        out.append({"analitico": "faces", "modelo": "faces", "prioridade": cfg.get("prioridade", "normal"),
                    "ritmo": float(face.get("fps") or 0), "efetivo": 0.0,
                    "conseguido": float(st.get("analyzed_fps") or 0),
                    "estado": estado(float(st.get("analyzed_fps") or 0)),
                    "erro": erro if erro_recente else "", "ultima": float(st.get("last_event_ts") or 0),
                    "ms": float(st.get("lat_p50") or 0)})
    return out, pedido


def situacao_ia() -> dict:
    """Capacidade medida da IA (nunca presumida), demanda e estado do processo, para a Central."""
    from .ai import processo
    from .ai.agenda import distribuidor

    origem = processo.origem()
    st = distribuidor.status()
    estado = "ok"
    if origem == "nenhuma":
        estado = "desligada"
    elif processo.externo():
        p = processo.status() or {}
        estado = {"ok": "ok", "falhou": "falhou", "parado": "parado"}.get(p.get("state"), p.get("state") or "parado")
        if estado == "ok" and p.get("force_cpu"):
            estado = "so_processador"   # a placa de vídeo falhou e a IA voltou só no processador
        if origem == "remota" and p.get("state") != "ok":
            estado = "remota_indisponivel"
    return {"capacidade": float(st.get("capacidade") or 0), "origem_capacidade": st.get("origem") or "",
            "demanda": float(st.get("demanda") or 0), "estado": estado, "origem": origem}
