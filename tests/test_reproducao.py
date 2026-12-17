"""Reprodução 2.0: busca inteligente, quadro da gravação, exportação de evidências e histórico."""
import hashlib
import io
import json
import shutil
import subprocess
import time
import zipfile
from datetime import datetime

import pytest

from conftest import ADMIN, login, new_user

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")
PASSWORD = "Senha2026ok"


def _make_segment(cid, start, seconds=12):
    from app import config, db

    rel = f"{cid}/{datetime.fromtimestamp(start):%Y%m%d}/{datetime.fromtimestamp(start):%H%M%S}.mp4"
    path = config.RECORDINGS_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=15", "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "15", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", str(path)], check=True)
    # o indexador de gravações (laço do servidor) pode ter registrado o arquivo enquanto o FFmpeg gravava
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?) "
               "ON CONFLICT(path) DO UPDATE SET start_ts=excluded.start_ts, end_ts=excluded.end_ts, size=excluded.size",
               (cid, rel, start, start + seconds, path.stat().st_size))


@pytest.fixture(scope="module")
def pb(app_client, full_license):
    from app import atividade, db, events

    login(app_client, *ADMIN)
    comp = app_client.post("/api/companies", json={"name": "Empresa Reprodução"}).json()["id"]
    other = app_client.post("/api/companies", json={"name": "Empresa Reprodução B"}).json()["id"]
    cams = []
    for i in range(2):
        r = app_client.post("/api/cameras", json={"name": f"Portaria {i + 1}", "main_url": f"rtsp://192.0.2.5{i}/x",
                                                  "record": False, "company_id": comp})
        cams.append(r.json()["id"])
    cam_b = app_client.post("/api/cameras", json={"name": "Outra empresa", "main_url": "rtsp://192.0.2.59/x",
                                                  "record": False, "company_id": other}).json()["id"]
    start = (int(time.time()) - 7200) // 10 * 10          # alinhado ao balde de 10 s da atividade
    for cid in cams:
        _make_segment(cid, start)
    # eventos reais de cada tipo
    events.record(cams[0], "intrusao", "Pessoa entrou em Doca")          # analítico + alarme (prioridade alta)
    events.record(cams[0], "placa", "Placa ABC1D23")
    events.record(cams[1], "rosto_desconhecido", "Rosto não cadastrado")
    db.execute("UPDATE events SET ts = ? WHERE camera_id IN (?, ?)", (start + 4, cams[0], cams[1]))
    # atividade da IA: movimento e pessoas por 30 s, veículos por 10 s
    for k in range(3):
        atividade.observe(cams[0], True, 2, 0, now=start + 2 + k * 10)
    atividade.observe(cams[1], True, 0, 1, now=start + 5)
    atividade.flush()
    new_user(app_client, "op_pb", "operador", company_id=comp)
    new_user(app_client, "sup_pb", "supervisor", company_id=comp)
    new_user(app_client, "sup_pb_b", "supervisor", company_id=other)
    return {"cams": cams, "cam_b": cam_b, "start": start}


def test_search_finds_real_events_and_activity(app_client, pb):
    login(app_client, *ADMIN)
    c0, c1 = pb["cams"]
    r = app_client.get("/api/playback/search", params={"cameras": f"{c0},{c1}", "start": pb["start"] - 60,
                                                       "end": pb["start"] + 600})
    assert r.status_code == 200, r.text
    j = r.json()
    kinds = {m["type"] for m in j["moments"]}
    assert {"alarme", "placa", "face", "movimento", "pessoa", "veiculo"} <= kinds
    pessoa = next(m for m in j["moments"] if m["type"] == "pessoa")
    assert pessoa["camera_id"] == c0 and pessoa["end"] - pessoa["ts"] >= 30 and "2 pessoas" in pessoa["title"]
    assert all(m["recorded"] for m in j["moments"]), [(m["type"], m["ts"], m["recorded"]) for m in j["moments"]]
    assert all(m["thumb"] for m in j["moments"])
    # filtro por tipo
    r = app_client.get("/api/playback/search", params={"cameras": str(c0), "start": pb["start"] - 60,
                                                       "end": pb["start"] + 600, "types": "placa"})
    assert {m["type"] for m in r.json()["moments"]} == {"placa"}
    # fora do intervalo: nada
    r = app_client.get("/api/playback/search", params={"cameras": str(c0), "start": pb["start"] + 3000,
                                                       "end": pb["start"] + 3600})
    assert r.json()["moments"] == []


def test_timeline_has_motion_band(app_client, pb):
    login(app_client, *ADMIN)
    c0 = pb["cams"][0]
    t = app_client.get(f"/api/cameras/{c0}/timeline", params={"start": pb["start"] - 60, "end": pb["start"] + 600}).json()
    assert t["motion"] and t["motion"][0]["start"] <= pb["start"] + 2 and t["motion"][0]["end"] >= pb["start"] + 30


def test_frame_from_recording(app_client, pb):
    login(app_client, *ADMIN)
    r = app_client.get("/api/playback/frame", params={"camera_id": pb["cams"][0], "ts": pb["start"] + 3, "w": 320})
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    r = app_client.get("/api/playback/frame", params={"camera_id": pb["cams"][0], "ts": pb["start"] + 5000})
    assert r.status_code == 404


def test_export_single_mp4_with_stamp_and_history(app_client, pb, tmp_path):
    login(app_client, "sup_pb", PASSWORD)
    c0 = pb["cams"][0]
    r = app_client.post("/api/playback/export", json={"cameras": [c0], "start": pb["start"] + 2, "end": pb["start"] + 6,
                                                      "format": "mp4", "stamp": True})
    assert r.status_code == 200, r.text
    assert hashlib.sha256(r.content).hexdigest() == r.headers["x-sha256"]
    f = tmp_path / "a.mp4"
    f.write_bytes(r.content)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name:format=duration",
                            "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout.split()
    assert probe[0] == "h264" and 3.5 <= float(probe[-1]) <= 4.6       # carimbo exige recodificar
    h = app_client.get("/api/playback/exports").json()
    assert h[0]["kind"] == "mp4" and h[0]["camera_names"] == ["Portaria 1"] and h[0]["stamped"] == 1
    assert h[0]["sha256"] == r.headers["x-sha256"]


def test_export_jpg_multi_camera_zip_with_manifest(app_client, pb):
    login(app_client, "sup_pb", PASSWORD)
    r = app_client.post("/api/playback/export", json={"cameras": pb["cams"], "start": pb["start"] + 3, "format": "jpg"})
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "manifesto.txt" in names and sum(n.endswith(".jpg") for n in names) == 2
    man = z.read("manifesto.txt").decode()
    for n in names:
        if n.endswith(".jpg"):
            assert hashlib.sha256(z.read(n)).hexdigest() in man


def test_export_permissions_and_scope(app_client, pb):
    login(app_client, "op_pb", PASSWORD)              # operador: assiste, mas não exporta
    r = app_client.post("/api/playback/export", json={"cameras": [pb["cams"][0]], "start": pb["start"] + 2,
                                                      "end": pb["start"] + 4})
    assert r.status_code == 403
    login(app_client, "sup_pb_b", PASSWORD)           # outra empresa não vê estas câmeras
    r = app_client.post("/api/playback/export", json={"cameras": [pb["cams"][0]], "start": pb["start"] + 2,
                                                      "end": pb["start"] + 4})
    assert r.status_code == 404
    assert app_client.get("/api/playback/search", params={"cameras": str(pb["cams"][0]), "start": pb["start"],
                                                          "end": pb["start"] + 60}).status_code == 404
    assert all(set(x["camera_ids"]) <= {pb["cam_b"]} for x in app_client.get("/api/playback/exports").json())


def test_export_validation(app_client, pb):
    login(app_client, *ADMIN)
    c0 = pb["cams"][0]
    bad = [{"cameras": [], "start": 1, "end": 2}, {"cameras": [c0], "start": 10, "end": 5},
           {"cameras": [c0], "start": 0, "end": 4 * 3600}, {"cameras": [c0], "start": 1, "end": 2, "format": "gif"}]
    for b in bad:
        assert app_client.post("/api/playback/export", json=b).status_code == 400, b
    r = app_client.post("/api/playback/export", json={"cameras": [c0], "start": pb["start"] + 5000,
                                                      "end": pb["start"] + 5010})
    assert r.status_code == 404
    audit = app_client.get("/api/audit", params={"limit": 50}).json()
    rows = audit if isinstance(audit, list) else audit.get("rows", audit.get("items", []))
    assert any(a.get("action") == "captura_exportada" for a in rows)
    assert json.dumps(rows)  # serializável


def test_data_do_arquivo_nao_estica_o_trecho(app_client, pb):
    """Arquivo copiado sem preservar a data (data de modificação = agora): o índice não estica o trecho de
    12 s até agora e um instante depois do fim real responde 404, não 500 (antes: falha intermitente)."""
    from app import config, db, recorder

    login(app_client, *ADMIN)
    c1 = pb["cams"][1]
    recorder._last_cam_index.pop(c1, None)
    recorder.index_camera(c1, 0)                    # o índice de fundo roda a qualquer momento
    seg = db.one("SELECT start_ts, end_ts FROM recordings WHERE camera_id = ?", (c1,))
    assert seg["end_ts"] - seg["start_ts"] <= 2 * config.SEGMENT_SECONDS
    r = app_client.get("/api/playback/frame", params={"camera_id": c1, "ts": pb["start"] + 200})
    assert r.status_code == 404, r.text             # dentro do trecho registrado, depois do fim do arquivo
    r = app_client.post("/api/playback/export", json={"cameras": [c1], "start": pb["start"] + 200,
                                                      "end": pb["start"] + 210, "stamp": False})
    assert r.status_code == 404, r.text
    r = app_client.get("/api/playback/frame", params={"camera_id": c1, "ts": pb["start"] + 3})
    assert r.status_code == 200


def test_fim_do_trecho_limitado():
    from app import config
    from app.recorder import segment_end

    s = 1_000_000.0
    assert segment_end(s, s + 300) == s + 300                          # caso normal: a data do arquivo
    assert segment_end(s, s + 86400) == s + 2 * config.SEGMENT_SECONDS  # cópia sem preservar a data
    assert segment_end(s, s + 86400, s + 300) == s + 300              # nunca passa do trecho seguinte
    assert segment_end(s, s - 50) == s                                 # relógio para trás
