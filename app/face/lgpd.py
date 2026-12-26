"""Face Audit e LGPD: exclusão segura, retenção, histórico do cadastro, solicitações de titulares,
relatório de tratamento e rascunho do RIPD (Relatório de Impacto à Proteção de Dados).

Dados biométricos de pessoa identificada são dados pessoais sensíveis (LGPD, art. 5º, II e art. 11).
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from .. import auditoria, config, db, empresas
from . import ajustes, capturas, modelos
from . import licenca as face_lic

REQUEST_KINDS = {"acesso": "Acesso aos dados", "correcao": "Correção", "eliminacao": "Eliminação",
                 "portabilidade": "Portabilidade", "revogacao": "Revogação do consentimento",
                 "informacao": "Informação sobre compartilhamento", "oposicao": "Oposição ao tratamento"}
REQUEST_STATUS = {"aberta": "Aberta", "em_andamento": "Em andamento", "atendida": "Atendida",
                  "indeferida": "Indeferida (com justificativa)"}
DUE_DAYS = 15  # prazo de resposta adotado (art. 19, II: até 15 dias para a declaração completa)


def history(person_id: int, company_id: int | None, username: str | None, action: str, details: dict | None = None):
    """Histórico do cadastro. Nunca guarda assinatura facial nem foto, só o que mudou."""
    db.execute("INSERT INTO face_person_history (person_id, company_id, ts, username, action, details) "
               "VALUES (?,?,?,?,?,?)", (person_id, company_id, time.time(), username, action,
                                        json.dumps(details or {}, ensure_ascii=False)))


def _unlink(name: str | None, folder=None):
    if not name:
        return
    p = (folder or config.FACES_DIR) / name
    try:
        if p.exists():
            # Sobrescreve antes de apagar (dificulta recuperar a foto do disco)
            size = p.stat().st_size
            with open(p, "r+b") as f:
                f.write(b"\0" * size)
            p.unlink()
    except OSError:
        pass


def delete_person(pid: int, with_occurrences: bool = False) -> dict:
    """Eliminação: fotos, assinaturas, vínculos com coleções e (opcional) ocorrências com evidências.
    As correspondências que ficam perdem a assinatura e o nome (só resta o registro de que houve revisão)."""
    from .servico import service

    capturas.forget_person(pid, with_occurrences)
    photos = db.query("SELECT photo FROM face_embeddings WHERE person_id = ?", (pid,))
    for r in photos:
        _unlink(r["photo"])
    matches = db.query("SELECT id, event_id, snapshot FROM face_matches WHERE person_id = ?", (pid,))
    with db.transaction() as c:
        c.execute("DELETE FROM face_embeddings WHERE person_id = ?", (pid,))
        c.execute("DELETE FROM face_collection_members WHERE person_id = ?", (pid,))
        c.execute("DELETE FROM persons WHERE id = ?", (pid,))
        if with_occurrences:
            ids = [m["id"] for m in matches]
            evs = [m["event_id"] for m in matches if m["event_id"]]
            if ids:
                c.execute(f"DELETE FROM face_matches WHERE id IN ({','.join('?' * len(ids))})", ids)
            if evs:
                c.execute(f"DELETE FROM events WHERE id IN ({','.join('?' * len(evs))})", evs)
        else:
            c.execute("UPDATE face_matches SET template = NULL, person_id = NULL, candidates = '[]' "
                      "WHERE person_id = ?", (pid,))
            for m in matches:
                if m["event_id"]:
                    row = c.execute("SELECT data FROM events WHERE id = ?", (m["event_id"],)).fetchone()
                    if row:
                        d = json.loads(row[0] or "{}")
                        d.update(person_id=None, name="(cadastro eliminado)")
                        c.execute("UPDATE events SET data = ?, title = ? WHERE id = ?",
                                  (json.dumps(d, ensure_ascii=False), "Correspondência facial (cadastro eliminado)",
                                   m["event_id"]))
    if with_occurrences:
        for m in matches:
            _unlink(m["snapshot"], config.SNAPSHOTS_DIR)
    service.reload_gallery()
    return {"fotos": len(photos), "ocorrencias": len(matches), "ocorrencias_apagadas": with_occurrences}


def retention_days(company_id: int) -> int:
    """Prazo que vale de verdade para as ocorrências: o menor entre a política da empresa e o ajuste do servidor."""
    srv = int(ajustes.get()["match_retention_days"])
    return min(int(empresas.face_policy(company_id).get("retencao_eventos_dias") or srv), srv)


def retention(now: float | None = None) -> dict:
    """Limpeza diária: eventos/correspondências vencidos, cadastros vencidos e limite de armazenamento."""
    now = now or time.time()
    s = ajustes.get()
    out = {"correspondencias": 0, "eventos": 0, "cadastros": 0, "evidencias_limite": 0, "capturas": capturas.retention(now)}
    for comp in db.query("SELECT id FROM companies"):
        days = retention_days(comp["id"])
        cut = now - days * 86400
        old = db.query("SELECT id, snapshot FROM events WHERE company_id = ? AND type LIKE 'rosto%' AND ts < ?",
                       (comp["id"], cut))
        for e in old:
            _unlink(e["snapshot"], config.SNAPSHOTS_DIR)
        if old:
            ids = [e["id"] for e in old]
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                db.execute(f"DELETE FROM events WHERE id IN ({','.join('?' * len(part))})", tuple(part))
        out["eventos"] += len(old)
        n = db.one("SELECT COUNT(*) AS n FROM face_matches WHERE company_id = ? AND ts < ?", (comp["id"], cut))["n"]
        db.execute("DELETE FROM face_matches WHERE company_id = ? AND ts < ?", (comp["id"], cut))
        out["correspondencias"] += n
    # Correspondências de câmeras sem empresa (instalação antiga)
    db.execute("DELETE FROM face_matches WHERE company_id IS NULL AND ts < ?", (now - s["match_retention_days"] * 86400,))
    expired = db.query("SELECT id, name, code, company_id FROM persons WHERE expires_at IS NOT NULL AND expires_at < ?",
                       (now,))
    for p in expired:
        delete_person(p["id"])
        auditoria.log_action(None, "pessoa_excluida", p["name"] or p["code"] or str(p["id"]),
                             {"motivo": "prazo de retenção do cadastro vencido"}, company_id=p["company_id"])
    out["cadastros"] = len(expired)
    out["evidencias_limite"] = enforce_storage(int(s["storage_limit_mb"]))
    return out


def evidence_bytes() -> int:
    total = 0
    for r in db.query("SELECT snapshot FROM face_matches WHERE snapshot IS NOT NULL"):
        p = config.SNAPSHOTS_DIR / r["snapshot"]
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def enforce_storage(limit_mb: int) -> int:
    """Acima do limite, apaga as evidências mais antigas (primeiro as já revisadas)."""
    limit = limit_mb * 1048576
    used = evidence_bytes()
    removed = 0
    if used <= limit:
        return 0
    rows = db.query("SELECT id, snapshot FROM face_matches WHERE snapshot IS NOT NULL "
                    "ORDER BY CASE WHEN status IN ('pendente','em_analise') THEN 1 ELSE 0 END, ts")
    for r in rows:
        if used <= limit * 0.9:
            break
        p = config.SNAPSHOTS_DIR / r["snapshot"]
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        _unlink(r["snapshot"], config.SNAPSHOTS_DIR)
        db.execute("UPDATE face_matches SET snapshot = NULL WHERE id = ?", (r["id"],))
        used -= size
        removed += 1
    return removed


# ------------------------------------------------------------------ relatórios
def report(company_id: int | None) -> dict:
    """Relatório de tratamento (o que existe, para quê, com qual base, quem acessou)."""
    where, args = ("WHERE company_id = ?", (company_id,)) if company_id else ("", ())
    persons = db.query(f"SELECT status, purpose, legal_basis, consent, expires_at FROM persons {where}", args)
    by_purpose: dict = {}
    for p in persons:
        k = (p["purpose"] or "—", p["legal_basis"] or "—")
        by_purpose[k] = by_purpose.get(k, 0) + 1
    since = time.time() - 30 * 86400
    m_args = (*args, since) if company_id else (since,)
    m_where = ("WHERE company_id = ? AND ts > ?" if company_id else "WHERE ts > ?")
    matches = db.query(f"SELECT status, COUNT(*) AS n FROM face_matches {m_where} GROUP BY status", m_args)
    a_where = "WHERE ts > ? AND (action LIKE 'face_%' OR action LIKE 'pessoa_%')"
    audit = db.query(f"SELECT action, COUNT(*) AS n FROM audit {a_where} GROUP BY action", (since,))
    colls = db.query(f"SELECT id, name, purpose, legal_basis, active, (SELECT COUNT(*) FROM face_collection_members m "
                     f"WHERE m.collection_id = c.id) AS pessoas FROM face_collections c {where}", args)
    reqs = db.query(f"SELECT kind, status, COUNT(*) AS n FROM face_requests {where} GROUP BY kind, status", args)
    return {"gerado_em": time.time(), "politica": empresas.face_policy(company_id or empresas.default_company_id()),
            "cadastros": {"total": len(persons), "ativos": sum(1 for p in persons if p["status"] == "ativo"),
                          "com_consentimento": sum(1 for p in persons if p["consent"]),
                          "com_validade": sum(1 for p in persons if p["expires_at"])},
            "por_finalidade": [{"finalidade": k[0], "base_legal": k[1], "pessoas": v} for k, v in by_purpose.items()],
            "colecoes": colls, "correspondencias_30d": {r["status"]: r["n"] for r in matches},
            "operacoes_30d": {auditoria.ACTIONS.get(r["action"], r["action"]): r["n"] for r in audit}, "solicitacoes": reqs,
            "capturas": db.one(f"SELECT COUNT(*) AS n FROM face_captures {where}", args)["n"],
            "retencao_capturas_dias": capturas.retention_days(company_id or empresas.default_company_id()),
            "licenca": face_lic.usage(), "configuracao": _config_summary(),
            "retencao_eventos_dias": retention_days(company_id or empresas.default_company_id())}


def _config_summary() -> dict:
    s = ajustes.get()
    rec = modelos.all_specs().get(s["recognizer"], {})
    det = modelos.all_specs().get(s["detector"], {})
    return {"detector": f"{det.get('name', s['detector'])} ({det.get('license', '?')})",
            "reconhecimento": f"{rec.get('name', s['recognizer'])} {rec.get('version', '')} ({rec.get('license', '?')})",
            "limiar": ajustes.threshold(), "retencao_correspondencias_dias": s["match_retention_days"],
            "guarda_assinatura_das_correspondencias": s["store_match_templates"],
            "limite_evidencias_mb": s["storage_limit_mb"]}


def ripd(company_id: int | None, author: str) -> str:
    """Rascunho do RIPD em Markdown, preenchido com o que o sistema sabe. O controlador revisa e completa."""
    r = report(company_id)
    pol = r["politica"]
    comp = db.one("SELECT name, document FROM companies WHERE id = ?",
                  (company_id or empresas.default_company_id(),)) or {}
    cfg = r["configuracao"]
    lines = [
        "# Relatório de Impacto à Proteção de Dados Pessoais (RIPD) — Reconhecimento facial",
        "",
        f"**Controlador:** {comp.get('name', '')} {('— ' + comp['document']) if comp.get('document') else ''}  ",
        f"**Encarregado (DPO):** {pol.get('responsavel') or '(preencher)'} — contato do titular: "
        f"{pol.get('contato_titular') or '(preencher)'}  ",
        f"**Rascunho gerado pelo Vision IA em** {datetime.now():%d/%m/%Y %H:%M} por {author}. "
        "Revise, complete e assine. Este rascunho não substitui a análise jurídica.",
        "",
        "## 1. Descrição do tratamento",
        f"- Finalidade declarada: {pol.get('finalidade') or '(não registrada)'}",
        f"- Base legal (art. 11): {pol.get('base_legal') or '(não registrada)'}",
        f"- Aviso de reconhecimento facial no local: {'sim' if pol.get('aviso_no_local') else 'não informado'}",
        f"- Validação humana obrigatória das correspondências: {'sim' if pol.get('exige_validacao', True) else 'não'}",
        "- Dados tratados: imagem do rosto (foto de referência), assinatura facial (vetor numérico derivado da foto), "
        "nome ou código autorizado, categoria, finalidade e validade do cadastro; nas câmeras: foto do evento de "
        "correspondência, data/hora, câmera, similaridade e qualidade da imagem.",
        "- Capturas: nas câmeras com a captura ligada, a foto do rosto e a assinatura facial de TODAS as pessoas que "
        "passam, inclusive as não cadastradas, para conferência e comparação posterior por operador autorizado "
        f"(guardadas agora: {r['capturas']}).",
        "- Dados NÃO tratados: idade, gênero, raça/etnia, emoção, religião, opinião política ou qualquer outro "
        "atributo sensível. O sistema não classifica pessoas por esses atributos.",
        "",
        "## 2. Necessidade e proporcionalidade",
        f"- Cadastros: {r['cadastros']['total']} (ativos: {r['cadastros']['ativos']}; com prazo de validade: "
        f"{r['cadastros']['com_validade']}; com consentimento registrado: {r['cadastros']['com_consentimento']}).",
        "- Coleções autorizadas (cada uma com finalidade e base legal próprias):",
        *[f"  - {c['name']}: {c['purpose']} — {c['legal_basis']} ({c['pessoas']} pessoa(s))"
          f"{'' if c['active'] else ' — inativa'}" for c in r["colecoes"]],
        "- O sistema não importa rostos das gravações para o cadastro; cada cadastro é feito por usuário autorizado, "
        "com finalidade registrada.",
        "",
        "## 3. Retenção e eliminação",
        f"- Eventos e correspondências faciais: {r['retencao_eventos_dias']} dias "
        f"(limite do servidor: {cfg['retencao_correspondencias_dias']} dias).",
        f"- Capturas de rosto: {r['retencao_capturas_dias']} dias; depois são apagadas automaticamente. Não vão no backup.",
        f"- Cadastros: {('vencem após ' + str(pol.get('retencao_cadastro_dias')) + ' dias') if pol.get('retencao_cadastro_dias') else 'sem prazo geral (definir por cadastro)'}.",
        f"- Limite de espaço das evidências: {cfg['limite_evidencias_mb']} MB.",
        "- Eliminação a pedido do titular: apaga fotos (sobrescritas), assinaturas e vínculos; opcionalmente as ocorrências.",
        "",
        "## 4. Medidas de segurança",
        "- Assinaturas faciais e fotos de referência cifradas em repouso (AES-256-GCM), chaves versionadas com rotação.",
        "- Acesso por perfil: cada consulta à base de pessoas e cada busca exige permissão própria (o perfil "
        "Operador de CFTV as tem desde a 1.3.2 e o administrador pode retirá-las por usuário); busca forense e "
        "identificação 1:N exigem justificativa registrada.",
        "- Isolamento por empresa (cliente) em todas as consultas e buscas.",
        "- Auditoria de consultas, cadastros, alterações, revisões, exportações e exclusões.",
        "- Autenticação com senha forte, MFA disponível, sessões com expiração e bloqueio por tentativas.",
        "- Nenhum dado biométrico é escrito nos logs do sistema.",
        f"- Modelos: detector {cfg['detector']}; reconhecimento {cfg['reconhecimento']}; limiar {cfg['limiar']:.2f}.",
        "",
        "## 5. Riscos e mitigação",
        "| Risco | Mitigação no sistema | Ação do controlador |",
        "|---|---|---|",
        "| Falso positivo (pessoa confundida) | Correspondência é só candidata; revisão humana obrigatória; limiar calibrável | "
        "Treinar operadores; calibrar o limiar com scripts/face_avaliacao.py |",
        "| Desempenho desigual entre grupos demográficos | Avaliação por grupo no script de avaliação | "
        "Testar com dados representativos do local antes do uso |",
        "| Acesso indevido à base | Perfis, empresa, auditoria, cifragem | Revisar acessos periodicamente |",
        "| Vazamento de backup | Dados biométricos cifrados; senha de backup opcional | Guardar backups em local seguro |",
        "| Uso para finalidade diversa | Finalidade por coleção e por cadastro | Política interna e aviso no local |",
        "",
        "## 6. Operações nos últimos 30 dias",
        *[f"- {k}: {v}" for k, v in sorted(r["operacoes_30d"].items())],
        *[f"- Correspondências {k}: {v}" for k, v in sorted(r["correspondencias_30d"].items())],
        "",
        "## 7. Solicitações de titulares",
        *([f"- {REQUEST_KINDS.get(q['kind'], q['kind'])} — {REQUEST_STATUS.get(q['status'], q['status'])}: {q['n']}"
           for q in r["solicitacoes"]] or ["- Nenhuma registrada."]),
        "",
        "## 8. Conclusão e aprovação",
        "(Preencher: parecer do encarregado, decisão do controlador, data e assinatura.)",
    ]
    return "\n".join(lines) + "\n"
