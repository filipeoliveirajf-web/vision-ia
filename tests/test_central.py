"""Central de Infraestrutura (D1): registro seguro, canal gRPC com mTLS, inventário, métricas, comandos, queda e
volta da Central, revogação, permissões e banco PostgreSQL (migrações e partições).

Sobe um PostgreSQL de verdade numa pasta temporária (initdb). Sem PostgreSQL no computador o teste é pulado,
a não ser com VISIONIA_EXIGIR_PG=1 (CI), quando falha.
"""
from __future__ import annotations

import datetime as dt
import glob
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from conftest import ADMIN, login

ROOT = Path(__file__).resolve().parents[1]


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pg_bin() -> Path | None:
    for cand in [os.environ.get("VISIONIA_PG_BIN", "")] + sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True):
        if cand and (Path(cand) / "initdb").exists():
            return Path(cand)
    exe = shutil.which("initdb")
    return Path(exe).parent if exe else None


def _esperar(cond, timeout=30.0, passo=0.2):
    fim = time.time() + timeout
    while time.time() < fim:
        try:
            v = cond()
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
        time.sleep(passo)
    return None


@pytest.fixture(scope="module")
def postgres():
    bin_ = _pg_bin()
    if not bin_:
        if os.environ.get("VISIONIA_EXIGIR_PG") == "1":
            pytest.fail("PostgreSQL (initdb) não encontrado")
        pytest.skip("PostgreSQL não instalado neste computador")
    base = Path(tempfile.mkdtemp(prefix="visionia-pg-"))
    dados, sock = base / "dados", base / "sock"
    sock.mkdir()
    porta = _porta_livre()
    como = []
    if hasattr(os, "geteuid") and os.geteuid() == 0:  # o PostgreSQL não roda como root
        como = ["runuser", "-u", "postgres", "--"]
        shutil.chown(base, "postgres")
        shutil.chown(sock, "postgres")
    subprocess.run(como + [str(bin_ / "initdb"), "-D", str(dados), "-A", "trust", "-U", "visionia", "-E", "UTF8",
                           "--no-locale"], check=True, capture_output=True)
    subprocess.run(como + [str(bin_ / "pg_ctl"), "-D", str(dados), "-l", str(base / "pg.log"), "-w", "-o",
                           f"-p {porta} -k {sock} -c listen_addresses=127.0.0.1", "start"], check=True,
                   capture_output=True)
    subprocess.run([str(bin_ / "createdb"), "-h", "127.0.0.1", "-p", str(porta), "-U", "visionia", "visionia_central"],
                   check=True, capture_output=True)
    yield f"postgresql://visionia@127.0.0.1:{porta}/visionia_central"
    subprocess.run(como + [str(bin_ / "pg_ctl"), "-D", str(dados), "-m", "immediate", "stop"], capture_output=True)
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture(scope="module")
def central(postgres, tmp_path_factory):
    pasta = tmp_path_factory.mktemp("central")
    antes = dict(os.environ)
    os.environ.update({"VISIONIA_CENTRAL_DIR": str(pasta), "VISIONIA_CENTRAL_BANCO": postgres,
                       "VISIONIA_CENTRAL_PORTA": str(_porta_livre()), "VISIONIA_CENTRAL_PORTA_GRPC": str(_porta_livre()),
                       "VISIONIA_CENTRAL_ENDERECO": "127.0.0.1", "VISIONIA_CENTRAL_SENHA_ADMIN": "CentralTeste2026",
                       "VISIONIA_CENTRAL_OUVIR": "127.0.0.1"})
    import importlib

    import uvicorn

    from central import config as cconfig

    importlib.reload(cconfig)
    from central import __main__ as principal
    from central import canal, nucleo, web

    importlib.reload(nucleo)
    importlib.reload(canal)
    importlib.reload(web)
    cconfig.garantir_pastas()
    c = principal.montar()
    web.garantir_admin(c)
    grpc_srv, porta = canal.iniciar(c, "127.0.0.1", cconfig.PORTA_GRPC)
    app = web.criar_app(c)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cconfig.PORTA_WEB, log_level="warning",
                                        ssl_certfile=str(c.ac.cert_file), ssl_keyfile=str(c.ac.key_file)))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    assert _esperar(lambda: srv.started, 20)
    estado = {"central": c, "grpc": grpc_srv, "canal": canal, "config": cconfig, "web": web}
    yield estado
    estado["grpc"].stop(0)
    srv.should_exit = True
    t.join(10)
    c.banco.fechar()
    # não deixa a configuração desta Central de teste para os outros testes (nem para os processos que eles abrem)
    os.environ.clear()
    os.environ.update(antes)


@pytest.fixture(scope="module")
def instalacao(central):
    c = central["central"]
    r = c.banco.um("INSERT INTO instalacoes (nome, cliente, cidade) VALUES ('Matriz (teste)', 'Cliente Fictício', "
                   "'Juiz de Fora') RETURNING uid")
    return str(r["uid"])


@pytest.fixture
def cweb(central):
    from fastapi.testclient import TestClient

    with TestClient(central["web"].criar_app(central["central"]), base_url="https://testserver") as tc:
        r = tc.post("/api/login", json={"usuario": "admin", "senha": "CentralTeste2026"})
        assert r.status_code == 200, r.text
        yield tc


def _csr(uid: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    csr = x509.CertificateSigningRequestBuilder().subject_name(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, uid)])).sign(key, hashes.SHA256())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()), csr.public_bytes(serialization.Encoding.PEM).decode()


def _token(codigo: str) -> str:
    from app import agente

    return agente.decodificar(codigo)["t"]


class AgenteSimulado:
    """Segundo servidor, falando o protocolo direto (sem o servidor Vision IA inteiro)."""

    def __init__(self, central, chave: bytes, cert: bytes, uid: str):
        import grpc

        from app.protocolo import agente_pb2_grpc as rpc

        c = central["central"]
        creds = grpc.ssl_channel_credentials(root_certificates=c.ac.ac_pem, private_key=chave, certificate_chain=cert)
        self.canal = grpc.secure_channel(f"127.0.0.1:{central['config'].PORTA_GRPC}", creds,
                                         options=[("grpc.ssl_target_name_override", "visionia-central")])
        self.stub = rpc.AgenteStub(self.canal)
        self.uid = uid

    def conversar(self, msgs, esperar=1):
        """Manda as mensagens e devolve as respostas recebidas (confirmações e comandos)."""
        import queue

        q: queue.Queue = queue.Queue()
        for m in msgs:
            q.put(m)
        fim = object()

        def gen():
            while True:
                m = q.get()
                if m is fim:
                    return
                yield m

        call = self.stub.Canal(gen())
        respostas = []

        def ler():
            try:
                for r in call:
                    respostas.append(r)
            except Exception as e:  # noqa: BLE001
                respostas.append(e)

        t = threading.Thread(target=ler, daemon=True)
        t.start()
        _esperar(lambda: sum(1 for r in respostas if not isinstance(r, Exception)
                             and r.WhichOneof("corpo") == "confirmacao") >= esperar or
                 any(isinstance(r, Exception) for r in respostas), 15)
        q.put(fim)
        call.cancel()
        t.join(5)
        return respostas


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
    r = cweb.post("/api/login", json={"usuario": "leitor", "senha": "LeituraTeste2026"})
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
