"""D5 — ponta a ponta: servidor Vision IA de verdade recebendo a cota da Central pelo canal gRPC (mTLS).

A Central instala a licença de central, atribui uma cota ao servidor real (comando licenca.cota), o servidor confere
a cadeia inteira localmente, aplica e confirma; uma transferência reduz a cota dele e o aumento no outro servidor
(simulado) sai sozinho quando o servidor real confirma; tirar a cota volta o servidor à licença própria.
"""
from __future__ import annotations

import json
import uuid

import pytest

from apoio_central import _csr, _esperar, _token, central, postgres  # noqa: F401
from apoio_licenca import licenca_central
from conftest import ADMIN, login


@pytest.fixture
def desregistrar(app_client):
    """Mesmo se o teste falhar, o servidor sai desta Central e a cota é apagada (volta a licença própria)."""
    yield
    from app import agente, licenca

    login(app_client, *ADMIN)
    app_client.delete("/api/central")
    _esperar(lambda: not agente.status()["conectado"], 20)
    licenca.remover_cota(motivo="fim do teste")


def _ultima(c, uid, tipo="licenca.cota"):
    return c.banco.um("SELECT id, dados, ok, detalhe, resultado, concluido_em FROM comandos WHERE servidor_uid = %s "
                      "AND tipo = %s ORDER BY criado DESC LIMIT 1", (uid, tipo))


def _confirmada(c, uid) -> int:
    r = c.banco.um("SELECT confirmada_seq FROM cotas WHERE servidor_uid = %s", (uid,))
    return int(r["confirmada_seq"]) if r else 0


def test_cota_chega_ao_servidor_real_transferencia_e_remocao(central, app_client, full_license, license_key,
                                                              monkeypatch, desregistrar):
    from app import agente, licenca, server

    monkeypatch.setattr(agente, "INTERVALO_METRICAS", 1.0)
    c = central["central"]
    lm = c.licencas
    lm.arquivo_fornecedor = licenca.PUBLIC_KEY_FILE   # o mesmo fornecedor dos servidores
    for t in ("cotas", "cotas_emitidas", "licencas_central"):
        c.banco.executar(f"DELETE FROM {t}")
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Ponta a ponta D5') RETURNING uid")["uid"])
    login(app_client, *ADMIN)
    propria = licenca.state(force=True)
    assert propria["origem"] == "instalacao"
    assert app_client.post("/api/central/registrar",
                           json={"codigo": c.criar_codigo(inst, "teste")["codigo"]}).status_code == 200
    a = server.identity()["uid"]
    assert _esperar(lambda: c.online(a), 30)
    assert c.banco.um("SELECT codigo_instalacao FROM servidores WHERE uid = %s", (a,))["codigo_instalacao"] == \
        licenca.installation_id()

    # segundo servidor (simulado) na mesma instalação
    b = str(uuid.uuid4())
    _, csr = _csr(b)
    c.registrar({"token": _token(c.criar_codigo(inst, "t")["codigo"]), "csr_pem": csr, "servidor_uid": b,
                 "nome": "srv-simulado"})
    c.banco.executar("UPDATE servidores SET codigo_instalacao = 'VIA-0000-0000-0001' WHERE uid = %s", (b,))

    # ---- licença de central e cota do servidor real (pelo canal)
    lic = licenca_central(license_key, lm.chave(), cameras=1500, cameras_ia=20, servidores=3)
    lm.instalar(json.dumps(lic), "admin")
    mods = {"CORE": {}, "LPR": {}, "FACE": {"max_cameras": 2}}
    r = lm.definir(a, {"max_cameras": 1000, "max_cameras_ia": 12, "modulos": mods}, "admin")
    assert r["online"]
    cmd = _esperar(lambda: (x := _ultima(c, a)) and x["concluido_em"] and x, 30)
    assert cmd and cmd["ok"], cmd
    assert cmd["resultado"]["seq"] == r["seq"]
    assert _confirmada(c, a) == r["seq"]
    st = licenca.state(force=True)
    assert st["origem"] == "central" and st["central"] == lm.codigo()["id"] and st["max_cameras"] == 1000
    assert st["modulos"]["FACE"]["max_cameras"] == 2 and "FLOW" not in st["modulos"]
    # a tela do servidor mostra a origem; o inventário leva a cota até a Central
    assert app_client.get("/api/license").json()["origem"] == "central"
    c.criar_comando(a, "inventario", {}, "teste")
    assert _esperar(lambda: ((c.banco.um("SELECT inventario FROM servidores WHERE uid = %s", (a,))["inventario"] or {})
                             .get("extra") or {}).get("licenca", {}).get("cota_seq") == r["seq"], 20)

    # ---- transferência: o aumento do destino espera o servidor real confirmar a redução
    lm.definir(b, {"max_cameras": 500, "max_cameras_ia": 8, "modulos": {"CORE": {}}}, "admin")
    t = lm.transferir(a, b, "max_cameras_ia", 4, "admin")
    assert t["estado"] == "aguardando"          # 12 + 8 = 20: sem saldo até o servidor real trocar a cota
    seq_a = c.banco.um("SELECT seq FROM cotas WHERE servidor_uid = %s", (a,))["seq"]
    assert _esperar(lambda: _confirmada(c, a) == seq_a, 30)
    assert _esperar(lambda: c.banco.um("SELECT limites FROM cotas WHERE servidor_uid = %s", (b,))["limites"]
                    ["max_cameras_ia"] == 12, 10)
    assert licenca.state(force=True)["max_cameras_ia"] == 8
    pend = c.banco.um("SELECT dados FROM comandos WHERE servidor_uid = %s AND tipo = 'licenca.cota' AND "
                      "concluido_em IS NULL", (b,))
    assert pend["dados"]["cota"]["dados"]["max_cameras_ia"] == 12   # vai ao simulado quando ele conectar

    # ---- cota de outro servidor mandada ao servidor real: recusada lá, alerta na Central
    falsa = c.criar_comando(a, "licenca.cota", pend["dados"], "teste")
    r2 = _esperar(lambda: c.banco.um("SELECT ok, detalhe FROM comandos WHERE id = %s AND concluido_em IS NOT NULL",
                                     (falsa,)), 20)
    assert r2 and r2["ok"] is False and "outro servidor" in r2["detalhe"]
    assert c.banco.um("SELECT 1 AS x FROM alertas WHERE servidor_uid = %s AND tipo = 'licenca_cota' AND "
                      "resolvido_em IS NULL", (a,))
    assert licenca.state(force=True)["max_cameras_ia"] == 8          # nada mudou no servidor

    # ---- tirar a cota: o servidor volta à licença própria e confirma
    lm.remover(a, "admin")
    rem = _esperar(lambda: (x := _ultima(c, a, "licenca.remover")) and x["concluido_em"] and x, 30)
    assert rem and rem["ok"], rem
    st = licenca.state(force=True)
    assert st["origem"] == "instalacao" and st["max_cameras"] == propria["max_cameras"]
    assert not c.banco.um("SELECT 1 AS x FROM cotas_emitidas WHERE servidor_uid = %s", (a,))
