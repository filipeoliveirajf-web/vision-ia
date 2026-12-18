"""D4 — lado do servidor: câmera recebida e liberada por comando da Central, ritmo por analítico, tarefas de IA."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid

import pytest
from conftest import ADMIN, login


def _esperar(cond, segundos):
    fim = time.time() + segundos
    while time.time() < fim:
        if cond():
            return True
        time.sleep(0.2)
    return False


@pytest.fixture
def video(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("sem FFmpeg")
    v = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=10", "-t", "30", "-c:v", "libx264", "-preset", "ultrafast", str(v)],
                   check=True)
    return v


def _config(uid, video, **extra):
    return {"uid": uid, "name": "Portaria (transferida)", "main_url": str(video), "sub_url": None, "enabled": True,
            "record": False, "group_name": "Entrada", "sector": "Portaria", "live_stream": "auto",
            "analytics_stream": "sub", "onvif_port": 80,
            "analytics": {"enabled": True, "fps": 3, "prioridade": "alta", "classes": ["pessoa"],
                          "lpr": {"enabled": False, "fps": 1.5}}} | extra


def test_receber_liberar_e_receber_de_volta(app_client, full_license, video):
    from app import db, distribuicao
    from app.camera import manager

    login(app_client, *ADMIN)
    uid = str(uuid.uuid4())
    ok, detalhe, r = distribuicao.executar("camera.importar", {"config": _config(uid, video), "origem": "srv-a"})
    assert ok, detalhe
    cid = r["id"]
    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    assert cam["uid"] == uid and cam["enabled"] == 1 and cam["sector"] == "Portaria"
    an = json.loads(cam["analytics"])
    assert an["enabled"] and an["fps"] == 3 and an["prioridade"] == "alta" and an["lpr"]["fps"] == 1.5
    assert _esperar(lambda: manager.get(cid) is not None and manager.get(cid).frame is not None, 60)
    # A Central reenviou o mesmo comando (resposta perdida): nada é duplicado
    ok, _, r2 = distribuicao.executar("camera.importar", {"config": _config(uid, video), "origem": "srv-a"})
    assert ok and r2["id"] == cid and not r2["novo"]
    assert db.one("SELECT COUNT(*) AS n FROM cameras WHERE uid = ?", (uid,))["n"] == 1
    # Aparece na configuração que sobe para a Central (com o endereço aberto: só vai pelo canal mTLS)
    cfgs = {u: json.loads(j) for u, j, _ in distribuicao.configs()}
    assert cfgs[uid]["main_url"] == str(video) and cfgs[uid]["analytics"]["fps"] == 3
    assinatura = distribuicao.assinatura_configs()

    # Foi para outro servidor: desliga aqui, guarda o destino, sai da configuração enviada
    ok, _, _ = distribuicao.executar("camera.liberar", {"uid": uid, "destino": "srv-b"})
    assert ok
    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    assert cam["enabled"] == 0 and cam["transferida_para"] == "srv-b" and manager.get(cid) is None
    assert uid not in {u for u, _, _ in distribuicao.configs()} and distribuicao.assinatura_configs() != assinatura
    aud = db.one("SELECT username, details FROM audit WHERE action = 'camera_transferida' ORDER BY id DESC")
    assert aud["username"] == "Central de Infraestrutura" and "srv-b" in aud["details"]

    # Volta para cá: o mesmo cadastro é religado (gravações antigas continuam ligadas a ele)
    ok, _, r3 = distribuicao.executar("camera.importar", {"config": _config(uid, video), "origem": "srv-b"})
    assert ok and r3["id"] == cid and not r3["novo"]
    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    assert cam["enabled"] == 1 and not cam["transferida_para"]
    app_client.delete(f"/api/cameras/{cid}")


def test_recusas_do_destino(app_client, full_license, video, monkeypatch):
    from app import config, distribuicao, funcoes, licenca

    login(app_client, *ADMIN)
    # Endereço dentro da pasta de dados (fotos, banco): recusado como no cadastro manual
    ok, detalhe, _ = distribuicao.executar("camera.importar", {
        "config": _config(str(uuid.uuid4()), config.DATA_DIR / "vms.db")})
    assert not ok and "endereço da câmera recusado" in detalhe
    ok, detalhe, _ = distribuicao.executar("camera.importar", {"config": _config("não é uuid", video)})
    assert not ok and "identificador" in detalhe
    # Licença cheia: o destino recusa e diz por quê (a Central mostra e tenta outro servidor)

    def cheia(n, company=None):
        raise licenca.LicenseError("limite de câmeras da licença atingido")

    monkeypatch.setattr(licenca, "check_cameras", cheia)
    uid = str(uuid.uuid4())
    ok, detalhe, _ = distribuicao.executar("camera.importar", {"config": _config(uid, video)})
    assert not ok and "licença deste servidor" in detalhe
    monkeypatch.undo()
    # Servidor sem a função de vídeo não recebe câmera
    monkeypatch.setattr(funcoes, "tem", lambda f: f != "video")
    ok, detalhe, _ = distribuicao.executar("camera.importar", {"config": _config(uid, video)})
    assert not ok and "função de vídeo" in detalhe


def test_ritmo_por_analitico_e_tarefas(app_client, full_license, video):
    from app import db, distribuicao
    from app.analytics import merged_config
    from app.camera import manager

    login(app_client, *ADMIN)
    uid = str(uuid.uuid4())
    cfg = _config(uid, video)
    cfg["analytics"]["lpr"] = {"enabled": True, "fps": 2}
    ok, detalhe, r = distribuicao.executar("camera.importar", {"config": cfg})
    assert ok, detalhe
    cid = r["id"]
    try:
        ok, detalhe, res = distribuicao.executar("camera.ritmo", {"uid": uid, "analitico": "placas", "ritmo": 0.5})
        assert ok, detalhe
        assert res["placas_fps"] == 0.5
        ok, _, res = distribuicao.executar("camera.ritmo", {"uid": uid, "analitico": "deteccao", "ritmo": 2,
                                                            "prioridade": "baixa"})
        assert ok and res["fps"] == 2 and res["prioridade"] == "baixa"
        an = merged_config(json.loads(db.one("SELECT analytics FROM cameras WHERE id = ?", (cid,))["analytics"]))
        assert an["fps"] == 2 and an["lpr"]["fps"] == 0.5 and an["prioridade"] == "baixa"
        w = manager.get(cid)
        assert w is not None and w.analytics.cfg["lpr"]["fps"] == 0.5          # vale já, sem reiniciar a câmera
        for ruim in ({"analitico": "deteccao", "ritmo": 0}, {"analitico": "faces", "ritmo": 40},
                     {"analitico": "xyz", "ritmo": 1}, {"analitico": "deteccao", "prioridade": "urgente"}):
            ok, _, _ = distribuicao.executar("camera.ritmo", {"uid": uid} | ruim)
            assert not ok, ruim
        # Tarefas de IA da câmera (o que a Central mostra no gerenciador de tarefas)
        assert _esperar(lambda: w.frame is not None, 60)
        tarefas, carga = distribuicao.tarefas(w)
        nomes = {t["analitico"]: t for t in tarefas}
        assert set(nomes) == {"deteccao", "placas"} and carga == 2.0
        assert nomes["placas"]["ritmo"] == 0.5 and nomes["deteccao"]["prioridade"] == "baixa"
        assert nomes["deteccao"]["estado"] in ("rodando", "limitada", "parada", "sem_ia", "erro", "sem_imagem")
        ia = distribuicao.situacao_ia()
        assert set(ia) == {"capacidade", "origem_capacidade", "demanda", "estado", "origem"}
    finally:
        app_client.delete(f"/api/cameras/{cid}")


def test_ritmo_das_placas_limita_as_leituras():
    import numpy as np

    from app.analytics import CameraAnalytics

    a = CameraAnalytics(999, "teste", {"lpr": {"enabled": True, "fps": 1}})
    rng = np.random.default_rng(1)
    feitos = 0
    fim = time.time() + 2.05
    while time.time() < fim:
        if a._lpr_should_scan(rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)):
            feitos += 1
        time.sleep(0.02)
    assert 2 <= feitos <= 3 and a.lpr_taxa() > 0      # 1 por segundo (sem o limite seriam dezenas)
    b = CameraAnalytics(998, "teste", {"lpr": {"enabled": True, "fps": 0}})
    n = sum(b._lpr_should_scan(rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)) for _ in range(5))
    assert n == 5                                      # 0 = acompanha a detecção, sem limite próprio
