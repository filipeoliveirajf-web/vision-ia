"""Fila de saída para a Central (outbox) — D2.

* Os gatilhos do banco (``db.py``, migração ``sync_150``) põem na tabela ``sync_outbox`` cada evento novo ou
  alterado, cada registro de auditoria e cada evento de reconhecimento facial apagado pela LGPD — na mesma
  transação da gravação, então nada escapa da fila, venha de onde vier.
* Os gatilhos só agem com o servidor registrado numa Central (``settings['central:sync'] = '1'``). Sem Central,
  a fila não existe na prática e o servidor funciona como antes.
* O conteúdo é lido na hora do envio (estado mais recente do evento). Cada item tem número de sequência crescente;
  o agente manda lotes em ordem e só apaga da fila o que a Central confirmou ter gravado.
* Sem conexão, a fila guarda até ``MAX_PENDENTES`` itens ou ``MAX_DIAS`` dias. Passou disso, os mais antigos são
  descartados e contados (a Central recebe a contagem e abre alerta): o servidor nunca enche o disco por causa da
  Central.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid

from . import db

log = logging.getLogger("agente.sync")

CHAVE_ATIVO = "central:sync"
CHAVE_DESCARTADOS = "central:sync_descartados"
MAX_PENDENTES = int(os.environ.get("VISIONIA_SYNC_MAX_PENDENTES", "500000"))
MAX_DIAS = float(os.environ.get("VISIONIA_SYNC_MAX_DIAS", "30"))
TAMANHO_LOTE = 200
MAX_JSON = 16000  # dados de um evento acima disso vão resumidos (a foto e o detalhe completo ficam no servidor)


# ------------------------------------------------------------------ liga / desliga
def ativo() -> bool:
    r = db.one("SELECT value FROM settings WHERE key = ?", (CHAVE_ATIVO,))
    return bool(r and r["value"] == "1")


def ativar() -> None:
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET value = '1'",
               (CHAVE_ATIVO,))


def desativar() -> None:
    """Servidor desligado da Central: para de enfileirar e esvazia a fila (o que não subiu não vai mais subir)."""
    with db.transaction() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?, '0') ON CONFLICT(key) DO UPDATE SET value = '0'",
                  (CHAVE_ATIVO,))
        c.execute("DELETE FROM sync_outbox")
        c.execute("DELETE FROM settings WHERE key = ?", (CHAVE_DESCARTADOS,))


def alinhar(registrado: bool) -> None:
    """Na subida: fila ligada se e só se houver registro (cobre a atualização de um servidor já registrado)."""
    if registrado and not ativo():
        ativar()
        log.info("fila de saída para a Central ligada")
    elif not registrado and ativo():
        desativar()


# ------------------------------------------------------------------ situação
def descartados() -> int:
    r = db.one("SELECT value FROM settings WHERE key = ?", (CHAVE_DESCARTADOS,))
    try:
        return int(r["value"]) if r else 0
    except ValueError:
        return 0


def situacao() -> dict:
    r = db.one("SELECT count(*) AS n, MIN(ts) AS antigo, MAX(seq) AS ultimo FROM sync_outbox") or {}
    return {"ativo": ativo(), "pendentes": int(r.get("n") or 0), "mais_antigo": r.get("antigo"),
            "ultimo_seq": int(r.get("ultimo") or 0), "descartados": descartados()}


def podar(agora: float | None = None) -> int:
    """Aplica os limites da fila (idade e quantidade). Devolve quantos itens foram descartados."""
    agora = agora or time.time()
    n = 0
    with db.transaction() as c:
        n += c.execute("DELETE FROM sync_outbox WHERE ts < ?", (agora - MAX_DIAS * 86400,)).rowcount
        total = c.execute("SELECT count(*) FROM sync_outbox").fetchone()[0]
        if total > MAX_PENDENTES:
            corte = c.execute("SELECT seq FROM sync_outbox ORDER BY seq LIMIT 1 OFFSET ?",
                              (total - MAX_PENDENTES,)).fetchone()[0]
            n += c.execute("DELETE FROM sync_outbox WHERE seq < ?", (corte,)).rowcount
        if n:
            c.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                      "value = CAST(CAST(value AS INTEGER) + ? AS TEXT)", (CHAVE_DESCARTADOS, str(n), n))
    if n:
        log.warning("fila de saída para a Central acima do limite: %d item(ns) mais antigo(s) descartado(s)", n)
    return n


def confirmar(ate_seq: int) -> int:
    """A Central gravou tudo até ``ate_seq``: sai da fila."""
    if not ate_seq:
        return 0
    with db.transaction() as c:
        return c.execute("DELETE FROM sync_outbox WHERE seq <= ?", (int(ate_seq),)).rowcount


# ------------------------------------------------------------------ montagem do lote
def proximos(depois_de: int, limite: int = TAMANHO_LOTE) -> list[dict]:
    return db.query("SELECT seq, tipo, ref_id, ref_uid, ref_ts, ts FROM sync_outbox WHERE seq > ? ORDER BY seq "
                    "LIMIT ?", (int(depois_de), int(limite)))


def _uid_de(tabela: str, row: dict) -> str:
    """Itens antigos (de antes da 1.5) ganham o identificador global no primeiro envio."""
    if row.get("uid"):
        return row["uid"]
    novo = str(uuid.uuid4())
    db.execute(f"UPDATE {tabela} SET uid = ? WHERE id = ? AND uid IS NULL", (novo, row["id"]))
    r = db.one(f"SELECT uid FROM {tabela} WHERE id = ?", (row["id"],))
    return (r or {}).get("uid") or novo


def _json(d) -> str:
    s = d if isinstance(d, str) else json.dumps(d or {}, ensure_ascii=False, default=str)
    if len(s) > MAX_JSON:
        try:
            v = json.loads(s)
            s = json.dumps({k: v[k] for k in list(v)[:40] if len(json.dumps(v[k], default=str)) < 500},
                           ensure_ascii=False, default=str)
        except (ValueError, TypeError, AttributeError):
            s = "{}"
        s = s[:MAX_JSON] if len(s) <= MAX_JSON else "{}"
    return s


def montar_lote(itens: list[dict], pb):
    """Lê o estado atual de cada item e devolve (LoteSincronizacao, ate_seq). Itens cujo conteúdo já foi apagado
    no servidor (retenção) não vão, mas o lote cobre a sequência deles (saem da fila com a confirmação)."""
    from .auditoria import ACTIONS
    from .events import EVENT_TYPES

    ids_ev = sorted({i["ref_id"] for i in itens if i["tipo"] == "evento"})
    ids_au = sorted({i["ref_id"] for i in itens if i["tipo"] == "auditoria"})
    eventos, auditoria = {}, {}
    if ids_ev:
        for r in db.query(f"SELECT e.*, c.uid AS camera_uid, c.name AS camera_nome FROM events e LEFT JOIN cameras c "
                          f"ON c.id = e.camera_id WHERE e.id IN ({','.join('?' * len(ids_ev))})", tuple(ids_ev)):
            eventos[r["id"]] = r
    if ids_au:
        for r in db.query(f"SELECT * FROM audit WHERE id IN ({','.join('?' * len(ids_au))})", tuple(ids_au)):
            auditoria[r["id"]] = r
    # o mesmo evento alterado várias vezes no lote: vai uma vez só, na posição da última alteração
    ultima = {}
    for i in itens:
        if i["tipo"] == "evento":
            ultima[i["ref_id"]] = i["seq"]
    lote = pb.LoteSincronizacao()
    for i in itens:
        if i["tipo"] == "evento":
            e = eventos.get(i["ref_id"])
            if not e or ultima.get(i["ref_id"]) != i["seq"]:
                continue
            lote.itens.append(pb.ItemSincronizacao(seq=i["seq"], enfileirado=i["ts"], evento=pb.Evento(
                uid=_uid_de("events", e), id_local=e["id"], ts=e["ts"], camera_uid=e.get("camera_uid") or "",
                camera_nome=e.get("camera_nome") or "", tipo=e["type"], tipo_nome=EVENT_TYPES.get(e["type"], e["type"]),
                titulo=e["title"] or "", categoria=e.get("category") or "", prioridade=e.get("priority") or "",
                situacao=e.get("status") or "", atendido_por=e.get("assigned_to") or e.get("ack_by") or "",
                validacao=e.get("validation") or "", tem_foto=bool(e.get("snapshot")),
                foto=(e.get("snapshot") or "")[:200], json_dados=_json(e.get("data") or "{}"))))
        elif i["tipo"] == "auditoria":
            a = auditoria.get(i["ref_id"])
            if not a:
                continue
            lote.itens.append(pb.ItemSincronizacao(seq=i["seq"], enfileirado=i["ts"], auditoria=pb.RegistroAuditoria(
                uid=_uid_de("audit", a), id_local=a["id"], ts=a["ts"], usuario=a.get("username") or "",
                ip=a.get("ip") or "", acao=a["action"], acao_nome=ACTIONS.get(a["action"], a["action"]),
                alvo=a.get("target") or "", ok=bool(a.get("ok", 1)), json_detalhes=_json(a.get("details") or "{}"))))
        elif i["tipo"] == "evento_apagado" and i.get("ref_uid"):
            lote.itens.append(pb.ItemSincronizacao(seq=i["seq"], enfileirado=i["ts"], evento_apagado=pb.EventoApagado(
                uid=i["ref_uid"], ts=i.get("ref_ts") or 0)))
    ate = itens[-1]["seq"] if itens else 0
    lote.ate_seq = ate
    resto = db.one("SELECT count(*) AS n, MIN(ts) AS antigo FROM sync_outbox WHERE seq > ?", (ate,)) or {}
    lote.pendentes = int(resto.get("n") or 0)
    lote.mais_antigo_ts = float(resto.get("antigo") or 0)
    lote.descartados = descartados()
    return lote, ate
