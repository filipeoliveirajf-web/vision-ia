"""Instalador da Central no Windows (D1b): o instalador, os scripts, o Serviço e a Central falam das mesmas portas,
do mesmo serviço e levam tudo o que a Central importa. A instalação de verdade é testada na CI do Windows
(job test-central de .github/workflows/windows-installer.yml)."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_portas_padrao_iguais_no_instalador_scripts_e_central():
    nsi = _read("installer/vision-ia-central.nsi")
    cfg = _read("central/config.py")
    for define, var in (("PORTA_PADRAO", "VISIONIA_CENTRAL_PORTA"), ("PORTA_GRPC_PADRAO", "VISIONIA_CENTRAL_PORTA_GRPC"),
                        ("PORTA_BANCO_PADRAO", "VISIONIA_CENTRAL_PG_PORTA")):
        porta = re.search(rf'!define {define} "(\d+)"', nsi).group(1)
        assert f'_int("{var}", {porta})' in cfg, var
        assert f'FileWrite $0 "{var}=' in nsi, var
    ps = _read("installer/instalar_central.ps1")
    assert "Read-Port 'VISIONIA_CENTRAL_PORTA' 37500" in ps and "Read-Port 'VISIONIA_CENTRAL_PORTA_GRPC' 37501" in ps
    cs = _read("servico/ServicoVisionIA.cs")
    assert "porta = 37500; https = true;" in cs and '"VISIONIA_CENTRAL_PORTA="' in cs
    # fora das portas do servidor (37080/37443) e da faixa de portas temporárias do Windows
    assert {"37500", "37501", "37502"}.isdisjoint({"37080", "37443", "8080", "8443"})


def test_mesmo_servico_regra_e_pastas_em_todos_os_lugares():
    nome = "Vision IA Central"
    assert '!define APP "Vision IA Central"' in _read("installer/vision-ia-central.nsi")
    assert f'o.Nome = "{nome}"' in _read("servico/ServicoVisionIA.cs")
    inst, rem = _read("installer/instalar_central.ps1"), _read("installer/remover_central.ps1")
    assert f"$ServiceName = '{nome}'" in inst and f"$ServiceName = '{nome}'" in rem
    assert f"$Rule = '{nome}'" in inst and f"-DisplayName '{nome}'" in rem
    assert '" --central --dados' in inst.replace("`\"", '"')
    for f in (ROOT / "installer/cmd-central").glob("*.cmd"):
        assert nome in f.read_text(encoding="utf-8"), f.name
    # dados: a mesma pasta que a Central usa por padrão no Windows
    assert '"Vision IA Central"' in _read("central/config.py")
    assert 'StrCpy $DataDir "$APPDATA\\${APP}"' in _read("installer/vision-ia-central.nsi")


def test_arquivos_do_instalador_existem_e_entram_no_pacote():
    build = _read("installer/build_central.sh")
    nsi = _read("installer/vision-ia-central.nsi")
    for nome in re.findall(r'scripts\\(\w+\.(?:ps1|cmd))', nsi):
        fonte = ROOT / "installer" / nome if nome.endswith(".ps1") else ROOT / "installer/cmd-central" / nome
        assert fonte.exists(), nome
        if nome.endswith(".ps1"):
            assert nome in build, nome
    assert "installer/cmd-central/*.cmd" in build
    assert "requirements-central.lock" in build and "LICENCAS-central.txt" in build
    env = _read("installer/versoes.env")
    for k in ("PG_VERSION", "PG_URL", "PG_SHA256"):
        assert re.search(rf"^{k}=\S+", env, re.M), k
        assert f"${k}" in build, k
    assert re.search(r"^PG_SHA256=[0-9a-f]{64}$", env, re.M)
    assert "get.enterprisedb.com" in re.search(r"^PG_URL=(.*)$", env, re.M).group(1)


def _imports_externos() -> set[str]:
    proprios = {"central", "app"}
    nomes = set()
    for f in (ROOT / "central").glob("*.py"):
        for no in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(no, ast.Import):
                nomes |= {a.name.split(".")[0] for a in no.names}
            elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
                nomes.add(no.module.split(".")[0])
    import sys

    return {n for n in nomes if n not in proprios and n not in sys.stdlib_module_names}


def test_lista_da_central_tem_tudo_o_que_a_central_importa():
    pacote = {"grpc": "grpcio", "google": "protobuf"}
    lock = _read("installer/requirements-central.lock").lower()
    for mod in _imports_externos():
        assert re.search(rf"^{pacote.get(mod, mod)}==", lock, re.M), mod
    assert re.search(r"^psycopg-binary==", lock, re.M)   # libpq dentro do pacote (Windows sem PostgreSQL cliente)


def test_central_so_usa_o_protocolo_do_servidor():
    """O instalador da Central leva só app/protocolo do servidor (sem o servidor de vídeo e IA)."""
    for f in (ROOT / "central").glob("*.py"):
        for no in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(no, ast.ImportFrom) and no.level == 0 and no.module and no.module.split(".")[0] == "app":
                assert no.module.startswith("app.protocolo"), f"{f.name}: {no.module}"
            if isinstance(no, ast.Import):
                for a in no.names:
                    assert a.name.split(".")[0] != "app" or a.name.startswith("app.protocolo"), f.name
    assert not (ROOT / "app/__init__.py").exists()   # "app" é pacote de namespace: app/protocolo basta
    build = _read("installer/build_central.sh")
    assert "cp -r app/protocolo" in build


def test_interface_da_central_tem_os_arquivos_que_o_instalador_leva():
    build = _read("installer/build_central.sh")
    linha = re.search(r'^cp -r (web/style\.css .*) "\$STAGE/web/"$', build, re.M)
    assert linha, "a montagem não copia a interface"
    levados = {x.removeprefix("web/") for x in linha.group(1).split()}      # o que vai de verdade no instalador
    for f in (ROOT / "central/web").iterdir():
        if f.suffix in (".html", ".css", ".js"):
            for ref in re.findall(r"/static/([\w./-]+)", f.read_text(encoding="utf-8")):
                assert ref.split("/")[0] in levados, f"{f.name}: /static/{ref}"
                assert (ROOT / "web" / ref).exists(), ref
