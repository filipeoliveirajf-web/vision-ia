"""D5 — servidor com licença pela Central: a cadeia fornecedor → Central → cota conferida localmente.

* cota válida vira a licença do servidor (limites, módulos, recursos do Vision Face);
* cota mais antiga é recusada e a repetida não faz nada;
* **Central fora por dias**: dentro do prazo continua; depois do prazo bloqueia cadastros e módulos pagos (como
  licença vencida), a não ser que o servidor tenha licença própria válida;
* **cadeia adulterada**: cota alterada, cota assinada por outra Central, licença de central alterada ou de outro
  fornecedor, cota de outro servidor e cota acima da licença de central são recusadas;
* remover a cota volta à licença própria.
"""
from __future__ import annotations

import copy
import json
import time
import types
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apoio_licenca import cota, licenca_central
from conftest import make_license


@pytest.fixture
def ambiente(app_client, license_key):
    """Guarda e devolve os arquivos de licença deste servidor (a pasta de dados é a mesma da sessão inteira)."""
    from app import licenca, server

    guardados = {f: f.read_bytes() for f in (licenca.LICENSE_FILE, licenca.CENTRAL_FILE) if f.exists()}
    licenca.CENTRAL_FILE.unlink(missing_ok=True)
    licenca.LICENSE_FILE.unlink(missing_ok=True)   # cada teste decide se o servidor tem licença própria
    central = Ed25519PrivateKey.generate()
    lic = licenca_central(license_key, central, cameras=1000)   # a pasta de dados da sessão já tem câmeras
    meu = {"servidor": server.identity()["uid"], "instalacao": licenca.installation_id()}
    yield types.SimpleNamespace(central=central, lic=lic, meu=meu, fornecedor=license_key)
    for f in (licenca.LICENSE_FILE, licenca.CENTRAL_FILE):
        f.unlink(missing_ok=True)
    for f, b in guardados.items():
        f.write_bytes(b)
    licenca.state(force=True)


def _pacote(amb, **kw):
    return {"licenca_central": amb.lic, "cota": cota(amb.central, amb.lic, amb.meu["servidor"], amb.meu["instalacao"],
                                                     **kw)}


def test_cota_valida_vira_a_licenca_do_servidor(ambiente):
    from app import licenca

    usadas = licenca.cameras_na_licenca()
    r = licenca.aplicar_cota(_pacote(ambiente, cameras=usadas + 1, cameras_ia=4))
    assert r["seq"] == 1 and r["status"] == "ativa"
    st = licenca.state(force=True)
    assert st["origem"] == "central" and st["central"] == ambiente.lic["dados"]["central"]
    assert st["max_cameras"] == usadas + 1 and st["max_cameras_ia"] == 4
    assert set(st["modulos"]) == {"CORE", "LPR", "FACE"} and st["modulos"]["FACE"]["max_cameras"] == 2
    assert licenca.module_ok("LPR") and not licenca.module_ok("FLOW")
    assert 29 <= st["dias_sem_central"] <= 30
    licenca.check_cameras(1)                                    # cabe mais uma
    with pytest.raises(licenca.LicenseError, match="Limite da licença"):
        licenca.check_cameras(2)
    assert licenca.resumo()["origem"] == "central" and licenca.resumo()["cota_seq"] == 1
    # cota nova (mais câmeras), repetida e mais antiga
    assert licenca.aplicar_cota(_pacote(ambiente, seq=3, cameras=usadas + 5))["seq"] == 3
    assert licenca.state(force=True)["max_cameras"] == usadas + 5
    with pytest.raises(licenca.LicenseError, match="mais antiga"):
        licenca.aplicar_cota(_pacote(ambiente, seq=2, cameras=usadas + 9))
    pac = json.loads(licenca.CENTRAL_FILE.read_text())
    assert licenca.aplicar_cota(pac)["repetida"] is True
    hist = [h for h in licenca.history_list() if h["action"] == "central"]
    assert len(hist) >= 2


def test_central_fora_por_dias(ambiente, monkeypatch, app_client):
    from app import licenca

    licenca.aplicar_cota(_pacote(ambiente, valida_ate=time.time() + 30 * 86400))
    real = time.time
    # 29 dias sem falar com a Central: continua valendo, com aviso nos últimos dias
    monkeypatch.setattr(licenca, "time", types.SimpleNamespace(time=lambda: real() + 29 * 86400))
    st = licenca.state(force=True)
    assert st["status"] == "ativa" and st["dias_sem_central"] == 0 and licenca.core_writable()
    assert any("Central de Infraestrutura" in a for a in licenca.expiring_alerts())
    # 31 dias: bloqueia cadastros e módulos pagos (gravação e ao vivo continuam), sem cair na avaliação
    monkeypatch.setattr(licenca, "time", types.SimpleNamespace(time=lambda: real() + 31 * 86400))
    st = licenca.state(force=True)
    assert st["status"] == "cota_vencida" and not licenca.core_writable() and not licenca.module_ok("LPR")
    assert "Sem renovação da Central" in st["erro"]
    with pytest.raises(licenca.LicenseError):
        licenca.check_cameras(1)
    # com licença própria válida, ela volta a valer (com aviso)
    licenca.LICENSE_FILE.write_text(make_license(ambiente.fornecedor, {"CORE": None}, cameras=99))
    st = licenca.state(force=True)
    assert st["origem"] == "instalacao" and st["max_cameras"] == 99 and "Sem renovação" in st["aviso_central"]
    assert licenca.core_writable()
    # a Central volta e renova: a cota vale de novo e a licença própria fica guardada
    monkeypatch.undo()
    licenca.aplicar_cota(_pacote(ambiente, seq=2))
    st = licenca.state(force=True)
    assert st["origem"] == "central" and st["licenca_propria"]["max_cameras"] == 99
    # página e aviso do servidor
    r = app_client.get("/api/license")
    assert r.status_code in (200, 401)


def test_cadeia_adulterada_e_recusada(ambiente):
    from app import licenca

    def recusa(pacote, texto):
        with pytest.raises(licenca.LicenseError, match=texto):
            licenca.aplicar_cota(pacote)

    bom = _pacote(ambiente)
    # cota com um número trocado depois de assinada
    p = copy.deepcopy(bom)
    p["cota"]["dados"]["max_cameras"] = 500
    recusa(p, "assinatura inválida")
    # cota assinada por outra Central (com a licença desta)
    outra = Ed25519PrivateKey.generate()
    recusa({"licenca_central": ambiente.lic, "cota": cota(outra, ambiente.lic, **ambiente.meu)}, "assinatura inválida")
    # licença de central alterada (mais câmeras) ou emitida por outro fornecedor
    p = copy.deepcopy(bom)
    p["licenca_central"]["dados"]["max_cameras"] = 9999
    recusa(p, "Licença de central: assinatura inválida")
    falsa = licenca_central(Ed25519PrivateKey.generate(), ambiente.central)
    recusa({"licenca_central": falsa, "cota": cota(ambiente.central, falsa, **ambiente.meu)}, "assinatura inválida")
    # chave da Central trocada dentro da licença (o identificador não bate) — assinada pelo fornecedor de verdade
    lic2 = licenca_central(ambiente.fornecedor, ambiente.central)
    lic2["dados"]["chave_central"] = licenca_central(ambiente.fornecedor, outra)["dados"]["chave_central"]
    from app.protocolo import cadeia_licenca as cadeia

    lic2 = cadeia.assinar(lic2["dados"], ambiente.fornecedor, cadeia.FORMATO_CENTRAL)
    recusa({"licenca_central": lic2, "cota": cota(ambiente.central, lic2, **ambiente.meu)}, "não corresponde")
    # cota de outro servidor, acima da licença de central e com módulo que ela não tem
    recusa({"licenca_central": ambiente.lic, "cota": cota(ambiente.central, ambiente.lic, str(uuid.uuid4()),
                                                          ambiente.meu["instalacao"])}, "outro servidor")
    recusa(_pacote(ambiente, cameras=1001), "acima da licença")
    recusa(_pacote(ambiente, modulos={"CORE": {"vencimento": "2099-12-31"}, "FLOW": {"vencimento": "2099-12-31"}}),
           "fora da licença")
    # licença de instalação no lugar da licença de central
    inst = json.loads(make_license(ambiente.fornecedor, {"CORE": None}))
    recusa({"licenca_central": inst, "cota": bom["cota"]}, "não é uma licença de central")
    assert not licenca.CENTRAL_FILE.exists()
    # arquivo adulterado direto no disco: a licença fica inválida (não volta para a avaliação)
    licenca.aplicar_cota(bom)
    p = json.loads(licenca.CENTRAL_FILE.read_text())
    p["cota"]["dados"]["valida_ate"] += 365 * 86400
    licenca.CENTRAL_FILE.write_text(json.dumps(p))
    licenca.LICENSE_FILE.unlink(missing_ok=True)
    st = licenca.state(force=True)
    assert st["status"] == "cota_invalida" and not licenca.core_writable()


def test_remover_cota_volta_a_licenca_propria(ambiente):
    from app import licenca

    licenca.LICENSE_FILE.write_text(make_license(ambiente.fornecedor, {"CORE": None, "FLOW": None}, cameras=77))
    licenca.aplicar_cota(_pacote(ambiente))
    assert licenca.state(force=True)["origem"] == "central"
    assert licenca.remover_cota() is True and licenca.remover_cota() is False
    st = licenca.state(force=True)
    assert st["origem"] == "instalacao" and st["max_cameras"] == 77 and licenca.module_ok("FLOW")
