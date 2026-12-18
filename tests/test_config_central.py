"""D7 — configurações dos servidores definidas na Central.

* o servidor aplica só as chaves enviadas (backup sem mexer na pasta de destino, exigir HTTPS, capturas por
  minuto), repetir a mesma configuração não faz nada e o que não conhece é recusado sem mudar nada;
* **servidor fora do ar recebe depois**: a configuração salva na Central com o servidor desconectado fica
  pendente e chega quando ele volta;
* ajuste por instalação substitui o padrão; recusa do servidor não é reenviada sozinha, só pelo "Reenviar".
"""
from __future__ import annotations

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


@pytest.fixture
def restaura_local():
    """Devolve as configurações locais do servidor da sessão como estavam."""
    from app import desempenho, manutencao, tls

    backup = manutencao._get(manutencao.BACKUP_KEY, None)
    estado = manutencao._get("central:config", None)
    https = tls.required()
    capt = desempenho.get()["capture_per_min"]
    yield
    for k, v in ((manutencao.BACKUP_KEY, backup), ("central:config", estado)):
        if v is None:
            from app import db

            db.execute("DELETE FROM settings WHERE key = ?", (k,))
        else:
            manutencao._set(k, v)
    tls.set_required(https)
    desempenho.update(capture_per_min=capt)


def test_servidor_aplica_so_o_que_a_central_manda(app_client, restaura_local, tmp_path):
    from app import config_central, db, desempenho, manutencao, tls

    destino = tmp_path / "backups-locais"
    manutencao._set(manutencao.BACKUP_KEY, {"ativo": False, "hora": "01:00", "manter": 5, "destino": str(destino),
                                            "senha_cifrada": ""})
    tls.set_required(False)
    desempenho.update(capture_per_min=6)
    ok, det, res = config_central.aplicar({"hash": "h1", "chaves": {
        "backup": {"ativo": True, "hora": "02:15", "manter": 30, "senha": "SenhaDaCentral2026"},
        "capturas_por_min": 12}})
    assert ok, det
    assert res == {"hash": "h1", "chaves": ["backup", "capturas_por_min"]}
    cfg = manutencao.backup_settings()
    assert (cfg["ativo"], cfg["hora"], cfg["manter"], cfg["destino"]) == (True, "02:15", 30, str(destino))
    assert manutencao.backup_passphrase() == "SenhaDaCentral2026"
    assert desempenho.get()["capture_per_min"] == 12
    assert db.one("SELECT value FROM settings WHERE key = ?", (tls.REQUIRE_KEY,))["value"] == "0"   # não foi enviado
    assert config_central.gerenciadas() == ["backup", "capturas_por_min"]
    # auditado sem a senha
    a = db.one("SELECT details FROM audit WHERE action = 'configuracao_central' ORDER BY id DESC LIMIT 1")
    assert a and "SenhaDaCentral2026" not in a["details"] and '"senha": true' in a["details"]
    # a mesma configuração de novo: nada muda
    manutencao._set(manutencao.BACKUP_KEY, {**manutencao.backup_settings(), "hora": "05:00"})
    ok, det, res = config_central.aplicar({"hash": "h1", "chaves": {"backup": {"ativo": True, "hora": "02:15",
                                                                               "manter": 30}}})
    assert ok and res["repetida"] and manutencao.backup_settings()["hora"] == "05:00"
    # sem senha na configuração: a senha local continua
    ok, _, _ = config_central.aplicar({"hash": "h2", "chaves": {"backup": {"ativo": True, "hora": "03:00",
                                                                           "manter": 7, "senha": None},
                                                                "exigir_https": True}})
    assert ok and manutencao.backup_passphrase() == "SenhaDaCentral2026"
    assert db.one("SELECT value FROM settings WHERE key = ?", (tls.REQUIRE_KEY,))["value"] == "1"
    # o que esta versão não conhece ou valor inválido: recusa sem mudar nada
    for ruim in ({"tema": "escuro"}, {"capturas_por_min": 1000}, {"backup": {"ativo": True, "hora": "25:00", "manter": 3}},
                 {"exigir_https": "sim"}, {"backup": {"ativo": True, "hora": "03:00", "manter": 3, "senha": "curta"}}):
        ok, det, res = config_central.aplicar({"hash": "ruim", "chaves": ruim})
        assert not ok and det and res["hash"] == "ruim"
    assert config_central.estado()["hash"] == "h2" and manutencao.backup_settings()["hora"] == "03:00"
    assert not config_central.aplicar({"chaves": {}})[0]   # sem resumo


def test_configuracao_chega_ao_servidor_que_estava_fora_do_ar(central, instalacao, app_client, cweb, restaura_local,
                                                               full_license):
    from app import agente, desempenho, manutencao, server

    c = central["central"]
    login(app_client, *ADMIN)
    if not agente.status().get("registrado"):
        cod = c.criar_codigo(instalacao, "teste D7")["codigo"]
        r = app_client.post("/api/central/registrar", json={"codigo": cod})
        assert r.status_code == 200, r.text
    uid = server.identity()["uid"]
    assert _esperar(lambda: agente.status()["conectado"], 30)
    desempenho.update(capture_per_min=6)
    # sem nada definido na Central: nada a mandar
    s = cweb.get("/api/config-servidores").json()
    assert [x["estado"] for x in s["servidores"] if x["uid"] == uid] == ["sem"]
    assert c.configuracoes.sincronizar() == 0

    # servidor fora do ar
    central["grpc"].stop(0)
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    r = cweb.put("/api/config-servidores/global", json={
        "backup": {"ativo": True, "hora": "04:10", "manter": 21, "senha": "SenhaServidores2026"},
        "capturas_por_min": 9})
    assert r.status_code == 200, r.text
    assert r.json()["enviados"] >= 1
    s = cweb.get("/api/config-servidores").json()
    meu = next(x for x in s["servidores"] if x["uid"] == uid)
    assert meu["estado"] == "pendente" and not meu["online"] and meu["chaves"] == ["backup", "capturas_por_min"]
    assert s["global"]["dados"]["backup"]["senha_definida"] and "senha_cifrada" not in s["global"]["dados"]["backup"]
    # a senha fica cifrada no banco da Central (no comando e na configuração)
    cmd = c.banco.um("SELECT dados::text AS t FROM comandos WHERE servidor_uid = %s AND tipo = 'config.aplicar' "
                     "AND concluido_em IS NULL", (uid,))
    assert cmd and "SenhaServidores2026" not in cmd["t"]
    assert "SenhaServidores2026" not in c.banco.um("SELECT dados::text AS t FROM config_servidores "
                                                   "WHERE escopo = 'global'")["t"]
    assert c.configuracoes.sincronizar() == 0     # já está a caminho: não duplica
    assert desempenho.get()["capture_per_min"] == 6

    # o servidor volta: recebe e confirma
    central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)
    assert _esperar(lambda: agente.status()["conectado"], 90)
    assert _esperar(lambda: next(x for x in cweb.get("/api/config-servidores").json()["servidores"]
                                 if x["uid"] == uid)["estado"] == "aplicada", 30)
    assert desempenho.get()["capture_per_min"] == 9
    cfg = manutencao.backup_settings()
    assert (cfg["hora"], cfg["manter"]) == ("04:10", 21) and manutencao.backup_passphrase() == "SenhaServidores2026"

    # ajuste da instalação substitui o padrão só na chave dela
    r = cweb.put(f"/api/config-servidores/{instalacao}", json={"capturas_por_min": 3})
    assert r.status_code == 200, r.text
    assert _esperar(lambda: desempenho.get()["capture_per_min"] == 3, 30)
    assert _esperar(lambda: next(x for x in cweb.get("/api/config-servidores").json()["servidores"]
                                 if x["uid"] == uid)["estado"] == "aplicada", 30)
    assert manutencao.backup_settings()["hora"] == "04:10"
    inst = next(i for i in cweb.get("/api/config-servidores").json()["instalacoes"] if i["uid"] == instalacao)
    assert inst["dados"] == {"capturas_por_min": 3} and inst["alterado_por"] == "admin"

    # recusa do servidor (ex.: versão antiga): fica em erro e a vigia não insiste; "Reenviar" manda de novo
    central["grpc"].stop(0)
    assert _esperar(lambda: not agente.status()["conectado"], 20)
    assert cweb.put("/api/config-servidores/global", json={"capturas_por_min": 9, "exigir_https": False}).json()["enviados"] >= 1
    cmd = c.banco.um("SELECT id FROM comandos WHERE servidor_uid = %s AND tipo = 'config.aplicar' "
                     "AND concluido_em IS NULL", (uid,))
    c.comando_concluido(uid, str(cmd["id"]), False, "comando desconhecido nesta versão (1.9.0)", {})
    meu = next(x for x in cweb.get("/api/config-servidores").json()["servidores"] if x["uid"] == uid)
    assert meu["estado"] == "erro" and "1.9.0" in meu["erro"]
    assert c.configuracoes.vigiar() == 0
    r = cweb.post(f"/api/config-servidores/{uid}/reenviar")
    assert r.status_code == 200 and r.json()["enviados"] == 1
    central["grpc"], _ = central["canal"].iniciar(c, "127.0.0.1", central["config"].PORTA_GRPC)
    assert _esperar(lambda: next(x for x in cweb.get("/api/config-servidores").json()["servidores"]
                                 if x["uid"] == uid)["estado"] == "aplicada", 90)
    assert desempenho.get()["capture_per_min"] == 3   # o ajuste da instalação continua valendo
    assert c.banco.um("SELECT count(*) AS n FROM operacoes WHERE acao = 'configuração dos servidores alterada'")["n"] >= 3
    assert c.banco.um("SELECT count(*) AS n FROM operacoes WHERE acao = 'configuração reenviada'")["n"] == 1

    # validação e permissões
    assert cweb.put("/api/config-servidores/global", json={"capturas_por_min": 1000}).status_code in (400, 422)
    assert cweb.put("/api/config-servidores/global", json={"backup": {"ativo": True, "hora": "04:10", "manter": 3,
                                                                      "senha": "curta"}}).status_code == 400
    assert cweb.put("/api/config-servidores/nao-existe", json={}).status_code == 400
    # instalação sem ajustes: apaga o nível dela
    assert cweb.put(f"/api/config-servidores/{instalacao}", json={}).json()["chaves"] == []

    login(app_client, *ADMIN)
    assert app_client.delete("/api/central").status_code == 200
    assert _esperar(lambda: not agente.status()["conectado"], 20)
