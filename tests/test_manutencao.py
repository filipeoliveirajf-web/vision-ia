"""Arquitetura Cliente/Servidor local (1.1): serviços vigiados, painel do servidor, backup verificado,
atualização offline assinada com reversão e pacote de suporte sem credenciais."""
import base64
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest

from conftest import ADMIN, login, new_user


# ================================================================== serviços vigiados
@pytest.fixture
def svc(monkeypatch, app_client):
    """Registro de serviços isolado: não mexe nos serviços reais do servidor de teste."""
    from app import servicos

    monkeypatch.setattr(servicos, "_services", {})
    monkeypatch.setattr(servicos, "_stop", None)
    return servicos


def _events(kind, title_part=""):
    from app import db

    return [e for e in db.query("SELECT * FROM events WHERE type = ? ORDER BY id", (kind,)) if title_part in e["title"]]


def _die(box):
    box["n"] = box.get("n", 0) + 1
    raise RuntimeError("quebrou de propósito")


def test_laco_que_morre_e_religado(svc):
    box = {}
    s = svc.register_loop("t_morre", "Laço de teste A", _die, (box,))
    s.thread.join(2)
    now = time.time()
    svc.check_all(now)
    assert s.restarts == 1 and s.state == "reiniciando"
    assert s.last_error.startswith("RuntimeError")
    s.thread.join(2)
    svc.check_all(now + 1)                      # ainda no tempo de espera: não religa de novo
    assert s.restarts == 1
    svc.check_all(now + 7)                      # passou a espera (5 s)
    assert s.restarts == 2 and box["n"] == 3     # 1ª execução + 2 religações


def test_desiste_depois_de_varias_falhas_e_avisa_uma_vez(svc):
    s = svc.register_loop("t_desiste", "Laço de teste B", _die, ({},))
    now = time.time()
    for i in range(8):
        s.thread.join(2)
        now += 125
        svc.check_all(now)
    assert s.state == "falhou" and s.give_up_until > now - 130
    assert len(_events("servico_falhou", "Laço de teste B")) == 1       # um alerta, não um por volta
    assert s.restarts == svc.MAX_FAST_RESTARTS
    # passado o tempo de desistência volta a tentar
    now += svc.GIVE_UP_SECONDS + 1
    s.thread.join(2)
    svc.check_all(now)
    assert s.restarts == svc.MAX_FAST_RESTARTS + 1


def test_laco_saudavel_nao_e_religado_e_travado_so_e_sinalizado(svc):
    stop = threading.Event()
    s = svc.register_loop("t_vivo", "Laço de teste C", lambda: stop.wait(30), (), stale_after=5)
    now = time.time()
    svc.check_all(now)
    assert s.state == "ok" and s.restarts == 0
    svc.check_all(now + 20)                     # sem sinal de vida há 20 s, mas a thread está viva
    assert s.state == "atencao" and "sem sinal" in s.detail and s.restarts == 0
    assert _events("servico_falhou", "Laço de teste C")
    s.beat()
    svc.check_all(time.time())
    assert s.state == "ok"
    assert _events("servico_recuperado", "Laço de teste C")
    stop.set()


def test_verificacao_critica_e_nao_critica(svc):
    state = {"ok": False}
    svc.register_probe("t_prova", "Prova crítica", lambda: (state["ok"], "detalhe"), critical=True)
    svc.register_probe("t_prova2", "Prova leve", lambda: (False, "só aviso"), critical=False)
    svc.check_all()
    svc.check_all()
    info = {x["name"]: x for x in svc.status()}
    assert info["t_prova"]["state"] == "falhou" and info["t_prova2"]["state"] == "atencao"
    assert len(_events("servico_falhou", "Prova crítica")) == 1
    assert not _events("servico_falhou", "Prova leve")             # não crítico não gera alerta
    state["ok"] = True
    svc.check_all()
    assert len(_events("servico_recuperado", "Prova crítica")) == 1
    s = svc.summary()
    assert s["total"] == 2 and s["com_problema"] == 1 and s["problemas"] == ["Prova leve"]


def test_probe_que_estoura_vira_falha(svc):
    def bad():
        raise ValueError("x")

    svc.register_probe("t_estoura", "Prova que estoura", bad, critical=True)
    svc.check_all()
    assert svc.status()[0]["state"] == "falhou"


def test_nao_religa_durante_o_desligamento(svc):
    stop = threading.Event()
    s = svc.register_loop("t_para", "Laço de teste D", _die, ({},))
    s.thread.join(2)
    svc._stop = stop
    stop.set()
    svc.check_all(time.time())
    assert s.restarts == 0 and s.state == "parado"


# ================================================================== atualização offline assinada
VERSION_NOVA = "99.0.0"


def make_pkg(key, files: dict, versao=VERSION_NOVA, minima="1.0.0", remover=(), tamper=None, notas="teste"):
    from app import atualizacao

    manifest = {"formato": atualizacao.FORMAT, "produto": "Vision IA", "versao": versao, "versao_minima": minima,
                "criado": "2026-01-01T00:00:00", "notas": notas,
                "arquivos": {p: atualizacao._sha(b) for p, b in files.items()}, "remover": list(remover)}
    sig = base64.b64encode(key.sign(atualizacao.SIGN_PREFIX + atualizacao.canonical(manifest))).decode()
    shown = tamper(manifest) if tamper else manifest
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(shown))
        z.writestr("assinatura.json", json.dumps({"assinatura": sig}))
        for p, b in files.items():
            z.writestr(f"payload/{p}", b)
    return buf.getvalue()


@pytest.fixture
def inst(tmp_path, monkeypatch, license_key):
    """Uma 'instalação' falsa numa pasta temporária."""
    from app import atualizacao

    root = tmp_path / "instalacao"
    (root / "app").mkdir(parents=True)
    (root / "web").mkdir()
    (root / "app" / "x.py").write_text("versao_antiga = 1\n")
    (root / "app" / "velho.py").write_text("sera removido\n")
    (root / "web" / "a.js").write_text("// antigo\n")
    monkeypatch.setattr(atualizacao, "ROOT", root)
    monkeypatch.setattr(atualizacao, "UPD_DIR", tmp_path / "atualizacoes")
    monkeypatch.setattr(atualizacao, "restart_requested", False)
    return root


def files_novos():
    return {"app/x.py": b"versao_nova = 2\n", "app/novo.py": b"# arquivo novo\n", "web/a.js": b"// novo\n"}


def test_pacote_valido_aplica_e_reverte(inst, license_key):
    from app import atualizacao as a

    pkg = make_pkg(license_key, files_novos(), remover=["app/velho.py"])
    meta = a.stage(pkg, by="admin")
    assert meta["versao"] == VERSION_NOVA and meta["assinatura"] == "válida" and meta["arquivos"] == 3 and meta["removidos"] == 1
    assert a.staged()[0]["id"] == meta["id"]
    feito = []
    r = a.apply(meta["id"], by="admin", backup=lambda note: feito.append(note) or {"name": "bk.zip"})
    assert r["reinicio_pendente"] and r["backup"] == "bk.zip" and "99.0.0" in feito[0]
    assert (inst / "app" / "x.py").read_text() == "versao_nova = 2\n"
    assert (inst / "app" / "novo.py").exists() and not (inst / "app" / "velho.py").exists()
    assert not list(inst.rglob("*.vupd-novo"))                      # sem restos de cópia temporária
    st = a.state()
    assert st["status"] == "aplicada" and st["para"] == VERSION_NOVA and a.can_rollback()
    # Uma segunda atualização não pode ser aplicada por cima enquanto esta espera o reinício
    meta2 = a.stage(make_pkg(license_key, files_novos(), versao="99.1.0"), by="admin")
    with pytest.raises(a.UpdateError, match="aguardando reinício"):
        a.apply(meta2["id"], by="admin")

    a.rollback(by="admin")
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    assert (inst / "app" / "velho.py").read_text() == "sera removido\n"        # o removido volta
    assert not (inst / "app" / "novo.py").exists()                            # o criado some
    assert (inst / "web" / "a.js").read_text() == "// antigo\n"
    assert a.state()["status"] == "revertida" and not a.can_rollback()
    assert [h["acao"] for h in a.history()][:2] == ["revertida", "aplicada"]
    with pytest.raises(a.UpdateError):
        a.rollback()                                                           # não reverte duas vezes


def test_assinatura_e_adulteracao(inst, license_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app import atualizacao as a

    # assinado por outra chave
    with pytest.raises(a.UpdateError, match="Assinatura inválida"):
        a.inspect(make_pkg(Ed25519PrivateKey.generate(), files_novos()))
    # manifesto alterado depois de assinar (muda a versão para parecer mais nova)
    with pytest.raises(a.UpdateError, match="Assinatura inválida"):
        a.inspect(make_pkg(license_key, files_novos(), tamper=lambda m: {**m, "versao": "100.0.0"}))
    # um arquivo do payload trocado
    good = make_pkg(license_key, files_novos())
    src = zipfile.ZipFile(io.BytesIO(good))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in src.namelist():
            z.writestr(n, b"print('malicioso')\n" if n == "payload/app/x.py" else src.read(n))
    with pytest.raises(a.UpdateError, match="adulterado"):
        a.inspect(buf.getvalue())
    # arquivo extra no payload que o manifesto não lista
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in src.namelist():
            z.writestr(n, src.read(n))
        z.writestr("payload/app/escondido.py", b"x=1")
    with pytest.raises(a.UpdateError, match="diferente do manifesto"):
        a.inspect(buf.getvalue())
    # lixo, zip vazio e arquivo que não é do produto
    with pytest.raises(a.UpdateError):
        a.inspect(b"isto nao e um zip")
    with pytest.raises(a.UpdateError, match="incompleto"):
        a.inspect(make_zip({"qualquer.txt": b"x"}))
    with pytest.raises(a.UpdateError, match="Assinatura inválida|ilegíveis|não é uma atualização"):
        a.inspect(make_zip({"manifest.json": b'{"formato":"outro"}', "assinatura.json": b'{"assinatura":"AAAA"}'}))
    assert not a.staged() and a.state() == {}                               # nada ficou guardado nem foi alterado


def make_zip(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, b in entries.items():
            z.writestr(n, b)
    return buf.getvalue()


@pytest.mark.parametrize("path", ["../fora.py", "app/../../fora.py", "/etc/passwd", "C:/Windows/x.py", "app\\x.py", "data/vms.db",
                                  "app/programa.exe", "app/lib.dll", "app/", "", "app//x.py", "./app/x.py", "installer/x.py",
                                  "app/x.py\x00.txt", "ffmpeg/ffmpeg.exe"])
def test_caminhos_perigosos_sao_recusados(path, inst, license_key):
    from app import atualizacao as a

    with pytest.raises(a.UpdateError):
        a.safe_path(path)
    # mesmo assinado corretamente, o pacote com esse caminho é recusado
    pkg = make_pkg(license_key, {path: b"x"}) if path else None
    if pkg:
        with pytest.raises(a.UpdateError):
            a.inspect(pkg)


def test_caminhos_permitidos():
    from app import atualizacao as a

    for ok in ("app/main.py", "web/app.js", "docs/OPERACAO.md", "scripts/x.py", "vision_ia.py", "models/yolo.onnx", "web/img/logo.png"):
        assert a.safe_path(ok) == ok


def test_regras_de_versao(inst, license_key, monkeypatch):
    from app import atualizacao as a, config

    atual = config.VERSION
    with pytest.raises(a.UpdateError, match="não é mais nova"):
        a.inspect(make_pkg(license_key, files_novos(), versao=atual))
    with pytest.raises(a.UpdateError, match="não é mais nova"):
        a.inspect(make_pkg(license_key, files_novos(), versao="0.5.0"))
    assert a.inspect(make_pkg(license_key, files_novos(), versao="0.5.0"), allow_older=True)["mais_antiga"] is True
    with pytest.raises(a.UpdateError, match="exige a versão"):
        a.inspect(make_pkg(license_key, files_novos(), minima="98.0.0"))
    with pytest.raises(a.UpdateError, match="Versão inválida"):
        a.inspect(make_pkg(license_key, files_novos(), versao="abc"))
    assert a.parse_version("1.10.0") > a.parse_version("1.9.9")             # comparação numérica, não de texto


def test_falha_no_meio_nao_deixa_instalacao_pela_metade(inst, license_key, monkeypatch):
    from app import atualizacao as a

    meta = a.stage(make_pkg(license_key, files_novos(), remover=["app/velho.py"]))
    real = a._write_atomic
    n = {"i": 0}

    def quebra(dest, body):
        n["i"] += 1
        if n["i"] == 2:
            raise OSError("disco cheio")
        real(dest, body)

    monkeypatch.setattr(a, "_write_atomic", quebra)
    with pytest.raises(a.UpdateError, match="Nada foi alterado"):
        a.apply(meta["id"])
    monkeypatch.undo()
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    assert (inst / "web" / "a.js").read_text() == "// antigo\n"
    assert (inst / "app" / "velho.py").exists() and not (inst / "app" / "novo.py").exists()
    assert a.state().get("status") != "aplicada"


def test_sem_backup_nao_atualiza(inst, license_key):
    from app import atualizacao as a

    meta = a.stage(make_pkg(license_key, files_novos()))

    def falha(note):
        raise RuntimeError("sem espaço")

    with pytest.raises(a.UpdateError, match="backup"):
        a.apply(meta["id"], backup=falha)
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    assert a.state() == {}


def test_pacote_trocado_no_disco_e_pego_ao_aplicar(inst, license_key):
    from app import atualizacao as a

    meta = a.stage(make_pkg(license_key, files_novos()))
    pkg = a.UPD_DIR / "pendentes" / f"{meta['id']}.vupd"
    raw = bytearray(pkg.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    pkg.write_bytes(bytes(raw))
    with pytest.raises(a.UpdateError):
        a.apply(meta["id"])
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    with pytest.raises(a.UpdateError, match="Identificador"):
        a.apply("../../etc/passwd")
    with pytest.raises(a.UpdateError, match="Identificador"):
        a.discard("../x")


def test_reversao_automatica_pelo_supervisor(inst, license_key, tmp_path):
    import vision_ia
    from app import atualizacao as a

    meta = a.stage(make_pkg(license_key, files_novos(), remover=["app/velho.py"]))
    a.apply(meta["id"], by="admin")
    data = a.UPD_DIR.parent
    assert vision_ia.auto_rollback(data, inst, 75, 3) is None              # reinício pedido não é falha
    assert vision_ia.auto_rollback(data, inst, 0, 3) is None               # encerramento normal
    assert vision_ia.auto_rollback(data, inst, 1, 5) is None               # 1ª queda: ainda espera
    assert a.state()["falhas"] == 1 and (inst / "app" / "x.py").read_text() == "versao_nova = 2\n"
    msg = vision_ia.auto_rollback(data, inst, 1, 4)                        # 2ª queda: volta
    assert msg and VERSION_NOVA in msg
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    assert (inst / "app" / "velho.py").exists() and not (inst / "app" / "novo.py").exists()
    st = a.state()
    assert st["status"] == "revertida_automaticamente" and a.history()[0]["acao"] == "revertida automaticamente"
    assert vision_ia.auto_rollback(data, inst, 1, 4) is None               # já revertida: não repete
    # o servidor, ao subir de novo, avisa uma vez
    a.worker_started()
    assert len(_events("atualizacao_revertida")) >= 1
    n = len(_events("atualizacao_revertida"))
    a.worker_started()
    assert len(_events("atualizacao_revertida")) == n


def test_queda_tardia_ou_confirmada_nao_reverte(inst, license_key):
    import vision_ia
    from app import atualizacao as a

    meta = a.stage(make_pkg(license_key, files_novos()))
    a.apply(meta["id"])
    data = a.UPD_DIR.parent
    for _ in range(3):                                                      # caiu depois de muito tempo de uso: é outro problema
        assert vision_ia.auto_rollback(data, inst, 1, 3600) is None
    assert (inst / "app" / "x.py").read_text() == "versao_nova = 2\n"
    a.confirm()
    assert a.state()["status"] == "confirmada" and a.can_rollback()         # ainda dá para reverter manualmente
    for _ in range(3):
        assert vision_ia.auto_rollback(data, inst, 1, 3) is None
    assert (inst / "app" / "x.py").read_text() == "versao_nova = 2\n"


def test_confirmacao_apos_subir(inst, license_key, monkeypatch):
    from app import atualizacao as a, config

    meta = a.stage(make_pkg(license_key, files_novos()))
    a.apply(meta["id"])
    timers = []
    monkeypatch.setattr(a.threading, "Timer", lambda t, fn: timers.append((t, fn)) or type("T", (), {"start": lambda s: None, "daemon": False})())
    st = a.state()
    st["para"] = config.VERSION                     # como se o servidor novo já estivesse rodando
    a._save_state(st)
    a.worker_started()
    assert not a.state()["reinicio_pendente"] and timers and timers[0][0] == a.CONFIRM_AFTER
    timers[0][1]()
    assert a.state()["status"] == "confirmada"


def test_ferramenta_do_fornecedor_gera_pacote_que_o_servidor_aceita(inst, license_key, tmp_path, monkeypatch):
    """Roda o script de verdade, com a chave de teste, e confere o pacote com o mesmo código do servidor."""
    import importlib.util

    from cryptography.hazmat.primitives import serialization

    from app import atualizacao as a, config

    pem = tmp_path / "priv.pem"
    pem.write_bytes(license_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
    spec = importlib.util.spec_from_file_location("forn", Path(config.ROOT) / "scripts" / "fornecedor_gerar_atualizacao.py")
    forn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(forn)
    monkeypatch.setattr(forn, "ROOT", Path(config.ROOT))
    out = tmp_path / "pac.vupd"
    monkeypatch.setattr("sys.argv", ["x", "--chave", str(pem), "--saida", str(out), "--versao", "99.2.0", "--notas", "n"])
    forn.main()
    info = a.inspect(out.read_bytes())
    assert info["versao"] == "99.2.0" and info["arquivos"] > 50
    names = zipfile.ZipFile(out).namelist()
    assert "payload/app/main.py" in names and "payload/vision_ia.py" in names
    assert not any(n.endswith((".pyc", ".pem")) or "LICENCIAMENTO_FORNECEDOR" in n or "licencas.py" in n or "fornecedor_gerar" in n
                   for n in names)
    assert not any("chave_privada" in n or "secret.key" in n for n in names)
    assert not any("docs/historico/" in n or "MONTAGEM_E_PUBLICACAO" in n for n in names)   # guias internos ficam fora
    # Sem --minima: só instalações com o runtime atual (Python e bibliotecas) aceitam o pacote
    assert json.loads(zipfile.ZipFile(out).read("manifest.json"))["versao_minima"] == config.RUNTIME_DESDE
    # --minima anterior ao runtime atual é recusada (essas instalações precisam do instalador completo)
    monkeypatch.setattr("sys.argv", ["x", "--chave", str(pem), "--saida", str(tmp_path / "b.vupd"), "--minima", "1.2.0"])
    with pytest.raises(SystemExit, match="instalador completo"):
        forn.main()
    assert not (tmp_path / "b.vupd").exists()
    monkeypatch.setattr("sys.argv", ["x", "--chave", str(pem), "--saida", str(tmp_path / "c.vupd"), "--minima", "1.2.0",
                                     "--aceitar-runtime-antigo"])
    forn.main()
    assert json.loads(zipfile.ZipFile(tmp_path / "c.vupd").read("manifest.json"))["versao_minima"] == "1.2.0"


# ================================================================== API: painel, atualização, backup, suporte
@pytest.fixture(scope="module")
def mm(app_client, full_license):
    login(app_client, *ADMIN)
    new_user(app_client, "op_manut", "operador")
    new_user(app_client, "sup_manut", "supervisor")
    return True


def test_painel_do_servidor(app_client, mm):
    login(app_client, *ADMIN)
    r = app_client.get("/api/servidor/painel")
    assert r.status_code == 200, r.text
    d = r.json()
    nomes = {s["name"] for s in d["servicos"]}
    assert {"gravacao", "saude", "backup", "descoberta", "banco", "armazenamento", "cameras", "ia", "veiculos"} <= nomes
    assert d["resumo_servicos"]["total"] == len(d["servicos"])
    banco = next(s for s in d["servicos"] if s["name"] == "banco")
    assert banco["state"] == "ok" and "ms" in banco["detail"]
    assert d["rede"]["porta"] and isinstance(d["rede"]["enderecos"], list) and "api" in d["rede"]
    assert d["rede"]["https"] in (True, False) and d["rede"]["painel_em_tempo_real"] >= 0
    assert isinstance(d["estacoes"], list) and isinstance(d["alertas"], list)
    assert d["backup"]["config"]["hora"] and d["versao"] and d["uptime"] >= 0
    assert d["atualizacao"]["estado"] is None or isinstance(d["atualizacao"]["estado"], str)
    s = app_client.get("/api/servidor/painel", headers={})
    assert s.status_code == 200
    login(app_client, "sup_manut", "Senha2026ok")
    assert app_client.get("/api/servidor/painel").status_code == 200           # supervisor vê o painel
    login(app_client, "op_manut", "Senha2026ok")
    assert app_client.get("/api/servidor/painel").status_code == 403           # operador não
    app_client.cookies.clear()
    assert app_client.get("/api/servidor/painel").status_code == 401


def test_painel_mostra_estacao_e_alerta_tecnico(app_client, mm):
    from app import events

    login(app_client, *ADMIN)
    app_client.post("/api/clients/ping", json={"station": "Estacao-Teste-Manut", "window": "w1"})
    events.record(None, "servico_falhou", "Serviço interno com problema: Teste do painel", {"servico": "x"})
    d = app_client.get("/api/servidor/painel").json()
    assert any(e["station"] == "Estacao-Teste-Manut" for e in d["estacoes"]), d["estacoes"]
    assert any("Teste do painel" in a["title"] for a in d["alertas"])


def test_so_superadmin_mexe_na_manutencao(app_client, mm):
    login(app_client, "sup_manut", "Senha2026ok")
    for method, url in [("get", "/api/atualizacao"), ("post", "/api/atualizacao/reverter"), ("post", "/api/atualizacao/reiniciar"),
                        ("get", "/api/backup/config"), ("post", "/api/backup/agora"), ("post", "/api/suporte/pacote"),
                        ("delete", "/api/atualizacao/123-abcdef0123")]:
        r = getattr(app_client, method)(url)
        assert r.status_code == 403, (url, r.status_code)
    r = app_client.post("/api/atualizacao/pacote", files={"file": ("x.vupd", b"x")})
    assert r.status_code == 403
    login(app_client, "op_manut", "Senha2026ok")
    assert app_client.post("/api/suporte/pacote").status_code == 403


def test_api_atualizacao_ponta_a_ponta(app_client, mm, inst, license_key, monkeypatch):
    from app import atualizacao as a

    login(app_client, *ADMIN)
    reinicios = []
    monkeypatch.setattr(a, "request_restart", lambda *x, **k: reinicios.append(1))
    # pacote inválido
    r = app_client.post("/api/atualizacao/pacote", files={"file": ("x.vupd", b"lixo")})
    assert r.status_code == 400 and "zip" in r.json()["detail"]
    # pacote válido
    pkg = make_pkg(license_key, files_novos())
    r = app_client.post("/api/atualizacao/pacote", files={"file": ("x.vupd", pkg)})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    v = app_client.get("/api/atualizacao").json()
    assert v["pacotes"][0]["id"] == pid and v["versao"] and not v["pode_reverter"]
    r = app_client.post(f"/api/atualizacao/{pid}/aplicar")
    assert r.status_code == 200, r.text
    assert r.json()["backup"] and r.json()["pode_reverter"]
    assert (inst / "app" / "x.py").read_text() == "versao_nova = 2\n"
    r = app_client.post("/api/atualizacao/reiniciar")
    assert r.status_code == 200 and reinicios == [1]
    r = app_client.post("/api/atualizacao/reverter")
    assert r.status_code == 200 and r.json()["estado"]["status"] == "revertida"
    assert (inst / "app" / "x.py").read_text() == "versao_antiga = 1\n"
    assert app_client.post("/api/atualizacao/reverter").status_code == 400
    # descartar um pacote guardado
    pid2 = app_client.post("/api/atualizacao/pacote", files={"file": ("y.vupd", make_pkg(license_key, files_novos(), versao="99.5.0"))}).json()["id"]
    assert app_client.delete(f"/api/atualizacao/{pid2}").status_code == 200
    assert app_client.post(f"/api/atualizacao/{pid2}/aplicar").status_code == 400
    # auditoria
    rows = app_client.get("/api/audit?limit=60").json()["rows"]
    acoes = {x["action"] for x in rows}
    assert {"atualizacao_conferida", "atualizacao_aplicada", "atualizacao_revertida", "atualizacao_recusada",
            "servidor_reiniciado"} <= acoes


# ------------------------------------------------------------------ backup
def test_backup_agora_verifica_e_registra(app_client, mm):
    login(app_client, *ADMIN)
    r = app_client.post("/api/backup/agora")
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["ultimo"]["ok"] and st["ultimo"]["verificado"] and st["problema"] is None
    name = st["ultimo"]["name"]
    v = app_client.post(f"/api/backups/{name}/verificar").json()
    assert v["ok"] and v["usuarios"] >= 1 and v["chave_incluida"] and v["tabelas"] > 5
    assert app_client.post("/api/backups/nao-existe.zip/verificar").status_code == 404
    assert app_client.post("/api/backups/..%2F..%2Fvms.db/verificar").status_code in (404, 422)


def test_verificacao_pega_backup_ruim(tmp_path):
    from app import manutencao

    ruim = tmp_path / "a.zip"
    ruim.write_bytes(b"nao e zip")
    assert not manutencao.verify_backup(ruim)["ok"]
    sem_banco = tmp_path / "b.zip"
    sem_banco.write_bytes(make_zip({"outro.txt": b"x"}))
    assert "vms.db" in manutencao.verify_backup(sem_banco)["erro"]
    db_ruim = tmp_path / "c.zip"
    db_ruim.write_bytes(make_zip({"vms.db": b"SQLite format 3\x00" + b"\x00" * 200}))
    assert not manutencao.verify_backup(db_ruim)["ok"]
    from app import api_operacao

    real = api_operacao.BACKUP_DIR
    ultimo = sorted(real.glob("vision-ia-backup_*.zip"))[-1]
    cortado = tmp_path / "d.zip"
    cortado.write_bytes(ultimo.read_bytes()[:-60])                 # zip truncado
    assert not manutencao.verify_backup(cortado)["ok"]


def test_backup_config_destino_e_validacao(app_client, mm, tmp_path):
    login(app_client, *ADMIN)
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "25:99", "manter": 5, "destino": ""}).status_code == 422
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "02:15", "manter": 0, "destino": ""}).status_code == 422
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "02:15", "manter": 5, "destino": "pasta/relativa"}).status_code == 422
    # destino que não dá para gravar (um arquivo no lugar da pasta)
    arq = tmp_path / "arquivo"
    arq.write_text("x")
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "02:15", "manter": 5, "destino": str(arq / "sub")}).status_code == 422
    dest = tmp_path / "copia"
    r = app_client.put("/api/backup/config", json={"ativo": True, "hora": "02:15", "manter": 3, "destino": str(dest)})
    assert r.status_code == 200 and r.json()["config"]["hora"] == "02:15"
    r = app_client.post("/api/backup/agora")
    assert r.status_code == 200 and r.json()["ultimo"]["copiado_para"] == str(dest)
    assert len(list(dest.glob("vision-ia-backup_*.zip"))) == 1
    for _ in range(4):
        time.sleep(1.1)
        app_client.post("/api/backup/agora")
    assert len(list(dest.glob("vision-ia-backup_*.zip"))) == 3                       # retenção respeitada na cópia
    from app import api_operacao

    assert len(list(api_operacao.BACKUP_DIR.glob("vision-ia-backup_*.zip"))) <= 3
    app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": ""})


def test_backup_que_falha_avisa(app_client, mm, monkeypatch):
    from app import api_operacao

    login(app_client, *ADMIN)
    antes = len(_events("backup_falhou"))

    def quebra(note="", keep=14):
        raise OSError("pasta de backup cheia")

    monkeypatch.setattr(api_operacao, "make_backup", quebra)
    r = app_client.post("/api/backup/agora")
    assert r.status_code == 500 and "cheia" in r.json()["detail"]
    assert len(_events("backup_falhou")) == antes + 1
    st = app_client.get("/api/backup/config").json()
    assert not st["ultimo"]["ok"] and "falhou" in st["problema"]
    d = app_client.get("/api/servidor/painel").json()
    assert any(x["type"] == "backup_falhou" for x in d["alertas"])


def test_backup_desligado_ou_antigo_aparece_como_problema(app_client, mm):
    from app import manutencao

    login(app_client, *ADMIN)
    app_client.post("/api/backup/agora")
    manutencao._set(manutencao.BACKUP_LAST, {"ts": time.time() - 50 * 3600, "ok": True, "name": "x.zip"})
    assert "horas" in app_client.get("/api/backup/config").json()["problema"]
    app_client.put("/api/backup/config", json={"ativo": False, "hora": "03:30", "manter": 14, "destino": ""})
    assert "desligado" in app_client.get("/api/backup/config").json()["problema"]
    app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": ""})
    app_client.post("/api/backup/agora")


# ------------------------------------------------------------------ pacote de suporte
SEGREDOS = ["SuperSenhaDaCamera777", "Hunter2xyzSecreto", "tokenDeAcessoQueNaoPodeVazar", "ABC1D23", "joao.silva@empresa.com.br",
            "123.456.789-09", "VALOR-SECRETO-DA-CONFIGURACAO", "ChaveApiMuitoSecreta9988"]


def test_redacao():
    from app.manutencao import redact, sanitize_url

    texto = ("rtsp://admin:SuperSenhaDaCamera777@192.168.0.10/stream?token=xyz123 password=Hunter2xyzSecreto senha: abc123 "
             "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123 Cookie: sessao=zzzz1234 api_key=ChaveApiMuitoSecreta9988 "
             'placa ABC1D23 e BRA-2E19 cpf 123.456.789-09 mail joao.silva@empresa.com.br enc.v1.QUJDREVGR0g= '
             '{"password": "outra-senha-qualquer", "token": "t0k3n"} ' + "A" * 60)
    out = redact(texto)
    for s in SEGREDOS + ["abc123 ", "xyz123", "abcdefghijklmnopqrstuvwxyz0123", "zzzz1234", "BRA-2E19", "outra-senha-qualquer", "t0k3n",
                         "QUJDREVGR0g="]:
        assert s not in out, (s, out)
    assert "192.168.0.10" in out and "rtsp://" in out                       # o que ajuda no suporte continua
    assert sanitize_url("rtsp://admin:senha@10.0.0.5:554/cam/1?user=a&password=b") == "rtsp://10.0.0.5:554/cam/1"
    assert sanitize_url(None) == ""
    # texto comum não é destruído
    assert redact("Câmera 3 ficou offline às 10:32 (latência 120 ms)") == "Câmera 3 ficou offline às 10:32 (latência 120 ms)"


def test_pacote_de_suporte_nao_vaza_credenciais(app_client, mm, tmp_path, monkeypatch):
    from app import config, db, manutencao

    manifesto = tmp_path / "MANIFESTO.txt"
    manifesto.write_text("Vision IA Servidor 9.9.9\r\nPython: 3.13.17\r\n", encoding="utf-8")
    monkeypatch.setattr(manutencao, "_manifest_path", lambda: manifesto)
    login(app_client, *ADMIN)
    r = app_client.post("/api/cameras", json={"name": "Camera Suporte", "main_url": "rtsp://192.0.2.88/x", "record": False,
                                              "username": "admin", "password": "SuperSenhaDaCamera777"})
    assert r.status_code == 200, r.text
    db.execute("UPDATE cameras SET main_url = ? WHERE id = ?",
               ("rtsp://admin:SuperSenhaDaCamera777@192.0.2.88/x?token=tokenDeAcessoQueNaoPodeVazar", r.json()["id"]))
    db.execute("INSERT INTO settings (key, value) VALUES ('teste:segredo', 'VALOR-SECRETO-DA-CONFIGURACAO') "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    log = config.LOGS_DIR / "vision-ia.log"
    log.write_text("2026-01-01 INFO conexao rtsp://admin:SuperSenhaDaCamera777@192.0.2.88/x senha=Hunter2xyzSecreto\n"
                   "Authorization: Bearer tokenDeAcessoQueNaoPodeVazar placa ABC1D23 dono joao.silva@empresa.com.br "
                   "cpf 123.456.789-09 api_key=ChaveApiMuitoSecreta9988\n" + "linha normal de log\n" * 5, encoding="utf-8")
    manutencao.STARTED  # noqa: B018
    r = app_client.post("/api/suporte/pacote")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "vision-ia-suporte_" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    nomes = z.namelist()
    for esperado in ("LEIA-ME.txt", "sistema.json", "servicos.json", "hardware.json", "licenca.json", "banco.json", "cameras.json",
                     "configuracao.json", "atualizacao.json", "logs/vision-ia.log"):
        assert esperado in nomes, nomes
    assert not any(n.endswith((".db", ".key", ".jpg", ".mp4", ".vlic", ".pem")) for n in nomes)
    assert b"Vision IA Servidor 9.9.9" in z.read("MANIFESTO.txt")              # versões exatas da instalação
    assert "onnxruntime" in json.loads(z.read("sistema.json"))["pacotes"]
    tudo = b"".join(z.read(n) for n in nomes).decode("utf-8", "replace")
    for s in SEGREDOS:
        assert s not in tudo, f"vazou: {s}"
    chave = (config.DATA_DIR / "secret.key")
    if chave.exists():
        assert chave.read_bytes().strip().decode("latin-1") not in tudo
    cams = json.loads(z.read("cameras.json"))
    c = next(x for x in cams if x["nome"] == "Camera Suporte")
    assert c["principal"] == "rtsp://192.0.2.88/x"
    assert "linha normal de log" in z.read("logs/vision-ia.log").decode()
    assert "teste:segredo" in z.read("configuracoes_chaves.json").decode()           # só o nome da chave
    banco = json.loads(z.read("banco.json"))
    assert banco["tabelas"]["users"] >= 1
    rows = app_client.get("/api/audit?limit=20").json()["rows"]
    assert any(x["action"] == "suporte_pacote" for x in rows)


def test_painel_e_rotas_novas_na_interface(app_client, mm):
    login(app_client, *ADMIN)
    html = app_client.get("/").text
    assert "manutencao.js" in html


# ------------------------------------------------------------------ teste de restauração (Etapa 7)
def _zip_alterado(src: Path, dst: Path, troca: dict):
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as b:
        for n in a.namelist():
            b.writestr(n, troca[n](a.read(n)) if n in troca else a.read(n))


def test_teste_de_restauracao_ponta_a_ponta(app_client, mm):
    """Backup com senha e câmera com senha cifrada: restaura em pasta temporária e confere tudo, sem tocar nos dados."""
    from app import api_operacao, config, db, manutencao

    login(app_client, *ADMIN)
    cam = app_client.post("/api/cameras", json={"name": "Cam restauração", "record": False,
                                                 "main_url": "rtsp://admin:Segr3do@192.0.2.77:554/x"})
    assert cam.status_code == 200, cam.text
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": "",
                                                       "senha": "SenhaBackup2026"}).status_code == 200
    from app.face import cripto

    cripto._load()                                  # garante as chaves do cadastro facial (face_keys.json)
    try:
        name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
        with zipfile.ZipFile(api_operacao.BACKUP_DIR / name) as z:
            meta = json.loads(z.read("backup.json"))
            assert "secret.key.enc" in z.namelist() and meta["tabelas"]["cameras"] >= 1
            # D7: com senha, o banco também vai cifrado (nada do SQLite legível dentro do zip)
            assert api_operacao.BANCO_CIFRADO in z.namelist() and "vms.db" not in z.namelist() and meta["banco_cifrado"]
            assert z.read(api_operacao.BANCO_CIFRADO).startswith(api_operacao.BANCO_MAGICO)
        bruto = (api_operacao.BACKUP_DIR / name).read_bytes()
        assert b"SQLite format 3" not in bruto and b"Cam restaura" not in bruto
        v = manutencao.verify_backup(api_operacao.BACKUP_DIR / name)
        assert v["ok"] and v["banco_cifrado"] and v["tabelas"] >= 1, v
        antes = db.one("SELECT COUNT(*) AS n FROM cameras")["n"]
        r = app_client.post(f"/api/backups/{name}/testar-restauracao")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["ok"], d
        nomes = {c["nome"]: c for c in d["verificacoes"]}
        assert {"Integridade completa do banco", "Linhas de cada tabela", "Migrações desta versão", "Chave de cifragem",
                "Contratos dos clientes", "Licença", "Fotos do cadastro facial"} <= set(nomes)
        assert nomes["Chave de cifragem"]["ok"] and not nomes["Chave de cifragem"]["detalhe"].startswith("0 ")
        assert nomes["Licença"]["ok"] and nomes["Linhas de cada tabela"]["ok"] and nomes["Chaves do cadastro facial"]["ok"]
        # dados em uso intactos e nada sobrando na pasta de dados
        assert db.one("SELECT COUNT(*) AS n FROM cameras")["n"] == antes
        assert not list(config.DATA_DIR.glob(".restauracao-teste-*"))
        st = app_client.get("/api/backup/config").json()
        assert st["restauracao_teste"]["ok"] and st["restauracao_problema"] is None
        # "Fazer backup agora" com o teste de restauração em seguida (o mesmo backup recém-feito)
        r = app_client.post("/api/backup/agora?testar=1")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["teste_restauracao"]["ok"] and d["teste_restauracao"]["arquivo"] == d["ultimo"]["name"]
        assert d["ultimo"]["restauracao_teste"] is True
        assert app_client.get("/api/backup/config").json()["restauracao_teste"]["ok"]
        st = app_client.get("/api/backup/config").json()
        # sem teste bem-sucedido há mais de 35 dias: aviso
        manutencao._set(manutencao.DRILL_KEY, {**st["restauracao_teste"], "ultimo_ok_ts": time.time() - 40 * 86400})
        assert "40 dias" in app_client.get("/api/backup/config").json()["restauracao_problema"]
        # só o superadministrador; caminho fora da pasta de backups é recusado
        assert app_client.post("/api/backups/nao-existe.zip/testar-restauracao").status_code == 404
        login(app_client, "sup_manut", "Senha2026ok")
        assert app_client.post(f"/api/backups/{name}/testar-restauracao").status_code == 403
    finally:
        login(app_client, *ADMIN)
        app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": "", "senha": ""})
        app_client.delete(f"/api/cameras/{cam.json()['id']}")


def test_teste_de_restauracao_pega_chave_trocada_e_linhas_faltando(app_client, mm, tmp_path):
    import os

    from app import api_operacao, manutencao

    login(app_client, *ADMIN)
    cam = app_client.post("/api/cameras", json={"name": "Cam chave trocada", "record": False,
                                                 "main_url": "rtsp://admin:Outr4@192.0.2.78:554/x"}).json()
    try:
        from app.face import cripto

        cripto._load()
        name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
        src = api_operacao.BACKUP_DIR / name
        antes = len(_events("restauracao_falhou"))
        chave = tmp_path / "chave.zip"
        _zip_alterado(src, chave, {"secret.key": lambda b: os.urandom(32)})
        d = manutencao.restore_drill(chave)
        falhas = {c["nome"] for c in d["verificacoes"] if c["ok"] is False}
        assert not d["ok"] and "Chave de cifragem" in falhas
        assert "Chaves do cadastro facial" in falhas
        assert len(_events("restauracao_falhou")) == antes + 1
        assert "falhou" in app_client.get("/api/backup/config").json()["restauracao_problema"]

        def mais_um_usuario(b):
            meta = json.loads(b)
            meta["tabelas"]["users"] += 1
            return json.dumps(meta).encode()

        linhas = tmp_path / "linhas.zip"
        _zip_alterado(src, linhas, {"backup.json": mais_um_usuario})
        d = manutencao.restore_drill(linhas)
        assert not d["ok"] and "users" in next(c for c in d["verificacoes"] if c["nome"] == "Linhas de cada tabela")["detalhe"]
        assert not manutencao.restore_drill(tmp_path / "nao-existe.zip")["ok"]
        assert manutencao.restore_drill(src)["ok"]                    # o original continua bom
    finally:
        app_client.delete(f"/api/cameras/{cam['id']}")


def test_backup_automatico_testa_a_restauracao_uma_vez_por_semana(app_client, mm):
    from app import manutencao

    manutencao._set(manutencao.DRILL_KEY, {})
    r = manutencao.run_scheduled_backup("automático")
    assert r["ok"] and r["restauracao_teste"] is True
    r = manutencao.run_scheduled_backup("automático")
    assert r["ok"] and "restauracao_teste" not in r                  # já testado nesta semana
    assert "restauracao_teste" not in manutencao.run_scheduled_backup("manual por admin")


def test_restauracao_pelo_terminal_continua_igual(app_client, mm, tmp_path, monkeypatch):
    """A restauração real (serviço parado) usa as mesmas funções do teste: grava banco, chave, licença e fotos."""
    from app import api_operacao, config

    login(app_client, *ADMIN)
    name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
    src = api_operacao.BACKUP_DIR / name
    dados = tmp_path / "dados"
    dados.mkdir()
    (dados / "vms.db").write_bytes(b"banco antigo")
    monkeypatch.setattr(config, "DATA_DIR", dados)
    monkeypatch.setattr(config, "DB_PATH", dados / "vms.db")
    monkeypatch.setattr(config, "FACES_DIR", dados / "faces")
    msg = api_operacao.restore(str(src))
    assert "restaurado" in msg
    assert (dados / "secret.key").exists() and (dados / "licenca.vlic").exists()
    assert (dados / "vms.db").read_bytes()[:15] == b"SQLite format 3"
    assert [p.read_bytes() for p in dados.glob("vms.antes-da-restauracao_*.db")] == [b"banco antigo"]


def test_restauracao_pelo_terminal_com_banco_cifrado(app_client, mm, tmp_path, monkeypatch):
    """D7: backup com senha leva o banco cifrado; a restauração pede a senha e recusa a errada sem tocar nos dados."""
    from app import api_operacao, config

    login(app_client, *ADMIN)
    assert app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": "",
                                                       "senha": "SenhaBackup2026"}).status_code == 200
    try:
        name = app_client.post("/api/backup/agora").json()["ultimo"]["name"]
    finally:
        app_client.put("/api/backup/config", json={"ativo": True, "hora": "03:30", "manter": 14, "destino": "", "senha": ""})
    src = api_operacao.BACKUP_DIR / name
    with zipfile.ZipFile(src) as z:
        assert "vms.db" not in z.namelist() and api_operacao.BANCO_CIFRADO in z.namelist()
    dados = tmp_path / "dados"
    dados.mkdir()
    (dados / "vms.db").write_bytes(b"banco antigo")
    monkeypatch.setattr(config, "DATA_DIR", dados)
    monkeypatch.setattr(config, "DB_PATH", dados / "vms.db")
    monkeypatch.setattr(config, "FACES_DIR", dados / "faces")
    with pytest.raises(SystemExit, match="senha"):
        api_operacao.restore(str(src), "SenhaErrada2026")
    assert (dados / "vms.db").read_bytes() == b"banco antigo"
    msg = api_operacao.restore(str(src), "SenhaBackup2026")
    assert "restaurado" in msg
    assert (dados / "vms.db").read_bytes()[:15] == b"SQLite format 3"
    assert (dados / "secret.key").exists()
