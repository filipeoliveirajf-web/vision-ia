"""Gravações do DVR/NVR: Intelbras/Dahua pelo CGI, pela RPC2 (CGI desligado) e câmera cadastrada pelo RTSP do NVD."""
import base64
import hashlib
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import ADMIN, login

USER, PASSWORD = "admin", "Senh@123"
DAY = "2026-12-09"
FILES = [("2026-12-09 08:00:00", "2026-12-09 08:30:00"), ("2026-12-09 08:30:01", "2026-12-09 09:00:00"),
         ("2026-12-09 14:10:00", "2026-12-09 14:20:00")]


class FakeDahua(BaseHTTPRequestHandler):
    """Gravador simulado. server.cgi = False imita firmware com o CGI desligado (só a RPC2 responde)."""

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/plain"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="NVD"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        srv = self.server
        u = urlsplit(self.path)
        if not srv.cgi:
            return self._send(404, "Not Found")
        expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        if self.headers.get("Authorization") != expected:
            return self._send(401, "Unauthorized")
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/cgi-bin/magicBox.cgi":
            return self._send(200, "type=NVD 1432\r\n")
        if u.path == "/cgi-bin/configManager.cgi":
            return self._send(200, "table.ChannelTitle[0].Name=Portaria\r\ntable.ChannelTitle[1].Name=Garagem\r\n")
        if u.path == "/cgi-bin/mediaFileFind.cgi":
            a = q.get("action")
            if a == "factory.create":
                return self._send(200, "result=77\r\n")
            if a == "findFile":
                srv.cond = q
                if not q["condition.StartTime"].startswith(DAY):
                    return self._send(400, "Error\r\nBad Request!")
                return self._send(200, "OK\r\n")
            if a == "findNextFile":
                lines = [f"found={len(FILES)}"]
                for i, (s, e) in enumerate(FILES):
                    lines += [f"items[{i}].StartTime={s}", f"items[{i}].EndTime={e}", f"items[{i}].Events[0]=Timing"]
                return self._send(200, "\r\n".join(lines) + "\r\n")
            return self._send(200, "OK\r\n")
        return self._send(404, "Not Found")

    def do_POST(self):
        srv = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        reply = {"id": body.get("id"), "session": "S123"}
        m, p = body.get("method"), body.get("params") or {}
        if self.path == "/RPC2_Login":
            if not p.get("password"):
                reply.update(result=False, error={"code": 268632079, "message": "Component error: login challenge!"},
                             params={"encryption": "Default", "random": "R4ND", "realm": "Login to NVD"})
            else:
                md5 = lambda t: hashlib.md5(t.encode()).hexdigest().upper()  # noqa: E731
                ok = p["password"] == md5(f"{USER}:R4ND:" + md5(f"{USER}:Login to NVD:{PASSWORD}"))
                reply.update(result=ok, params=None) if ok else reply.update(
                    result=False, error={"code": 268632071, "message": "Component error: password not valid!"})
            return self._send(200, json.dumps(reply), "application/json")
        if self.path != "/RPC2" or body.get("session") != "S123":
            return self._send(404, "Not Found")
        srv.rpc_calls.append(m)
        if m == "magicBox.getDeviceType":
            reply.update(result=True, params={"type": "NVD 3316"})
        elif m == "configManager.getConfig":
            reply.update(result=True, params={"table": [{"Name": "Entrada"}, {"Name": "Doca"}, {"Name": ""}]})
        elif m == "mediaFileFind.factory.create":
            reply.update(result=55)
        elif m == "mediaFileFind.findFile":
            srv.cond = p["condition"]
            reply.update(result=p["condition"]["StartTime"].startswith(DAY))
        elif m == "mediaFileFind.findNextFile":
            infos = [{"Channel": 0, "StartTime": s, "EndTime": e, "Type": "dav", "Events": ["Timing"]} for s, e in FILES]
            reply.update(result=len(infos), params={"found": len(infos), "infos": infos})
        else:
            reply.update(result=True)
        return self._send(200, json.dumps(reply), "application/json")


@pytest.fixture
def fake():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeDahua)
    srv.cgi, srv.cond, srv.rpc_calls = True, None, []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def _rec(fake, brand="intelbras", password=PASSWORD):
    from app import nvr

    return nvr.Recorder(brand, "127.0.0.1", fake.server_address[1], 554, USER, password, timeout=5)


def _day():
    from app import nvr

    return nvr.day_bounds(DAY)


@pytest.mark.parametrize("cgi", [True, False])
def test_dahua_channels_and_records(fake, cgi):
    fake.cgi = cgi
    rec = _rec(fake, "auto")
    info = rec.info()
    assert info["brand"] == "intelbras"
    names = [c["name"] for c in info["channels"]]
    assert names == (["Portaria", "Garagem"] if cgi else ["Entrada", "Doca", "Canal 3"])
    assert info["channels"][1]["main_url"].endswith("/cam/realmonitor?channel=2&subtype=0")
    segs = rec.find_records(2, *_day())
    # Os dois arquivos seguidos viram um trecho só na linha do tempo
    assert [(datetime.fromtimestamp(s["start"]).strftime("%H:%M"), datetime.fromtimestamp(s["end"]).strftime("%H:%M"))
            for s in segs] == [("08:00", "09:00"), ("14:10", "14:20")]
    # Canal: o CGI usa 1, 2, 3...; a RPC2 começa do zero
    assert (fake.cond["condition.Channel"] == "2") if cgi else (fake.cond["Channel"] == 1)
    if not cgi:
        assert "mediaFileFind.destroy" in fake.rpc_calls


@pytest.mark.parametrize("cgi", [True, False])
def test_dahua_day_without_files(fake, cgi):
    from app import nvr

    fake.cgi = cgi
    assert _rec(fake).find_records(1, *nvr.day_bounds("2026-12-01")) == []


@pytest.mark.parametrize("cgi", [True, False])
def test_dahua_wrong_password(fake, cgi):
    from app import nvr

    fake.cgi = cgi
    with pytest.raises(nvr.RecorderError, match="senha"):
        _rec(fake, password="errada").find_records(1, *_day())


def test_device_from_rtsp_url():
    from app import nvr

    r, ch = nvr.device_from_url("rtsp://admin:a%40b@192.168.1.10:5554/cam/realmonitor?channel=7&subtype=1")
    assert (r.brand, r.host, r.rtsp_port, r.http_port, r.user, r.password, ch) == \
        ("intelbras", "192.168.1.10", 5554, 80, "admin", "a@b", 7)
    assert "/cam/playback?channel=7&subtype=0&starttime=2026_12_09_08_00_00" in r.playback_url(
        ch, datetime(2026, 12, 9, 8), datetime(2026, 12, 9, 9))
    r, ch = nvr.device_from_url("rtsp://admin:x@10.0.0.2/Streaming/Channels/1601")
    assert (r.brand, ch) == ("hikvision", 16)
    assert nvr.device_from_url("rtsp://10.0.0.3/live/main") is None
    assert nvr.device_from_url("http://10.0.0.3/cam/realmonitor?channel=1") is None


def test_camera_by_nvd_rtsp_has_recordings(app_client, license_key):
    """Câmera cadastrada direto pelo RTSP do NVD (sem importar o gravador): a Reprodução oferece as gravações do NVD.
    Sem a API HTTP do aparelho, a lista volta vazia com o aviso (o vídeo ainda pode ser pedido pelo RTSP)."""
    from conftest import make_license

    login(app_client, *ADMIN)
    app_client.post("/api/license", json={"conteudo": make_license(license_key, {"CORE": None})})
    r = app_client.post("/api/cameras", json={"name": "NVD canal 3", "record": False,
                                              "main_url": "rtsp://admin:Senh%40123@127.0.0.1:1554/cam/realmonitor?channel=3&subtype=0"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    cam = next(c for c in app_client.get("/api/cameras").json() if c["id"] == cid)
    assert cam["dvr"] == {"name": "Intelbras/Dahua 127.0.0.1", "channel": 3}
    assert "Senh" not in json.dumps(cam)
    r = app_client.get(f"/api/cameras/{cid}/dvr/records", params={"date": DAY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["segments"] == [] and "127.0.0.1" in body["warning"]
    # Câmera comum (sem aparelho com gravações) continua sem a opção
    r = app_client.post("/api/cameras", json={"name": "Comum", "main_url": "rtsp://127.0.0.1:1554/live", "record": False})
    cam = next(c for c in app_client.get("/api/cameras").json() if c["id"] == r.json()["id"])
    assert cam["dvr"] is None
    assert app_client.get(f"/api/cameras/{cam['id']}/dvr/records", params={"date": DAY}).status_code == 400
