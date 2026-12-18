"""D7 — segurança da Central: verificação em duas etapas obrigatória e backup cifrado com restauração testada.

* quem ainda não cadastrou a verificação entra numa sessão que só serve para o cadastro (nenhuma tela abre);
* código do celular obrigatório depois; o mesmo código não vale duas vezes; código de recuperação vale uma vez;
* o administrador zera a verificação de quem perdeu o celular; operadores seguem a política da Central;
* backup: sem a senha não sai nada legível; cortado ou alterado é recusado; teste de restauração num banco
  temporário confere as linhas de cada tabela; a restauração pelo console devolve banco e certificados.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import zipfile

import pytest
from apoio_central import (  # noqa: F401
    SEGREDOS_MFA,
    _esperar,
    central,
    cweb,
    entrar,
    postgres,
)

from app.protocolo import totp

SENHA_BACKUP = "SenhaDoBackup2026!"


def _cliente(central):
    from fastapi.testclient import TestClient

    tc = TestClient(central["web"].criar_app(central["central"]), base_url="https://testserver")
    tc.__enter__()
    return tc


def test_verificacao_em_duas_etapas_obrigatoria(central, cweb):
    c = central["central"]
    assert cweb.post("/api/usuarios", json={"usuario": "leitora", "senha": "LeituraMfa2026", "papel": "leitura"}
                     ).status_code == 200
    tc = _cliente(central)
    r = tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026"})
    assert r.status_code == 200 and r.json()["cadastrar_mfa"] is True
    # sessão só para o cadastro: nenhuma tela da Central
    for rota in ("/api/painel", "/api/servidores", "/api/alertas", "/api/operador/cameras"):
        assert tc.get(rota).status_code == 403, rota
    eu = tc.get("/api/eu").json()
    assert eu["mfa_pendente"] is True and "permissoes" not in eu
    ini = tc.post("/api/eu/mfa/inicio").json()
    assert ini["uri"].startswith("otpauth://totp/") and "<svg" in ini["qr_svg"]
    assert tc.post("/api/eu/mfa/ativar", json={"codigo": "000000" if totp.codigo(ini["segredo"]) != "000000"
                                               else "111111"}).status_code == 400
    a = tc.post("/api/eu/mfa/ativar", json={"codigo": totp.codigo(ini["segredo"])})
    assert a.status_code == 200
    recuperacao = a.json()["codigos_recuperacao"]
    assert len(recuperacao) == 8 and len(set(recuperacao)) == 8
    assert tc.get("/api/painel").status_code == 200
    # já ativa: não dá para trocar o celular pela sessão (só um administrador zera)
    assert tc.post("/api/eu/mfa/inicio").status_code == 409
    tc.post("/api/logout")

    # segredo guardado cifrado no banco
    linha = c.banco.um("SELECT mfa_segredo FROM usuarios WHERE usuario = 'leitora'")
    assert linha["mfa_segredo"].startswith("c1.") and ini["segredo"] not in linha["mfa_segredo"]

    # próximo login: senha certa pede o código; código errado recusado
    r = tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026"})
    assert r.status_code == 200 and r.json() == {"ok": False, "mfa_codigo": True}
    assert tc.get("/api/painel").status_code == 401
    errado = "123456" if totp.codigo(ini["segredo"]) != "123456" else "654321"
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026", "codigo": errado}
                   ).status_code == 401
    # o código usado no cadastro já não vale (mesmo passo de 30 s); o do próximo passo vale uma vez só
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026",
                                       "codigo": totp.codigo(ini["segredo"])}).status_code == 401
    prox = totp.codigo(ini["segredo"], time.time() + 30)
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026", "codigo": prox}
                   ).status_code == 200
    assert tc.get("/api/painel").status_code == 200
    tc.post("/api/logout")
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026", "codigo": prox}
                   ).status_code == 401
    # código de recuperação: vale uma vez
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026",
                                       "codigo": recuperacao[0].upper()}).status_code == 200
    assert tc.get("/api/eu").json()["mfa_recuperacao_restantes"] == 7
    tc.post("/api/logout")
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026", "codigo": recuperacao[0]}
                   ).status_code == 401
    acoes = {o["acao"] for o in cweb.get("/api/operacoes").json()}
    assert {"verificação em duas etapas ativada", "login com código de recuperação"} <= acoes

    # perdeu o celular: o administrador zera, as sessões caem e a pessoa cadastra de novo
    assert tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026",
                                       "codigo": recuperacao[1]}).status_code == 200
    uid = next(u["id"] for u in cweb.get("/api/usuarios").json() if u["usuario"] == "leitora")
    assert next(u for u in cweb.get("/api/usuarios").json() if u["usuario"] == "leitora")["mfa_ativo"] is True
    assert cweb.post(f"/api/usuarios/{uid}/mfa/zerar").status_code == 200
    assert tc.get("/api/painel").status_code == 401
    r = tc.post("/api/login", json={"usuario": "leitora", "senha": "LeituraMfa2026"})
    assert r.json()["cadastrar_mfa"] is True
    seg = cweb.get("/api/seguranca").json()
    assert "leitora" in [u["usuario"] for u in seg["sem_mfa"]]
    tc.__exit__(None, None, None)


def test_politica_dos_operadores(central, cweb):
    assert cweb.post("/api/usuarios", json={"usuario": "op.mfa", "senha": "OperadorMfa2026", "papel": "operador",
                                            "permissoes": ["eventos"]}).status_code == 200
    tc = _cliente(central)
    assert tc.post("/api/login", json={"usuario": "op.mfa", "senha": "OperadorMfa2026"}).json()["cadastrar_mfa"]
    assert tc.get("/api/operador/cameras").status_code == 403
    # política: operadores sem verificação (administradores e leitura continuam obrigados)
    assert cweb.put("/api/seguranca/politica", json={"mfa_operadores": False}).json() == {"mfa_operadores": False}
    assert tc.get("/api/operador/cameras").status_code == 200
    assert tc.get("/api/eu").json()["mfa_pendente"] is False
    assert central["central"].seguranca.exige("admin") and central["central"].seguranca.exige("leitura")
    assert cweb.put("/api/seguranca/politica", json={"mfa_operadores": True}).status_code == 200
    assert tc.get("/api/operador/cameras").status_code == 403
    # quem não é administrador não mexe na segurança
    assert entrar(tc, "op.mfa", "OperadorMfa2026").status_code == 200
    assert tc.get("/api/seguranca").status_code == 403
    assert tc.put("/api/seguranca/politica", json={"mfa_operadores": False}).status_code == 403
    tc.__exit__(None, None, None)


def test_backup_cifrado_teste_e_restauracao(central, cweb, postgres, tmp_path):
    c = central["central"]
    sit = cweb.get("/api/seguranca").json()["backup"]
    assert sit["senha_definida"] is False and "senha" in sit["problema"].lower()
    assert cweb.post("/api/seguranca/backup").status_code == 400          # sem senha não faz
    assert cweb.put("/api/seguranca/backup", json={"senha": "curta"}).status_code == 400
    assert cweb.put("/api/seguranca/backup", json={"pasta": "relativa/x", "senha": SENHA_BACKUP}).status_code == 400
    pasta = tmp_path / "backups"
    r = cweb.put("/api/seguranca/backup", json={"ativo": True, "hora": "03:15", "manter": 2, "pasta": str(pasta),
                                                "senha": SENHA_BACKUP})
    assert r.status_code == 200 and r.json()["senha_definida"] is True
    assert SENHA_BACKUP not in c.config("backup")                         # guardada cifrada

    c.set_config("marca_do_teste", "valor-antes-do-backup")
    b = cweb.post("/api/seguranca/backup")
    assert b.status_code == 200, b.text
    nome = b.json()["nome"]
    arq = pasta / nome
    bruto = arq.read_bytes()
    assert bruto.startswith(b"VCBK1\n")
    for claro in (b"PGDMP", b"valor-antes-do-backup", b"BEGIN PRIVATE KEY", b"backup.json"):
        assert claro not in bruto
    assert not list(pasta.glob(".*"))                                     # nada de arquivo temporário sobrando

    # teste de restauração: num banco temporário, com as linhas conferidas
    t = cweb.post(f"/api/seguranca/backup/{nome}/testar", json={})
    assert t.status_code == 200 and t.json()["ok"] is True, t.json()
    assert [e["etapa"] for e in t.json()["etapas"]] == ["decifrar", "manifesto", "restaurar o banco",
                                                        "conferir as tabelas"]
    assert not c.banco.um("SELECT 1 AS x FROM pg_database WHERE datname LIKE 'visionia_teste_%%'")
    ruim = cweb.post(f"/api/seguranca/backup/{nome}/testar", json={"senha": "OutraSenha2026!!"}).json()
    assert ruim["ok"] is False and "senha" in ruim["etapas"][-1]["detalhe"].lower()
    assert cweb.get("/api/seguranca").json()["backup"]["teste"]["ok"] is False

    # cortado ou alterado: recusado
    from central.seguranca import ErroBackup, decifrar_arquivo, restaurar

    cortado = tmp_path / "cortado.vcbk"
    cortado.write_bytes(bruto[:-40])
    with pytest.raises(ErroBackup):
        decifrar_arquivo(cortado, tmp_path / "x.zip", SENHA_BACKUP)
    alterado = bytearray(bruto)
    alterado[len(alterado) // 2] ^= 0x01
    (tmp_path / "alterado.vcbk").write_bytes(bytes(alterado))
    with pytest.raises(ErroBackup):
        decifrar_arquivo(tmp_path / "alterado.vcbk", tmp_path / "y.zip", SENHA_BACKUP)
    decifrar_arquivo(arq, tmp_path / "ok.zip", SENHA_BACKUP)
    with zipfile.ZipFile(tmp_path / "ok.zip") as z:
        man = json.loads(z.read("backup.json"))
        assert set(man["certificados"]) == {f.name for f in c.ac.pasta.iterdir() if f.is_file()}
        assert "segredos.key" in man["certificados"] and len(man["certificados"]) >= 4
        assert man["tabelas"]["usuarios"] >= 1

    # baixar: o arquivo cifrado, registrado no histórico
    d = cweb.get(f"/api/seguranca/backup/{nome}")
    assert d.status_code == 200 and d.content == bruto
    assert cweb.get("/api/seguranca/backup/..%2Fcentral.env").status_code == 404

    # restauração pelo console num banco novo e numa pasta nova: tudo volta
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    base = {k: str(v) for k, v in conninfo_to_dict(postgres).items()}
    dsn_novo = make_conninfo(**{**base, "dbname": "visionia_restaurada"})
    certs = tmp_path / "nova" / "certificados"
    certs.parent.mkdir()
    (certs).mkdir()
    (certs / "lixo.txt").write_text("antes")
    man = restaurar(arq, SENHA_BACKUP, dsn_novo, certs)
    assert man["central"] == c.nome()
    for n in man["certificados"]:
        assert (certs / n).read_bytes() == (c.ac.pasta / n).read_bytes()
    assert not (certs / "lixo.txt").exists() and list((tmp_path / "nova").glob("certificados.antes-*"))
    import psycopg

    with psycopg.connect(dsn_novo) as con:
        assert con.execute("SELECT valor FROM config WHERE chave = 'marca_do_teste'").fetchone()[0] == \
            "valor-antes-do-backup"
        assert con.execute("SELECT count(*) FROM usuarios").fetchone()[0] == man["tabelas"]["usuarios"]
    with psycopg.connect(make_conninfo(**{**base, "dbname": "postgres"}), autocommit=True) as con:
        con.execute('DROP DATABASE "visionia_restaurada" WITH (FORCE)')

    # mantém só os 2 mais recentes
    time.sleep(1.1)
    cweb.post("/api/seguranca/backup")
    time.sleep(1.1)
    cweb.post("/api/seguranca/backup")
    assert len(list(pasta.glob("central-backup_*.vcbk"))) == 2 and not arq.exists()


def test_backup_automatico_no_horario(central, cweb, tmp_path):
    c = central["central"]
    cweb.put("/api/seguranca/backup", json={"ativo": True, "hora": "03:15", "manter": 5, "pasta": str(tmp_path),
                                            "senha": SENHA_BACKUP})
    c.set_config("backup_ultimo", json.dumps({"ok": True, "ts": time.time() - 3 * 86400}))
    c.seguranca.vigiar(dt.datetime.now().replace(hour=3, minute=10))  # noqa: DTZ005 — antes do horário: o de ontem já passou
    assert _esperar(lambda: list(tmp_path.glob("central-backup_*.vcbk")), 60)
    assert _esperar(lambda: not c.seguranca._em_andamento, 30)
    n = len(list(tmp_path.glob("central-backup_*.vcbk")))
    c.seguranca.vigiar(dt.datetime.now())  # noqa: DTZ005 — o último já é posterior ao horário mais recente: não repete
    time.sleep(1)
    assert len(list(tmp_path.glob("central-backup_*.vcbk"))) == n
    assert cweb.get("/api/seguranca").json()["backup"]["problema"] is None
    assert "admin" in SEGREDOS_MFA
