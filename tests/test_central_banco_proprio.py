"""Central com o PostgreSQL próprio (como no instalador do Windows): cria o banco na primeira vez, sobe só em
127.0.0.1 com senha gerada, para de forma limpa pelo arquivo de parada do Serviço do Windows, reaproveita o banco
na volta e se recupera de uma parada brusca (banco que ficou rodando sozinho).

O PostgreSQL não roda como root: aqui o processo da Central roda como o usuário ``postgres`` quando o teste é
executado como root (na CI, com usuário comum, roda direto).
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _pg_bin() -> Path | None:
    import glob

    for cand in [os.environ.get("VISIONIA_PG_BIN", "")] + sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True):
        if cand and (Path(cand) / "initdb").exists():
            return Path(cand)
    exe = shutil.which("initdb")
    return Path(exe).parent if exe else None


def _porta() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _saude(porta: int) -> dict | None:
    import json

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(f"https://127.0.0.1:{porta}/api/saude", context=ctx, timeout=3) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def _esperar(cond, timeout):
    fim = time.time() + timeout
    while time.time() < fim:
        v = cond()
        if v:
            return v
        time.sleep(0.5)
    return None


@pytest.fixture
def ambiente():
    bin_ = _pg_bin()
    if not bin_:
        if os.environ.get("VISIONIA_EXIGIR_PG") == "1":
            pytest.fail("PostgreSQL (initdb) não encontrado")
        pytest.skip("PostgreSQL não instalado neste computador")
    como = []
    pasta = Path(tempfile.mkdtemp(prefix="visionia-central-"))
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        if not shutil.which("runuser"):
            pytest.skip("rodando como root sem runuser")
        como = ["runuser", "-u", "postgres", "--"]
        shutil.chown(pasta, "postgres")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(pasta), "VISIONIA_CENTRAL_DIR": str(pasta),
           "VISIONIA_CENTRAL_PG_BIN": str(bin_), "VISIONIA_CENTRAL_PG_PORTA": str(_porta()),
           "VISIONIA_CENTRAL_PORTA": str(_porta()), "VISIONIA_CENTRAL_PORTA_GRPC": str(_porta()),
           "VISIONIA_CENTRAL_OUVIR": "127.0.0.1", "VISIONIA_CENTRAL_ENDERECO": "127.0.0.1",
           "VISIONIA_ARQUIVO_PARAR": str(pasta / "parar.solicitado"), "PYTHONUNBUFFERED": "1"}
    estado = {"pasta": pasta, "env": env, "como": como, "bin": bin_, "procs": []}
    yield estado
    for p in estado["procs"]:
        if p.poll() is None:
            p.kill()
            p.wait(10)
    subprocess.run(como + [str(bin_ / "pg_ctl"), "stop", "-D", str(pasta / "banco"), "-m", "immediate"],
                   capture_output=True)
    shutil.rmtree(pasta, ignore_errors=True)


def _subir(a) -> subprocess.Popen:
    (a["pasta"] / "parar.solicitado").unlink(missing_ok=True)
    saida = open(a["pasta"] / f"saida-{len(a['procs'])}.txt", "w")
    p = subprocess.Popen(a["como"] + ["env", "-i"] + [f"{k}={v}" for k, v in a["env"].items()] +
                         [sys.executable, "-m", "central"], cwd=ROOT, stdout=saida, stderr=subprocess.STDOUT)
    a["procs"].append(p)
    porta = int(a["env"]["VISIONIA_CENTRAL_PORTA"])
    ok = _esperar(lambda: p.poll() is not None or _saude(porta), 120)
    if not (ok and p.poll() is None):
        logs = ""
        for nome in ("pg_ctl.log", "postgresql.log"):
            f = a["pasta"] / "logs" / nome
            logs += f"\n--- {nome}\n" + (f.read_text(errors="replace")[-2000:] if f.exists() else "(não existe)")
        pytest.fail((a["pasta"] / f"saida-{len(a['procs']) - 1}.txt").read_text()[-3000:] + logs)
    return p


def _pg_rodando(a) -> bool:
    return subprocess.run(a["como"] + [str(a["bin"] / "pg_ctl"), "status", "-D", str(a["pasta"] / "banco")],
                          capture_output=True).returncode == 0


def test_banco_proprio_cria_sobe_para_e_reaproveita(ambiente):
    import psycopg

    a = ambiente
    porta_pg = int(a["env"]["VISIONIA_CENTRAL_PG_PORTA"])
    p = _subir(a)
    assert _saude(int(a["env"]["VISIONIA_CENTRAL_PORTA"]))["ok"] is True
    senha = (a["pasta"] / "banco.senha").read_text().strip()
    assert len(senha) >= 24 and (os.stat(a["pasta"] / "banco.senha").st_mode & 0o077) == 0
    assert "Senha:" in (a["pasta"] / "senha-inicial.txt").read_text()
    dsn = f"postgresql://visionia:{senha}@127.0.0.1:{porta_pg}/visionia_central"
    with psycopg.connect(dsn) as c:
        assert c.execute("SHOW listen_addresses").fetchone()[0] == "127.0.0.1"
        assert c.execute("SHOW unix_socket_directories").fetchone()[0] == ""
        assert c.execute("SELECT count(*) FROM usuarios").fetchone()[0] == 1
        c.execute("INSERT INTO instalacoes (nome) VALUES ('persiste')")
    with pytest.raises(psycopg.OperationalError):  # sem a senha não entra
        psycopg.connect(f"postgresql://visionia:errada@127.0.0.1:{porta_pg}/visionia_central", connect_timeout=5)

    # parada controlada pelo arquivo do Serviço do Windows: a Central fecha e desliga o banco
    (a["pasta"] / "parar.solicitado").write_text("x")
    assert p.wait(90) == 0
    assert not _pg_rodando(a)

    # volta: reaproveita o banco (mesmos dados, nenhum administrador novo)
    p = _subir(a)
    with psycopg.connect(dsn) as c:
        assert c.execute("SELECT count(*) FROM instalacoes WHERE nome = 'persiste'").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM usuarios").fetchone()[0] == 1

    # senha do admin redefinida pelo console (atalho do menu Iniciar) com a Central no ar: usa o banco dela e
    # não o desliga ao terminar
    r = subprocess.run(a["como"] + ["env", "-i"] + [f"{k}={v}" for k, v in a["env"].items()] +
                       [sys.executable, "-m", "central", "--senha-admin"], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    nova = r.stdout.split("Nova senha do usuário admin:")[1].split()[0]
    assert _pg_rodando(a) and p.poll() is None
    assert _saude(int(a["env"]["VISIONIA_CENTRAL_PORTA"]))["ok"] is True
    import json

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(f"https://127.0.0.1:{a['env']['VISIONIA_CENTRAL_PORTA']}/api/login",
                                 data=json.dumps({"usuario": "admin", "senha": nova}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
        assert json.loads(resp.read())["ok"] is True

    # parada brusca da Central (processo morto): o banco fica rodando sozinho e é reaproveitado na volta
    if a["como"]:  # o processo é o runuser; o python da Central é filho dele
        filhos = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        assert filhos
        for pid in filhos:
            os.kill(int(pid), signal.SIGKILL)
    os.kill(p.pid, signal.SIGKILL)
    p.wait(10)
    time.sleep(1)
    assert _pg_rodando(a)
    p = _subir(a)
    with psycopg.connect(dsn) as c:
        assert c.execute("SELECT count(*) FROM instalacoes").fetchone()[0] == 1
    (a["pasta"] / "parar.solicitado").write_text("x")
    assert p.wait(90) == 0
    assert not _pg_rodando(a)
    log = (a["pasta"] / "logs" / "central.log").read_text(encoding="utf-8")
    assert "banco da Central criado" in log and "já estava rodando" in log and "parada pedida pelo serviço" in log
