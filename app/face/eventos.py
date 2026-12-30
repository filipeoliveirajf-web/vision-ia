"""Face Event Manager e Face Alert Manager: correspondências e revisão humana.

Uma correspondência é sempre CANDIDATA: nasce "pendente" e só um operador com a permissão face.validate
muda o estado. O sistema não executa nenhuma ação automática (abordagem, bloqueio, punição) por causa
de uma correspondência.

Estados: pendente → em_analise → confirmado | nao_correspondente | inconclusivo → encerrado.
Cada correspondência guarda: data/hora, câmera, cadastro, evidência (foto do evento), similaridade,
limiar usado, qualidade da imagem, modelo e versão, candidatas, estado da revisão e operador.
"""
from __future__ import annotations

import json
import time

import numpy as np

from .. import auditoria, db, events
from . import ajustes, cripto
from . import licenca as face_lic

STATUSES = {"pendente": "Pendente", "em_analise": "Em análise", "confirmado": "Confirmado pelo operador",
            "nao_correspondente": "Não correspondente", "inconclusivo": "Inconclusivo", "encerrado": "Encerrado"}
FINAL = {"confirmado", "nao_correspondente", "inconclusivo", "encerrado"}
# Estado da revisão -> validação do evento na central de eventos
_EVENT_VALIDATION = {"confirmado": "confirmado", "nao_correspondente": "falso_positivo", "inconclusivo": "inconclusivo"}
PRIORITY_RANK = {"baixa": 0, "media": 1, "alta": 2, "critica": 3}


# categoria da pessoa no cadastro (vip: só cadastros antigos) e as que geram alerta forte
LISTS = ("conhecido", "suspeito", "bloqueado", "vip")
WATCH_LISTS = ("suspeito", "bloqueado")


def display_name(person: dict | None) -> str:
    if not person:
        return "Rosto não cadastrado"
    return person.get("name") or person.get("code") or f"Cadastro {person['id']}"


def create(camera_id: int, company_id: int | None, kind: str, person: dict | None, collection: dict | None,
           similarity: float | None, threshold: float | None, quality: dict, candidates: list[dict],
           model: str, model_version: str, detector: str, frame: np.ndarray | None, box: np.ndarray | None,
           embedding: np.ndarray | None) -> dict:
    s = ajustes.get()
    # valores numpy (float32) não passam pelo json nem pelo sqlite: normaliza tudo para tipos nativos
    similarity = float(similarity) if similarity is not None else None
    threshold = float(threshold) if threshold is not None else None
    quality = json.loads(json.dumps(quality, default=_native))
    candidates = json.loads(json.dumps(candidates, default=_native))
    alerts = face_lic.feature_ok("ALERTS", company_id)
    if kind == "correspondencia":
        prio = (collection or {}).get("priority") or "media"
        if person and person.get("list") in WATCH_LISTS:
            prio = max(prio, s["alerts"].get("priority_watchlist") or "alta", key=lambda p: PRIORITY_RANK.get(p, 1))
        watch = PRIORITY_RANK.get(prio, 1) >= 2
        etype = "rosto_bloqueado" if watch else "rosto_conhecido"
        title = (f"Correspondência facial candidata: {display_name(person)} ({similarity:.0%}) — requer revisão humana")
        if collection and not collection.get("alert"):
            alerts = False
    else:
        prio, etype, title = "media", "rosto_desconhecido", "Rosto não cadastrado (alerta configurado na câmera)"
    if not alerts:
        prio = "baixa"
    data = {"person_id": person["id"] if person else None, "name": display_name(person) if person else None,
            "list": person.get("list") if person else None, "collection": (collection or {}).get("name"),
            "similarity": round(similarity, 3) if similarity is not None else None,
            "threshold": round(threshold, 3) if threshold is not None else None, "model": model,
            "model_version": model_version, "quality": round(float(quality.get("score", 0)), 3),
            "validation": "pendente", "candidate": True}
    template = None
    if embedding is not None and s.get("store_match_templates") and face_lic.feature_ok("FORENSICS", company_id):
        template = cripto.seal_template(embedding, model)
    evt = events.record(camera_id, etype, title, data, frame, box, company_id=company_id, priority=prio)
    try:
        mid = _insert_match(evt, camera_id, company_id, data, collection, kind, similarity, threshold, quality,
                            candidates, model, model_version, detector, template)
    except Exception:
        # sem a correspondência o evento ficaria órfão (e o reenvio criaria outro): desfaz o evento
        db.execute("DELETE FROM events WHERE id = ?", (evt["id"],))
        raise
    data["match_id"] = mid
    db.execute("UPDATE events SET data = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), evt["id"]))
    return {"match_id": mid, "event_id": evt["id"], "priority": prio}


def _native(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"tipo não serializável: {type(o).__name__}")


def _insert_match(evt, camera_id, company_id, data, collection, kind, similarity, threshold, quality, candidates,
                  model, model_version, detector, template) -> int:
    return db.execute(
        "INSERT INTO face_matches (ts, camera_id, company_id, event_id, person_id, collection_id, kind, similarity, "
        "threshold, quality, candidates, model, model_version, detector, template, snapshot, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'pendente')",
        (evt["ts"], camera_id, company_id, evt["id"], data["person_id"], (collection or {}).get("id"), kind,
         similarity, threshold, json.dumps(quality, ensure_ascii=False), json.dumps(candidates), model,
         model_version, detector, template, evt.get("snapshot")))


def review(match_id: int, status: str, ctx, notes: str = "") -> dict:
    if status not in STATUSES or status == "pendente":
        raise ValueError("Estado de revisão inválido")
    m = db.one("SELECT * FROM face_matches WHERE id = ?", (match_id,))
    if not m:
        raise LookupError("Correspondência não encontrada")
    if m["status"] == "encerrado":
        raise ValueError("Correspondência já encerrada")
    if status == "encerrado" and m["status"] in ("pendente", "em_analise"):
        raise ValueError("Conclua a revisão (confirmado, não correspondente ou inconclusivo) antes de encerrar")
    now = time.time()
    db.execute("UPDATE face_matches SET status = ?, operator = ?, reviewed_ts = ?, review_notes = ? WHERE id = ?",
               (status, ctx.username, now, (notes or "")[:2000], match_id))
    if m["event_id"]:
        e = db.one("SELECT data, status FROM events WHERE id = ?", (m["event_id"],))
        if e:
            data = json.loads(e["data"] or "{}")
            data.update(validation=status, validated_by=ctx.username, validated_ts=now)
            ev_status = {"nao_correspondente": "falso_positivo", "encerrado": "encerrado"}.get(status, e["status"])
            db.execute("UPDATE events SET validation = COALESCE(?, validation), data = ?, status = ? WHERE id = ?",
                       (_EVENT_VALIDATION.get(status), json.dumps(data, ensure_ascii=False), ev_status, m["event_id"]))
            db.execute("INSERT INTO event_notes (event_id, ts, username, action, text) VALUES (?,?,?,?,?)",
                       (m["event_id"], now, ctx.username, "revisao_facial",
                        STATUSES[status] + (f": {notes}" if notes else "")))
    auditoria.log_action(ctx, "face_revisao", str(match_id), {"de": m["status"], "para": status,
                                                              "pessoa": m["person_id"], "evento": m["event_id"]})
    return db.one("SELECT * FROM face_matches WHERE id = ?", (match_id,))


def sync_from_event(event_id: int, result: str, username: str):
    """Validação feita pela central de eventos (rota antiga): reflete na correspondência."""
    status = {"confirmado": "confirmado", "falso_positivo": "nao_correspondente"}.get(result)
    if status:
        db.execute("UPDATE face_matches SET status = ?, operator = ?, reviewed_ts = ? WHERE event_id = ? "
                   "AND status != 'encerrado'", (status, username, time.time(), event_id))
