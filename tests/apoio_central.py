"""Apoio aos testes da Central: PostgreSQL de verdade numa pasta temporária, a Central inteira (web + gRPC) e um
agente simulado que fala o protocolo direto. Usado por test_central.py e test_sincronizacao.py.

Sem PostgreSQL no computador os testes são pulados, a não ser com VISIONIA_EXIGIR_PG=1 (CI), quando falham.
"""
from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class BancoDeTeste(str):
    """Endereço do banco (str) com parar()/iniciar() para os testes de falha."""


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
    dsn = BancoDeTeste(f"postgresql://visionia@127.0.0.1:{porta}/visionia_central")

    def parar():  # banco da Central fora do ar (teste de falha)
        subprocess.run(como + [str(bin_ / "pg_ctl"), "-D", str(dados), "-m", "fast", "-w", "stop"], check=True,
                       capture_output=True)

    def iniciar():
        subprocess.run(como + [str(bin_ / "pg_ctl"), "-D", str(dados), "-l", str(base / "pg.log"), "-w", "-o",
                               f"-p {porta} -k {sock} -c listen_addresses=127.0.0.1", "start"], check=True,
                       capture_output=True)

    dsn.parar, dsn.iniciar = parar, iniciar
    yield dsn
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
        r = entrar(tc, "admin", "CentralTeste2026")
        assert r.status_code == 200, r.text
        yield tc


SEGREDOS_MFA: dict[str, str] = {}   # usuário -> segredo do aplicativo autenticador (D7)


def entrar(tc, usuario: str, senha: str):
    """Login na Central como uma pessoa faria: com o código do celular e, no primeiro acesso, o cadastro da
    verificação em duas etapas (obrigatória). O mesmo código não vale duas vezes; nos testes, que entram várias
    vezes no mesmo meio minuto, o último passo usado é zerado antes."""
    from app.protocolo import totp

    seg = SEGREDOS_MFA.get(usuario)
    if seg:
        tc.app.state.central.banco.executar("UPDATE usuarios SET mfa_passo = 0 WHERE lower(usuario) = lower(%s)",
                                            (usuario,))
    r = tc.post("/api/login", json={"usuario": usuario, "senha": senha, "codigo": totp.codigo(seg) if seg else ""})
    if r.status_code == 200 and r.json().get("mfa_codigo"):
        raise AssertionError(f"{usuario} tem verificação em duas etapas e o teste não tem o segredo")
    if r.status_code == 200 and r.json().get("cadastrar_mfa"):
        ini = tc.post("/api/eu/mfa/inicio")
        assert ini.status_code == 200, ini.text
        SEGREDOS_MFA[usuario] = ini.json()["segredo"]
        a = tc.post("/api/eu/mfa/ativar", json={"codigo": totp.codigo(ini.json()["segredo"])})
        assert a.status_code == 200, a.text
    return r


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
