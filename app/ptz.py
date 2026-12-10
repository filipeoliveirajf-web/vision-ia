"""Controle PTZ (mover, zoom, foco, íris e presets).

A forma de controle é escolhida automaticamente:
- Intelbras / Dahua: API HTTP nativa (/cgi-bin/ptz.cgi), que funciona direto na câmera e também
  pelo canal do DVR/NVR;
- Hikvision: ISAPI (/ISAPI/PTZCtrl);
- demais marcas: ONVIF.
Se a forma principal não responder, tenta o ONVIF.
"""
from __future__ import annotations

import re
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlparse

from . import onvif


class PtzError(Exception):
    pass


def http(host: str, port: int, user: str, password: str, path: str, method: str = "GET",
         data: bytes | None = None, timeout: float = 6) -> str:
    url = f"http://{host}:{port}{path}"
    mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    mgr.add_password(None, url, user, password)
    opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr),
                                         urllib.request.HTTPBasicAuthHandler(mgr))
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/xml"} if data is not None else {})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise PtzError("usuário ou senha recusados pela câmera")
        raise PtzError(f"a câmera recusou o comando de PTZ (HTTP {e.code})")
    except (urllib.error.URLError, OSError) as e:
        raise PtzError(f"sem resposta em {host}:{port} ({getattr(e, 'reason', e)})")


# ---------------------------------------------------------------------- Intelbras / Dahua
class DahuaPTZ:
    method = "Intelbras/Dahua (HTTP)"
    features = ["move", "zoom", "focus", "iris", "presets"]

    def __init__(self, host, port, user, password, channel=1):
        self.host, self.port, self.user, self.password, self.channel = host, port, user, password, channel
        self.last_code = None
        self.lock = threading.Lock()

    def _cgi(self, query: str) -> str:
        txt = http(self.host, self.port, self.user, self.password, f"/cgi-bin/ptz.cgi?{query}")
        if txt.strip().lower().startswith("error"):
            raise PtzError("a câmera recusou o comando de PTZ (" + txt.strip()[:80] + ")")
        return txt

    def probe(self):
        # A resposta real traz linhas "status.Campo=valor"; qualquer outra coisa não é a API da Intelbras/Dahua
        txt = self._cgi(f"action=getStatus&channel={self.channel}")
        if not re.search(r"^\s*status\.\w+", txt, re.M):
            raise PtzError("a câmera não respondeu ao comando de PTZ da Intelbras/Dahua")

    def _start(self, code: str, a1: int, a2: int, a3: int = 0):
        with self.lock:
            if self.last_code and self.last_code != code:
                self._stop_locked()
            self._cgi(f"action=start&channel={self.channel}&code={code}&arg1={a1}&arg2={a2}&arg3={a3}")
            self.last_code = code

    def move(self, pan=0.0, tilt=0.0, zoom=0.0, focus=0.0, iris=0.0):
        speed = lambda v: max(1, min(8, round(abs(v) * 8)))  # noqa: E731
        if zoom:
            return self._start("ZoomTele" if zoom > 0 else "ZoomWide", 0, speed(zoom))
        if focus:
            return self._start("FocusFar" if focus > 0 else "FocusNear", 0, speed(focus))
        if iris:
            return self._start("IrisLarge" if iris > 0 else "IrisSmall", 0, speed(iris))
        v = "Up" if tilt > 0 else "Down" if tilt < 0 else ""
        h = "Left" if pan < 0 else "Right" if pan > 0 else ""
        if not v and not h:
            return self.stop()
        if v and h:  # diagonais: LeftUp, RightUp, LeftDown, RightDown
            return self._start(f"{h}{v}", speed(tilt), speed(pan))
        return self._start(v or h, 0, speed(tilt or pan))

    def _stop_locked(self):
        code = self.last_code or "Up"
        self._cgi(f"action=stop&channel={self.channel}&code={code}&arg1=0&arg2=0&arg3=0")
        self.last_code = None

    def stop(self):
        with self.lock:
            self._stop_locked()

    def presets(self):
        txt = self._cgi(f"action=getPresets&channel={self.channel}")
        items: dict[str, dict] = {}
        for idx, key, val in re.findall(r"presets\[(\d+)\]\.(\w+)=(.*)", txt):
            items.setdefault(idx, {})[key] = val.strip()
        out = [{"token": it.get("Index", ""), "name": it.get("Name") or f"Preset {it.get('Index')}"}
               for it in items.values() if it.get("Index")]
        return sorted(out, key=lambda p: int(p["token"]) if p["token"].isdigit() else 0)

    def goto_preset(self, token):
        self._cgi(f"action=start&channel={self.channel}&code=GotoPreset&arg1=0&arg2={int(token)}&arg3=0")

    def set_preset(self, name):
        used = {int(p["token"]) for p in self.presets() if p["token"].isdigit()}
        idx = next(i for i in range(1, 300) if i not in used)
        try:  # firmwares novos aceitam nome
            self._cgi(f"action=setPreset&channel={self.channel}&index={idx}&name={quote(name)}")
        except PtzError:
            self._cgi(f"action=start&channel={self.channel}&code=SetPreset&arg1=0&arg2={idx}&arg3=0")
        return str(idx)


# ---------------------------------------------------------------------- Hikvision
class HikPTZ:
    method = "Hikvision (ISAPI)"
    features = ["move", "zoom", "focus", "iris", "presets"]

    def __init__(self, host, port, user, password, channel=1):
        self.host, self.port, self.user, self.password, self.channel = host, port, user, password, channel

    def _req(self, path, method="GET", body: str | None = None) -> str:
        return http(self.host, self.port, self.user, self.password, path, method,
                    body.encode() if body is not None else None)

    def probe(self):
        txt = self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/capabilities")
        if "<" not in txt or "PTZ" not in txt:
            raise PtzError("a câmera não respondeu ao comando de PTZ da Hikvision")

    def move(self, pan=0.0, tilt=0.0, zoom=0.0, focus=0.0, iris=0.0):
        if focus:
            return self._req(f"/ISAPI/System/Video/inputs/channels/{self.channel}/focus", "PUT",
                             f"<FocusData><focus>{int(focus * 60)}</focus></FocusData>")
        if iris:
            return self._req(f"/ISAPI/System/Video/inputs/channels/{self.channel}/iris", "PUT",
                             f"<IrisData><iris>{int(iris * 60)}</iris></IrisData>")
        self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/continuous", "PUT",
                  f"<PTZData><pan>{int(pan * 100)}</pan><tilt>{int(tilt * 100)}</tilt><zoom>{int(zoom * 100)}</zoom></PTZData>")

    def stop(self):
        self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/continuous", "PUT",
                  "<PTZData><pan>0</pan><tilt>0</tilt><zoom>0</zoom></PTZData>")
        for kind, tag in (("focus", "FocusData"), ("iris", "IrisData")):
            try:
                self._req(f"/ISAPI/System/Video/inputs/channels/{self.channel}/{kind}", "PUT",
                          f"<{tag}><{kind}>0</{kind}></{tag}>")
            except PtzError:
                pass

    def presets(self):
        root = ET.fromstring(self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/presets"))
        out = []
        for p in root.iter():
            if not p.tag.endswith("PTZPreset"):
                continue
            pid, name, en = p.find("{*}id"), p.find("{*}presetName"), p.find("{*}enabled")
            if pid is None or (en is not None and (en.text or "").strip() == "false"):
                continue
            out.append({"token": pid.text.strip(), "name": (name.text or "").strip() if name is not None else f"Preset {pid.text}"})
        return out

    def goto_preset(self, token):
        self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/presets/{int(token)}/goto", "PUT", "")

    def set_preset(self, name):
        used = {int(p["token"]) for p in self.presets() if p["token"].isdigit()}
        idx = next(i for i in range(1, 256) if i not in used)
        self._req(f"/ISAPI/PTZCtrl/channels/{self.channel}/presets/{idx}", "PUT",
                  f"<PTZPreset><id>{idx}</id><presetName>{name}</presetName></PTZPreset>")
        return str(idx)


# ---------------------------------------------------------------------- ONVIF
class OnvifPTZ:
    method = "ONVIF"
    features = ["move", "zoom", "presets"]

    def __init__(self, host, port, user, password):
        self.cam = onvif.OnvifCamera(host, port, user, password)

    def _wrap(self, fn, *a):
        try:
            return fn(*a)
        except onvif.OnvifError as e:
            raise PtzError(str(e))

    def probe(self):
        self._wrap(self.cam.connect)

    def move(self, pan=0.0, tilt=0.0, zoom=0.0, focus=0.0, iris=0.0):
        if focus or iris:
            raise PtzError("foco e íris não estão disponíveis pelo ONVIF nesta câmera")
        self._wrap(self.cam.move, pan, tilt, zoom)

    def stop(self):
        self._wrap(self.cam.stop)

    def presets(self):
        return self._wrap(self.cam.presets)

    def goto_preset(self, token):
        self._wrap(self.cam.goto_preset, token)

    def set_preset(self, name):
        return self._wrap(self.cam.set_preset, name)


# ---------------------------------------------------------------------- escolha automática
def brand_from_url(url: str) -> tuple[str, int]:
    """(marca, canal) deduzidos do endereço RTSP."""
    path = urlparse(url).path + "?" + urlparse(url).query
    m = re.search(r"/cam/(?:realmonitor|playback)\?channel=(\d+)", path, re.I)
    if m:
        return "intelbras", int(m.group(1))
    m = re.search(r"/Streaming/(?:Channels|tracks)/(\d+?)0[1-9]\b", path, re.I)
    if m:
        return "hikvision", int(m.group(1))
    return "onvif", 1


_cache: dict[int, tuple[tuple, object]] = {}
_cache_lock = threading.Lock()


def for_camera(cam: dict, recorder: dict | None = None):
    """Devolve o controlador PTZ desta câmera (já verificado), tentando as formas possíveis."""
    from .seguranca import decrypt, open_url

    cam = {**cam, "main_url": open_url(cam["main_url"])}
    if recorder:
        recorder = {**recorder, "password": decrypt(recorder["password"])}
        host, port = recorder["host"], int(recorder["http_port"] or 80)
        user, password = recorder["username"], recorder["password"]
        brand, channel = recorder["brand"], int(cam.get("channel") or 1)
    else:
        u = urlparse(cam["main_url"])
        host, user, password = u.hostname or "", unquote(u.username or ""), unquote(u.password or "")
        port = int(cam.get("onvif_port") or 80)
        brand, channel = brand_from_url(cam["main_url"])
    if not host:
        raise PtzError("não foi possível obter o IP da câmera a partir do endereço")
    sig = (host, port, user, password, brand, channel)
    with _cache_lock:
        hit = _cache.get(cam["id"])
        if hit and hit[0] == sig:
            return hit[1]
    candidates = []
    if brand == "intelbras":
        candidates.append(DahuaPTZ(host, port, user, password, channel))
    elif brand == "hikvision":
        candidates.append(HikPTZ(host, port, user, password, channel))
    if not recorder or brand == "onvif":  # pelo NVR o ONVIF não identifica o canal
        candidates.append(OnvifPTZ(host, port, user, password))
    errors = []
    for c in candidates:
        try:
            c.probe()
        except PtzError as e:
            errors.append(f"{c.method}: {e}")
            if "senha" in str(e):
                break
            continue
        with _cache_lock:
            _cache[cam["id"]] = (sig, c)
        return c
    raise PtzError("; ".join(errors) or "PTZ indisponível")


def forget(camera_id: int):
    with _cache_lock:
        _cache.pop(camera_id, None)
