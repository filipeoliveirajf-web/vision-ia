"""Descobre o endereço RTSP de uma câmera sem ONVIF.

Pergunta direto à câmera (comando RTSP DESCRIBE, o mesmo que um player faz ao abrir o vídeo) por
caminhos usados pelos fabricantes, até achar o que responde com vídeo. É rápido (só troca de
cabeçalhos, sem baixar vídeo) e cuidadoso com a senha: se a câmera recusar o usuário/senha, para na
hora, para não bloquear o acesso (muitas câmeras bloqueiam o IP após algumas senhas erradas).
"""
from __future__ import annotations

import base64
import hashlib
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote

# (marca, nome, caminho principal, caminho secundário). {ch} = canal (1, 2, ...); {u}/{p} = usuário/senha
FAMILIES: list[tuple[str, str, str, str | None]] = [
    ("intelbras", "Intelbras / Dahua / Imou / Amcrest", "/cam/realmonitor?channel={ch}&subtype=0", "/cam/realmonitor?channel={ch}&subtype=1"),
    ("hikvision", "Hikvision / Hilook", "/Streaming/Channels/{ch}01", "/Streaming/Channels/{ch}02"),
    ("ezviz", "Hikvision antiga / Ezviz", "/h264/ch{ch}/main/av_stream", "/h264/ch{ch}/sub/av_stream"),
    ("tapo", "TP-Link Tapo / VIGI", "/stream1", "/stream2"),
    ("uniview", "Uniview", "/unicast/c{ch}/s0/live", "/unicast/c{ch}/s1/live"),
    ("uniview2", "Uniview (antiga)", "/media/video1", "/media/video2"),
    ("reolink", "Reolink", "/h264Preview_0{ch}_main", "/h264Preview_0{ch}_sub"),
    ("reolink2", "Reolink (H.265)", "/Preview_0{ch}_main", "/Preview_0{ch}_sub"),
    ("hisilicon", "Genérica (HiSilicon: Giga, Jortan, Tecvoz e outras)", "/11", "/12"),
    ("xiongmai", "Xiongmai / iCSee / XMEye", "/user={u}&password={p}&channel={ch}&stream=0.sdp", "/user={u}&password={p}&channel={ch}&stream=1.sdp"),
    ("v380", "V380 / Yoosee", "/onvif1", "/onvif2"),
    ("axis", "Axis", "/axis-media/media.amp", None),
    ("hanwha", "Hanwha / Samsung Wisenet", "/profile2/media.smp", "/profile3/media.smp"),
    ("foscam", "Foscam", "/videoMain", "/videoSub"),
    ("vivotek", "Vivotek", "/live.sdp", "/live2.sdp"),
    ("milesight", "Milesight", "/main", "/sub"),
    ("bosch", "Bosch", "/?inst=1", "/?inst=2"),
    ("panasonic", "Panasonic", "/MediaInput/h264/stream_1", "/MediaInput/h264/stream_2"),
    ("grandstream", "Grandstream", "/0", "/4"),
    ("live_ch", "Genérica (/live/ch00_0)", "/live/ch00_0", "/live/ch00_1"),
    ("live_main", "Genérica (/live/main)", "/live/main", "/live/sub"),
    ("ch0", "Genérica (/ch0_0.h264)", "/ch0_0.h264", "/ch0_1.h264"),
    ("av0", "Genérica (/av0_0)", "/av0_0", "/av0_1"),
    ("h264", "Genérica (/h264)", "/h264", None),
    ("live", "Genérica (/live)", "/live", None),
    ("video1", "Genérica (/video1)", "/video1", "/video2"),
    ("stream0", "Genérica (/stream0)", "/stream0", "/stream1"),
    ("onvif_profile", "Genérica (/onvif/profile1)", "/onvif/profile1/media.smp", "/onvif/profile2/media.smp"),
    ("raiz", "Genérica (endereço raiz)", "/", None),
]

# Palavras no cabeçalho "Server" da câmera que indicam a marca (testa essa família primeiro)
SERVER_HINTS = [
    (r"dahua|intelbras|imou|amcrest|rtsp server/1\.0", ["intelbras"]),
    (r"hikvision|hik|ezviz", ["hikvision", "ezviz"]),
    (r"uniview|unv", ["uniview", "uniview2"]),
    (r"axis", ["axis"]),
    (r"tp-?link|tapo|vigi", ["tapo"]),
    (r"reolink", ["reolink", "reolink2"]),
    (r"hanwha|samsung|wisenet", ["hanwha"]),
    (r"xiongmai|xm|h264dvr|icsee", ["xiongmai", "hisilicon"]),
    (r"hisilicon|hi3|ipcam", ["hisilicon", "live_ch", "av0"]),
    (r"vivotek", ["vivotek"]),
    (r"foscam", ["foscam"]),
    (r"milesight", ["milesight"]),
    (r"bosch", ["bosch"]),
    (r"panasonic", ["panasonic"]),
    (r"grandstream", ["grandstream"]),
]

TIMEOUT = 4.0


class DetectError(Exception):
    pass


@dataclass
class Reply:
    status: int
    headers: dict
    body: str
    authed: bool = False  # a resposta veio depois de enviarmos usuário e senha


def _recv(sock: socket.socket) -> Reply:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("a câmera encerrou a conexão")
        data += chunk
        if len(data) > 65536:
            raise ConnectionError("resposta inválida")
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    m = re.match(r"RTSP/\d\.\d\s+(\d+)", lines[0])
    if not m:
        raise ConnectionError("não é um serviço RTSP")
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        k, _, v = ln.partition(":")
        k = k.strip().lower()
        # pode haver mais de um WWW-Authenticate (Basic e Digest): guarda todos
        headers[k] = (headers[k] + "\n" + v.strip()) if k in headers else v.strip()
    size = int(headers.get("content-length", "0") or 0)
    while len(rest) < size:
        chunk = sock.recv(4096)
        if not chunk:
            break
        rest += chunk
    return Reply(int(m.group(1)), headers, rest[:size].decode("utf-8", "replace"))


def _auth_header(challenge: str, method: str, uri: str, user: str, password: str) -> str | None:
    digest = next((c for c in challenge.split("\n") if c.lower().startswith("digest")), None)
    if digest:
        f = dict(re.findall(r'(\w+)="?([^",]*)"?', digest[6:]))
        realm, nonce = f.get("realm", ""), f.get("nonce", "")
        ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        if "auth" in f.get("qop", "").split(","):
            cnonce, nc = "0a4f113b", "00000001"
            resp = hashlib.md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}".encode()).hexdigest()
            return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                    f'response="{resp}", qop=auth, nc={nc}, cnonce="{cnonce}"'
                    + (f', opaque="{f["opaque"]}"' if "opaque" in f else ""))
        resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
        return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}"'
                + (f', opaque="{f["opaque"]}"' if "opaque" in f else ""))
    if any(c.lower().startswith("basic") for c in challenge.split("\n")):
        return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    return None


def describe(host: str, port: int, path: str, user: str, password: str, timeout: float = TIMEOUT) -> Reply:
    """DESCRIBE com autenticação (Basic ou Digest). Devolve a resposta final."""
    uri = f"rtsp://{host}:{port}{path}"
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        cseq = 1

        def send(extra: str = "") -> Reply:
            nonlocal cseq
            req = (f"DESCRIBE {uri} RTSP/1.0\r\nCSeq: {cseq}\r\nAccept: application/sdp\r\n"
                   f"User-Agent: Vision IA\r\n{extra}\r\n")
            cseq += 1
            sock.sendall(req.encode("latin-1"))
            return _recv(sock)

        r = send()
        if r.status == 401 and (user or password):
            auth = _auth_header(r.headers.get("www-authenticate", ""), "DESCRIBE", uri, user, password)
            if auth:
                r2 = send(f"Authorization: {auth}\r\n")
                r2.headers.setdefault("server", r.headers.get("server", ""))
                r2.authed = True
                return r2
        return r


def _has_video(r: Reply) -> bool:
    return r.status == 200 and "m=video" in r.body


def _sdp_info(body: str) -> dict:
    info = {}
    m = re.search(r"a=rtpmap:\d+\s+([A-Za-z0-9\-]+)/", body[body.find("m=video"):])
    if m:
        info["codec"] = {"H264": "h264", "H265": "hevc", "JPEG": "mjpeg"}.get(m.group(1).upper(), m.group(1).lower())
    m = re.search(r"a=x-dimensions:(\d+),(\d+)", body) or re.search(r"a=framesize:\d+\s+(\d+)-(\d+)", body)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    return info


def build_url(host: str, port: int, path: str, user: str, password: str) -> str:
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
    return f"rtsp://{auth}{host}:{port}{path}"


def _fill(path: str, ch: int, user: str, password: str) -> str:
    return path.replace("{ch}", str(ch)).replace("{u}", quote(user, safe="")).replace("{p}", quote(password, safe=""))


def detect(host: str, port: int = 554, user: str = "", password: str = "", channel: int = 1,
           brand_hint: str = "", deadline: float = 45.0) -> dict:
    """Procura o endereço do fluxo principal (e do secundário) da câmera.

    Devolve {brand, brand_name, main_url, sub_url, main: {...}, sub: {...}, tried}.
    Erros (câmera fora do ar, senha errada, nenhum caminho) viram DetectError com mensagem amigável.
    """
    host = host.strip()
    if not host:
        raise DetectError("Informe o IP da câmera.")
    start = time.time()
    ch = max(1, int(channel or 1))

    # 1) A câmera responde RTSP nesta porta? (e qual marca ela diz ser)
    try:
        first = describe(host, port, _fill(FAMILIES[0][2], ch, user, password), user, password)
    except socket.timeout:
        raise DetectError(f"A câmera {host} não respondeu na porta {port} (tempo esgotado). Confira o IP e a porta RTSP.")
    except ConnectionRefusedError:
        raise DetectError(f"A câmera {host} recusou a conexão na porta {port}. Confira a porta RTSP (normalmente 554) "
                          "e se o RTSP está ativado na câmera.")
    except OSError as e:
        raise DetectError(f"Não foi possível conectar em {host}:{port}: {e}")

    server = (first.headers.get("server", "") or "").lower()
    order = [f[0] for f in FAMILIES]
    preferred: list[str] = []
    if brand_hint:
        preferred += [k for k in order if k == brand_hint or k.startswith(brand_hint)]
    for pat, keys in SERVER_HINTS:
        if server and re.search(pat, server):
            preferred += keys
    order = list(dict.fromkeys(preferred + order))
    fams = {f[0]: f for f in FAMILIES}

    tried: list[dict] = []
    found = None
    refused = None  # 401: senha recusada (ou câmera pedindo senha que não foi informada)

    def check(r: Reply):
        nonlocal refused
        if r.status == 401 and refused is None:
            refused = r

    if _has_video(first):
        found = FAMILIES[0]
    tried.append({"path": FAMILIES[0][2], "status": first.status})
    check(first)

    # 2) Demais caminhos, três por vez (as câmeras aceitam poucas conexões ao mesmo tempo)
    rest = [fams[k] for k in order if k != FAMILIES[0][0]]
    with ThreadPoolExecutor(3) as pool:
        i = 0
        while not found and refused is None and i < len(rest):
            if time.time() - start > deadline:
                break
            batch = rest[i:i + 3]
            i += 3
            futs = [(fam, pool.submit(describe, host, port, _fill(fam[2], ch, user, password), user, password)) for fam in batch]
            for fam, fut in futs:
                try:
                    r = fut.result()
                except OSError as e:
                    tried.append({"path": fam[2], "error": str(e)})
                    continue
                tried.append({"path": fam[2], "status": r.status})
                check(r)
                if _has_video(r) and not found:
                    found = fam

    # Senha recusada: para na primeira recusa, para não bloquear o usuário na câmera
    # (muitas câmeras bloqueiam o acesso por alguns minutos após algumas senhas erradas)
    if not found and refused is not None:
        if refused.authed:
            raise DetectError("A câmera recusou o usuário ou a senha. Confira os dados de acesso e tente de novo "
                              "(atenção: muitas câmeras bloqueiam o acesso por alguns minutos após várias senhas erradas).")
        raise DetectError("A câmera pede usuário e senha. Preencha os dados de acesso e tente de novo.")

    if not found:
        raise DetectError("Nenhum endereço conhecido respondeu com vídeo. Ative o RTSP na câmera, confira a porta, "
                          "ou informe o endereço completo (modo avançado) do manual do fabricante.")

    key, name, main_p, sub_p = found
    main_path = _fill(main_p, ch, user, password)
    r = describe(host, port, main_path, user, password)
    result = {
        "brand": key, "brand_name": name, "server": first.headers.get("server", ""),
        "main_url": build_url(host, port, main_path, user, password), "main": _sdp_info(r.body),
        "sub_url": "", "sub": {}, "tried": len(tried),
    }
    if sub_p:
        sub_path = _fill(sub_p, ch, user, password)
        try:
            rs = describe(host, port, sub_path, user, password)
            if _has_video(rs) and sub_path != main_path:
                result["sub_url"] = build_url(host, port, sub_path, user, password)
                result["sub"] = _sdp_info(rs.body)
        except OSError:
            pass
    # Confirma abrindo o vídeo de verdade (e lê a resolução), os dois fluxos ao mesmo tempo
    from .video import probe

    urls = [("main", result["main_url"])] + ([("sub", result["sub_url"])] if result["sub_url"] else [])
    with ThreadPoolExecutor(2) as pool:
        probes = list(pool.map(lambda kv: (kv[0], probe(kv[1])), urls))
    for which, (info, err) in probes:
        if info:
            result[which] = {"codec": info.get("codec_name", ""), "width": info.get("width"), "height": info.get("height")}
        elif which == "main":
            raise DetectError(f"Endereço encontrado ({name}), mas o vídeo não abriu: {err}")
        else:
            result["sub_url"], result["sub"] = "", {}
    result["seconds"] = round(time.time() - start, 1)
    return result
