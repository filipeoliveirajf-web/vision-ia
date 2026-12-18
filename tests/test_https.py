"""HTTPS por padrão (Etapa 7): HTTP + HTTPS no mesmo servidor, impressão digital anunciada ao Cliente,
opção "Exigir HTTPS" e certificado incluído no backup."""
import asyncio
import hashlib
import json
import os
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

from conftest import ADMIN, login, new_user

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("valor,modo", [("", "duplo"), ("1", "https"), ("sim", "https"), ("0", "http"),
                                        ("nao", "http"), ("qualquer", "duplo")])
def test_modos(monkeypatch, valor, modo):
    from app import tls

    monkeypatch.setenv("VMS_HTTPS", valor)
    assert tls.mode() == modo and tls.enabled() == (modo == "https")


def test_impressao_digital_e_par(tmp_path):
    from app import tls

    cert, key = tls.self_signed(tmp_path)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    assert tls.fingerprint(cert) == hashlib.sha256(der).hexdigest().upper()
    assert len(tls.pretty(tls.fingerprint(cert)).split(":")) == 32
    tls.check_pair(cert, key)
    other, _ = tls.self_signed(tmp_path / "outro")
    with pytest.raises(ssl.SSLError):
        tls.check_pair(other, key)


@pytest.fixture
def ativo(app_client, tmp_path):
    from app import config, tls

    cert, _ = tls.self_signed(config.DATA_DIR / "tls")
    tls.activate(8443, str(cert))
    yield tls
    tls.set_required(False)
    tls.ACTIVE.clear()


def test_info_anuncia_porta_e_certificado(app_client, ativo):
    r = app_client.get("/api/info").json()
    assert r["https_port"] == 8443 and r["tls_sha256"] == ativo.ACTIVE["sha256"]


def test_info_sem_https_nao_anuncia(app_client):
    from app import tls

    tls.ACTIVE.clear()
    assert "https_port" not in app_client.get("/api/info").json()


def _call(scope):
    """Chama o middleware com uma requisição falsa e devolve (status, cabeçalhos, corpo, chamou_o_app, mensagens)."""
    from app import tls

    out = {"called": False, "msgs": []}

    async def app(scope, receive, send):
        out["called"] = True

    mw = tls.RequireHttps(app)

    async def send(msg):
        out["msgs"].append(msg)

    async def receive():
        return {"type": "http.request"}

    asyncio.run(mw(scope, receive, send))
    start = next((m for m in out["msgs"] if m["type"] == "http.response.start"), None)
    body = b"".join(m.get("body", b"") for m in out["msgs"] if m["type"] == "http.response.body")
    return (start or {}).get("status"), dict((start or {}).get("headers", [])), body, out["called"], out["msgs"]


def _scope(path="/api/me", method="GET", scheme="http", client="192.0.2.10", kind="http", host=b"servidor:8080"):
    return {"type": kind, "scheme": scheme, "path": path, "method": method, "client": (client, 5000),
            "headers": [(b"host", host)], "query_string": b"a=1"}


def test_exigir_https(app_client, ativo):
    tls = ativo
    assert _call(_scope())[3] is True                     # desligado: passa
    tls.set_required(True)
    st, hd, body, called, _ = _call(_scope())
    assert st == 403 and not called and "https://servidor:8443" in json.loads(body)["detail"]
    st, hd, _, _, _ = _call(_scope(path="/ao-vivo"))
    assert st == 307 and hd[b"location"] == b"https://servidor:8443/ao-vivo?a=1"
    assert _call(_scope(path="/api/info"))[3]             # o Cliente descobre a porta HTTPS por aqui
    assert _call(_scope(scheme="https"))[3]               # HTTPS passa
    assert _call(_scope(client="127.0.0.1"))[3]           # o próprio servidor continua usando HTTP
    assert _call(_scope(host=b"[fe80::1]:8080", path="/x"))[1][b"location"].startswith(b"https://[fe80::1]:8443/")
    _, _, _, called, msgs = _call(_scope(kind="websocket", scheme="ws", path="/ws/eventos"))
    assert not called and msgs == [{"type": "websocket.close", "code": 1008}]
    tls.ACTIVE.clear()                                    # sem porta HTTPS ativa a opção não vale
    assert _call(_scope())[3]


def test_api_exigir_https(app_client, ativo):
    login(app_client, *ADMIN)
    r = app_client.get("/api/servidor/https").json()
    assert r["https"] and r["https_porta"] == 8443 and len(r["certificado_sha256"]) == 95 and not r["exigir_https"]
    assert app_client.get("/api/servidor/painel").json()["rede"]["certificado_sha256"] == r["certificado_sha256"]
    r = app_client.put("/api/servidor/https", json={"exigir": True})
    assert r.status_code == 200 and r.json()["exigir_https"]
    # o cliente de teste vem de "testclient" (não é o próprio servidor): HTTP passa a ser recusado
    assert app_client.get("/api/me").status_code == 403
    assert app_client.get("/api/info").status_code == 200
    ativo.set_required(False)
    assert app_client.get("/api/me").status_code == 200
    ativo.ACTIVE.clear()
    assert app_client.put("/api/servidor/https", json={"exigir": True}).status_code == 409
    new_user(app_client, "sup_https", "supervisor")
    login(app_client, "sup_https", "Senha2026ok")
    assert app_client.put("/api/servidor/https", json={"exigir": False}).status_code == 403
    login(app_client, *ADMIN)


def test_certificado_vai_no_backup_e_volta(app_client, ativo, tmp_path, monkeypatch):
    from app import api_operacao, config, manutencao, tls

    login(app_client, *ADMIN)
    name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
    src = api_operacao.BACKUP_DIR / name
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        assert "tls/certificado.pem" in names and "tls/chave.pem.enc" in names and "tls/chave.pem" not in names
        assert b"PRIVATE KEY" not in z.read("tls/chave.pem.enc")
    d = manutencao.restore_drill(src)
    c = next(x for x in d["verificacoes"] if x["nome"] == "Certificado HTTPS")
    assert d["ok"] and c["ok"]
    dados = tmp_path / "dados"
    dados.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", dados)
    monkeypatch.setattr(config, "DB_PATH", dados / "vms.db")
    monkeypatch.setattr(config, "FACES_DIR", dados / "faces")
    api_operacao.restore(str(src))
    assert tls.fingerprint(dados / "tls" / "certificado.pem") == ativo.ACTIVE["sha256"]
    tls.check_pair(dados / "tls" / "certificado.pem", dados / "tls" / "chave.pem")


def test_servidor_real_atende_http_e_https(tmp_path):
    """Sobe o servidor de verdade: HTTP para clientes antigos, HTTPS com o certificado anunciado, parada em ordem."""
    port, sport = _free_port(), _free_port()
    data = tmp_path / "dados"
    stop = tmp_path / "parar.solicitado"
    env = dict(os.environ, VMS_DATA_DIR=str(data), VMS_PORT=str(port), VMS_HTTPS_PORT=str(sport), VMS_HOST="127.0.0.1",
               VISIONIA_ARQUIVO_PARAR=str(stop), VMS_DISCOVERY_PORT="0", VMS_ADMIN_USER="admin",
               VMS_ADMIN_PASSWORD="Teste2026adm")
    for k in ("VMS_CONFIG", "VMS_HTTPS", "VMS_TLS_CERT", "VMS_TLS_KEY"):
        env.pop(k, None)
    proc = subprocess.Popen([sys.executable, str(ROOT / "vision_ia.py"), "--worker"], cwd=str(ROOT), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        info = None
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=2) as r:
                    info = json.loads(r.read())
                    break
            except OSError:
                time.sleep(0.5)
        assert info and info["https_port"] == sport, info
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        for _ in range(20):
            try:
                with socket.create_connection(("127.0.0.1", sport), timeout=3) as raw, \
                        ctx.wrap_socket(raw, server_hostname="localhost") as s:
                    der = s.getpeercert(binary_form=True)
                break
            except OSError:
                time.sleep(0.25)
        assert hashlib.sha256(der).hexdigest().upper() == info["tls_sha256"]      # o que o Cliente vai fixar
        with urllib.request.urlopen(f"https://127.0.0.1:{sport}/api/info", timeout=5, context=ctx) as r:
            assert json.loads(r.read())["server_id"] == info["server_id"]
        # Certificado para instalar nas estações (Edge/Chrome sem aviso): só a parte pública, o mesmo do HTTPS
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tls/certificado.crt", timeout=5) as r:
            crt = r.read()
            assert "attachment" in r.headers["Content-Disposition"] and ".crt" in r.headers["Content-Disposition"]
        assert b"PRIVATE KEY" not in crt and crt.startswith(b"-----BEGIN CERTIFICATE-----")
        (tmp_path / "servidor.crt").write_bytes(crt)
        assert tls_fingerprint(tmp_path / "servidor.crt") == info["tls_sha256"]
        # Instalado como confiável, a conexão passa com a verificação completa (cadeia e nome), sem exceção
        strict = ssl.create_default_context(cafile=str(tmp_path / "servidor.crt"))
        with urllib.request.urlopen(f"https://localhost:{sport}/api/info", timeout=5, context=strict) as r:
            assert json.loads(r.read())["server_id"] == info["server_id"]
        stop.write_text("agora")
        assert proc.wait(60) == 0
        log = (data / "logs" / "vision-ia.log").read_text(encoding="utf-8")
        assert "HTTPS em https://" in log and "porta HTTPS parou" not in log
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)


def test_backup_com_certificado_da_empresa_avisa_na_restauracao(app_client, ativo, tmp_path, monkeypatch):
    """O certificado da empresa fica fora do backup (de propósito); quem restaura é avisado de configurar o mesmo,
    senão as estações com o Cliente (que fixaram esse certificado) bloqueiam a conexão."""
    import json as _json

    from app import api_operacao, config, manutencao, tls

    cert, key = tls.self_signed(tmp_path / "empresa")
    monkeypatch.setenv("VMS_TLS_CERT", str(cert))
    monkeypatch.setenv("VMS_TLS_KEY", str(key))
    monkeypatch.setattr(tls, "ACTIVE", {"https_port": 8443, "sha256": tls.fingerprint(cert), "cert": str(cert)})
    login(app_client, *ADMIN)
    name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
    src = api_operacao.BACKUP_DIR / name
    with zipfile.ZipFile(src) as z:
        meta = _json.loads(z.read("backup.json"))
        assert meta["tls"] == {"origem": "empresa", "sha256": tls.fingerprint(cert)}
        assert not any(key.read_bytes()[:60] in z.read(n) for n in z.namelist())   # a chave da empresa não vai
    d = manutencao.restore_drill(src)
    c = next(x for x in d["verificacoes"] if x["nome"] == "Certificado HTTPS")
    assert c["ok"] is None and "VMS_TLS_CERT" in c["detalhe"] and tls.pretty(tls.fingerprint(cert))[:23] in c["detalhe"]
    assert d["ok"]                                       # aviso, não falha: o backup em si está bom
    dados = tmp_path / "dados"
    dados.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", dados)
    monkeypatch.setattr(config, "DB_PATH", dados / "vms.db")
    monkeypatch.setattr(config, "FACES_DIR", dados / "faces")
    msg = api_operacao.restore(str(src))
    assert "ATENÇÃO" in msg and "VMS_TLS_KEY" in msg
    # Backup com o autoassinado: sem aviso
    assert api_operacao.company_tls_warning({"tls": {"origem": "autoassinado", "sha256": "AB" * 32}}) == ""
    assert api_operacao.company_tls_warning({}) == ""


def tls_fingerprint(path):
    from app import tls

    return tls.fingerprint(path)


def test_certificado_baixado_nunca_leva_a_chave(app_client, tmp_path, monkeypatch):
    """Arquivo da empresa com chave e certificado juntos: o download leva só o certificado."""
    from app import tls

    cert, key = tls.self_signed(tmp_path / "emp")
    junto = tmp_path / "junto.pem"
    junto.write_bytes(key.read_bytes() + cert.read_bytes())
    monkeypatch.setattr(tls, "ACTIVE", {"https_port": 8443, "sha256": tls.fingerprint(cert), "cert": str(junto)})
    r = app_client.get("/api/tls/certificado.crt")
    assert r.status_code == 200 and b"PRIVATE KEY" not in r.content
    assert r.content.strip() == cert.read_bytes().strip()
    monkeypatch.setattr(tls, "ACTIVE", {})
    assert app_client.get("/api/tls/certificado.crt").status_code == 404


def test_codigo_do_cliente_fixa_o_certificado():
    """Cliente (C#, compilado no CI): só aceita o certificado fixado e não volta sozinho para HTTP."""
    cert = (ROOT / "client" / "Certificado.cs").read_text(encoding="utf-8")
    cli = (ROOT / "client" / "VisionIACliente.cs").read_text(encoding="utf-8")
    jan = (ROOT / "client" / "JanelaApp.cs").read_text(encoding="utf-8")
    build = (ROOT / "installer" / "build_client.sh").read_text(encoding="utf-8")
    assert '"$BUILD/Certificado.cs"' in build and "cp client/Certificado.cs" in build
    # nunca "aceita qualquer certificado": só o fixado; o primeiro contato com uma Central lê a resposta para
    # comparar a impressão anunciada com a apresentada, e nada vale sem a confirmação do usuário (Offer)
    assert "return firstContact || (pin != null && r.Seen == pin);" in cert
    import re
    assert re.findall(r"Tls\.Get\([^;]*, true\)", cli) == ['Tls.Get(s.HttpsUrl(s.Port) + "api/central/info", null, 3000, true)']
    assert "s.Secure ? s.Pin : null, 3000, !s.Secure)" in cli and "anunciado != r.Seen" in cli
    assert "if (s.Central && !s.Secure)" in cli                       # Central só abre com o certificado confirmado
    # servidores dos locais: só o certificado que a Central (fixada) informou, para aquele endereço
    assert "AppWindow.Vouched(Server, req.Authority, fp)" in jan and "central.Central && central.Secure" in jan
    assert "!string.Equals(src.Authority, own.Authority" in jan
    assert "=> true" not in cert and "return true; };" not in cert
    assert "if (TestMode || !ValidPin(s.SeenPin)) return false;" in cert   # certificado trocado nunca é aceito sozinho
    assert "o servidor não oferece mais HTTPS" in cli                  # sem volta silenciosa para HTTP
    assert "CoreWebView2ServerCertificateErrorAction.AlwaysAllow" in jan and "fp == Server.Pin" in jan
    # o formato de servidores.txt continua legível pelos Clientes antigos (colunas novas no fim)
    assert "código do servidor\\tporta HTTPS\\tcertificado confirmado" in cli


def test_hsts_so_quando_o_servidor_e_so_https(app_client, monkeypatch):
    """HSTS vale para o host em todas as portas: no modo duplo quebraria o HTTP da porta 8080 no navegador."""
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app, base_url="https://testserver")
    monkeypatch.delenv("VMS_HTTPS", raising=False)
    assert "strict-transport-security" not in c.get("/api/info").headers
    monkeypatch.setenv("VMS_HTTPS", "1")
    assert c.get("/api/info").headers["strict-transport-security"].startswith("max-age=")
    assert "strict-transport-security" not in app_client.get("/api/info").headers      # HTTP nunca
