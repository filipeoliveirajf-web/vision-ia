"""Política de capturas (JPG) e detecção/validação de hardware (Server Core 2.0)."""
import shutil

import numpy as np
import pytest

from conftest import ADMIN, login, new_user

IMG = np.zeros((48, 64, 3), dtype=np.uint8)


@pytest.fixture
def pol(app_client):
    """Política limpa: limite 4/min, janelas zeradas."""
    from app import capturas, desempenho

    before = desempenho.get()["capture_per_min"]
    desempenho.update(capture_per_min=4)
    capturas._windows.clear()
    yield capturas
    desempenho.update(capture_per_min=before)
    capturas._windows.clear()


def test_limit_per_camera_and_origin(pol, tmp_path):
    ok = [pol.write_jpeg(tmp_path / f"a{i}.jpg", IMG, 9001, "evento") for i in range(7)]
    assert ok == [True] * 4 + [False] * 3
    assert len(list(tmp_path.glob("*.jpg"))) == 4
    # outra câmera e outra origem têm cota própria
    assert pol.write_jpeg(tmp_path / "b.jpg", IMG, 9002, "evento")
    assert pol.write_jpeg(tmp_path / "c.jpg", IMG, 9001, "placa")


def test_priority_gets_three_times_and_manual_is_never_limited(pol, tmp_path):
    ok = [pol.write_jpeg(tmp_path / f"p{i}.jpg", IMG, 9003, "evento", priority=True) for i in range(14)]
    assert sum(ok) == 12                      # 4 x 3
    for i in range(20):                      # captura manual (cadastro de rosto) ignora o limite
        assert pol.write_jpeg(tmp_path / f"m{i}.jpg", IMG, 9003, "rosto", force=True)


def test_zero_means_unlimited_and_write_is_atomic(pol, tmp_path):
    from app import desempenho

    desempenho.update(capture_per_min=0)
    assert all(pol.write_jpeg(tmp_path / f"z{i}.jpg", IMG, 9004, "evento") for i in range(30))
    assert not list(tmp_path.glob("*.tmp"))   # nenhum arquivo pela metade
    assert (tmp_path / "z0.jpg").stat().st_size > 100


def test_counters_and_stats(pol, tmp_path):
    for i in range(6):
        pol.write_jpeg(tmp_path / f"s{i}.jpg", IMG, 9005, "placa")
    s = pol.stats(1)
    placa = next(o for o in s["by_origin"] if o["origin"] == "placa")
    assert placa["saved"] >= 4 and placa["dropped"] >= 2 and placa["bytes"] > 0
    assert s["policy"]["per_minute"] == 4
    assert s["total_saved"] >= 4


def test_capture_api_permissions_and_audit(app_client, full_license):
    login(app_client, *ADMIN)
    assert app_client.get("/api/captures/stats").status_code == 200
    r = app_client.put("/api/captures/policy", json={"capture_per_min": 10})
    assert r.status_code == 200 and r.json()["per_minute"] == 10
    assert app_client.put("/api/captures/policy", json={"capture_per_min": 9999}).status_code == 400
    app_client.put("/api/captures/policy", json={"capture_per_min": 6})
    new_user(app_client, "op_cap", "operador")
    assert login(app_client, "op_cap", "Senha2026ok").status_code == 200
    assert app_client.put("/api/captures/policy", json={"capture_per_min": 1}).status_code == 403
    assert app_client.post("/api/hardware/test").status_code == 403


# ---------------------------------------------------------------------------- hardware
def test_detect_returns_inventory():
    from app import hardware

    hw = hardware.detect()
    assert hw["cpu"]["threads"] >= 1 and hw["ram"]["total_gb"] > 0
    assert hw["discos"] and all("livre_gb" in d for d in hw["discos"])
    assert isinstance(hw["gpus"], list) and "ffmpeg" in hw


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")
def test_acceleration_is_only_enabled_after_a_real_test(monkeypatch, tmp_path):
    from app import config, hardware

    monkeypatch.setattr(hardware, "FILE", tmp_path / "hw.json")
    hardware._reset_cache()
    monkeypatch.setattr(config, "HWACCEL", "auto")
    assert hardware.hwaccel() == "none"       # sem teste: processador
    r = hardware.run_tests()
    assert r["amostra"] == "" and r["decodificadores"]
    for item in r["decodificadores"].values():
        assert set(item) >= {"ok", "ms", "erro"}
        if not item["ok"]:
            assert item["erro"]
    # só o que passou é recomendado; o servidor de CI/sandbox não tem placa de vídeo
    ok = [a for a, x in r["decodificadores"].items() if x["ok"]]
    assert r["recomendado"] == (ok[0] if ok else "none")
    assert hardware.hwaccel() == r["recomendado"]
    assert (tmp_path / "hw.json").exists()
    monkeypatch.setattr(config, "HWACCEL", "none")
    assert hardware.hwaccel() == "none"       # o administrador pode desligar
    monkeypatch.setattr(config, "HWACCEL", "cuda")
    assert hardware.hwaccel() == "cuda"       # escolha explícita é respeitada
    hardware._reset_cache()


def test_failed_decoder_is_rejected(tmp_path):
    from app import hardware

    if not shutil.which("ffmpeg"):
        pytest.skip("sem FFmpeg")
    res = hardware.test_decoder("acelerador_que_nao_existe", str(tmp_path / "nao_existe.mp4"))
    assert res["ok"] is False and res["erro"]


def test_disk_speed_cleans_up(tmp_path):
    from app import hardware

    r = hardware.disk_speed(str(tmp_path), size_mb=16)
    assert r["ok"] and r["escrita_mb_s"] > 0 and r["leitura_mb_s"] > 0
    assert not list(tmp_path.iterdir())       # arquivo temporário removido


def test_hardware_api(app_client, full_license):
    login(app_client, *ADMIN)
    r = app_client.get("/api/hardware")
    assert r.status_code == 200
    j = r.json()
    assert "hwaccel_em_uso" in j and j["cpu"]["threads"] >= 1


def test_every_plate_gets_its_first_photo(app_client, pol, monkeypatch):
    """Muitos carros no mesmo minuto: nenhuma placa fica sem foto (o limite vale só para trocar por uma melhor)."""
    from app import db, plates_log
    from app.analytics import CameraAnalytics

    a = CameraAnalytics(987, "Portaria", {})
    img = np.full((360, 640, 3), 90, np.uint8)
    plates = [f"TST{chr(65 + i) * 2}{i:02d}" for i in range(25)]        # diferentes entre si
    for p in plates:
        a._log_plate(img, p, 0.7, [100, 100, 180, 130])
    rows = {r["plate"]: r["snapshot"] for r in plates_log.search("TST", camera_id=987)}
    assert len(rows) == 25 and all(rows.values())
    a.plate_log_t.clear()
    for p in plates:                                   # fotos melhores: aí sim o limite por minuto
        a._log_plate(img, p, 0.95, [100, 100, 180, 130])
    new = {r["plate"]: r["snapshot"] for r in plates_log.search("TST", camera_id=987)}
    assert all(new.values()) and 0 < sum(new[p] != rows[p] for p in plates) <= 6
    db.execute("DELETE FROM plate_reads WHERE plate LIKE 'TST%'")
