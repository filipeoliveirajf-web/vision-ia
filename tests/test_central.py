"""Central de Infraestrutura (D1): registro seguro, canal gRPC com mTLS, inventário, métricas, comandos, queda e
volta da Central, revogação, permissões e banco PostgreSQL (migrações e partições).

Sobe um PostgreSQL de verdade numa pasta temporária (initdb). Sem PostgreSQL no computador o teste é pulado,
a não ser com VISIONIA_EXIGIR_PG=1 (CI), quando falha.
"""
from __future__ import annotations

import datetime as dt
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from apoio_central import (ROOT, AgenteSimulado, entrar, _csr, _esperar, _porta_livre, _token, central, cweb,  # noqa: F401
                           instalacao, postgres)
from conftest import ADMIN, login


# ====================================================================== banco
def test_migracoes_idempotentes_e_particoes(central):
    b = central["central"].banco
    v = b.versao_schema()
    assert v >= 1
    assert b.migrar() == v and b.versao_schema() == v
    hoje = dt.date.today()
    nomes = {r["relname"] for r in b.todos(
        "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'metricas'")}
    assert f"metricas_{hoje:%Y%m}" in nomes and len(nomes) >= 3
    # partição antiga é apagada inteira pela retenção; as atuais ficam
    antiga = dt.date(2020, 1, 15)
    b.garantir_particoes(antiga)
    assert "metricas_202001" in {r["relname"] for r in b.todos("SELECT relname FROM pg_class WHERE relname LIKE %s", ("metricas_2020%",))}
    apagadas = b.limpar_metricas(90)
    assert "metricas_202001" in apagadas and f"metricas_{hoje:%Y%m}" not in apagadas


# ====================================================================== registro
def test_codigo_de_uso_unico_vencido_e_falso(central, instalacao):
    from app import agente

    c = central["central"]
    cod = c.criar_codigo(instalacao, "teste")["codigo"]
    d = agente.decodificar(cod)
    assert d["h"] == "127.0.0.1" and d["f"] == c.ac.ac_impressao
    uid = str(uuid.uuid4())
    _, csr = _csr(uid)
    r = c.registrar({"token": d["t"], "csr_pem": csr, "servidor_uid": uid, "nome": "srv-unico"})
    assert r["instalacao_uid"] == instalacao and "BEGIN CERTIFICATE" in r["certificado_pem"]
    from central.nucleo import ErroRegistro

    with pytest.raises(ErroRegistro):  # o mesmo código não serve duas vezes
        c.registrar({"token": d["t"], "csr_pem": _csr(str(uuid.uuid4()))[1], "servidor_uid": str(uuid.uuid4())})
    cod2 = c.criar_codigo(instalacao, "teste")["codigo"]
    c.banco.executar("UPDATE tokens_registro SET expira = now() - interval '1 minute' WHERE hash = %s",
                     (__import__("hashlib").sha256(_token(cod2).encode()).hexdigest(),))
    with pytest.raises(ErroRegistro):  # vencido
        c.registrar({"token": _token(cod2), "csr_pem": _csr(str(uuid.uuid4()))[1], "servidor_uid": str(uuid.uuid4())})
    # pedido de certificado de outro servidor (CN diferente) é recusado e o código continua valendo
    cod3 = c.criar_codigo(instalacao, "teste")["codigo"]
    with pytest.raises(ErroRegistro):
        c.registrar({"token": _token(cod3), "csr_pem": _csr("outro")[1], "servidor_uid": str(uuid.uuid4())})
    u3 = str(uuid.uuid4())
    assert c.registrar({"token": _token(cod3), "csr_pem": _csr(u3)[1], "servidor_uid": u3})
    # código com impressão digital de outra Central: o agente recusa antes de mandar qualquer coisa
    falso = agente.decodificar(cod3)
    falso["f"] = "0" * 64
    import base64
    import json

    cod_falso = "VIAC1-" + base64.urlsafe_b64encode(json.dumps(falso).encode()).decode().rstrip("=")
    with pytest.raises(agente.ErroAgente, match="impressão digital"):
        agente.registrar(cod_falso)
    with pytest.raises(agente.ErroAgente):
        agente.decodificar("qualquer coisa")


def _com(cod: str, **troca) -> str:
    import base64
    import json

    d = json.loads(base64.urlsafe_b64decode(cod[6:] + "=" * (-len(cod[6:]) % 4)))
    d.update(troca)
    return "VIAC1-" + base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def test_nome_da_central_nao_encontrado_usa_o_ip_do_codigo(central, instalacao, app_client, monkeypatch):
    from app import agente
    from central import config

    c = central["central"]
    monkeypatch.setattr(config, "enderecos_locais", lambda: ["192.168.0.50", "127.0.0.1"])
    monkeypatch.setenv("NO_PROXY", "*")      # um proxy no ambiente responderia no lugar da rede
    monkeypatch.setenv("no_proxy", "*")
    cod = c.criar_codigo(instalacao, "teste")["codigo"]
    assert agente.decodificar(cod)["i"] == ["192.168.0.50"]          # sem repetir o endereço principal (127.0.0.1)
    assert agente.decodificar(_com(cod, i=["x y", "10.0.0.1"]))["i"] == ["10.0.0.1"]
    nome = "central-que-nao-existe.invalid"
    # código sem IP (Central até a 2.0.7): a mensagem diz o que fazer, sem texto técnico, e o código continua valendo
    with pytest.raises(agente.ErroAgente, match="Digite o IP da Central") as erro:
        agente.registrar(_com(cod, h=nome, i=[]))
    assert nome in str(erro.value) and "getaddrinfo" not in str(erro.value) and "Errno" not in str(erro.value)
    # endereço digitado errado: não troca por outro sem avisar
    with pytest.raises(agente.ErroAgente, match="não encontrou"):
        agente.registrar(_com(cod, h=nome, i=["127.0.0.1"]), nome)
    try:
        r = agente.registrar(_com(cod, h=nome, i=["127.0.0.1"]))
        assert r["registrado"] and r["endereco"] == "127.0.0.1"
        e = agente.estado()
        assert e["reserva"] == [nome]
        # depois de registrado: se o endereço em uso para de responder, o canal vai pela reserva
        assert agente.host_central({**e, "host": nome, "reserva": ["127.0.0.1"]}, e["porta_grpc"]) == "127.0.0.1"
        assert agente.host_central(e, e["porta_grpc"]) == "127.0.0.1"
        assert agente.host_central({"host": nome}, e["porta_grpc"]) == nome    # registro antigo, sem reserva
    finally:
        agente.desligar()


def test_enderecos_locais_da_central(monkeypatch):
    from central import config

    monkeypatch.setattr(config.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", (ip, 0)) for ip in
                        ("127.0.1.1", "169.254.3.4", "10.1.1.1", "10.1.1.1")])
    ips = config.enderecos_locais()
    assert "10.1.1.1" in ips and len(ips) == len(set(ips)) and not any(i.startswith(("127.", "169.254.")) for i in ips)


# ====================================================================== servidor Vision IA de verdade
def test_servidor_registra_conecta_e_envia_inventario_e_metricas(central, instalacao, app_client, full_license,
                                                                  monkeypatch):
    from app import agente, server

    monkeypatch.setattr(agente, "INTERVALO_METRICAS", 1.0)
    c = central["central"]
    login(app_client, *ADMIN)
    cam = app_client.post("/api/cameras", json={"name": "Cam Central", "main_url": "rtsp://192.0.2.50:554/x",
                                                "record": False, "enabled": False})
    assert cam.status_code == 200, cam.text
    assert app_client.get("/api/central").json()["registrado"] is False
    cod = c.criar_codigo(instalacao, "teste")["codigo"]
    r = app_client.post("/api/central/registrar", json={"codigo": cod})
    assert r.status_code == 200, r.text
    uid = server.identity()["uid"]
    assert r.json()["servidor_uid"] == uid and r.json()["instalacao"] == "Matriz (teste)"
    assert _esperar(lambda: app_client.get("/api/central").json()["conectado"], 30), app_client.get("/api/central").json()
    row = _esperar(lambda: c.banco.um("SELECT * FROM servidores WHERE uid = %s AND inventario IS NOT NULL "
                                      "AND metricas IS NOT NULL", (uid,)), 30)
    assert row and row["conectado"] and row["versao"] and "video" in row["funcoes"]
    cams = row["inventario"].get("cameras") or []
    alvo = [x for x in cams if x["nome"] == "Cam Central"]
    assert alvo and uuid.UUID(alvo[0]["uid"]).version == 4  # identificador global da câmera
    assert _esperar(lambda: c.banco.um("SELECT count(*) AS n FROM metricas WHERE servidor_uid = %s", (uid,))["n"] >= 2, 20)
    # comando pelo canal: inventário de novo, concluído pelo servidor
    cid = c.criar_comando(uid, "inventario", {}, "teste")
    assert _esperar(lambda: c.banco.um("SELECT ok FROM comandos WHERE id = %s AND concluido_em IS NOT NULL",
                                       (cid,)), 20)["ok"] is True
    assert c.banco.um("SELECT count(*) AS n FROM operacoes WHERE acao = 'servidor conectado'")["n"] >= 1


def test_queda_da_central_nao_afeta_o_servidor_e_ele_volta_sozinho(central, app_client, monkeypatch):
    from app import agente, server

    c = central["central"]
    uid = server.identity()["uid"]
    assert _esperar(lambda: agente.status()["conectado"], 30)
    central["grpc"].stop(0)  # Central fora do ar
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    st = _esperar(lambda: agente.status() if agente.status()["erro"] else None, 20)
    assert st and st["erro"]
    login(app_client, *ADMIN)
    assert app_client.get("/api/cameras").status_code == 200  # monitoramento local continua
    # sem notícia além do limite: a Central marca fora do ar e abre alerta
    monkeypatch.setattr(central["config"], "LIMITE_SILENCIO_S", 1)
    c.banco.executar("UPDATE servidores SET ultimo_contato = now() - interval '1 hour' WHERE uid = %s", (uid,))
    assert c.vigiar() >= 1
    assert c.banco.um("SELECT count(*) AS n FROM alertas WHERE servidor_uid = %s AND tipo = 'indisponivel' "
                      "AND resolvido_em IS NULL", (uid,))["n"] == 1
    assert c.vigiar() == 0  # não duplica o alerta
    # Central de volta na mesma porta: o servidor reconecta sozinho e o alerta é resolvido
    central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)
    assert _esperar(lambda: agente.status()["conectado"], 90)
    assert _esperar(lambda: c.banco.um("SELECT count(*) AS n FROM alertas WHERE servidor_uid = %s AND "
                                       "tipo = 'indisponivel' AND resolvido_em IS NULL", (uid,))["n"] == 0, 20)


def test_segundo_servidor_protocolo_e_certificados(central, instalacao):
    from app.protocolo import agente_pb2 as pb

    c = central["central"]
    uid = str(uuid.uuid4())
    chave, csr = _csr(uid)
    r = c.registrar({"token": _token(c.criar_codigo(instalacao, "teste")["codigo"]), "csr_pem": csr,
                     "servidor_uid": uid, "nome": "srv-simulado"})
    ag = AgenteSimulado(central, chave, r["certificado_pem"].encode(), uid)
    msgs = [pb.MensagemAgente(seq=1, ts=time.time(), ola=pb.Ola(servidor_uid=uid, nome="srv-simulado", versao="9.9")),
            pb.MensagemAgente(seq=2, ts=time.time(), metricas=pb.Metricas(cpu=97, ram=96.5, disco=95, cameras_total=4,
                                                                          cameras_online=3))]
    resp = ag.conversar(msgs, esperar=2)
    seqs = [x.confirmacao.seq for x in resp if not isinstance(x, Exception) and x.WhichOneof("corpo") == "confirmacao"]
    assert seqs == [1, 2]
    tipos = {a["tipo"] for a in c.banco.todos("SELECT tipo FROM alertas WHERE servidor_uid = %s AND resolvido_em IS NULL",
                                              (uid,))}
    assert {"ram", "disco", "cameras"} <= tipos
    # certificado de outra autoridade: nem conecta
    from central.ac import Autoridade

    outra = Autoridade(Path(tempfile.mkdtemp()))
    outra.garantir()
    u2 = str(uuid.uuid4())
    k2, csr2 = _csr(u2)
    cert2, _ = outra.assinar_servidor(csr2.encode(), u2)
    resp = AgenteSimulado(central, k2, cert2, u2).conversar([pb.MensagemAgente(seq=1, ola=pb.Ola(servidor_uid=u2))])
    assert resp and isinstance(resp[-1], Exception)
    # revogado: a Central recusa o certificado que antes valia
    assert c.revogar(uid, "teste")
    resp = ag.conversar([pb.MensagemAgente(seq=3, ola=pb.Ola(servidor_uid=uid))])
    assert resp and isinstance(resp[-1], Exception) and "revogado" in str(resp[-1].details())
    # registro novo do mesmo servidor substitui o certificado: o antigo deixa de valer
    u4 = str(uuid.uuid4())
    k4, csr4 = _csr(u4)
    r4 = c.registrar({"token": _token(c.criar_codigo(instalacao, "t")["codigo"]), "csr_pem": csr4, "servidor_uid": u4})
    k4b, csr4b = _csr(u4)
    c.registrar({"token": _token(c.criar_codigo(instalacao, "t")["codigo"]), "csr_pem": csr4b, "servidor_uid": u4})
    resp = AgenteSimulado(central, k4, r4["certificado_pem"].encode(), u4).conversar(
        [pb.MensagemAgente(seq=1, ola=pb.Ola(servidor_uid=u4))])
    assert isinstance(resp[-1], Exception)


# ====================================================================== interface e API da Central
def test_api_painel_instalacoes_servidores_e_permissoes(central, instalacao, cweb):
    from app import server

    p = cweb.get("/api/painel").json()
    assert p["instalacoes"] >= 1 and p["servidores"] >= 1
    nova = cweb.post("/api/instalacoes", json={"nome": "Filial (teste)", "cidade": "BH"}).json()
    assert cweb.put(f"/api/instalacoes/{nova['uid']}", json={"nome": "Filial Centro (teste)"}).status_code == 200
    assert cweb.delete(f"/api/instalacoes/{instalacao}").status_code == 409  # tem servidores
    cod = cweb.post(f"/api/instalacoes/{nova['uid']}/codigo", json={"horas": 2}).json()
    assert cod["codigo"].startswith("VIAC1-")
    assert cweb.delete(f"/api/instalacoes/{nova['uid']}").status_code == 200
    srvs = cweb.get("/api/servidores").json()
    uid = server.identity()["uid"]
    assert any(s["uid"] == uid for s in srvs)
    d = cweb.get(f"/api/servidores/{uid}").json()
    assert d["inventario"]["processador"] is not None and isinstance(d["comandos"], list)
    m = cweb.get(f"/api/servidores/{uid}/metricas?horas=1").json()
    assert m["pontos"] and "cpu" in m["pontos"][0]
    assert cweb.post(f"/api/servidores/{uid}/comandos", json={"tipo": "apagar_tudo"}).status_code == 400
    assert cweb.delete(f"/api/servidores/{uid}").status_code == 409  # só depois de revogar
    rec = cweb.get("/api/recursos").json()
    assert any(r["uid"] == uid for r in rec)
    ops = cweb.get("/api/operacoes").json()
    assert {"instalação criada", "instalação removida", "código de registro criado"} <= {o["acao"] for o in ops}
    # usuário de leitura: vê, não altera
    assert cweb.post("/api/usuarios", json={"usuario": "leitor", "senha": "curta", "papel": "leitura"}).status_code == 400
    assert cweb.post("/api/usuarios", json={"usuario": "leitor", "senha": "LeituraTeste2026", "papel": "leitura"}).status_code == 200
    r = entrar(cweb, "leitor", "LeituraTeste2026")
    assert r.status_code == 200
    assert cweb.get("/api/servidores").status_code == 200
    assert cweb.post("/api/instalacoes", json={"nome": "x"}).status_code == 403
    assert cweb.post(f"/api/servidores/{uid}/revogar").status_code == 403
    assert cweb.get("/api/usuarios").status_code == 403
    cweb.post("/api/logout")
    assert cweb.get("/api/painel").status_code == 401
    # senha errada repetida: bloqueio temporário
    for _ in range(8):
        cweb.post("/api/login", json={"usuario": "leitor", "senha": "errada"})
    assert cweb.post("/api/login", json={"usuario": "leitor", "senha": "LeituraTeste2026"}).status_code == 429


def test_desligar_da_central(central, app_client):
    from app import agente

    login(app_client, *ADMIN)
    r = app_client.delete("/api/central")
    assert r.status_code == 200 and r.json()["registrado"] is False
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    assert not agente.CERT.exists() and not agente.CHAVE.exists()


# ====================================================================== identificador global das câmeras (SQLite local)
def test_migracao_uid_das_cameras_em_banco_existente():
    """Banco de versão anterior (sem uid): a migração preenche um UUID v4 único em cada câmera, e câmeras novas
    ganham o seu pelo gatilho, sem mudar nada no código que já insere câmeras."""
    import sqlite3

    from app import db

    c = sqlite3.connect(":memory:")
    db.migrate(c)
    for n in range(50):
        c.execute("INSERT INTO cameras (name, main_url, created_at) VALUES (?, ?, 0)", (f"cam {n}", f"rtsp://192.0.2.{n}/x"))
    # volta o banco ao estado da 1.3.x: sem gatilho, sem índice, sem marca da migração e uid vazio
    c.executescript("DROP TRIGGER cameras_uid; DROP INDEX idx_cameras_uid; UPDATE cameras SET uid = NULL; "
                    "DELETE FROM settings WHERE key = 'migracao:uid_140';")
    db.migrate(c)
    uids = [r[0] for r in c.execute("SELECT uid FROM cameras ORDER BY id")]
    assert len(uids) == 50 and len(set(uids)) == 50
    assert all(uuid.UUID(u).version == 4 and str(uuid.UUID(u)) == u for u in uids)
    c.execute("INSERT INTO cameras (name, main_url, created_at) VALUES ('nova', 'rtsp://192.0.2.99/x', 0)")
    nova = c.execute("SELECT uid FROM cameras WHERE name = 'nova'").fetchone()[0]
    assert uuid.UUID(nova).version == 4 and nova not in uids
    db.migrate(c)  # rodar de novo não troca identificadores
    assert [r[0] for r in c.execute("SELECT uid FROM cameras WHERE name <> 'nova' ORDER BY id")] == uids
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE cameras SET uid = ? WHERE name = 'nova'", (uids[0],))
