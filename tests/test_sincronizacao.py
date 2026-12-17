"""D2 — sincronização confiável servidor → Central.

* Fila de saída no SQLite do servidor (gatilhos, limites, liga/desliga com o registro).
* Central grava os lotes numa transação, sem duplicar, na ordem, com partição mensal criada sob demanda.
* Internet caindo com eventos acontecendo: tudo chega depois, uma vez só e em ordem.
* Confirmação perdida (a Central gravou mas a resposta não chegou): reenvio sem duplicar.
* Banco da Central fora do ar: nada é confirmado, nada se perde; volta sozinho.
* Histórico de disponibilidade e alertas de atraso/descarte; telas (API) de Alertas, Auditoria e Sincronização.
"""
from __future__ import annotations

import datetime as dt
import time
import uuid

import pytest

from apoio_central import (AgenteSimulado, _csr, _esperar, _token, central, cweb,  # noqa: F401
                           instalacao, postgres)
from conftest import ADMIN, login


def _evento(tipo="intrusao", titulo="Intrusão (teste D2)", camera_id=None, **dados):
    from app import events

    return events.record(camera_id, tipo, titulo, dados or {"teste": "d2"})


def _fila() -> list[dict]:
    from app import db

    return db.query("SELECT * FROM sync_outbox ORDER BY seq")


# ====================================================================== fila de saída (só SQLite)
def test_fila_de_saida_gatilhos_limites_e_lote(app_client, monkeypatch):
    from app import auditoria, db, sincronizacao
    from app.protocolo import agente_pb2 as pb

    sincronizacao.desativar()
    _evento()
    assert _fila() == []  # sem Central registrada, nada entra na fila
    sincronizacao.ativar()
    e1 = _evento()
    db.execute("UPDATE events SET status = 'em_atendimento', assigned_to = 'op1' WHERE id = ?", (e1["id"],))
    db.execute("UPDATE events SET snapshot = snapshot WHERE id = ?", (e1["id"],))  # coluna que não interessa
    auditoria.log_action({"id": 1, "username": "admin"}, "configuracao", "teste d2", {"x": 1})
    rosto = _evento("rosto_desconhecido", "Rosto (teste D2)")
    db.execute("DELETE FROM events WHERE id = ?", (rosto["id"],))  # LGPD: some da Central também
    placa = _evento("placa", "Placa (teste D2)")
    db.execute("DELETE FROM events WHERE id = ?", (placa["id"],))  # retenção comum: não apaga na Central
    tipos = [(f["tipo"], f["ref_id"]) for f in _fila()]
    assert tipos == [("evento", e1["id"]), ("evento", e1["id"]), ("auditoria", tipos[2][1]),
                     ("evento", rosto["id"]), ("evento_apagado", rosto["id"]), ("evento", placa["id"])]
    itens = _fila()
    assert [i["seq"] for i in itens] == sorted(i["seq"] for i in itens)
    lote, ate = sincronizacao.montar_lote(itens, pb)
    assert ate == itens[-1]["seq"] and lote.ate_seq == ate and lote.pendentes == 0
    corpos = [i.WhichOneof("corpo") for i in lote.itens]
    # o evento alterado vai uma vez, no estado atual; o apagado (sem conteúdo) não vai, mas o lote cobre a seq dele
    assert corpos == ["evento", "auditoria", "evento_apagado"]
    ev = lote.itens[0].evento
    assert ev.situacao == "em_atendimento" and ev.atendido_por == "op1" and uuid.UUID(ev.uid).version == 4
    assert ev.uid == db.one("SELECT uid FROM events WHERE id = ?", (e1["id"],))["uid"]
    assert lote.itens[2].evento_apagado.uid == itens[4]["ref_uid"] and uuid.UUID(itens[4]["ref_uid"])
    # evento antigo (de antes da 1.5, sem uid) ganha o uid no envio
    db.execute("UPDATE events SET uid = NULL WHERE id = ?", (e1["id"],))
    lote2, _ = sincronizacao.montar_lote(itens[:1], pb)
    assert uuid.UUID(lote2.itens[0].evento.uid) and db.one("SELECT uid FROM events WHERE id = ?", (e1["id"],))["uid"]
    # confirmação tira da fila só até o número confirmado
    assert sincronizacao.confirmar(itens[2]["seq"]) == 3 and len(_fila()) == 3
    # limites: quantidade e idade; o descarte é contado (vai para a Central)
    monkeypatch.setattr(sincronizacao, "MAX_PENDENTES", 2)
    assert sincronizacao.podar() == 1 and len(_fila()) == 2 and sincronizacao.descartados() == 1
    db.execute("UPDATE sync_outbox SET ts = ts - 40 * 86400")
    assert sincronizacao.podar() == 2 and _fila() == [] and sincronizacao.descartados() == 3
    s = sincronizacao.situacao()
    assert s["ativo"] and s["pendentes"] == 0 and s["descartados"] == 3
    # desligado da Central: fila vazia, contadores zerados e nada mais entra
    sincronizacao.desativar()
    _evento()
    assert _fila() == [] and sincronizacao.descartados() == 0 and not sincronizacao.ativo()


def test_migracao_da_fila_em_banco_existente():
    """Banco de versão anterior: a atualização cria a fila, as colunas uid e os gatilhos sem varrer as tabelas."""
    import sqlite3

    from app import db

    c = sqlite3.connect(":memory:")
    db.migrate(c)
    c.execute("INSERT INTO events (ts, type, title) VALUES (1, 'intrusao', 'antigo')")
    db.migrate(c)  # idempotente
    nomes = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert {"events_uid", "audit_uid", "events_sync_novo", "events_sync_alterado", "events_sync_apagado",
            "audit_sync"} <= nomes
    c.execute("INSERT INTO settings (key, value) VALUES ('central:sync', '1')")
    c.execute("INSERT INTO events (ts, type, title) VALUES (2, 'intrusao', 'novo')")
    uids = [r[0] for r in c.execute("SELECT uid FROM events ORDER BY id")]
    assert uids[1] and uuid.UUID(uids[1]).version == 4
    assert c.execute("SELECT count(*) FROM sync_outbox").fetchone()[0] == 1


# ====================================================================== Central (agente simulado)
@pytest.fixture(scope="module")
def simulado(central, instalacao):
    from app.protocolo import agente_pb2 as pb

    c = central["central"]
    uid = str(uuid.uuid4())
    chave, csr = _csr(uid)
    r = c.registrar({"token": _token(c.criar_codigo(instalacao, "teste")["codigo"]), "servidor_uid": uid,
                     "csr_pem": csr, "nome": "Servidor simulado D2"})
    ag = AgenteSimulado(central, chave, r["certificado_pem"].encode(), uid)
    ag.conversar([pb.MensagemAgente(seq=1, ts=time.time(), ola=pb.Ola(servidor_uid=uid, nome="Servidor simulado D2",
                                                                         versao="1.5.0"))])
    return ag


def _lote(itens, ate=None, pendentes=0, mais_antigo=0.0, descartados=0):
    from app.protocolo import agente_pb2 as pb

    return pb.LoteSincronizacao(itens=itens, ate_seq=ate or (itens[-1].seq if itens else 0), pendentes=pendentes,
                                mais_antigo_ts=mais_antigo, descartados=descartados)


def _item_evento(seq, uid, ts, situacao="novo", tipo="intrusao", **kw):
    from app.protocolo import agente_pb2 as pb

    return pb.ItemSincronizacao(seq=seq, enfileirado=time.time(), evento=pb.Evento(
        uid=uid, id_local=seq, ts=ts, tipo=tipo, tipo_nome="Intrusão em área", titulo=kw.get("titulo", f"evento {seq}"),
        categoria="seguranca", prioridade=kw.get("prioridade", "alta"), situacao=situacao, json_dados='{"a": 1}'))


def test_central_grava_lote_sem_duplicar_em_ordem_e_particao_sob_demanda(central, simulado):
    from app.protocolo import agente_pb2 as pb

    c = central["central"]
    agora = time.time()
    antigo = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=75)).timestamp()
    u = [str(uuid.uuid4()) for _ in range(4)]
    aud = pb.ItemSincronizacao(seq=4, enfileirado=agora, auditoria=pb.RegistroAuditoria(
        uid=str(uuid.uuid4()), id_local=9, ts=agora, usuario="admin", acao="login", acao_nome="Entrada no sistema",
        ok=True, json_detalhes="{}"))
    lote = _lote([_item_evento(1, u[0], agora), _item_evento(2, u[1], antigo), _item_evento(3, u[2], agora), aud,
                  _item_evento(5, "isto-nao-e-uuid", agora)])
    msgs = [pb.MensagemAgente(seq=1, ts=agora, lote=lote), pb.MensagemAgente(seq=2, ts=agora, lote=lote)]
    resp = simulado.conversar(msgs, esperar=2)
    assert [r.confirmacao.seq for r in resp if not isinstance(r, Exception)
            and r.WhichOneof("corpo") == "confirmacao"][:2] == [1, 2]
    ev = c.banco.todos("SELECT uid, seq_origem FROM eventos WHERE servidor_uid = %s ORDER BY seq_origem",
                       (simulado.uid,))
    assert [str(e["uid"]) for e in ev] == u[:3] and [e["seq_origem"] for e in ev] == [1, 2, 3]  # uma vez, em ordem
    assert c.banco.um("SELECT count(*) AS n FROM auditoria WHERE servidor_uid = %s", (simulado.uid,))["n"] == 1
    s = c.banco.um("SELECT * FROM servidores WHERE uid = %s", (simulado.uid,))
    assert s["sync_seq"] == 5 and s["sync_recebidos"] == 4 and s["sync_repetidos"] == 4
    mes = dt.datetime.fromtimestamp(antigo, dt.timezone.utc)
    assert c.banco.um("SELECT 1 AS ok FROM pg_class WHERE relname = %s", (f"eventos_{mes:%Y%m}",))
    # alteração do atendimento atualiza; o apagamento LGPD apaga; reenvio do mesmo estado não muda nada
    lote2 = _lote([_item_evento(6, u[0], agora, situacao="resolvido"),
                   pb.ItemSincronizacao(seq=7, evento_apagado=pb.EventoApagado(uid=u[2], ts=agora))])
    simulado.conversar([pb.MensagemAgente(seq=1, ts=agora, lote=lote2)], esperar=1)
    r = c.banco.um("SELECT situacao, alterado FROM eventos WHERE uid = %s", (u[0],))
    assert r["situacao"] == "resolvido" and r["alterado"]
    assert not c.banco.um("SELECT 1 AS x FROM eventos WHERE uid = %s", (u[2],))
    # outro servidor não consegue sobrescrever evento alheio pelo uid
    assert c.banco.um("SELECT servidor_uid FROM eventos WHERE uid = %s", (u[0],))["servidor_uid"] == uuid.UUID(simulado.uid)


def test_atraso_e_descarte_abrem_alerta(central, simulado, monkeypatch):
    from app.protocolo import agente_pb2 as pb

    c = central["central"]
    monkeypatch.setattr(central["config"], "LIMITE_ATRASO_SYNC_S", 60)
    agora = time.time()
    lote = _lote([_item_evento(10, str(uuid.uuid4()), agora)], pendentes=500, mais_antigo=agora - 3600, descartados=7)
    simulado.conversar([pb.MensagemAgente(seq=1, ts=agora, lote=lote)], esperar=1)
    abertos = {a["tipo"]: a for a in c.banco.todos("SELECT tipo, mensagem FROM alertas WHERE servidor_uid = %s AND "
                                                    "resolvido_em IS NULL", (simulado.uid,))}
    assert "sincronizacao" in abertos and "500 na fila" in abertos["sincronizacao"]["mensagem"]
    assert "descarte" in abertos and abertos["descarte"]["mensagem"].startswith("7 ")
    # fila esvaziou: o alerta de atraso se resolve; o de descarte fica até alguém reconhecer
    simulado.conversar([pb.MensagemAgente(seq=1, ts=agora, lote=_lote([_item_evento(11, str(uuid.uuid4()), agora)],
                                                                       descartados=7))], esperar=1)
    abertos = {a["tipo"] for a in c.banco.todos("SELECT tipo FROM alertas WHERE servidor_uid = %s AND "
                                                 "resolvido_em IS NULL", (simulado.uid,))}
    assert "sincronizacao" not in abertos and "descarte" in abertos


# ====================================================================== servidor de verdade (agente + Central)
@pytest.fixture(scope="module")
def registrado(central, instalacao, app_client, full_license):
    from app import agente, server

    mp = pytest.MonkeyPatch()
    mp.setattr(agente, "INTERVALO_METRICAS", 1.0)
    mp.setattr(agente, "ESPERA_MAX", 2.0)
    c = central["central"]
    login(app_client, *ADMIN)
    r = app_client.post("/api/central/registrar", json={"codigo": c.criar_codigo(instalacao, "teste")["codigo"]})
    assert r.status_code == 200, r.text
    assert _esperar(lambda: agente.status()["conectado"], 30), agente.status()
    yield server.identity()["uid"]
    login(app_client, *ADMIN)
    app_client.delete("/api/central")
    _esperar(lambda: not agente.status()["conectado"], 20)
    mp.undo()


def _na_central(c, uid, uids) -> int:
    return c.banco.um("SELECT count(*) AS n FROM eventos WHERE servidor_uid = %s AND uid = ANY(%s::uuid[])",
                      (uid, list(uids)))["n"]


def _uids(evts) -> list[str]:
    from app import db

    return [db.one("SELECT uid FROM events WHERE id = ?", (e["id"],))["uid"] for e in evts]


def test_internet_cai_com_eventos_acontecendo(central, registrado, app_client):
    from app import agente

    c = central["central"]
    antes = [_evento(titulo=f"antes {i}") for i in range(5)]
    assert _esperar(lambda: _na_central(c, registrado, _uids(antes)) == 5, 30)
    central["grpc"].stop(0)  # internet caiu
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    durante = [_evento(titulo=f"sem internet {i}") for i in range(250)]  # mais de um lote
    login(app_client, *ADMIN)  # auditoria acontecendo também
    assert agente.status()["fila"]["pendentes"] >= 250
    assert _na_central(c, registrado, _uids(durante)) == 0
    central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)  # voltou
    assert _esperar(lambda: _na_central(c, registrado, _uids(durante)) == 250, 90), agente.status()
    assert _esperar(lambda: agente.status()["fila"]["pendentes"] == 0, 30)
    # uma vez só e na ordem em que aconteceram
    rows = c.banco.todos("SELECT id_local, seq_origem FROM eventos WHERE servidor_uid = %s ORDER BY seq_origem",
                         (registrado,))
    ids = [r["id_local"] for r in rows]
    assert len(ids) == len(set(ids))
    assert ids == sorted(ids)
    assert c.banco.um("SELECT count(*) AS n FROM auditoria WHERE servidor_uid = %s AND acao = 'login'",
                      (registrado,))["n"] >= 1
    # histórico de disponibilidade: a queda aparece
    assert c.quedas(registrado) and c.disponibilidade(registrado, 1)["pct"] < 100


def test_confirmacao_perdida_reenvio_sem_duplicar(central, registrado, monkeypatch):
    """A Central grava o lote mas a conexão cai antes da confirmação: o servidor reenvia e nada duplica."""
    c = central["central"]
    original = c.sincronizar
    falhas = []

    def grava_e_cai(uid, lote):
        r = original(uid, lote)
        if not falhas and len(lote.itens) >= 3:
            falhas.append(r)
            raise ConnectionError("conexão caiu antes da confirmação")
        return r

    monkeypatch.setattr(c, "sincronizar", grava_e_cai)
    rep_antes = c.banco.um("SELECT sync_repetidos FROM servidores WHERE uid = %s", (registrado,))["sync_repetidos"]
    from app import db

    with db.transaction() as conn:  # três eventos no mesmo lote
        for i in range(3):
            conn.execute("INSERT INTO events (ts, type, title, data, category, priority, status) "
                         "VALUES (?, 'intrusao', ?, '{}', 'seguranca', 'alta', 'novo')", (time.time(), f"reenvio {i}"))
    novos = db.query("SELECT id FROM events WHERE title LIKE 'reenvio %' ORDER BY id")
    assert _esperar(lambda: falhas, 30)
    assert _esperar(lambda: _na_central(c, registrado, _uids(novos)) == 3, 60)
    from app import agente

    assert _esperar(lambda: agente.status()["fila"]["pendentes"] == 0, 60)
    assert _esperar(lambda: c.banco.um("SELECT sync_repetidos FROM servidores WHERE uid = %s",
                                       (registrado,))["sync_repetidos"] >= rep_antes + 3, 20)
    assert c.banco.um("SELECT count(*) AS n FROM eventos WHERE servidor_uid = %s AND titulo LIKE 'reenvio %%'",
                      (registrado,))["n"] == 3


def test_banco_da_central_fora(central, registrado, postgres):
    from app import agente

    c = central["central"]
    assert _esperar(lambda: agente.status()["conectado"], 60)
    postgres.parar()
    try:
        evts = [_evento(titulo=f"banco fora {i}") for i in range(20)]
        st = _esperar(lambda: agente.status() if "banco" in (agente.status().get("erro") or "") else None, 60)
        assert st, agente.status()
        assert agente.status()["fila"]["pendentes"] >= 20  # nada confirmado, nada perdido
    finally:
        postgres.iniciar()
    assert _esperar(lambda: _na_central(c, registrado, _uids(evts)) == 20, 120), agente.status()
    assert _esperar(lambda: agente.status()["conectado"] and agente.status()["fila"]["pendentes"] == 0, 60)


def _reconectar(central):
    from app import agente

    c = central["central"]
    central["grpc"].stop(0)
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)
    assert _esperar(lambda: agente.status()["conectado"], 60)


def test_central_antiga_nao_recebe_lotes(central, registrado, monkeypatch):
    """Central sem o recurso de sincronização (1.4): o servidor não manda a fila (ela confirmaria sem gravar)."""
    from app import agente

    c = central["central"]
    monkeypatch.setattr(central["canal"], "RECURSOS", [])
    _reconectar(central)
    assert agente.status()["sincroniza"] is False
    evts = [_evento(titulo=f"central antiga {i}") for i in range(5)]
    time.sleep(3)
    assert agente.status()["fila"]["pendentes"] >= 5 and _na_central(c, registrado, _uids(evts)) == 0
    monkeypatch.setattr(central["canal"], "RECURSOS", ["sincronizacao"])  # Central atualizada
    _reconectar(central)
    assert _esperar(lambda: _na_central(c, registrado, _uids(evts)) == 5, 60)
    assert agente.status()["sincroniza"] is True and agente.status()["central_versao"]


def test_api_das_telas_alertas_eventos_auditoria_sincronizacao(central, simulado, cweb):
    """As telas usam só dados gravados pela sincronização (nada simulado na interface)."""
    c = central["central"]
    ev = cweb.get("/api/eventos", params={"horas": 24 * 400, "servidor": simulado.uid}).json()
    assert ev and all(e["servidor"] == "Servidor simulado D2" for e in ev)
    assert [e["ts"] for e in ev] == sorted((e["ts"] for e in ev), reverse=True)
    abertos = cweb.get("/api/eventos", params={"horas": 24 * 400, "servidor": simulado.uid, "abertos": True,
                                               "prioridade": "critica,alta"}).json()
    assert abertos and all(e["situacao"] not in ("resolvido", "encerrado", "falso_positivo") for e in abertos)
    assert len(abertos) < len(ev)  # o evento resolvido não aparece entre os alertas abertos
    pag = cweb.get("/api/eventos", params={"horas": 24 * 400, "servidor": simulado.uid, "limite": 1}).json()
    resto = cweb.get("/api/eventos", params={"horas": 24 * 400, "servidor": simulado.uid, "antes": pag[0]["ts"],
                                                "antes_uid": pag[0]["uid"]}).json()
    assert len(pag) + len(resto) == len(ev)
    assert cweb.get("/api/eventos", params={"q": "nada-com-este-nome"}).json() == []
    au = cweb.get("/api/auditoria", params={"servidor": simulado.uid}).json()
    assert au and au[0]["acao_nome"] == "Entrada no sistema"
    sync = cweb.get("/api/sincronizacao").json()
    linha = next(s for s in sync["servidores"] if s["uid"] == simulado.uid)
    assert linha["sync_recebidos"] >= 4 and linha["sync_repetidos"] >= 4 and "disponibilidade_24h" in linha
    assert sync["eventos_24h"] >= 1
    d = cweb.get(f"/api/servidores/{simulado.uid}/disponibilidade").json()
    assert set(d) == {"h24", "d7", "d30", "quedas"} and d["h24"]["pct"] is not None
    # alerta de descarte: visto, ele se encerra
    a = c.banco.um("SELECT id FROM alertas WHERE servidor_uid = %s AND tipo = 'descarte' AND resolvido_em IS NULL",
                   (simulado.uid,))
    assert cweb.post(f"/api/alertas/{a['id']}/reconhecer").status_code == 200
    assert c.banco.um("SELECT resolvido_em FROM alertas WHERE id = %s", (a["id"],))["resolvido_em"]
    assert cweb.get("/api/servidores/00000000-0000-0000-0000-000000000000/disponibilidade").status_code == 404
