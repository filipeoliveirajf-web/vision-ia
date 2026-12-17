"""Gravações em formato que o computador não exibe (H.265): versão H.264 em fluxo e exportação compatível."""
import shutil
import subprocess
import time
from datetime import datetime

import pytest

from conftest import ADMIN, login

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")


def _codec(path):
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def hevc_segment(app_client, full_license):
    from app import config, db

    login(app_client, *ADMIN)
    cid = app_client.post("/api/cameras", json={"name": "Cam H265", "main_url": "rtsp://192.0.2.99/x",
                                                 "record": False}).json()["id"]
    start = time.time() - 3600
    rel = f"{cid}/{datetime.fromtimestamp(start):%Y%m%d}/{datetime.fromtimestamp(start):%H%M%S}.mp4"
    path = config.RECORDINGS_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=640x360:rate=15", "-t", "8", "-c:v", "libx265", "-preset", "ultrafast",
                        "-x265-params", "log-level=error", "-movflags", "+frag_keyframe+empty_moov+default_base_moof",
                        str(path)], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("FFmpeg sem libx265")
    # o indexador de gravações (laço do servidor) pode ter registrado o arquivo enquanto o FFmpeg gravava
    db.execute("INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?) "
               "ON CONFLICT(path) DO UPDATE SET start_ts=excluded.start_ts, end_ts=excluded.end_ts, size=excluded.size",
               (cid, rel, start, start + 8, path.stat().st_size))
    return {"cid": cid, "rel": rel, "start": start}


def test_original_is_served_as_is(app_client, hevc_segment, tmp_path):
    login(app_client, *ADMIN)
    r = app_client.get(f"/media/recordings/{hevc_segment['rel']}")
    assert r.status_code == 200
    (tmp_path / "o.mp4").write_bytes(r.content)
    assert _codec(tmp_path / "o.mp4") == "hevc"


def test_h264_stream_from_offset(app_client, hevc_segment, tmp_path):
    login(app_client, *ADMIN)
    r = app_client.get(f"/media/recordings/{hevc_segment['rel']}", params={"h264": 1, "ss": 3})
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    out = tmp_path / "c.mp4"
    out.write_bytes(r.content)
    assert _codec(out) == "h264"
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(out)], capture_output=True, text=True).stdout.strip() or 0)
    assert 4 <= dur <= 5.6            # começa no segundo 3 de um trecho de 8 s


def test_export_original_or_h264(app_client, hevc_segment, tmp_path):
    login(app_client, *ADMIN)
    body = {"cameras": [hevc_segment["cid"]], "start": hevc_segment["start"] + 1, "end": hevc_segment["start"] + 5,
            "format": "mp4", "stamp": False}
    for h264, want in ((False, "hevc"), (True, "h264")):
        r = app_client.post("/api/playback/export", json={**body, "h264": h264})
        assert r.status_code == 200, r.text
        f = tmp_path / f"e{h264}.mp4"
        f.write_bytes(r.content)
        assert _codec(f) == want


def test_missing_segment_and_permission(app_client, hevc_segment):
    login(app_client, *ADMIN)
    cid = hevc_segment["cid"]
    assert app_client.get(f"/media/recordings/{cid}/20000101/000000.mp4", params={"h264": 1}).status_code == 404
    assert app_client.get("/media/recordings/../secret.key", params={"h264": 1}).status_code in (400, 404)
