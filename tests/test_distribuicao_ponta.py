"""D4 — ponta a ponta: servidor Vision IA de verdade ligado à Central pelo canal gRPC (mTLS).

A Central recebe a configuração da câmera do servidor, transfere a câmera para outro servidor (simulado), pede ao
servidor de verdade para desligá-la (camera.liberar), transfere de volta (camera.importar com a configuração guardada
cifrada na Central) e muda o ritmo de um analítico (camera.ritmo) — tudo pelo canal, como em produção.
"""
from __future__ import annotations

import json
import uuid

import pytest

from apoio_central import _csr, _esperar, _token, central, postgres  # noqa: F401
from conftest import ADMIN, login


@pytest.fixture
def desregistrar(app_client):
    """Mesmo se o teste falhar, o servidor sai desta Central (os testes seguintes registram em outra)."""
    yield
    from app import agente

    login(app_client, *ADMIN)
    app_client.delete("/api/central")
    _esperar(lambda: not agente.status()["conectado"], 20)


def test_transferencia_de_ida_e_volta_com_servidor_real(central, app_client, full_license, monkeypatch, desregistrar):
    from app import agente, db, server

    monkeypatch.setattr(agente, "INTERVALO_METRICAS", 1.0)
    c = central["central"]
    d = c.distribuicao
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Ponta a ponta D4') RETURNING uid")["uid"])
    login(app_client, *ADMIN)
    r = app_client.post("/api/cameras", json={"name": "Cam D4", "main_url": "rtsp://usuario:Senha123@192.0.2.60:554/s",
                                              "record": False, "enabled": False})
    assert r.status_code == 200, r.text
    cam_id = r.json()["id"]
    cuid = db.one("SELECT uid FROM cameras WHERE id = ?", (cam_id,))["uid"]
    # servidor real registrado na Central
    assert app_client.post("/api/central/registrar",
                           json={"codigo": c.criar_codigo(inst, "teste")["codigo"]}).status_code == 200
    a = server.identity()["uid"]
    # a Central anuncia "distribuicao": o servidor manda a configuração completa, que fica cifrada
    linha = _esperar(lambda: c.banco.um("SELECT servidor_uid, config_cifrada FROM cameras WHERE uid = %s AND "
                                        "config_cifrada IS NOT NULL", (cuid,)), 40)
    assert linha and str(linha["servidor_uid"]) == a
    assert b"Senha123" not in bytes(linha["config_cifrada"])
    assert _esperar(lambda: c.online(a), 20)
    # segundo servidor (simulado) na mesma instalação
    b = str(uuid.uuid4())
    _, csr = _csr(b)
    c.registrar({"token": _token(c.criar_codigo(inst, "t")["codigo"]), "csr_pem": csr, "servidor_uid": b,
                 "nome": "srv-destino"})
    c.banco.executar("UPDATE servidores SET funcoes = %s WHERE uid = %s", (["video", "gravacao"], b))
    c.metricas(b, {"cpu": 5, "ram": 10, "disco": 10})
    d.definir_limites(b, 8, "teste")
    d.definir_limites(a, 1000, "teste")   # o servidor de verdade pode ter câmeras de outros testes

    # ---- ida: destino confirma, a Central pede ao servidor real para desligar
    t = d.transferir(cuid, b, "teste de ponta a ponta", "admin")
    imp = c.banco.um("SELECT id FROM comandos WHERE servidor_uid = %s AND tipo = 'camera.importar'", (b,))
    c.comando_concluido(b, str(imp["id"]), True, "câmera recebida", {})
    assert _esperar(lambda: d.transferencia(t["id"])["estado"] == "concluida", 30), d.transferencia(t["id"])
    cam = db.one("SELECT enabled, transferida_para FROM cameras WHERE id = ?", (cam_id,))
    assert cam["enabled"] == 0 and cam["transferida_para"] == "srv-destino"
    assert any(x["id"] == cam_id and x["transferida_para"] == "srv-destino"
               for x in app_client.get("/api/cameras").json())
    # o inventário seguinte do servidor real (câmera transferida) não toma a câmera de volta no catálogo
    c.criar_comando(a, "inventario", {}, "teste")
    assert _esperar(lambda: any(x.get("transferida_para") for x in (c.banco.um(
        "SELECT inventario FROM servidores WHERE uid = %s", (a,))["inventario"] or {}).get("cameras") or []), 20)
    assert str(c.banco.um("SELECT servidor_uid FROM cameras WHERE uid = %s", (cuid,))["servidor_uid"]) == b

    # ---- volta: a configuração guardada na Central volta ao servidor real
    t2 = d.transferir(cuid, a, "volta", "admin")
    assert _esperar(lambda: d.transferencia(t2["id"])["estado"] == "liberando", 30), d.transferencia(t2["id"])
    cam = db.one("SELECT enabled, transferida_para, main_url FROM cameras WHERE id = ?", (cam_id,))
    from app import seguranca

    # a senha volta íntegra (e o servidor a guarda cifrada no próprio banco, como sempre)
    assert cam["transferida_para"] in (None, "") and "Senha123" not in cam["main_url"]
    assert seguranca.open_url(cam["main_url"]) == "rtsp://usuario:Senha123@192.0.2.60:554/s"
    assert str(c.banco.um("SELECT servidor_uid FROM cameras WHERE uid = %s", (cuid,))["servidor_uid"]) == a
    assert db.one("SELECT 1 FROM audit WHERE action = 'camera_recebida' AND username = 'Central de Infraestrutura'")
    # o pedido de desligar fica esperando o servidor simulado (fora do ar)
    assert c.banco.um("SELECT 1 FROM comandos WHERE servidor_uid = %s AND tipo = 'camera.liberar' AND "
                      "concluido_em IS NULL", (b,))

    # ---- ritmo de um analítico, mudado na Central
    cid = c.criar_comando(a, "camera.ritmo", {"uid": cuid, "analitico": "placas", "ritmo": 1.5,
                                              "prioridade": "alta"}, "admin")
    r = _esperar(lambda: c.banco.um("SELECT ok, detalhe, resultado FROM comandos WHERE id = %s AND concluido_em IS "
                                    "NOT NULL", (cid,)), 20)
    assert r and r["ok"], r
    cfg = json.loads(db.one("SELECT analytics FROM cameras WHERE id = ?", (cam_id,))["analytics"])
    assert cfg["lpr"]["fps"] == 1.5 and cfg["prioridade"] == "alta"
    assert r["resultado"]["placas_fps"] == 1.5
    # comando inválido volta com erro, sem mudar nada
    cid = c.criar_comando(a, "camera.ritmo", {"uid": cuid, "analitico": "faces", "ritmo": 99}, "admin")
    r = _esperar(lambda: c.banco.um("SELECT ok, detalhe FROM comandos WHERE id = %s AND concluido_em IS NOT NULL",
                                    (cid,)), 20)
    assert r and r["ok"] is False and "ritmo" in r["detalhe"]
