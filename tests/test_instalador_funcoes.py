"""Funções por servidor no instalador (D3): componentes, requisitos e a porta da IA pela rede."""
import re
from pathlib import Path

from app import funcoes

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_componentes_gravam_as_mesmas_funcoes_que_o_servidor_aceita():
    ps = _read("installer/definir_funcoes.ps1")
    lista = dict(re.findall(r"'(completo|video|ia)'\s*\{\s*'([a-z_,]+)'", ps))
    assert set(lista) == {"completo", "video", "ia"}
    for comp, valor in lista.items():
        ativas = valor.split(",")
        remota = "127.0.0.1:37510" if comp == "video" else ""
        assert funcoes.validar(ativas, remota, funcoes.PORTA_IA_PADRAO) == [], comp
    assert set(lista["completo"].split(",")) == set(funcoes.PADRAO)
    assert "ia_rede" in lista["ia"] and "video" not in lista["ia"]
    assert "ia" not in lista["video"].split(",")
    for var in ("VMS_FUNCOES", "VMS_IA_REMOTA", "VMS_IA_PORTA"):
        assert var in ps and var in _read("app/funcoes.py")
    assert f"$IaPorta = {funcoes.PORTA_IA_PADRAO}" in ps.replace("[int]$IaPorta", "$IaPorta")


def test_instalador_escolhe_componentes_e_confere_requisitos():
    nsi = _read("installer/vision-ia.nsi")
    for opt in ("/FUNCOES=", "/IAREMOTA=", "/IAPORTA="):
        assert opt in nsi
    assert "Page custom ComponentesPage ComponentesPageLeave" in nsi
    assert nsi.index("Page custom ComponentesPage") < nsi.index("Page custom ConfigPage")
    assert "verificar_requisitos.ps1" in nsi
    # as funções são gravadas antes de registrar o serviço (o firewall lê VMS_FUNCOES)
    assert nsi.index("definir_funcoes.ps1") < nsi.index("instalar_servico.ps1")
    # atualização sem /FUNCOES mantém as funções atuais
    comp = nsi[nsi.index("Function ComponentesPage"):nsi.index("FunctionEnd", nsi.index("Function ComponentesPage"))]
    assert '${If} $Upgrade == "1"' in comp and "Abort" in comp
    build = _read("installer/build_windows.sh")
    assert "definir_funcoes.ps1" in build and "verificar_requisitos.ps1" in build


def test_porta_da_ia_no_firewall_e_na_desinstalacao():
    fw = _read("installer/liberar_firewall.ps1")
    assert '$IaRule = "$Rule (IA pela rede)"' in fw and "VMS_IA_PORTA" in fw and "ia_rede" in fw
    assert str(funcoes.PORTA_IA_PADRAO) in fw
    rm = _read("installer/remover_servico.ps1")
    assert '"$TaskName (IA pela rede)"' in rm
