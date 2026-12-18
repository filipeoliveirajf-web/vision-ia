"""D7 — atualização dos servidores em lotes pela Central, com verificação de saúde e reversão.

* a Central só aceita pacote assinado pelo fornecedor e íntegro;
* ponta a ponta com o servidor de verdade: baixa o pacote da Central por HTTPS, aplica (com backup), "reinicia",
  volta com a versão nova, é verificado e a implantação termina; numa segunda versão a verificação acusa problema
  e o servidor é revertido;
* lotes: piloto primeiro, próximo lote só com o anterior inteiro bem; falha interrompe e reverte o lote (inclusive
  quem termina depois), servidor que não volta no prazo, servidor que volta sozinho para a versão anterior,
  cancelamento e uma implantação por vez.
"""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from apoio_central import (  # noqa: F401
    _esperar,
    central,
    cweb,
    entrar,
    instalacao,
    postgres,
)
from conftest import ADMIN, login
from test_manutencao import make_pkg


@pytest.fixture
def atu(central, license_key):
    from app import licenca

    c = central["central"]
    c.licencas.arquivo_fornecedor = licenca.PUBLIC_KEY_FILE
    b = c.banco
    b.executar("DELETE FROM implantacoes")
    b.executar("DELETE FROM pacotes")
    b.executar("DELETE FROM comandos WHERE tipo LIKE 'atualizacao.%%'")
    return c.atualizacoes


@pytest.fixture
def inst(tmp_path, monkeypatch):
    """Instalação falsa do servidor numa pasta temporária (os arquivos do programa de verdade não são tocados)."""
    from app import atualizacao, atualizacao_central

    root = tmp_path / "instalacao"
    (root / "app").mkdir(parents=True)
    (root / "app" / "x.py").write_text("versao = 'antiga'\n")
    monkeypatch.setattr(atualizacao, "ROOT", root)
    monkeypatch.setattr(atualizacao, "UPD_DIR", tmp_path / "atualizacoes")
    reinicios = []
    monkeypatch.setattr(atualizacao_central, "_reiniciar", lambda: reinicios.append(1))
    return root, reinicios


def _linha(c, iid, uid):
    return c.banco.um("SELECT * FROM implantacao_servidores WHERE implantacao_id = %s AND servidor_uid = %s", (iid, uid))


def _impl(c, iid):
    return c.banco.um("SELECT * FROM implantacoes WHERE id = %s", (iid,))


def test_central_so_aceita_pacote_do_fornecedor(atu, cweb, license_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    ok = make_pkg(license_key, {"app/x.py": b"novo\n"}, versao="99.0.0")
    r = cweb.post("/api/atualizacoes/pacotes", content=ok, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    assert r.json()["versao"] == "99.0.0" and r.json()["arquivos"] == 1 and len(r.json()["id"]) == 16
    outro = make_pkg(Ed25519PrivateKey.generate(), {"app/x.py": b"novo\n"})
    r = cweb.post("/api/atualizacoes/pacotes", content=outro)
    assert r.status_code == 400 and "Assinatura inválida" in r.json()["detail"]
    adulterado = make_pkg(license_key, {"app/x.py": b"novo\n"}, tamper=lambda m: {**m, "versao": "99.9.9"})
    assert cweb.post("/api/atualizacoes/pacotes", content=adulterado).status_code == 400
    assert cweb.post("/api/atualizacoes/pacotes", content=b"nao e zip").status_code == 400
    assert cweb.post("/api/atualizacoes/pacotes", content=b"").status_code == 400
    s = cweb.get("/api/atualizacoes").json()
    assert [p["versao"] for p in s["pacotes"]] == ["99.0.0"] and "token" not in s["pacotes"][0]
    assert not list(atu.pasta.glob(".recebendo-*"))
    # download só com o token do pacote
    pid = s["pacotes"][0]["id"]
    assert cweb.get(f"/api/agente/pacotes/{pid}").status_code == 403
    tok = atu.pacote(pid)["token"]
    assert cweb.get(f"/api/agente/pacotes/{pid}", headers={"X-Pacote-Token": tok}).content == ok


def test_servidor_atualiza_pela_central_e_reverte_quando_a_verificacao_falha(central, instalacao, atu, inst, cweb,
                                                                            app_client, license_key, full_license,
                                                                            monkeypatch):
    from app import agente, atualizacao, config, server, servicos

    root, reinicios = inst
    monkeypatch.setattr(atualizacao, "CONFIRM_AFTER", 0.01)
    c = central["central"]
    login(app_client, *ADMIN)
    if not agente.status().get("registrado"):
        r = app_client.post("/api/central/registrar", json={"codigo": c.criar_codigo(instalacao, "D7c")["codigo"]})
        assert r.status_code == 200, r.text
    uid = server.identity()["uid"]
    assert _esperar(lambda: agente.status()["conectado"], 30)
    antiga = config.VERSION

    def reiniciar_com(versao):
        """Simula o reinício do servidor: a versão muda e o canal com a Central é refeito."""
        monkeypatch.setattr(config, "VERSION", versao)
        atualizacao.worker_started()                                        # subiu: confirma logo (prazo zerado)
        central["grpc"].stop(0)
        assert _esperar(lambda: not agente.status()["conectado"], 20)
        central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)
        assert _esperar(lambda: agente.status()["conectado"], 90)
        assert _esperar(lambda: c.banco.um("SELECT versao FROM servidores WHERE uid = %s", (uid,))["versao"] == versao, 20)

    # 1) versão nova boa
    pkg = make_pkg(license_key, {"app/x.py": b"versao = 'nova'\n"}, versao="99.0.0", minima="1.0.0")
    pid = cweb.post("/api/atualizacoes/pacotes", content=pkg).json()["id"]
    r = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [uid], "por_lote": 1,
                                                          "prazo_min": 10})
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    assert r.json()["servidores"] == 1 and r.json()["lotes"] == 1
    # baixou da Central por HTTPS, conferiu, fez backup, aplicou e pediu reinício
    assert _esperar(lambda: _linha(c, iid, uid)["estado"] == "reiniciando", 60), _linha(c, iid, uid)
    assert (root / "app" / "x.py").read_text() == "versao = 'nova'\n" and reinicios == [1]
    st = atualizacao.state()
    assert st["status"] == "aplicada" and st["para"] == "99.0.0" and st["por"] == "Central de Infraestrutura"
    assert st["backup"]                                                     # backup antes de trocar os arquivos
    c.atualizacoes.vigiar()
    assert _linha(c, iid, uid)["estado"] == "reiniciando"                   # ainda não voltou
    reiniciar_com("99.0.0")
    c.atualizacoes.vigiar()                                                 # voltou com a versão nova: verifica
    assert _esperar(lambda: _linha(c, iid, uid)["estado"] == "ok", 30), _linha(c, iid, uid)
    assert _impl(c, iid)["estado"] == "concluida"

    # 2) versão seguinte com problema na verificação: reverte
    pkg = make_pkg(license_key, {"app/x.py": b"versao = 'com problema'\n"}, versao="99.1.0", minima="1.0.0")
    pid = cweb.post("/api/atualizacoes/pacotes", content=pkg).json()["id"]
    iid = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [uid]}).json()["id"]
    assert _esperar(lambda: _linha(c, iid, uid)["estado"] == "reiniciando", 60), _linha(c, iid, uid)
    assert (root / "app" / "x.py").read_text() == "versao = 'com problema'\n"
    critico = [{"name": "gravacao", "label": "Gravação", "critical": True, "state": "falhou"}]
    monkeypatch.setattr(servicos, "status", lambda: critico)
    reiniciar_com("99.1.0")
    c.atualizacoes.vigiar()
    assert _esperar(lambda: _linha(c, iid, uid)["estado"] == "revertido", 30), _linha(c, iid, uid)
    assert (root / "app" / "x.py").read_text() == "versao = 'nova'\n"     # arquivos de antes voltaram
    assert atualizacao.state()["status"] == "revertida" and len(reinicios) == 3
    imp = _impl(c, iid)
    assert imp["estado"] == "interrompida" and "Gravação" in imp["motivo"]
    s = cweb.get("/api/atualizacoes").json()
    assert s["implantacoes"][0]["servidores"][0]["estado"] == "revertido"
    acoes = {r["acao"] for r in c.banco.todos("SELECT acao FROM operacoes")}
    assert {"pacote de atualização recebido", "atualização em lote iniciada", "atualização concluída",
            "atualização interrompida"} <= acoes

    monkeypatch.setattr(config, "VERSION", antiga)
    login(app_client, *ADMIN)
    assert app_client.delete("/api/central").status_code == 200
    assert _esperar(lambda: not agente.status()["conectado"], 20)


# ---------------------------------------------------------------- lotes (servidores simulados no banco)
def _srv(c, inst, nome, versao="1.9.0") -> str:
    u = str(uuid.uuid4())
    c.banco.executar("INSERT INTO servidores (uid, instalacao_uid, nome, versao, cert_serial, conectado, "
                     "conectado_desde) VALUES (%s,%s,%s,%s,%s,TRUE,now() - interval '1 day')",
                     (u, inst, nome, versao, u[:12]))
    return u


def _responder(c, iid, uid, ok=True, detalhe="", **res):
    r = _linha(c, iid, uid)
    c.comando_concluido(uid, str(r["cmd"]), ok, detalhe or ("ok" if ok else "falhou"), res)


def _voltou(c, uid, versao):
    c.banco.executar("UPDATE servidores SET versao = %s, conectado = TRUE, conectado_desde = now() + interval '1 second' "
                     "WHERE uid = %s", (versao, uid))


def _tipo(c, iid, uid):
    return c.banco.um("SELECT tipo FROM comandos WHERE id = %s", (_linha(c, iid, uid)["cmd"],))["tipo"]


def test_lotes_piloto_falha_interrompe_e_reverte_o_lote(central, atu, cweb, license_key):
    c = central["central"]
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Lotes D7') RETURNING uid")["uid"])
    a, b, d, velho, novo = (_srv(c, inst, "A-piloto"), _srv(c, inst, "B"), _srv(c, inst, "C"),
                            _srv(c, inst, "D-antigo", "1.0.0"), _srv(c, inst, "E-novo", "2.0.0"))
    pkg = make_pkg(license_key, {"app/x.py": b"2\n"}, versao="2.0.0", minima="1.5.0")
    pid = cweb.post("/api/atualizacoes/pacotes", content=pkg).json()["id"]
    r = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [a, b, d, velho, novo],
                                                          "por_lote": 2, "piloto": True, "prazo_min": 10})
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    assert r.json()["servidores"] == 3 and r.json()["lotes"] == 2
    assert {f["nome"] for f in r.json()["fora"]} == {"D-antigo", "E-novo"}
    # uma implantação por vez
    assert cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid}).status_code == 409

    # piloto primeiro; os outros esperam
    assert [_linha(c, iid, x)["estado"] for x in (a, b, d)] == ["instalando", "aguardando", "aguardando"]
    cmd = c.banco.um("SELECT dados FROM comandos WHERE id = %s", (_linha(c, iid, a)["cmd"],))["dados"]
    assert cmd["caminho"] == f"/api/agente/pacotes/{pid}" and cmd["versao"] == "2.0.0" and cmd["token"]
    _responder(c, iid, a, de="1.9.0", para="2.0.0")
    assert _linha(c, iid, a)["estado"] == "reiniciando"
    c.atualizacoes.vigiar()
    assert _linha(c, iid, a)["estado"] == "reiniciando"            # ainda não voltou
    _voltou(c, a, "2.0.0")
    c.atualizacoes.vigiar()
    assert _linha(c, iid, a)["estado"] == "verificando" and _tipo(c, iid, a) == "atualizacao.verificar"
    _responder(c, iid, a, versao="2.0.0")
    # piloto bem: o lote 2 começa
    assert _impl(c, iid)["lote_atual"] == 2
    assert [_linha(c, iid, x)["estado"] for x in (a, b, d)] == ["ok", "instalando", "instalando"]

    # B atualiza mas a verificação falha: B é revertido, a implantação para e o piloto também volta
    _responder(c, iid, b)
    _voltou(c, b, "2.0.0")
    c.atualizacoes.vigiar()
    _responder(c, iid, b, ok=False, detalhe="versão nova com problema: Gravação")
    assert _linha(c, iid, b)["estado"] == "revertendo" and _tipo(c, iid, b) == "atualizacao.reverter"
    imp = _impl(c, iid)
    assert imp["estado"] == "interrompida" and "B" in imp["motivo"] and "Gravação" in imp["motivo"]
    assert _linha(c, iid, a)["estado"] == "revertendo"
    _responder(c, iid, b, de="2.0.0", para="1.9.0")
    _responder(c, iid, a)
    assert _linha(c, iid, a)["estado"] == _linha(c, iid, b)["estado"] == "revertido"
    # C, que estava no meio, termina bem e também é revertido (lote inteiro volta)
    _responder(c, iid, d)
    _voltou(c, d, "2.0.0")
    c.atualizacoes.vigiar()
    _responder(c, iid, d, versao="2.0.0")
    assert _linha(c, iid, d)["estado"] == "revertendo"
    s = cweb.get("/api/atualizacoes").json()
    assert s["implantacoes"][0]["estado"] == "interrompida" and s["implantacoes"][0]["lotes"] == 2


def test_prazo_versao_anterior_cancelamento(central, atu, cweb, license_key):
    c = central["central"]
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Prazos D7') RETURNING uid")["uid"])
    pkg = make_pkg(license_key, {"app/x.py": b"3\n"}, versao="3.0.0", minima="1.0.0")
    pid = cweb.post("/api/atualizacoes/pacotes", content=pkg).json()["id"]

    # servidor que não volta no prazo depois de aplicar: falha e recebe a reversão (chega quando voltar)
    x = _srv(c, inst, "Sem volta")
    iid = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [x], "prazo_min": 5}).json()["id"]
    _responder(c, iid, x)
    c.atualizacoes.vigiar(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=6))
    assert _linha(c, iid, x)["estado"] == "revertendo" and "não voltou em 5 min" in _impl(c, iid)["motivo"]

    # servidor fora do ar que não responde ao instalar: falha sem reverter e o comando é cancelado
    y = _srv(c, inst, "Fora do ar")
    iid = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [y], "prazo_min": 5}).json()["id"]
    cmd = _linha(c, iid, y)["cmd"]
    c.atualizacoes.vigiar(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=6))
    assert _linha(c, iid, y)["estado"] == "falhou" and _impl(c, iid)["estado"] == "interrompida"
    assert c.banco.um("SELECT concluido_em FROM comandos WHERE id = %s", (cmd,))["concluido_em"] is not None

    # a versão nova não subiu e o supervisor do servidor já voltou a anterior
    z = _srv(c, inst, "Supervisor")
    iid = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [z]}).json()["id"]
    _responder(c, iid, z)
    _voltou(c, z, "1.9.0")
    c.atualizacoes.vigiar()
    assert _linha(c, iid, z)["estado"] == "revertido" and "voltou sozinho" in _linha(c, iid, z)["detalhe"]
    assert _impl(c, iid)["estado"] == "interrompida"

    # cancelar: quem não começou não começa mais
    w1, w2 = _srv(c, inst, "W1"), _srv(c, inst, "W2")
    iid = cweb.post("/api/atualizacoes/implantacoes", json={"pacote": pid, "servidores": [w1, w2],
                                                            "piloto": True}).json()["id"]
    assert cweb.post(f"/api/atualizacoes/implantacoes/{iid}/cancelar").status_code == 200
    assert _impl(c, iid)["estado"] == "cancelada" and _linha(c, iid, w2)["estado"] == "nao_iniciado"
    assert cweb.post(f"/api/atualizacoes/implantacoes/{iid}/cancelar").status_code == 409
    # W1 termina bem depois do cancelamento: fica atualizado (cancelar não reverte)
    _responder(c, iid, w1)
    _voltou(c, w1, "3.0.0")
    c.atualizacoes.vigiar()
    _responder(c, iid, w1, versao="3.0.0")
    assert _linha(c, iid, w1)["estado"] == "ok"
    # reverter a implantação: quem atualizou volta
    r = cweb.post(f"/api/atualizacoes/implantacoes/{iid}/reverter")
    assert r.status_code == 200 and r.json()["servidores"] == 1 and _linha(c, iid, w1)["estado"] == "revertendo"
    # pacote em uso não é apagado enquanto há implantação em andamento; depois some da lista
    assert cweb.delete(f"/api/atualizacoes/pacotes/{pid}").status_code == 200
    assert not atu.arquivo(pid).exists()
    # validações
    assert cweb.post("/api/atualizacoes/implantacoes", json={"pacote": "0" * 16}).status_code == 404
    assert cweb.post(f"/api/atualizacoes/implantacoes/{iid}/explodir").status_code == 404
