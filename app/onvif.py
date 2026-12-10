"""Controle PTZ (mover, zoom, presets) por ONVIF, padrão aceito pela maioria das câmeras IP.

Usuário e senha vêm do endereço RTSP da câmera. A autenticação usa WS-Security
(UsernameToken com digest) e, se a câmera exigir, HTTP Digest.
"""
from __future__ import annotations

import base64
import hashlib
import os
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

NS_DEVICE = "http://www.onvif.org/ver10/device/wsdl"
NS_MEDIA = "http://www.onvif.org/ver10/media/wsdl"
NS_PTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_SCHEMA = "http://www.onvif.org/ver10/schema"


class OnvifError(Exception):
    pass


def credentials_from_rtsp(url: str) -> tuple[str, str, str]:
    """Extrai (host, usuário, senha) do endereço RTSP da câmera."""
    u = urlparse(url)
    return u.hostname or "", unquote(u.username or ""), unquote(u.password or "")


def _security_header(user: str, password: str) -> str:
    if not user:
        return ""
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (
        '<s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/wss/2004/01/'
        'oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
        f"<Username>{_xml(user)}</Username>"
        '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0'
        f'#PasswordDigest">{digest}</Password>'
        '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0'
        f'#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
        '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
        f"{created}</Created></UsernameToken></Security></s:Header>"
    )


def _xml(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


class OnvifCamera:
    def __init__(self, host: str, port: int, user: str, password: str, timeout: float = 6):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.timeout = timeout
        self.device_url = f"http://{host}:{port}/onvif/device_service"
        self.media_url = ""
        self.ptz_url = ""
        self.profile = ""
        self.profiles: list[ET.Element] = []
        self.lock = threading.Lock()
        self._media_ready = False

    # ------------------------------------------------------------------ SOAP
    def _call(self, url: str, body: str) -> ET.Element:
        envelope = ('<?xml version="1.0" encoding="UTF-8"?>'
                    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    f"{_security_header(self.user, self.password)}<s:Body>{body}</s:Body></s:Envelope>")
        data = envelope.encode()
        headers = {"Content-Type": "application/soap+xml; charset=utf-8"}
        try:
            return self._post(url, data, headers, digest=False)
        except urllib.error.HTTPError as e:
            if e.code == 401:  # algumas câmeras exigem HTTP Digest além do WS-Security
                try:
                    return self._post(url, data, headers, digest=True)
                except urllib.error.HTTPError as e2:
                    raise OnvifError(_soap_fault(e2) or "usuário ou senha recusados pela câmera (ONVIF)")
            raise OnvifError(_soap_fault(e) or f"a câmera respondeu com erro HTTP {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise OnvifError(f"sem resposta ONVIF em {self.host}:{self.port} ({getattr(e, 'reason', e)}). "
                             "Confira se o ONVIF está ativado na câmera e a porta ONVIF.")

    def _post(self, url: str, data: bytes, headers: dict, digest: bool) -> ET.Element:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        if digest:
            mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            mgr.add_password(None, url, self.user, self.password)
            opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr))
        else:
            opener = urllib.request.build_opener()
        with opener.open(req, timeout=self.timeout) as r:
            root = ET.fromstring(r.read())
        fault = root.find(".//{*}Fault")
        if fault is not None:
            raise OnvifError(_fault_text(fault))
        return root

    # ------------------------------------------------------------------ descoberta dos serviços
    def connect_media(self):
        """Descobre os serviços da câmera e os perfis de vídeo."""
        with self.lock:
            if self._media_ready:
                return
            caps = self._call(self.device_url, f'<GetCapabilities xmlns="{NS_DEVICE}"><Category>All</Category>'
                                               "</GetCapabilities>")
            media = caps.find(".//{*}Media/{*}XAddr")
            ptz = caps.find(".//{*}PTZ/{*}XAddr")
            self.media_url = _fix_host(media.text if media is not None else self.device_url, self.host, self.port)
            self.ptz_url = _fix_host(ptz.text, self.host, self.port) if ptz is not None and (ptz.text or "").strip() else ""
            profiles = self._call(self.media_url, f'<GetProfiles xmlns="{NS_MEDIA}"/>').findall(".//{*}Profiles")
            if not profiles:
                raise OnvifError("a câmera não informou perfis de mídia")
            self.profiles = profiles
            with_ptz = [p for p in profiles if p.find("{*}PTZConfiguration") is not None]
            self.profile = (with_ptz or profiles)[0].get("token", "")
            self._media_ready = True

    def connect(self):
        """Prepara o controle PTZ (exige que a câmera tenha PTZ)."""
        self.connect_media()
        if not self.ptz_url:
            raise OnvifError("esta câmera não tem PTZ (ONVIF)")

    def _profile_uris(self, profiles: list[ET.Element]) -> list[dict]:
        out = []
        for p in profiles:
            token = p.get("token", "")
            body = (f'<GetStreamUri xmlns="{NS_MEDIA}"><StreamSetup><Stream xmlns="{NS_SCHEMA}">RTP-Unicast</Stream>'
                    f'<Transport xmlns="{NS_SCHEMA}"><Protocol>RTSP</Protocol></Transport></StreamSetup>'
                    f"<ProfileToken>{_xml(token)}</ProfileToken></GetStreamUri>")
            try:
                uri = self._call(self.media_url, body).find(".//{*}Uri")
            except OnvifError:
                continue
            if uri is None or not (uri.text or "").strip():
                continue
            w = p.find(".//{*}VideoEncoderConfiguration/{*}Resolution/{*}Width")
            h = p.find(".//{*}VideoEncoderConfiguration/{*}Resolution/{*}Height")
            enc = p.find(".//{*}VideoEncoderConfiguration/{*}Encoding")
            name = p.find("{*}Name")
            vsc = p.find("{*}VideoSourceConfiguration")
            src = vsc.find("{*}SourceToken") if vsc is not None else None
            src_name = vsc.find("{*}Name") if vsc is not None else None
            out.append({
                "token": token,
                "name": name.text if name is not None else token,
                "source": src.text if src is not None else "",
                "source_name": src_name.text if src_name is not None else "",
                "width": int(w.text) if w is not None and (w.text or "").isdigit() else 0,
                "height": int(h.text) if h is not None and (h.text or "").isdigit() else 0,
                "encoding": enc.text if enc is not None else "",
                "url": _with_credentials(uri.text.strip(), self.host, self.user, self.password),
            })
        return out

    def stream_uris(self) -> list[dict]:
        """Endereços RTSP de cada perfil de vídeo (normalmente o 1º é o principal e o 2º o secundário)."""
        self.connect_media()
        out = self._profile_uris(self.profiles[:4])
        if not out:
            raise OnvifError("a câmera não informou endereços de vídeo (RTSP)")
        return out

    def stream_uris_all(self) -> list[dict]:
        """Todos os perfis (gravadores têm um ou mais perfis por canal)."""
        self.connect_media()
        out = self._profile_uris(self.profiles[:128])
        if not out:
            raise OnvifError("o aparelho não informou endereços de vídeo (RTSP)")
        return out

    # ------------------------------------------------------------------ comandos
    def move(self, pan: float, tilt: float, zoom: float):
        self.connect()
        parts = []
        if pan or tilt:
            parts.append(f'<PanTilt xmlns="{NS_SCHEMA}" x="{_clip(pan)}" y="{_clip(tilt)}"/>')
        if zoom:
            parts.append(f'<Zoom xmlns="{NS_SCHEMA}" x="{_clip(zoom)}"/>')
        self._call(self.ptz_url, f'<ContinuousMove xmlns="{NS_PTZ}"><ProfileToken>{_xml(self.profile)}</ProfileToken>'
                                 f"<Velocity>{''.join(parts)}</Velocity></ContinuousMove>")

    def stop(self):
        self.connect()
        self._call(self.ptz_url, f'<Stop xmlns="{NS_PTZ}"><ProfileToken>{_xml(self.profile)}</ProfileToken>'
                                 "<PanTilt>true</PanTilt><Zoom>true</Zoom></Stop>")

    def presets(self) -> list[dict]:
        self.connect()
        root = self._call(self.ptz_url, f'<GetPresets xmlns="{NS_PTZ}"><ProfileToken>{_xml(self.profile)}'
                                        "</ProfileToken></GetPresets>")
        out = []
        for p in root.findall(".//{*}Preset"):
            name = p.find("{*}Name")
            out.append({"token": p.get("token", ""), "name": (name.text if name is not None else "") or p.get("token")})
        return out

    def goto_preset(self, token: str):
        self.connect()
        self._call(self.ptz_url, f'<GotoPreset xmlns="{NS_PTZ}"><ProfileToken>{_xml(self.profile)}</ProfileToken>'
                                 f"<PresetToken>{_xml(token)}</PresetToken></GotoPreset>")

    def set_preset(self, name: str) -> str:
        self.connect()
        root = self._call(self.ptz_url, f'<SetPreset xmlns="{NS_PTZ}"><ProfileToken>{_xml(self.profile)}'
                                        f"</ProfileToken><PresetName>{_xml(name)}</PresetName></SetPreset>")
        tok = root.find(".//{*}PresetToken")
        return tok.text if tok is not None else ""


def _with_credentials(uri: str, host: str, user: str, password: str) -> str:
    """Inclui usuário e senha (codificados) no endereço RTSP informado pela câmera."""
    from urllib.parse import quote

    u = urlparse(uri)
    hostname = u.hostname or host
    if hostname in ("0.0.0.0", "127.0.0.1", "localhost"):
        hostname = host
    netloc = hostname + (f":{u.port}" if u.port else "")
    if user:
        netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{netloc}"
    return u._replace(netloc=netloc).geturl()


def _clip(v: float) -> str:
    return f"{max(-1.0, min(1.0, float(v))):.2f}"


def _fix_host(xaddr: str, host: str, port: int) -> str:
    """Muitas câmeras informam o próprio IP interno no endereço do serviço; usa o IP/porta configurados."""
    u = urlparse(xaddr.strip())
    return f"http://{host}:{port}{u.path or '/onvif/device_service'}"


def _fault_text(fault: ET.Element) -> str:
    texts = [t.text.strip() for t in fault.iter() if t.text and t.text.strip()]
    msg = texts[-1] if texts else "erro ONVIF"
    if "notauthorized" in " ".join(texts).lower().replace(" ", ""):
        return "usuário ou senha recusados pela câmera (ONVIF). Confira também se o relógio da câmera está certo."
    return msg


def _soap_fault(e: urllib.error.HTTPError) -> str:
    try:
        fault = ET.fromstring(e.read()).find(".//{*}Fault")
        return _fault_text(fault) if fault is not None else ""
    except (ET.ParseError, OSError):
        return ""


# ---------------------------------------------------------------------- cache por câmera
_cache: dict[int, tuple[float, OnvifCamera]] = {}
_cache_lock = threading.Lock()


def for_camera(cam: dict) -> OnvifCamera:
    from .seguranca import open_url

    host, user, password = credentials_from_rtsp(open_url(cam["main_url"]))
    if not host:
        raise OnvifError("não foi possível obter o IP da câmera a partir do endereço RTSP")
    port = int(cam.get("onvif_port") or 80)
    key = cam["id"]
    sig = (host, port, user, password)
    with _cache_lock:
        cached = _cache.get(key)
        if cached and (cached[1].host, cached[1].port, cached[1].user, cached[1].password) == sig:
            return cached[1]
        oc = OnvifCamera(host, port, user, password)
        _cache[key] = (time.time(), oc)
        return oc


def forget(camera_id: int):
    with _cache_lock:
        _cache.pop(camera_id, None)
