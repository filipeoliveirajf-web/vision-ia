"""Resiliência: processos órfãos depois de uma queda, espera do supervisor e parada com estações conectadas."""
import os
import shutil
import subprocess
import sys
import time

import psutil
import pytest

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")


def _ffmpeg(tag: str) -> subprocess.Popen:
    env = dict(os.environ)
    env["VISIONIA_PROCESSO_DONO"] = tag
    return subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i",
                             "testsrc2=size=160x120:rate=5", "-f", "null", "-"], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_gravador_de_servidor_que_caiu_e_encerrado(app_client):
    from app import winjob

    mine = winjob.mark_children()
    # "servidor" que já morreu: um processo que terminou (número e horário de início deixam de existir)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    created = psutil.Process(dead.pid).create_time()
    dead.wait()
    orphan = _ffmpeg(winjob._tag(dead.pid, created))
    alive_owner = _ffmpeg(mine)
    unmarked = _ffmpeg("")
    try:
        time.sleep(0.5)
        assert winjob.kill_orphans() >= 1
        assert orphan.wait(5) is not None                  # o gravador órfão foi encerrado
        time.sleep(0.3)
        assert alive_owner.poll() is None                  # dono vivo (este processo): continua
        assert unmarked.poll() is None                     # sem marca (outro programa): nunca é tocado
    finally:
        for p in (orphan, alive_owner, unmarked):
            if p.poll() is None:
                p.kill()
                p.wait()


def test_marca_herdada_pelos_filhos(app_client):
    from app import winjob

    tag = winjob.mark_children()
    out = subprocess.run([sys.executable, "-c", f"import os; print(os.environ.get('{winjob.OWNER_ENV}'))"],
                         capture_output=True, text=True).stdout.strip()
    assert out == tag and winjob._owner_alive(tag)
    assert not winjob._owner_alive("1:0.00") and not winjob._owner_alive("lixo")


def test_supervisor_volta_rapido_na_primeira_queda():
    """Sem servidor não há gravação: a primeira queda volta em 1 s; quedas seguidas esperam cada vez mais."""
    import vision_ia

    assert [vision_ia.restart_delay(n) for n in range(1, 8)] == [1, 5, 10, 20, 40, 80, 160]
    assert vision_ia.restart_delay(30) == 300


def _free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_parada_nao_espera_a_estacao_fechar_a_tela(tmp_path):
    """Com operadores na central de eventos (atualização em tempo real aberta), a parada termina em segundos e em
    ordem. Antes ela esperava as estações fecharem a tela (o serviço encerrava à força depois de 40 s)."""
    import http.client
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    port, stop = _free_port(), tmp_path / "parar"
    env = dict(os.environ, VMS_DATA_DIR=str(tmp_path / "dados"), VMS_PORT=str(port), VMS_HTTPS_PORT=str(_free_port()),
               VMS_HOST="127.0.0.1", VMS_DISCOVERY_PORT="0", VMS_ADMIN_USER="admin", VMS_ADMIN_PASSWORD="Teste2026adm",
               VISIONIA_ARQUIVO_PARAR=str(stop))
    for k in ("VMS_CONFIG", "VMS_HTTPS"):
        env.pop(k, None)
    proc = subprocess.Popen([sys.executable, str(root / "vision_ia.py"), "--worker"], cwd=str(root), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    streams = []
    try:
        for _ in range(120):
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/info")
                if c.getresponse().status == 200:
                    break
            except OSError:
                time.sleep(0.5)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/api/login", json.dumps({"username": "admin", "password": "Teste2026adm", "code": ""}),
                  {"Content-Type": "application/json"})
        r = c.getresponse()
        cookie = r.getheader("set-cookie").split(";")[0]
        r.read()
        for _ in range(3):                                    # três estações com a central de eventos aberta
            s = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            s.request("GET", "/api/events/stream", headers={"Cookie": cookie})
            resp = s.getresponse()
            assert resp.status == 200
            assert b"retry" in resp.read1(64)                 # a atualização em tempo real começou
            streams.append((s, resp))
        t0 = time.time()
        stop.write_text("agora")
        assert proc.wait(30) == 0
        assert time.time() - t0 < 15, f"a parada levou {time.time() - t0:.1f} s"
        log = (tmp_path / "dados" / "logs" / "vision-ia.log").read_text(encoding="utf-8")
        assert "Application shutdown complete" in log           # câmeras, banco e IA fechados em ordem
        assert "timeout graceful shutdown exceeded" not in log  # as atualizações terminaram sozinhas
        for _, resp in streams:
            assert resp.read() is not None                      # a conexão foi encerrada pelo servidor
    finally:
        for s, _ in streams:
            s.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _old_recordings(cid: int, n: int, size: int) -> list[str]:
    """Trechos antigos (de 2001: os primeiros da fila da limpeza), com o arquivo no disco."""
    from app import config, db

    paths = []
    for i in range(n):
        rel = f"{cid}/20010101/00{i:02d}00.mp4"
        f = config.RECORDINGS_DIR / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 16)
        ts = 978307200 + i * 300
        db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)",
                   (cid, rel, ts, ts + 300, size))
        paths.append(rel)
    return paths


@pytest.mark.parametrize("protegido", [False, True])
def test_limite_de_espaco_apaga_as_mais_antigas(app_client, full_license, monkeypatch, protegido):
    """Disco no limite: apaga as gravações mais antigas. Sem nenhum marcador "manter" a limpeza dava erro de SQL a
    cada 30 s e o disco enchia até a gravação parar (visto no teste de estabilidade com 128 câmeras)."""
    from conftest import ADMIN, login
    from app import config, db, recorder

    login(app_client, *ADMIN)
    cid = app_client.post("/api/cameras", json={"name": f"Disco {protegido}", "main_url": "rtsp://192.0.2.77/x",
                                                "record": False, "enabled": False}).json()["id"]
    size = 50_000_000
    before = db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings")["s"]
    paths = _old_recordings(cid, 3, size)
    if protegido:
        db.execute("INSERT INTO markers (id, camera_id, camera_name, ts, username, title, keep, created_at) "
                   "VALUES ('disco01', ?, 'Disco', ?, 'admin', 'Evidência', 1, ?)", (cid, 978307200 + 60, time.time()))
    monkeypatch.setattr(config, "MAX_STORAGE_GB", (before + 1.5 * size) / 1024 ** 3)
    try:
        recorder.enforce_space()
        left = {r["path"] for r in db.query("SELECT path FROM recordings WHERE camera_id = ?", (cid,))}
        if protegido:
            assert left == {paths[0]}               # a marcada fica; as outras duas saem primeiro
        else:
            assert left == {paths[2]}               # as duas mais antigas saem, a mais nova fica
        for rel in paths:
            assert (config.RECORDINGS_DIR / rel).exists() == (rel in left)
        assert db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings")["s"] <= config.MAX_STORAGE_GB * 1024 ** 3
    finally:
        db.execute("DELETE FROM markers WHERE id = 'disco01'")
        db.execute("DELETE FROM recordings WHERE camera_id = ?", (cid,))
        app_client.delete(f"/api/cameras/{cid}")


def test_erro_na_limpeza_aparece_no_painel(app_client, monkeypatch):
    """O laço da manutenção continua vivo depois de um erro: o painel precisa mostrar o problema (antes: "ok")."""
    from app import config, manutencao, recorder

    monkeypatch.setattr(recorder, "last_error", {"ts": time.time(), "erro": "OperationalError: teste"})
    ok, detail = manutencao._probe_storage()
    assert not ok and "limpeza das gravações com erro" in detail
    monkeypatch.setattr(recorder, "last_error", {})
    monkeypatch.setattr(config, "MAX_STORAGE_GB", 1e-9)
    monkeypatch.setattr(recorder, "storage_info", lambda: {"recordings_bytes": 10 * 2**30})
    ok, detail = manutencao._probe_storage()
    assert not ok and "acima do limite" in detail
    monkeypatch.setattr(config, "MAX_STORAGE_GB", 0)
    assert manutencao._probe_storage()[0]
