"""D5 — License Manager na Central (PostgreSQL de verdade, servidores simulados).

* código da Central e instalação da licença de central (de outra Central, adulterada ou de servidor: recusada);
* **cota excedida**: a soma das cotas nunca passa da licença (câmeras, câmeras com IA, módulos) nem do número de
  servidores; a cota emitida passa na conferência que o servidor faz;
* **transferência**: a origem reduz na hora; o aumento do destino espera a origem confirmar (ou a cota antiga
  vencer), porque um servidor fora do ar pode estar com a cota antiga maior;
* **expansão**: licença nova da mesma Central reemite as cotas; redução que não comporta o atribuído é recusada;
* renovação diária, aviso de prazo e de vencimento; licença adulterada no banco para tudo e vira alerta;
* a distribuição de câmeras (D4) recusa destino com a licença cheia ou bloqueada.
"""
from __future__ import annotations

import datetime as dt
import json
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apoio_central import _csr, _token, central, cweb, instalacao, postgres  # noqa: F401
from apoio_licenca import licenca_central
from app.protocolo import cadeia_licenca as cadeia
from central.distribuicao import Camera, Servidor, motivo_recusa
from central.licencas import ErroLicenca


@pytest.fixture(scope="module")
def forn(central, license_key):
    """A Central confere a licença de central com a mesma chave do fornecedor que os servidores usam."""
    from app import licenca

    c = central["central"]
    c.licencas.arquivo_fornecedor = licenca.PUBLIC_KEY_FILE
    return license_key


@pytest.fixture
def lm(central, forn):
    c = central["central"]
    b = c.banco
    for t in ("cotas", "cotas_emitidas", "licencas_central"):
        b.executar(f"DELETE FROM {t}")
    b.executar("DELETE FROM comandos WHERE tipo LIKE 'licenca.%%'")
    b.executar("UPDATE alertas SET resolvido_em = now() WHERE tipo LIKE 'licenca%%' AND resolvido_em IS NULL")
    return c.licencas


def _chave_central(lm):
    return lm.chave()


def _lic(lm, forn, **kw) -> dict:
    return licenca_central(forn, _chave_central(lm), **kw)


def _srv(c, inst, nome) -> str:
    uid = str(uuid.uuid4())
    _, csr = _csr(uid)
    c.registrar({"token": _token(c.criar_codigo(inst, "teste")["codigo"]), "csr_pem": csr, "servidor_uid": uid,
                 "nome": nome})
    c.banco.executar("UPDATE servidores SET codigo_instalacao = %s WHERE uid = %s",
                     ("VIA-" + uid[:4].upper() + "-0000-0000", uid))
    return uid


def _cmds(c, uid, tipo="licenca.cota"):
    return c.banco.todos("SELECT id, dados FROM comandos WHERE servidor_uid = %s AND tipo = %s "
                         "AND concluido_em IS NULL ORDER BY criado", (uid, tipo))


def _confirmar(c, uid):
    """O servidor aplicou a última cota e respondeu ao comando."""
    cmd = _cmds(c, uid)[-1]
    seq = cmd["dados"]["cota"]["dados"]["seq"]
    c.comando_concluido(uid, str(cmd["id"]), True, "cota aplicada", {"seq": seq, "valida_ate": 0})
    return seq


def _lim(c, uid):
    r = c.banco.um("SELECT limites FROM cotas WHERE servidor_uid = %s", (uid,))
    return r["limites"] if r else None


FACE2 = {"CORE": {}, "LPR": {}, "FACE": {"max_cameras": 2}}


# ====================================================================== código e instalação
def test_codigo_e_instalacao_da_licenca(central, lm, forn):
    cod = lm.codigo()
    assert cod["codigo"].startswith("VIC1-") and cod["id"].startswith("VIC-")
    assert cadeia.id_central(cadeia.ler_codigo(cod["codigo"])) == cod["id"]
    assert lm.codigo() == cod                                   # a chave fica na pasta da Central
    assert lm.arquivo_chave.exists()

    outra = licenca_central(forn, Ed25519PrivateKey.generate())
    with pytest.raises(ErroLicenca, match="outra Central"):
        lm.instalar(json.dumps(outra), "admin")
    adulterada = _lic(lm, forn)
    adulterada["dados"]["max_cameras"] = 500
    with pytest.raises(ErroLicenca, match="assinatura inválida"):
        lm.instalar(json.dumps(adulterada), "admin")
    falsa = licenca_central(Ed25519PrivateKey.generate(), lm.chave())   # outro "fornecedor"
    with pytest.raises(ErroLicenca, match="assinatura inválida"):
        lm.instalar(json.dumps(falsa), "admin")
    with pytest.raises(ErroLicenca, match="não é uma licença de central"):
        lm.instalar(json.dumps({"formato": "vision-ia-licenca/1", "dados": {}, "assinatura": "x"}), "admin")
    with pytest.raises(ErroLicenca, match="ilegível"):
        lm.instalar("isto não é json", "admin")
    assert lm.situacao()["licenca"] is None

    r = lm.instalar(json.dumps(_lic(lm, forn)), "admin")
    assert r["reemitidas"] == 0
    s = lm.situacao()
    assert s["licenca"]["max_cameras"] == 20 and s["totais"]["FACE.max_cameras"] == 4
    assert s["licenca"]["dias_restantes"] > 1000 and not s["erro"]


# ====================================================================== cota excedida
def test_cota_excedida_e_cota_emitida_valida(central, lm, forn, instalacao):
    c = central["central"]
    lm.instalar(json.dumps(_lic(lm, forn, cameras=20, cameras_ia=10, servidores=2)), "admin")
    a, b, x = _srv(c, instalacao, "lic-a"), _srv(c, instalacao, "lic-b"), _srv(c, instalacao, "lic-c")

    with pytest.raises(ErroLicenca, match="Reconhecimento facial: de 1 a 4"):
        lm.definir(a, {"max_cameras": 12, "max_cameras_ia": 6}, "admin")      # FACE limitado: precisa de valor
    with pytest.raises(ErroLicenca, match="Câmeras: de 1 a 20"):
        lm.definir(a, {"max_cameras": 0, "max_cameras_ia": 6, "modulos": FACE2}, "admin")   # 0 seria sem limite
    with pytest.raises(ErroLicenca, match="fora da licença"):
        lm.definir(a, {"max_cameras": 5, "max_cameras_ia": 5, "modulos": {"CORE": {}, "FLOW": {}}}, "admin")
    r = lm.definir(a, {"max_cameras": 12, "max_cameras_ia": 6, "modulos": FACE2}, "admin")
    assert r["seq"] == 1

    # a cota que vai ao servidor passa na mesma conferência que ele faz (cadeia inteira)
    from app import licenca

    pacote = _cmds(c, a)[0]["dados"]
    srv_a = c.banco.um("SELECT codigo_instalacao FROM servidores WHERE uid = %s", (a,))["codigo_instalacao"]
    lic, cota = cadeia.verificar_pacote(pacote, licenca.PUBLIC_KEY_FILE.read_bytes(), a, srv_a)
    assert cota["max_cameras"] == 12 and cota["modulos"]["FACE"]["max_cameras"] == 2
    assert cota["max_usuarios"] == 30 and cota["valida_ate"] - cota["emitida"] == pytest.approx(30 * 86400)

    # soma acima da licença: câmeras, câmeras com IA e câmeras do Vision Face
    with pytest.raises(ErroLicenca, match="Sem saldo de câmeras na licença"):
        lm.definir(b, {"max_cameras": 9, "max_cameras_ia": 4, "modulos": FACE2}, "admin")
    with pytest.raises(ErroLicenca, match="Sem saldo de câmeras com IA"):
        lm.definir(b, {"max_cameras": 8, "max_cameras_ia": 5, "modulos": FACE2}, "admin")
    with pytest.raises(ErroLicenca, match="Sem saldo de câmeras de Reconhecimento facial"):
        lm.definir(b, {"max_cameras": 8, "max_cameras_ia": 4, "modulos": {"CORE": {}, "FACE": {"max_cameras": 3}}},
                   "admin")
    lm.definir(b, {"max_cameras": 8, "max_cameras_ia": 4, "modulos": {"CORE": {}, "LPR": {}}}, "admin")
    # número de servidores da licença
    with pytest.raises(ErroLicenca, match="permite 2 servidor"):
        lm.definir(x, {"max_cameras": 1, "max_cameras_ia": 1, "modulos": {"CORE": {}}}, "admin")
    s = lm.situacao()
    assert s["atribuido"]["max_cameras"] == 20 and s["comprometido"]["max_cameras"] == 20

    # diminuir a própria cota sempre pode; a antiga (maior) continua reservada até o servidor confirmar
    lm.definir(a, {"max_cameras": 10, "max_cameras_ia": 6, "modulos": FACE2}, "admin")
    assert len(_cmds(c, a)) == 1                                  # o pedido anterior foi substituído
    assert lm.situacao()["comprometido"]["max_cameras"] == 20
    with pytest.raises(ErroLicenca, match="ainda não confirmaram"):
        lm.definir(b, {"max_cameras": 10, "max_cameras_ia": 4, "modulos": {"CORE": {}}}, "admin")
    _confirmar(c, a)
    assert lm.situacao()["comprometido"]["max_cameras"] == 18
    lm.definir(b, {"max_cameras": 10, "max_cameras_ia": 4, "modulos": {"CORE": {}}}, "admin")

    # servidor que recusa a cota: erro guardado e alerta
    cmd = _cmds(c, b)[-1]
    c.comando_concluido(b, str(cmd["id"]), False, "Esta cota é de outro servidor", {})
    assert c.banco.um("SELECT erro FROM cotas WHERE servidor_uid = %s", (b,))["erro"].startswith("Esta cota")
    assert c.banco.um("SELECT 1 AS x FROM alertas WHERE servidor_uid = %s AND tipo = 'licenca_cota' AND "
                      "resolvido_em IS NULL", (b,))

    # remover: o servidor volta à licença própria; o saldo dele só libera quando confirmar
    lm.remover(b, "admin")
    rem = _cmds(c, b, "licenca.remover")
    assert len(rem) == 1 and not _cmds(c, b)
    assert lm.situacao()["comprometido"]["max_cameras"] == 20
    c.comando_concluido(b, str(rem[0]["id"]), True, "cota removida", {"removida": True})
    assert lm.situacao()["comprometido"]["max_cameras"] == 10
    lm.definir(x, {"max_cameras": 10, "max_cameras_ia": 4, "modulos": {"CORE": {}}}, "admin")

    # servidor revogado: a cota deixa de ser atribuída, mas a última emitida segura o saldo até vencer
    c.revogar(x, "admin")
    assert _lim(c, x) is None
    assert lm.situacao()["comprometido"]["max_cameras"] == 20
    assert any(s["uid"] == x and s["removido"] for s in lm.situacao()["servidores"])


# ====================================================================== transferência
def test_transferencia_entre_servidores(central, lm, forn, instalacao):
    c = central["central"]
    lm.instalar(json.dumps(_lic(lm, forn, cameras=20, cameras_ia=10)), "admin")
    a, b = _srv(c, instalacao, "tr-a"), _srv(c, instalacao, "tr-b")
    lm.definir(a, {"max_cameras": 14, "max_cameras_ia": 6, "modulos": {"CORE": {}, "FACE": {"max_cameras": 3}}},
               "admin")
    lm.definir(b, {"max_cameras": 6, "max_cameras_ia": 4, "modulos": {"CORE": {}, "FACE": {"max_cameras": 1}}},
               "admin")
    _confirmar(c, a)
    _confirmar(c, b)

    with pytest.raises(ErroLicenca, match="ficaria sem"):
        lm.transferir(a, b, "max_cameras", 14, "admin")
    with pytest.raises(ErroLicenca, match="mesmo servidor"):
        lm.transferir(a, a, "max_cameras", 1, "admin")
    with pytest.raises(ErroLicenca, match="não limita"):
        lm.transferir(a, b, "LPR.max_cameras", 1, "admin")

    # A origem reduz na hora; o destino espera a origem confirmar (ela pode estar com a cota de 14)
    r = lm.transferir(a, b, "max_cameras", 4, "admin")
    assert r["estado"] == "aguardando"
    assert _lim(c, a)["max_cameras"] == 10 and _lim(c, b)["max_cameras"] == 6
    assert _cmds(c, a)[-1]["dados"]["cota"]["dados"]["max_cameras"] == 10
    assert not _cmds(c, b)                                        # nada novo para o destino ainda
    # enquanto isso ninguém usa o saldo "liberado"
    with pytest.raises(ErroLicenca, match="Sem saldo"):
        lm.definir(b, {"max_cameras": 7, "max_cameras_ia": 4, "modulos": {"CORE": {}, "FACE": {"max_cameras": 1}}},
                   "admin")

    # a origem confirma pelo inventário (a resposta do comando se perdeu): o aumento sai sozinho
    seq_a = _cmds(c, a)[-1]["dados"]["cota"]["dados"]["seq"]
    c.inventario(a, {"cameras": [], "extra": {"licenca": {"origem": "central", "central": lm.codigo()["id"],
                                                          "cota_seq": seq_a}}})
    assert _lim(c, b)["max_cameras"] == 10
    assert _cmds(c, b)[-1]["dados"]["cota"]["dados"]["max_cameras"] == 10
    assert c.banco.um("SELECT pendente FROM cotas WHERE servidor_uid = %s", (b,))["pendente"] == {}

    # módulo: tudo do Vision Face de A vai para B (o módulo sai da cota de A)
    _confirmar(c, b)
    r = lm.transferir(a, b, "FACE.max_cameras", 3, "admin")
    assert "FACE" not in _lim(c, a)["modulos"]
    assert r["estado"] == "aguardando"
    # origem fora do ar que nunca confirma: o aumento vale quando a cota antiga dela vence
    c.banco.executar("UPDATE cotas_emitidas SET valida_ate = now() - interval '1 minute' WHERE servidor_uid = %s "
                     "AND seq < (SELECT seq FROM cotas WHERE servidor_uid = %s)", (a, a))
    assert lm.processar_pendentes() == 1
    assert _lim(c, b)["modulos"]["FACE"]["max_cameras"] == 4
    ops = [o["acao"] for o in c.banco.todos("SELECT acao FROM operacoes WHERE acao LIKE 'cota transferida%%'")]
    assert "cota transferida (aguardando a origem)" in ops and "cota transferida" in ops


# ====================================================================== expansão
def test_expansao_reducao_e_renovacao(central, lm, forn, instalacao):
    c = central["central"]
    lm.instalar(json.dumps(_lic(lm, forn, cameras=20)), "admin")
    a, b = _srv(c, instalacao, "ex-a"), _srv(c, instalacao, "ex-b")
    lm.definir(a, {"max_cameras": 12, "max_cameras_ia": 6, "modulos": FACE2}, "admin")
    lm.definir(b, {"max_cameras": 8, "max_cameras_ia": 4, "modulos": FACE2}, "admin")

    # redução que não comporta o que está atribuído: recusada (nada muda)
    with pytest.raises(ErroLicenca, match="somam 20 câmeras"):
        lm.instalar(json.dumps(_lic(lm, forn, cameras=15)), "admin")
    with pytest.raises(ErroLicenca, match="não cabe na licença nova"):
        lm.instalar(json.dumps(_lic(lm, forn, cameras=40, modulos={"CORE": {"vencimento": "2099-12-31"}})), "admin")
    # expansão: licença nova da mesma Central; as cotas são reemitidas com a licença nova
    nova = _lic(lm, forn, cameras=40, cameras_ia=20, venc="2030-06-30",
                modulos={"CORE": {"vencimento": "2030-06-30"}, "LPR": {"vencimento": "2030-06-30"},
                         "FACE": {"vencimento": "2030-06-30", "max_cameras": 8}})
    r = lm.instalar(json.dumps(nova), "admin")
    assert r["reemitidas"] == 2
    for uid in (a, b):
        cota = _cmds(c, uid)[-1]["dados"]["cota"]["dados"]
        assert cota["licenca"] == nova["dados"]["id"] and cota["seq"] == 2 and cota["vencimento"] == "2030-06-30"
    lm.definir(a, {"max_cameras": 30, "max_cameras_ia": 6, "modulos": FACE2}, "admin")   # agora cabe
    assert lm.instalar(json.dumps(nova), "admin")["repetida"]
    acoes = {o["acao"] for o in c.banco.todos("SELECT acao FROM operacoes WHERE acao LIKE 'licença de central%%'")}
    assert {"licença de central instalada", "licença de central trocada"} <= acoes

    # renovação diária: cota emitida há mais de 20 h é reemitida (só a mais nova fica na fila)
    seq_b = c.banco.um("SELECT seq FROM cotas WHERE servidor_uid = %s", (b,))["seq"]
    c.banco.executar("UPDATE cotas SET emitida = now() - interval '25 hours' WHERE servidor_uid = %s", (b,))
    assert lm.vigiar()["renovadas"] == 1
    assert c.banco.um("SELECT seq FROM cotas WHERE servidor_uid = %s", (b,))["seq"] == seq_b + 1
    assert len(_cmds(c, b)) == 1
    assert lm.vigiar()["renovadas"] == 0

    # aviso: servidor sem renovar a cota (prazo perto do fim) e licença perto do vencimento
    seq = _confirmar(c, b)
    c.banco.executar("UPDATE cotas_emitidas SET valida_ate = now() + interval '5 hours' WHERE servidor_uid = %s "
                     "AND seq = %s", (b, seq))
    lm._avisos(forcar=True)
    al = c.banco.um("SELECT mensagem FROM alertas WHERE servidor_uid = %s AND tipo = 'licenca_prazo' AND "
                    "resolvido_em IS NULL", (b,))
    assert al and "Reconecte" in al["mensagem"]
    _confirmar(c, a)
    venc = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    lm.instalar(json.dumps(_lic(lm, forn, cameras=40, venc=venc, modulos={
        "CORE": {"vencimento": venc}, "LPR": {"vencimento": venc}, "FACE": {"vencimento": venc, "max_cameras": 8}})),
        "admin")
    al = c.banco.um("SELECT mensagem, nivel FROM alertas WHERE servidor_uid IS NULL AND tipo = 'licenca_vencimento' "
                    "AND resolvido_em IS NULL")
    assert al and "vence em 10 dia(s)" in al["mensagem"] and al["nivel"] == "media"


# ====================================================================== adulteração no banco
def test_licenca_adulterada_no_banco(central, lm, forn, instalacao):
    c = central["central"]
    lm.instalar(json.dumps(_lic(lm, forn, cameras=20)), "admin")
    a = _srv(c, instalacao, "adult-a")
    c.banco.executar("UPDATE licencas_central SET doc = jsonb_set(doc, '{dados,max_cameras}', '999') WHERE ativa")
    s = lm.situacao()
    assert "assinatura inválida" in s["erro"] and s["licenca"] is None
    with pytest.raises(ErroLicenca, match="assinatura inválida"):
        lm.definir(a, {"max_cameras": 100, "max_cameras_ia": 1, "modulos": FACE2}, "admin")
    lm.vigiar()
    assert c.banco.um("SELECT 1 AS x FROM alertas WHERE servidor_uid IS NULL AND tipo = 'licenca_central' AND "
                      "resolvido_em IS NULL")
    assert not _cmds(c, a)


# ====================================================================== API e permissões
def test_api_licenciamento(central, lm, forn, instalacao, cweb):
    c = central["central"]
    a, b = _srv(c, instalacao, "api-a"), _srv(c, instalacao, "api-b")
    r = cweb.get("/api/licenca")
    assert r.status_code == 200 and r.json()["codigo"].startswith("VIC1-") and r.json()["licenca"] is None
    assert cweb.put(f"/api/licenca/cotas/{a}", json={"max_cameras": 5}).status_code == 409   # sem licença
    r = cweb.post("/api/licenca", json={"texto": json.dumps(_lic(lm, forn, cameras=20))})
    assert r.status_code == 200, r.text
    r = cweb.put(f"/api/licenca/cotas/{a}", json={"max_cameras": 15, "max_cameras_ia": 5, "modulos": FACE2})
    assert r.status_code == 200 and r.json()["seq"] == 1
    r = cweb.put(f"/api/licenca/cotas/{b}", json={"max_cameras": 6, "max_cameras_ia": 5, "modulos": FACE2})
    assert r.status_code == 409 and "Sem saldo" in r.json()["detail"]
    assert cweb.put(f"/api/licenca/cotas/{b}", json={"max_cameras": 5, "max_cameras_ia": 5,
                                                     "modulos": FACE2}).status_code == 200
    _confirmar(c, a)
    _confirmar(c, b)
    r = cweb.post("/api/licenca/transferir", json={"origem": a, "destino": b, "limite": "max_cameras",
                                                   "quantidade": 3})
    assert r.status_code == 200 and r.json()["estado"] == "aguardando"
    assert cweb.post(f"/api/licenca/cotas/{a}/reenviar").json()["seq"] == 3
    sit = cweb.get("/api/licenca").json()
    linha = next(s for s in sit["servidores"] if s["uid"] == b)
    assert linha["pendente"]["n"] == 3 and sit["rotulos"]["FACE.max_cameras"] == "câmeras de Reconhecimento facial"
    assert cweb.delete(f"/api/licenca/cotas/{b}").status_code == 200
    assert cweb.delete(f"/api/licenca/cotas/{b}").status_code == 404
    # usuário só de leitura da Central só consulta
    c.banco.executar("DELETE FROM usuarios WHERE usuario = 'oper-lic'")
    r = cweb.post("/api/usuarios", json={"usuario": "oper-lic", "nome": "Operador", "senha": "SenhaOper2026!",
                                         "papel": "leitura"})
    assert r.status_code == 200, r.text
    from fastapi.testclient import TestClient

    with TestClient(central["web"].criar_app(c), base_url="https://testserver") as op:
        assert op.post("/api/login", json={"usuario": "oper-lic", "senha": "SenhaOper2026!"}).status_code == 200
        assert op.get("/api/licenca").status_code == 200
        assert op.put(f"/api/licenca/cotas/{a}", json={"max_cameras": 1}).status_code == 403
        assert op.post("/api/licenca", json={"texto": "{}"}).status_code == 403


# ====================================================================== D4: licença do destino
def test_distribuicao_respeita_a_licenca_do_destino():
    cam = Camera("k")
    cheio = Servidor("a", "A", max_cameras=10, cameras=3, licenca_cameras=4, ocupadas_licenca=4, licenca_status="ativa")
    assert "licença do servidor cheia (4 de 4" in motivo_recusa(cheio, cam, 0.2)
    sem_central = Servidor("b", "B", max_cameras=10, licenca_status="cota_vencida")
    assert "sem renovação da Central" in motivo_recusa(sem_central, cam, 0.2)
    assert motivo_recusa(Servidor("c", "C", max_cameras=10, licenca_cameras=5, ocupadas_licenca=4,
                                  licenca_status="carencia"), cam, 0.2) is None
    assert motivo_recusa(Servidor("d", "D", max_cameras=10), cam, 0.2) is None   # sem informação: não bloqueia


# ====================================================================== script do fornecedor
def test_script_do_fornecedor_emite_licenca_de_central(central, lm, forn, tmp_path, monkeypatch, capsys):
    """scripts/licencas.py emitir-central: o arquivo que sai é instalado pela Central (mesmo formato do Gerador)."""
    import importlib.util

    from cryptography.hazmat.primitives import serialization

    pasta = tmp_path / "fornecedor"
    pasta.mkdir()
    (pasta / "chave_privada.pem").write_bytes(forn.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (pasta / "chave_publica.pem").write_bytes(forn.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    spec = importlib.util.spec_from_file_location("licencas_forn", "scripts/licencas.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    cod = lm.codigo()["codigo"]
    saida = tmp_path / "central.vlic"
    monkeypatch.setattr("sys.argv", ["x", "emitir-central", "--pasta", str(pasta), "--central", cod, "--cliente",
                                     "Shopping Ação", "--plano", "seguranca", "--cameras", "48", "--servidores", "4",
                                     "--tolerancia", "20", "--face-cameras", "4", "--vencimento", "2030-12-31",
                                     "--saida", str(saida)])
    script.main()
    assert "Licença de central LCC-" in capsys.readouterr().out
    r = lm.instalar(saida.read_text(encoding="utf-8"), "admin")
    s = lm.situacao()["licenca"]
    assert s["id"] == r["id"] and s["max_servidores"] == 4 and s["tolerancia_dias"] == 20
    assert set(s["modulos"]) == {"CORE", "FACE", "LPR"} and s["modulos"]["FACE"]["max_cameras"] == 4
    reg = json.loads((pasta / "registro.json").read_text(encoding="utf-8"))
    assert lm.codigo()["id"] in reg["centrais"]
    # código errado (truncado) é recusado antes de assinar
    monkeypatch.setattr("sys.argv", ["x", "emitir-central", "--pasta", str(pasta), "--central", cod[:-1], "--cliente",
                                     "X", "--plano", "core", "--cameras", "4", "--vencimento", "2030-12-31"])
    with pytest.raises(SystemExit, match="Código da Central inválido"):
        script.main()
