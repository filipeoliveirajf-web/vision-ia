"""Serviço do Windows (Etapa 5): parada controlada pelo arquivo de parada e código C# do serviço."""
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_parada_pedida_pelo_servico_fecha_em_ordem_e_nao_reinicia(tmp_path):
    """O serviço cria o arquivo de parada: o servidor fecha sozinho (como Ctrl+C) e o supervisor não sobe de novo."""
    port = _free_port()
    data = tmp_path / "dados"
    stop = tmp_path / "parar.solicitado"
    env = dict(os.environ, VMS_DATA_DIR=str(data), VMS_PORT=str(port), VMS_HOST="127.0.0.1", VMS_HTTPS_PORT=str(_free_port()),
               VISIONIA_ARQUIVO_PARAR=str(stop), VMS_DISCOVERY_PORT="0", VMS_ADMIN_USER="admin",
               VMS_ADMIN_PASSWORD="Teste2026adm")
    env.pop("VMS_CONFIG", None)
    proc = subprocess.Popen([sys.executable, str(ROOT / "vision_ia.py")], cwd=str(ROOT), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = False
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=2) as r:
                    up = r.status == 200
                    break
            except OSError:
                time.sleep(0.5)
        assert up, "o servidor não subiu"
        t0 = time.time()
        stop.write_text("agora")
        assert proc.wait(60) == 0
        assert time.time() - t0 < 30
        sup = (data / "logs" / "supervisor.log").read_text(encoding="utf-8")
        srv = (data / "logs" / "vision-ia.log").read_text(encoding="utf-8")
        assert "parada pedida pelo serviço do Windows" in sup
        assert "iniciando servidor" in sup and sup.count("iniciando servidor") == 1   # não reiniciou
        assert "encerrando em ordem" in srv
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)


def test_codigo_do_servico():
    """O serviço usa o mesmo arquivo de parada, os mesmos caminhos do instalador e o nome do serviço."""
    cs = (ROOT / "servico" / "ServicoVisionIA.cs").read_text(encoding="utf-8")
    py = (ROOT / "vision_ia.py").read_text(encoding="utf-8")
    assert re.search(r'STOP_FILE_ENV = "VISIONIA_ARQUIVO_PARAR"', py)
    assert 'EnvironmentVariables["VISIONIA_ARQUIVO_PARAR"]' in cs
    assert 'ServiceName = o.Nome' in cs and 'Nome = "Vision IA"' in cs
    # modo da Central de Infraestrutura (mesmo programa, outro serviço)
    assert 'o.Nome = "Vision IA Central"' in cs and '"-m central"' in cs and '"central.env"' in cs
    assert '/api/saude' in cs and 'EnvironmentVariables["VISIONIA_CENTRAL_DIR"]' in cs
    cen = (ROOT / "central" / "config.py").read_text(encoding="utf-8")
    assert 'os.environ.get("VISIONIA_ARQUIVO_PARAR"' in cen and '"VISIONIA_CENTRAL_PORTA", 37500' in cen
    assert '"python", "python.exe"' in cs and '"vision_ia.py"' in cs and '"vision-ia.env"' in cs
    ps = (ROOT / "installer" / "instalar_servico.ps1").read_text(encoding="utf-8")
    assert "servico\\VisionIA-Servico.exe" in ps and "New-Service" in ps
    assert "Register-ScheduledTask" in ps   # a tarefa agendada continua como alternativa


REF = ROOT / "build" / "windows" / "cache" / "netfx48-ref" / "build" / ".NETFramework" / "v4.8"


@pytest.mark.skipif(not shutil.which("mcs") or not (REF / "System.ServiceProcess.dll").exists(),
                    reason="mcs (mono-mcs) ou as definições do .NET 4.8 (baixadas pelo build_windows.sh) ausentes")
def test_servico_compila(tmp_path):
    """Compila contra as definições oficiais do .NET Framework 4.8 (o que existe no Windows do cliente)."""
    out = tmp_path / "VisionIA-Servico.exe"
    r = subprocess.run(["mcs", "-target:exe", "-platform:x64", "-codepage:utf8", "-nologo", "-nostdlib", "-noconfig",
                        f"-r:{REF / 'mscorlib.dll'}", f"-r:{REF / 'System.dll'}", f"-r:{REF / 'System.ServiceProcess.dll'}",
                        f"-out:{out}", str(ROOT / "servico" / "ServicoVisionIA.cs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "warning" not in (r.stdout + r.stderr).lower(), r.stdout + r.stderr
    assert out.stat().st_size > 10000
