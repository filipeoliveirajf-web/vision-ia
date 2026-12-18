"""Banco próprio da Central subido por um comando de console no Windows (restaurar backup, nova senha do admin) com
o serviço parado: o pg_ctl de um administrador roda sem o grupo Administradores, então a conta de quem roda o
comando ganha acesso à pasta de dados e aos logs enquanto o banco roda e perde ao parar."""

import subprocess

import pytest

from central import postgres_local as pl


@pytest.fixture
def pg(tmp_path, monkeypatch):
    chamadas: list[list[str]] = []
    estado = {"rodando": False}
    dados = tmp_path / "banco"
    dados.mkdir()
    (dados / "PG_VERSION").write_text("17")
    (tmp_path / "logs").mkdir()

    def rodar(args, timeout=180, arquivo=None):
        chamadas.append(["pg_ctl", args[1]])
        estado["rodando"] = args[1] == "start"
        return subprocess.CompletedProcess(args, 0, "", "")

    def run(args, **kw):
        chamadas.append(list(args))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(pl, "_rodar", rodar)
    monkeypatch.setattr(pl.subprocess, "run", run)
    monkeypatch.setattr(pl.PostgresLocal, "rodando", lambda self: estado["rodando"])
    monkeypatch.setattr(pl.PostgresLocal, "_garantir_banco", lambda self: None)
    monkeypatch.setattr(pl.PostgresLocal, "senha", lambda self: "x")
    p = pl.PostgresLocal(tmp_path / "bin", dados, tmp_path)
    return p, chamadas, dados, tmp_path / "logs"


def test_console_de_administrador_ganha_e_devolve_acesso(pg, monkeypatch):
    p, chamadas, dados, logs = pg
    monkeypatch.setattr(pl, "_sid_atual", lambda: "S-1-5-21-1-2-3-500")
    p.subir()
    assert chamadas[:3] == [
        ["icacls", str(dados), "/grant", "*S-1-5-21-1-2-3-500:(OI)(CI)F", "/T", "/C", "/Q"],
        ["icacls", str(logs), "/grant", "*S-1-5-21-1-2-3-500:(OI)(CI)F", "/T", "/C", "/Q"],
        ["pg_ctl", "start"],
    ]
    chamadas.clear()
    p.parar()
    assert chamadas == [
        ["pg_ctl", "stop"],
        ["icacls", str(dados), "/remove:g", "*S-1-5-21-1-2-3-500", "/T", "/C", "/Q"],
        ["icacls", str(logs), "/remove:g", "*S-1-5-21-1-2-3-500", "/T", "/C", "/Q"],
    ]
    chamadas.clear()
    p.parar()   # já devolvido: nada de novo
    assert chamadas == []


def test_servico_como_sistema_nao_mexe_nas_permissoes(pg, monkeypatch):
    p, chamadas, _, _ = pg
    for sid in (pl.SISTEMA, ""):   # serviço (SYSTEM) ou fora do Windows
        monkeypatch.setattr(pl, "_sid_atual", lambda s=sid: s)
        p.subir()
        p.parar()
        assert not [c for c in chamadas if c[0] == "icacls"]
        chamadas.clear()


def test_falha_ao_subir_devolve_o_acesso(pg, monkeypatch):
    p, chamadas, dados, logs = pg
    monkeypatch.setattr(pl, "_sid_atual", lambda: "S-1-5-21-9")
    monkeypatch.setattr(pl, "_rodar", lambda args, timeout=180, arquivo=None: subprocess.CompletedProcess(args, 1, "", ""))
    with pytest.raises(pl.ErroPostgres):
        p.subir()
    assert chamadas[-2:] == [["icacls", str(dados), "/remove:g", "*S-1-5-21-9", "/T", "/C", "/Q"],
                             ["icacls", str(logs), "/remove:g", "*S-1-5-21-9", "/T", "/C", "/Q"]]
