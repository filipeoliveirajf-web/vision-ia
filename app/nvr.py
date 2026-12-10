"""Gravadores DVR/NVR: lista de canais (com os nomes cadastrados no aparelho), endereços de vídeo
e gravações armazenadas no próprio gravador.

- Intelbras / Dahua (NVD, MHDX, NVR, XVR): API HTTP (CGI) com autenticação Digest e, quando o CGI
  está desligado no aparelho (comum nos firmwares novos), a API RPC2 que a própria página web do gravador usa.
  As gravações são reproduzidas pelo RTSP (/cam/playback), que funciona mesmo sem a API HTTP.
- Hikvision: ISAPI.
- Outras marcas: canais pelo ONVIF (só ao vivo; sem acesso às gravações do aparelho).
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import onvif


class RecorderError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# Respostas do CGI que indicam "API desligada ou inexistente" (tenta a RPC2 em seguida)
_CGI_OFF = (403, 404, 405, 501)


def _auth(user: str, password: str) -> str:
    return f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""


class Recorder:
    def __init__(self, brand: str, host: str, http_port: int = 80, rtsp_port: int = 554,
                 username: str = "", password: str = "", timeout: float = 8):
        self.brand = brand
        self.host = host.strip()
        self.http_port = int(http_port or 80)
        self.rtsp_port = int(rtsp_port or 554)
        self.user = username
        self.password = password
        self.timeout = timeout

    # ------------------------------------------------------------------ HTTP com Digest/Basic
    def _request(self, path: str, data: bytes | None = None, content_type: str = "application/xml",
                 timeout: float | None = None) -> str:
        url = f"http://{self.host}:{self.http_port}{path}"
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, url, self.user, self.password)
        opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr),
                                             urllib.request.HTTPBasicAuthHandler(mgr))
        req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                     headers={"Content-Type": content_type} if data is not None else {})
        try:
            with opener.open(req, timeout=timeout or self.timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RecorderError("usuário ou senha recusados pelo gravador", 401)
            if e.code == 404:
                raise RecorderError("o gravador não reconheceu o comando (fabricante errado?)", 404)
            raise RecorderError(f"o gravador respondeu com erro HTTP {e.code}", e.code)
        except (urllib.error.URLError, OSError) as e:
            raise RecorderError(f"sem resposta em {self.host}:{self.http_port} ({getattr(e, 'reason', e)}). "
                                "Confira o IP e a porta HTTP do gravador.")

    # ------------------------------------------------------------------ informações e canais
    def info(self) -> dict:
        if self.brand == "auto":
            errors = []
            for brand in ("intelbras", "hikvision", "onvif"):
                self.brand = brand
                try:
                    return self.info()
                except RecorderError as e:
                    if "senha" in str(e) or "sem resposta" in str(e):
                        self.brand = "auto"
                        raise
                    errors.append(str(e))
            self.brand = "auto"
            raise RecorderError("não foi possível identificar o gravador (Intelbras/Dahua, Hikvision ou ONVIF). "
                                "Confira IP, porta HTTP e se o ONVIF está ativo.")
        if self.brand == "intelbras":
            return self._dahua_info()
        if self.brand == "hikvision":
            return self._hik_info()
        return self._onvif_info()

    def _dahua_info(self) -> dict:
        try:
            return self._dahua_info_cgi()
        except RecorderError as e:
            if e.status not in _CGI_OFF and "não informou os canais" not in str(e):
                raise
            try:
                return self._dahua_info_rpc()
            except RecorderError as e2:
                if e2.status == 401:
                    raise
                raise e

    def _dahua_info_rpc(self) -> dict:
        with DahuaRpc(self) as rpc:
            model = ""
            for method in ("magicBox.getDeviceType", "magicBox.getMachineName"):
                try:
                    p = rpc.call(method).get("params") or {}
                    model = model or str(p.get("type") or p.get("name") or "").strip()
                except RecorderError:
                    pass
            r = rpc.call("configManager.getConfig", {"name": "ChannelTitle"})
            table = (r.get("params") or {}).get("table") or []
            if isinstance(table, dict):
                table = [table]
        if not table:
            raise RecorderError("o gravador não informou os canais. Confira se o fabricante escolhido está certo.")
        channels = [{"channel": i + 1, "name": (t or {}).get("Name", "").strip() or f"Canal {i + 1}", **self.live_urls(i + 1)}
                    for i, t in enumerate(table)]
        return {"brand": "intelbras", "model": model, "channels": channels}

    def _dahua_info_cgi(self) -> dict:
        model = ""
        try:
            for key in ("getDeviceType", "getMachineName"):
                txt = self._request(f"/cgi-bin/magicBox.cgi?action={key}")
                m = re.search(r"=(.+)", txt)
                if m and not model:
                    model = m.group(1).strip()
        except RecorderError as e:
            if "senha" in str(e):
                raise
        txt = self._request("/cgi-bin/configManager.cgi?action=getConfig&name=ChannelTitle")
        names: dict[int, str] = {}
        for idx, name in re.findall(r"table\.ChannelTitle\[(\d+)\]\.Name=(.*)", txt):
            names[int(idx) + 1] = name.strip()
        if not names:
            raise RecorderError("o gravador não informou os canais. Confira se o fabricante escolhido está certo.")
        channels = [{"channel": ch, "name": names[ch] or f"Canal {ch}", **self.live_urls(ch)} for ch in sorted(names)]
        return {"brand": "intelbras", "model": model, "channels": channels}

    def _hik_info(self) -> dict:
        model = ""
        try:
            m = re.search(r"<model>([^<]+)</model>", self._request("/ISAPI/System/deviceInfo"))
            model = m.group(1).strip() if m else ""
        except RecorderError as e:
            if "senha" in str(e):
                raise
        channels: list[dict] = []
        for path, tag in (("/ISAPI/ContentMgmt/InputProxy/channels", "InputProxyChannel"),
                          ("/ISAPI/System/Video/inputs/channels", "VideoInputChannel")):
            try:
                root = ET.fromstring(self._request(path))
            except (RecorderError, ET.ParseError):
                continue
            for ch in root.iter():
                if not ch.tag.endswith(tag):
                    continue
                cid = ch.find("{*}id")
                name = ch.find("{*}name")
                if cid is None or not (cid.text or "").strip().isdigit():
                    continue
                n = int(cid.text)
                if any(c["channel"] == n for c in channels):
                    continue
                channels.append({"channel": n, "name": (name.text or "").strip() if name is not None else f"Canal {n}",
                                 **self.live_urls(n)})
        if not channels:
            raise RecorderError("o gravador não informou os canais. Confira se o fabricante escolhido está certo.")
        channels.sort(key=lambda c: c["channel"])
        return {"brand": "hikvision", "model": model, "channels": channels}

    def _onvif_info(self) -> dict:
        cam = onvif.OnvifCamera(self.host, self.http_port, self.user, self.password)
        try:
            cam.connect_media()
            uris = cam.stream_uris_all()
        except onvif.OnvifError as e:
            raise RecorderError(str(e))
        # Agrupa os perfis por fonte de vídeo (cada canal tem normalmente um perfil principal e um secundário)
        by_source: dict[str, list[dict]] = {}
        for u in uris:
            by_source.setdefault(u["source"] or u["token"], []).append(u)
        channels = []
        for i, (src, profs) in enumerate(by_source.items(), start=1):
            profs.sort(key=lambda p: -(p["width"] * p["height"]))
            channels.append({"channel": i, "name": profs[0]["source_name"] or profs[0]["name"] or f"Canal {i}",
                             "main_url": profs[0]["url"], "sub_url": profs[1]["url"] if len(profs) > 1 else ""})
        return {"brand": "onvif", "model": "", "channels": channels}

    # ------------------------------------------------------------------ endereços de vídeo
    def _rtsp(self, path: str) -> str:
        return f"rtsp://{_auth(self.user, self.password)}{self.host}:{self.rtsp_port}{path}"

    def live_urls(self, ch: int) -> dict:
        if self.brand == "intelbras":
            return {"main_url": self._rtsp(f"/cam/realmonitor?channel={ch}&subtype=0"),
                    "sub_url": self._rtsp(f"/cam/realmonitor?channel={ch}&subtype=1")}
        if self.brand == "hikvision":
            return {"main_url": self._rtsp(f"/Streaming/Channels/{ch}01"),
                    "sub_url": self._rtsp(f"/Streaming/Channels/{ch}02")}
        return {"main_url": "", "sub_url": ""}

    def supports_playback(self) -> bool:
        return self.brand in ("intelbras", "hikvision")

    def playback_url(self, ch: int, start: datetime, end: datetime) -> str:
        if self.brand == "intelbras":
            f = "%Y_%m_%d_%H_%M_%S"
            return self._rtsp(f"/cam/playback?channel={ch}&subtype=0&starttime={start.strftime(f)}&endtime={end.strftime(f)}")
        if self.brand == "hikvision":
            f = "%Y%m%dT%H%M%SZ"  # a Hikvision usa o horário local do aparelho com o sufixo Z
            return self._rtsp(f"/Streaming/tracks/{ch}01?starttime={start.strftime(f)}&endtime={end.strftime(f)}")
        raise RecorderError("reprodução das gravações do gravador disponível só para Intelbras/Dahua e Hikvision")

    # ------------------------------------------------------------------ gravações do dia
    def find_records(self, ch: int, day_start: datetime, day_end: datetime) -> list[dict]:
        if self.brand == "intelbras":
            return self._dahua_find(ch, day_start, day_end)
        if self.brand == "hikvision":
            return self._hik_find(ch, day_start, day_end)
        raise RecorderError("busca de gravações do gravador disponível só para Intelbras/Dahua e Hikvision")

    def _dahua_find(self, ch: int, start: datetime, end: datetime) -> list[dict]:
        try:
            return self._dahua_find_cgi(ch, start, end)
        except RecorderError as e:
            if e.status not in _CGI_OFF:
                raise
            try:
                return self._dahua_find_rpc(ch, start, end)
            except RecorderError as e2:
                if e2.status == 401:
                    raise
                raise RecorderError(f"{e2} (API HTTP do gravador: {e})", e2.status)

    def _dahua_find_rpc(self, ch: int, start: datetime, end: datetime) -> list[dict]:
        out: list[dict] = []
        with DahuaRpc(self, timeout=max(self.timeout, 20)) as rpc:
            oid = rpc.call("mediaFileFind.factory.create").get("result")
            if not oid:
                raise RecorderError("o gravador não abriu a busca de gravações")
            try:
                cond = {"Channel": ch - 1, "StartTime": start.strftime("%Y-%m-%d %H:%M:%S"),
                        "EndTime": end.strftime("%Y-%m-%d %H:%M:%S"), "Types": ["dav"], "VideoStream": "Main"}
                if not rpc.call("mediaFileFind.findFile", {"condition": cond}, obj=oid).get("result"):
                    return []
                for _ in range(50):
                    p = rpc.call("mediaFileFind.findNextFile", {"count": 100}, obj=oid).get("params") or {}
                    infos = p.get("infos") or []
                    for it in infos:
                        try:
                            s = datetime.strptime(it["StartTime"], "%Y-%m-%d %H:%M:%S")
                            e = datetime.strptime(it["EndTime"], "%Y-%m-%d %H:%M:%S")
                        except (KeyError, TypeError, ValueError):
                            continue
                        evs = it.get("Events") or []
                        out.append({"start": s.timestamp(), "end": e.timestamp(), "type": evs[0] if evs else ""})
                    if len(infos) < 100 or int(p.get("found") or 0) < 100:
                        break
            finally:
                for m in ("mediaFileFind.close", "mediaFileFind.destroy"):
                    try:
                        rpc.call(m, obj=oid)
                    except RecorderError:
                        pass
        return _merge(out)

    def _dahua_find_cgi(self, ch: int, start: datetime, end: datetime) -> list[dict]:
        obj = re.search(r"result=(\d+)", self._request("/cgi-bin/mediaFileFind.cgi?action=factory.create"))
        if not obj:
            raise RecorderError("o gravador não abriu a busca de gravações")
        oid = obj.group(1)
        fmt = lambda d: quote(d.strftime("%Y-%m-%d %H:%M:%S"))  # noqa: E731
        out: list[dict] = []
        try:
            try:
                ok = self._request(f"/cgi-bin/mediaFileFind.cgi?action=findFile&object={oid}&condition.Channel={ch}"
                                   f"&condition.StartTime={fmt(start)}&condition.EndTime={fmt(end)}"
                                   "&condition.Types[0]=dav", timeout=max(self.timeout, 20))
            except RecorderError as e:
                if e.status == 400:  # vários Intelbras/Dahua respondem "Error" (400) quando não há arquivos
                    return []
                raise
            if "OK" not in ok:
                return []
            for _ in range(50):  # até 5000 arquivos
                txt = self._request(f"/cgi-bin/mediaFileFind.cgi?action=findNextFile&object={oid}&count=100",
                                    timeout=max(self.timeout, 20))
                found = re.search(r"found=(\d+)", txt)
                items: dict[str, dict] = {}
                for idx, key, val in re.findall(r"items\[(\d+)\]\.(\w+)=(.*)", txt):
                    items.setdefault(idx, {})[key] = val.strip()
                for it in items.values():
                    try:
                        s = datetime.strptime(it["StartTime"], "%Y-%m-%d %H:%M:%S")
                        e = datetime.strptime(it["EndTime"], "%Y-%m-%d %H:%M:%S")
                    except (KeyError, ValueError):
                        continue
                    out.append({"start": s.timestamp(), "end": e.timestamp(), "type": it.get("Events[0]", "")})
                if not found or int(found.group(1)) < 100:
                    break
        finally:
            for action in ("close", "destroy"):
                try:
                    self._request(f"/cgi-bin/mediaFileFind.cgi?action={action}&object={oid}")
                except RecorderError:
                    pass
        return _merge(out)

    def _hik_find(self, ch: int, start: datetime, end: datetime) -> list[dict]:
        f = "%Y-%m-%dT%H:%M:%SZ"
        out: list[dict] = []
        pos = 0
        for _ in range(20):
            body = (f"<?xml version=\"1.0\" encoding=\"UTF-8\"?><CMSearchDescription><searchID>{uuid.uuid4()}</searchID>"
                    f"<trackList><trackID>{ch}01</trackID></trackList><timeSpanList><timeSpan>"
                    f"<startTime>{start.strftime(f)}</startTime><endTime>{end.strftime(f)}</endTime></timeSpan></timeSpanList>"
                    f"<maxResults>100</maxResults><searchResultPostion>{pos}</searchResultPostion>"
                    "<metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>"
                    "</CMSearchDescription>")
            root = ET.fromstring(self._request("/ISAPI/ContentMgmt/search", body.encode()))
            items = [i for i in root.iter() if i.tag.endswith("searchMatchItem")]
            for it in items:
                s = it.find(".//{*}startTime")
                e = it.find(".//{*}endTime")
                try:
                    out.append({"start": datetime.strptime(s.text.strip(), f).timestamp(),
                                "end": datetime.strptime(e.text.strip(), f).timestamp(), "type": ""})
                except (AttributeError, ValueError):
                    continue
            status = root.find(".//{*}responseStatusStrg")
            pos += len(items)
            if not items or status is None or status.text != "MORE":
                break
        return _merge(out)


class DahuaRpc:
    """API RPC2 dos Intelbras/Dahua (a mesma da página web do aparelho). Funciona com o CGI desligado."""

    def __init__(self, rec: Recorder, timeout: float | None = None):
        self.rec = rec
        self.base = f"http://{rec.host}:{rec.http_port}"
        self.timeout = timeout or rec.timeout
        self.session = None
        self._id = 0

    def _post(self, path: str, body: dict) -> dict:
        self._id += 1
        body = {**body, "id": self._id}
        if self.session is not None:
            body["session"] = self.session
        headers = {"Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest"}
        if self.session:
            headers["Cookie"] = f"WebClientSessionID={self.session}; DWebClientSessionID={self.session}"
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8", errors="replace") or "{}")
        except urllib.error.HTTPError as e:
            # status 0: só o login recusado na própria RPC2 conta como senha errada
            raise RecorderError(f"o gravador não aceitou a API RPC2 (HTTP {e.code})")
        except ValueError:
            raise RecorderError("resposta inválida da API RPC2 do gravador")
        except (urllib.error.URLError, OSError) as e:
            raise RecorderError(f"sem resposta em {self.rec.host}:{self.rec.http_port} ({getattr(e, 'reason', e)}). "
                                "Confira o IP e a porta HTTP do gravador.")

    def login(self):
        user, pw = self.rec.user, self.rec.password
        params = {"userName": user, "password": "", "clientType": "Web3.0", "loginType": "Direct"}
        first = self._post("/RPC2_Login", {"method": "global.login", "params": params})
        self.session = first.get("session")
        if first.get("result") is True:
            return
        ch = first.get("params") or {}
        enc = ch.get("encryption") or "Default"
        if enc == "Basic":
            pw2 = base64.b64encode(f"{user}:{pw}".encode()).decode()
        elif enc == "Default":
            md5 = lambda t: hashlib.md5(t.encode()).hexdigest().upper()  # noqa: E731
            realm, rnd = ch.get("realm", ""), ch.get("random", "")
            pw2 = md5(user + ":" + rnd + ":" + md5(user + ":" + realm + ":" + pw))
        else:
            raise RecorderError(f"o gravador pede um tipo de senha não suportado ({enc})")
        r = self._post("/RPC2_Login", {"method": "global.login", "params": {
            **params, "password": pw2, "authorityType": enc, "passwordType": enc}})
        if r.get("result") is not True:
            err = (r.get("error") or {})
            code = err.get("code")
            if code in (268632085, 268632081):
                raise RecorderError("o usuário do gravador está bloqueado por tentativas erradas; aguarde e tente de novo", 401)
            raise RecorderError("usuário ou senha recusados pelo gravador", 401)
        self.session = r.get("session") or self.session

    def call(self, method: str, params=None, obj=None) -> dict:
        body = {"method": method, "params": params}
        if obj is not None:
            body["object"] = obj
        r = self._post("/RPC2", body)
        err = r.get("error")
        if err and r.get("result") in (None, False):
            if err.get("code") in (287637505, 287637504):  # sessão inválida/expirada
                raise RecorderError("o gravador encerrou a sessão", 401)
            raise RecorderError(f"o gravador recusou o comando {method} ({err.get('message') or err.get('code')})")
        return r

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc):
        try:
            self._post("/RPC2", {"method": "global.logout", "params": None})
        except RecorderError:
            pass


# ------------------------------------------------------------------ câmera cadastrada pelo endereço do aparelho
def device_from_url(url: str | None) -> tuple[Recorder, int] | None:
    """Endereço RTSP de um Intelbras/Dahua (/cam/realmonitor?channel=N) ou Hikvision (/Streaming/Channels/N01):
    o próprio aparelho (NVD/NVR/DVR ou câmera com cartão) tem as gravações desse canal."""
    if not url or not url.lower().startswith("rtsp://"):
        return None
    try:
        u = urlsplit(url)
        port = u.port or 554
    except ValueError:
        return None
    if not u.hostname:
        return None
    user, pw = unquote(u.username or ""), unquote(u.password or "")
    path = u.path.lower()
    if path.rstrip("/") == "/cam/realmonitor":
        try:
            ch = int((parse_qs(u.query).get("channel") or ["1"])[0])
        except ValueError:
            return None
        return Recorder("intelbras", u.hostname, 80, port, user, pw), max(1, ch)
    m = re.match(r"^/(?:isapi/)?streaming/channels/(\d+)/?$", path)
    if m and len(m.group(1)) >= 3:
        return Recorder("hikvision", u.hostname, 80, port, user, pw), max(1, int(m.group(1)) // 100)
    m = re.match(r"^/h26[45]/ch(\d+)/(?:main|sub)/av_stream/?$", path)
    if m:
        return Recorder("hikvision", u.hostname, 80, port, user, pw), max(1, int(m.group(1)))
    return None


def _merge(items: list[dict], gap: float = 2) -> list[dict]:
    """Junta arquivos seguidos num único trecho para a linha do tempo."""
    items = sorted(items, key=lambda x: x["start"])
    merged: list[dict] = []
    for it in items:
        if merged and it["start"] - merged[-1]["end"] <= gap:
            merged[-1]["end"] = max(merged[-1]["end"], it["end"])
        else:
            merged.append(dict(it))
    return merged


def from_row(r: dict) -> Recorder:
    from .seguranca import decrypt

    return Recorder(r["brand"], r["host"], r["http_port"], r["rtsp_port"], r["username"], decrypt(r["password"]))


def day_bounds(date: str) -> tuple[datetime, datetime]:
    d = datetime.strptime(date, "%Y-%m-%d")
    return d, d + timedelta(hours=23, minutes=59, seconds=59)


def now() -> float:
    return time.time()
