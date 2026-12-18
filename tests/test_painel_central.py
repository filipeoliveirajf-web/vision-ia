"""D7 — usuários da Central no painel dos servidores.

* o administrador da Central abre o painel de um servidor sem senha própria lá: credencial assinada pela Central,
  curta e de uso único; o servidor cria (ou atualiza) o usuário local ``<usuario>@central`` com o perfil definido
  na Central e registra na auditoria;
* perfil limitado (somente leitura) vale no servidor; quem não tem perfil não recebe credencial; operadores não
  têm painel;
* credencial adulterada, vencida, repetida, de outro servidor, ou a de vídeo usada como painel (e vice-versa):
  recusadas;
* bloquear o usuário na Central desativa o acesso local em todos os servidores (comando de revogação).
"""
from __future__ import annotations

import base64
import json
import time
import uuid

from apoio_central import (  # noqa: F401
    _esperar,
    central,
    cweb,
    entrar,
    instalacao,
    postgres,
)
from conftest import ADMIN, login
from fastapi.testclient import TestClient


def _token(url: str) -> str:
    assert "/static/central-entrar.html#" in url
    return url.split("#", 1)[1]


def _mexer(token: str, **mudar) -> str:
    """Troca campos dos dados sem assinar de novo (a assinatura deixa de bater)."""
    p, corpo, sig = token.split(".")
    d = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
    d.update(mudar)
    novo = base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{p}.{novo}.{sig}"


def test_usuario_da_central_abre_o_painel_do_servidor(central, instalacao, cweb, app_client, full_license):
    from app import agente, credencial_central, db, server

    c = central["central"]
    login(app_client, *ADMIN)
    if not agente.status().get("registrado"):
        r = app_client.post("/api/central/registrar", json={"codigo": c.criar_codigo(instalacao, "D7d")["codigo"]})
        assert r.status_code == 200, r.text
    uid = server.identity()["uid"]
    assert _esperar(lambda: agente.status()["conectado"] and credencial_central.chave_central(), 30)
    assert app_client.get("/static/central-entrar.html").status_code == 200

    # sem endereço HTTPS conhecido não há como abrir; com o endereço das estações definido, sim
    c.banco.executar("UPDATE servidores SET endereco_operadores = '' WHERE uid = %s", (uid,))
    eu = cweb.get("/api/eu").json()
    assert eu["perfil_servidores"] == "superadmin"            # administrador inicial: superadministrador
    c.banco.executar("UPDATE servidores SET endereco_operadores = '127.0.0.1:37443' WHERE uid = %s", (uid,))
    r = cweb.post(f"/api/servidores/{uid}/painel")
    assert r.status_code == 200, r.text
    assert r.json()["url"].startswith("https://127.0.0.1:37443/static/central-entrar.html#")
    tok = _token(r.json()["url"])

    # o servidor confere e abre a sessão local
    srv = TestClient(app_client.app)
    r = srv.post("/api/central/entrar", json={"credencial": tok})
    assert r.status_code == 200, r.text
    me = srv.get("/api/me").json()
    assert me["username"] == "admin@central" and me["role"] == "superadmin" and me["superadmin"]
    assert "(Central)" in me["full_name"]
    a = db.one("SELECT details FROM audit WHERE action = 'login_central' ORDER BY id DESC LIMIT 1")
    assert a and "superadmin" in a["details"]
    # uso único
    r = TestClient(app_client.app).post("/api/central/entrar", json={"credencial": tok})
    assert r.status_code == 401 and "já usada" in r.json()["detail"]
    assert db.one("SELECT details FROM audit WHERE action = 'login_central_recusado' ORDER BY id DESC LIMIT 1")
    # o usuário local não entra com senha (só pela Central)
    assert TestClient(app_client.app).post("/api/login", json={"username": "admin@central",
                                                               "password": "qualquer"}).status_code == 401

    # credenciais adulteradas ou fora das regras
    novo = lambda: _token(cweb.post(f"/api/servidores/{uid}/painel").json()["url"])  # noqa: E731
    for ruim in (_mexer(novo(), perfil="superadmin", usr="intruso"), _mexer(novo(), exp=time.time() + 9999)):
        r = TestClient(app_client.app).post("/api/central/entrar", json={"credencial": ruim})
        assert r.status_code == 401 and "assinatura" in r.json()["detail"]
    agora = time.time()
    base = {"v": 1, "tipo": "painel", "srv": uid, "usr": "admin", "perfil": "superadmin", "jti": str(uuid.uuid4())}
    for dados, motivo in (({**base, "iat": agora - 600, "exp": agora - 300}, "vencida"),
                          ({**base, "iat": agora, "exp": agora + 3600}, "prazo"),
                          ({**base, "srv": str(uuid.uuid4()), "iat": agora, "exp": agora + 60}, "outro servidor"),
                          ({**base, "perfil": "perfil:1", "iat": agora, "exp": agora + 60}, "perfil"),
                          ({**base, "usr": "x@y", "iat": agora, "exp": agora + 60}, "usuário"),
                          ({**base, "tipo": "video", "cams": [], "perms": [], "iat": agora, "exp": agora + 60}, "tipo")):
        r = TestClient(app_client.app).post("/api/central/entrar", json={"credencial": c.operadores.assinar(dados)})
        assert r.status_code == 401 and motivo in r.json()["detail"], (motivo, r.text)
    # a credencial de painel não serve como credencial de vídeo
    try:
        credencial_central.ler(novo())
        raise AssertionError("credencial de painel aceita como de vídeo")
    except credencial_central.CredencialInvalida as e:
        assert str(e) == "tipo"

    # usuário de leitura com perfil "somente leitura"; operador não tem painel
    r = cweb.post("/api/usuarios", json={"usuario": "ana.leitura", "nome": "Ana", "senha": "SenhaAna2026x",
                                         "papel": "leitura", "perfil_servidores": "leitura"})
    assert r.status_code == 200, r.text
    ana_id = r.json()["id"]
    r = cweb.post("/api/usuarios", json={"usuario": "op.d7d", "senha": "SenhaOp2026x", "papel": "operador",
                                         "perfil_servidores": "superadmin"})
    assert r.status_code == 200
    lista = {u["usuario"]: u for u in cweb.get("/api/usuarios").json()}
    assert lista["op.d7d"]["perfil_servidores"] == "" and lista["ana.leitura"]["perfil_servidores"] == "leitura"
    assert cweb.post("/api/usuarios", json={"usuario": "x.d7d", "senha": "SenhaX2026xx", "papel": "leitura",
                                            "perfil_servidores": "dono"}).status_code == 400
    with TestClient(cweb.app, base_url="https://testserver") as tana:
        assert entrar(tana, "ana.leitura", "SenhaAna2026x").status_code == 200
        r = tana.post(f"/api/servidores/{uid}/painel")
        assert r.status_code == 200, r.text
        sana = TestClient(app_client.app)
        assert sana.post("/api/central/entrar", json={"credencial": _token(r.json()["url"])}).status_code == 200
        assert sana.get("/api/me").json()["role"] == "leitura"
        assert sana.get("/api/backup/config").status_code == 403          # sem permissão de configuração
        # sem perfil: sem credencial
        assert cweb.put(f"/api/usuarios/{ana_id}", json={"perfil_servidores": ""}).status_code == 200
        # mudar o perfil revoga o acesso local já aberto (comando ao servidor)
        assert _esperar(lambda: sana.get("/api/me").status_code == 401, 30)
        assert entrar(tana, "ana.leitura", "SenhaAna2026x").status_code == 200
        assert tana.post(f"/api/servidores/{uid}/painel").status_code == 403

    # bloquear o administrador na Central (há outro admin) desativa o admin@central no servidor
    r = cweb.post("/api/usuarios", json={"usuario": "admin2.d7d", "senha": "SenhaAdm2026x", "papel": "admin"})
    assert r.status_code == 200
    assert cweb.get("/api/usuarios").json() and \
        {u["usuario"]: u for u in cweb.get("/api/usuarios").json()}["admin2.d7d"]["perfil_servidores"] == "superadmin"
    admin2 = r.json()["id"]
    with TestClient(cweb.app, base_url="https://testserver") as t2:
        assert entrar(t2, "admin2.d7d", "SenhaAdm2026x").status_code == 200
        s2 = TestClient(app_client.app)
        assert s2.post("/api/central/entrar", json={"credencial": _token(t2.post(f"/api/servidores/{uid}/painel")
                                                                            .json()["url"])}).status_code == 200
        assert s2.get("/api/me").json()["username"] == "admin2.d7d@central"
        assert cweb.put(f"/api/usuarios/{admin2}", json={"ativo": False}).status_code == 200
        assert _esperar(lambda: s2.get("/api/me").status_code == 401, 30)
        assert db.one("SELECT active FROM users WHERE username = 'admin2.d7d@central'")["active"] == 0
    # a sessão do primeiro admin continua (só quem foi bloqueado cai)
    assert srv.get("/api/me").status_code == 200
    ops = {r["acao"] for r in c.banco.todos("SELECT acao FROM operacoes")}
    assert "painel do servidor aberto" in ops

    login(app_client, *ADMIN)
    assert app_client.delete("/api/central").status_code == 200
    assert _esperar(lambda: not agente.status()["conectado"], 20)
