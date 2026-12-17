"""Porta própria e Firewall do Windows (1.3.2): o instalador, os scripts e o Cliente falam das mesmas portas."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_portas_proprias_iguais_no_instalador_e_no_cliente():
    nsi = _read("installer/vision-ia.nsi")
    porta = re.search(r'!define PORTA_PADRAO "(\d+)"', nsi).group(1)
    https = re.search(r'!define PORTA_HTTPS_PADRAO "(\d+)"', nsi).group(1)
    assert porta not in ("8080", "80", "443") and https not in ("8443", "443") and porta != https
    # fora da faixa que o Windows usa para portas temporárias (49152 em diante)
    assert 1024 < int(porta) < 49152 and 1024 < int(https) < 49152
    cs = _read("client/VisionIACliente.cs")
    assert f"public const int DefaultPort = {porta};" in cs
    assert "public const int LegacyPort = 8080;" in cs
    assert f'StrCpy $2 "{porta}"' in _read("client/vision-ia-cliente.nsi")
    assert f"-Inicio = {porta}" in _read("installer/porta_livre.ps1").replace("[int]$Inicio", "-Inicio")
    for doc in ("docs/NOTAS_DA_VERSAO.md", "docs/INSTALACAO.md", "README.md"):
        assert porta in _read(doc), doc


def test_instalacao_nova_grava_as_duas_portas_e_atualizacao_mantem():
    nsi = _read("installer/vision-ia.nsi")
    assert 'FileWrite $0 "VMS_PORT=$Port$\\r$\\n"' in nsi and 'FileWrite $0 "VMS_HTTPS_PORT=$HttpsPort$\\r$\\n"' in nsi
    # atualização: parte dos padrões do servidor e lê as duas do arquivo; a escolha de porta é só da instalação nova
    up = nsi[nsi.index('StrCpy $Upgrade "1"'):nsi.index("Call PickPort")]
    assert 'StrCpy $Port "8080"' in up and 'StrCpy $HttpsPort "8443"' in up
    assert '"VMS_PORT="' in up and '"VMS_HTTPS_PORT="' in up and "${Else}" in up
    # os padrões do servidor (Docker, código-fonte, instalações anteriores) não mudaram
    cfg = _read("app/config.py")
    assert '"VMS_PORT", "8080"' in cfg and '"VMS_HTTPS_PORT", "8443"' in cfg


def test_firewall_em_todas_as_redes_com_opcao_de_restringir():
    fw = _read("installer/liberar_firewall.ps1")
    assert "@('Any')" in fw and "@('Domain', 'Private')" in fw
    assert "VISIONIA_FIREWALL" in fw and "$DiscoveryPort = 37020" in fw
    assert 'DISCOVERY_PORT = int(os.environ.get("VMS_DISCOVERY_PORT", "37020"))' in _read("app/server.py")
    assert "public const int DiscoveryPort = 37020;" in _read("client/VisionIACliente.cs")
    svc = _read("installer/instalar_servico.ps1")
    assert "liberar_firewall.ps1" in svc and "New-NetFirewallRule" not in svc   # um lugar só cria as regras
    # as regras têm os mesmos nomes que a desinstalação remove
    rm = _read("installer/remover_servico.ps1")
    assert "$Rule = 'Vision IA'" in fw and '"$Rule (busca na rede)"' in fw
    assert "$TaskName = 'Vision IA'" in rm and '"$TaskName (busca na rede)"' in rm


def test_arquivos_novos_entram_no_pacote():
    build = _read("installer/build_windows.sh")
    assert "liberar_firewall.ps1" in build and "porta_livre.ps1" in build
    assert (ROOT / "installer/cmd/liberar_firewall.cmd").exists()
    nsi = _read("installer/vision-ia.nsi")
    assert "scripts\\liberar_firewall.cmd" in nsi and "scripts\\porta_livre.ps1" in nsi
    assert "/FIREWALL=" in nsi and "/HTTPSPORT=" in nsi
