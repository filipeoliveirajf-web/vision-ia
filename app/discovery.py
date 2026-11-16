"""Busca de câmeras na rede local.

1. ONVIF WS-Discovery: mensagem "Probe" em multicast (239.255.255.250:3702); as câmeras com ONVIF
   ativo respondem com o endereço do serviço, fabricante e modelo.
2. Varredura das portas típicas de câmeras na rede de cada placa de rede (/24):
   554 (RTSP), 80 (web/ONVIF), 37777 (Intelbras/Dahua) e 8000 (Hikvision).
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

WS_ADDR = ("239.255.255.250", 3702)
PORTS = {554: "rtsp", 80: "http", 37777: "intelbras_dahua", 8000: "hikvision"}

PROBE = """<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"
 xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
<e:Header><w:MessageID>uuid:{id}</w:MessageID><w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>
<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>
<e:Body><d:Probe>{types}</d:Probe></e:Body></e:Envelope>"""


def local_ipv4() -> list[str]:
    """Endereços IPv4 das placas de rede deste computador (redes privadas)."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # placa usada para a rota padrão
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if ipaddress.ip_address(ip).is_private
                  and not ip.startswith(("127.", "169.254.")))


def _networks() -> list[ipaddress.IPv4Network]:
    env = os.environ.get("VMS_SCAN_NETWORKS", "").strip()  # ex.: "192.168.1.0/24,10.0.0.0/24"
    if env:
        return [ipaddress.ip_network(n.strip(), strict=False) for n in env.split(",") if n.strip()]
    nets = []
    for ip in local_ipv4():
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
        if net not in nets:
            nets.append(net)
    return nets[:4]


# ---------------------------------------------------------------------- ONVIF WS-Discovery
def _scope(scopes: str, key: str) -> str:
    m = re.search(rf"onvif://www\.onvif\.org/{key}/(\S+)", scopes)
    return unquote(m.group(1)).replace("_", " ") if m else ""


def ws_discovery(timeout: float = 3.0) -> dict[str, dict]:
    found: dict[str, dict] = {}
    target = os.environ.get("VMS_DISCOVERY_ADDR")  # para testes: "127.0.0.1:3702"
    dest = (target.split(":")[0], int(target.split(":")[1])) if target else WS_ADDR
    sources = local_ipv4() or ["0.0.0.0"]
    if target:
        sources = ["127.0.0.1"]
    socks = []
    for src in sources:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if src != "0.0.0.0":
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(src))
            s.bind((src, 0))
            s.setblocking(False)
            for types in ("<d:Types>dn:NetworkVideoTransmitter</d:Types>", ""):
                s.sendto(PROBE.format(id=uuid.uuid4(), types=types).encode(), dest)
            socks.append(s)
        except OSError:
            continue
    end = time.time() + timeout
    while time.time() < end and socks:
        for s in socks:
            try:
                data, addr = s.recvfrom(65535)
            except (BlockingIOError, OSError):
                continue
            text = data.decode("utf-8", errors="ignore")
            xaddrs = re.search(r"<[^>]*XAddrs>([^<]+)</", text)
            scopes = re.search(r"<[^>]*Scopes[^>]*>([^<]+)</", text)
            scopes_t = scopes.group(1) if scopes else ""
            url = ""
            if xaddrs:
                # pode haver vários endereços (IPv4/IPv6); prefere o IPv4
                cands = xaddrs.group(1).split()
                url = next((u for u in cands if re.match(r"https?://\d+\.\d+\.\d+\.\d+", u)), cands[0])
            u = urlparse(url) if url else None
            ip = (u.hostname if u and u.hostname else addr[0])
            found[ip] = {
                "ip": ip,
                "onvif": True,
                "onvif_port": (u.port or 80) if u else 80,
                "name": _scope(scopes_t, "name"),
                "model": _scope(scopes_t, "hardware"),
                "vendor": _scope(scopes_t, "mfr") or _vendor_from_text(scopes_t),
            }
        time.sleep(0.05)
    for s in socks:
        s.close()
    return found


def _vendor_from_text(text: str) -> str:
    t = text.lower()
    for key, name in (("intelbras", "Intelbras"), ("dahua", "Dahua"), ("hikvision", "Hikvision"),
                      ("uniview", "Uniview"), ("axis", "Axis"), ("tp-link", "TP-Link"), ("giga", "Giga")):
        if key in t:
            return name
    return ""


# ---------------------------------------------------------------------- varredura de portas
def _open(ip: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def port_scan(networks: list[ipaddress.IPv4Network], timeout: float = 0.6) -> dict[str, dict]:
    own = set(local_ipv4())
    hosts = [str(h) for net in networks for h in net.hosts() if str(h) not in own][:1024]
    found: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=128) as pool:
        jobs = {(ip, port): pool.submit(_open, ip, port, timeout) for ip in hosts for port in PORTS}
        for (ip, port), job in jobs.items():
            if job.result():
                found.setdefault(ip, {"ip": ip, "ports": []})["ports"].append(port)
    return found


def discover(existing_hosts: set[str] | None = None) -> dict:
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ws = pool.submit(ws_discovery)
        nets = _networks()
        scan = pool.submit(port_scan, nets)
        onvif_found, scanned = ws.result(), scan.result()
    devices: dict[str, dict] = {}
    for ip in set(onvif_found) | set(scanned):
        d = {"ip": ip, "onvif": False, "onvif_port": 80, "name": "", "model": "", "vendor": "", "ports": []}
        d.update(scanned.get(ip, {}))
        d.update(onvif_found.get(ip, {}))
        ports = d.get("ports", [])
        # Aparelho que não é câmera (ex.: computador com só a porta 80) fica de fora se não tiver ONVIF
        if not d["onvif"] and 554 not in ports and 37777 not in ports and 8000 not in ports:
            continue
        if not d["vendor"]:
            d["vendor"] = "Intelbras / Dahua" if 37777 in ports else "Hikvision" if 8000 in ports else ""
        d["brand"] = ("intelbras" if 37777 in ports or d["vendor"].lower().startswith(("intelbras", "dahua"))
                      else "hikvision" if 8000 in ports or d["vendor"].lower().startswith("hik") else
                      "onvif" if d["onvif"] else "outro")
        d["added"] = ip in (existing_hosts or set())
        devices[ip] = d
    return {
        "networks": [str(n) for n in nets],
        "seconds": round(time.time() - t0, 1),
        "devices": sorted(devices.values(), key=lambda d: tuple(int(p) for p in d["ip"].split("."))),
    }
