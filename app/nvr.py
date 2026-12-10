"""Gravadores DVR/NVR: lista de canais (com os nomes cadastrados no aparelho), endereços de vídeo
e gravações armazenadas no próprio gravador.

- Intelbras / Dahua (NVD, MHDX, NVR, XVR): API HTTP (CGI) com autenticação Digest.
- Hikvision: ISAPI.
- Outras marcas: canais pelo ONVIF (só ao vivo; sem acesso às gravações do aparelho).
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import quote

from . import onvif


class RecorderError(Exception):
    pass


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
    def _request(self, path: str, data: bytes | None = None, content_type: str = "application/xml") -> str:
        url = f"http://{self.host}:{self.http_port}{path}"
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, url, self.user, self.password)
        opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr),
                                             urllib.request.HTTPBasicAuthHandler(mgr))
        req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                     headers={"Content-Type": content_type} if data is not None else {})
        try:
            with opener.open(req, timeout=self.timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RecorderError("usuário ou senha recusados pelo gravador")
            if e.code == 404:
                raise RecorderError("o gravador não reconheceu o comando (fabricante errado?)")
            raise RecorderError(f"o gravador respondeu com erro HTTP {e.code}")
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
        obj = re.search(r"result=(\d+)", self._request("/cgi-bin/mediaFileFind.cgi?action=factory.create"))
        if not obj:
            raise RecorderError("o gravador não abriu a busca de gravações")
        oid = obj.group(1)
        fmt = lambda d: quote(d.strftime("%Y-%m-%d %H:%M:%S"))  # noqa: E731
        out: list[dict] = []
        try:
            ok = self._request(f"/cgi-bin/mediaFileFind.cgi?action=findFile&object={oid}&condition.Channel={ch}"
                               f"&condition.StartTime={fmt(start)}&condition.EndTime={fmt(end)}"
                               "&condition.Types[0]=dav")
            if "OK" not in ok:
                return []
            for _ in range(50):  # até 5000 arquivos
                txt = self._request(f"/cgi-bin/mediaFileFind.cgi?action=findNextFile&object={oid}&count=100")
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
