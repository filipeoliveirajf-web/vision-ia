"""Webcam USB ligada no próprio servidor (Windows, DirectShow).

O endereço da câmera é `webcam:Nome%20do%20aparelho?size=1280x720&fps=30&codec=mjpeg` (sem `//`: não há IP).
A webcam só pode ser aberta por um programa de cada vez e não manda H.264: um único FFmpeg a abre, converte UMA vez
e entrega o mesmo vídeo para a gravação e para os decodificadores locais (muxer "tee"). Daí em diante ela é uma
câmera como as outras (ao vivo, analíticos, placas, rostos).
"""
from __future__ import annotations

import os
import re
import subprocess
from urllib.parse import parse_qs, quote, unquote, urlencode

from . import config

PREFIX = "webcam:"
MAX_FPS = 15            # quadros por segundo gravados (a conversão usa o processador)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DEVICE = re.compile(r'"(?P<name>.+)" \((?P<kind>[^)]*)\)\s*$')
_ALT = re.compile(r'Alternative name "(?P<alt>.+)"\s*$')
_MODE = re.compile(r"(?P<kind>vcodec|pixel_format)=(?P<fmt>\S+)\s+min s=\d+x\d+ fps=[\d.]+ "
                   r"max s=(?P<w>\d+)x(?P<h>\d+) fps=(?P<fps>[\d.]+)")


def supported() -> bool:
    return os.name == "nt"


def is_webcam(url: str | None) -> bool:
    return (url or "").strip().lower().startswith(PREFIX)


def build(name: str, mode: dict | None = None) -> str:
    q = {}
    if mode:
        q = {"size": f"{mode['width']}x{mode['height']}", "fps": mode["fps"], mode["kind"]: mode["format"]}
    return PREFIX + quote(name, safe="") + (f"?{urlencode(q)}" if q else "")


def parse(url: str) -> dict:
    """{name, size, fps, codec, pix}. Levanta ValueError se o endereço não for válido."""
    name, _, query = url.strip()[len(PREFIX):].partition("?")
    name = unquote(name).strip()
    q = {k: v[0] for k, v in parse_qs(query).items()}
    if not is_webcam(url) or not name or len(name) > 400 or re.search(r"[\x00-\x1f\"]", name):
        raise ValueError("Escolha a webcam na lista")
    for key, rule in (("size", r"\d{2,5}x\d{2,5}"), ("fps", r"\d{1,3}(\.\d+)?"), ("codec", r"\w{1,20}"),
                      ("pix", r"\w{1,20}")):
        if key in q and not re.fullmatch(rule, q[key]):
            raise ValueError("Resolução da webcam inválida")
    return {"name": name, **{k: q.get(k) for k in ("size", "fps", "codec", "pix")}}


def _dshow_name(name: str) -> str:
    return "video=" + name.replace(":", "_")      # ":" separa vídeo e áudio no DirectShow


def input_args(url: str) -> list[str]:
    p = parse(url)
    args = ["-f", "dshow", "-rtbufsize", "128M"]
    if p["codec"]:
        args += ["-vcodec", p["codec"]]
    elif p["pix"]:
        args += ["-pixel_format", p["pix"]]
    if p["size"]:
        args += ["-video_size", p["size"]]
    if p["fps"]:
        args += ["-framerate", p["fps"]]
    return [*args, "-i", _dshow_name(p["name"])]


def command(url: str, segment: str | None) -> list[str]:
    """FFmpeg que abre a webcam uma vez e codifica uma vez. `segment` é o modelo dos arquivos (None = não grava)."""
    from .hardware import cpu_h264_args

    outs = []
    if segment:
        path = re.sub(r"(['|\\])", r"\\\1", segment.replace("\\", "/") if os.name == "nt" else segment)
        outs.append(f"[f=segment:segment_time={config.SEGMENT_SECONDS}:segment_atclocktime=1:reset_timestamps=1:strftime=1:"
                    "segment_format=mp4:segment_format_options=movflags=+frag_keyframe+empty_moov+default_base_moof]"
                    + path)
    outs.append("[f=mpegts:max_delay=0:flush_packets=1:bsfs/v=dump_extra=freq=keyframe]pipe:1")
    return [config.FFMPEG, "-hide_banner", "-loglevel", "error", *input_args(url),
            "-map", "0:v:0", "-an", "-fpsmax", str(MAX_FPS), "-pix_fmt", "yuv420p", *cpu_h264_args("fluxo"),
            "-g", str(MAX_FPS * 2), "-force_key_frames", "expr:gte(t,n_forced*2)", "-flags", "+global_header",
            "-f", "tee", "|".join(outs)]


# ---------------------------------------------------------------------------- aparelhos
def _ask(*args: str) -> str:
    """Consulta ao DirectShow (o FFmpeg responde no stderr e sempre termina com erro)."""
    try:
        r = subprocess.run([config.FFMPEG, "-hide_banner", *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=15, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        return r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return ""


def parse_devices(text: str) -> list[str]:
    """Nomes das webcams. Com dois aparelhos de mesmo nome, usa o nome interno do Windows (muda com a porta USB)."""
    found: list[list[str]] = []
    video = False
    for line in text.splitlines():
        if m := _ALT.search(line):
            if video and found:
                found[-1][1] = m["alt"]
        elif m := _DEVICE.search(line):
            video = "video" in m["kind"] or m["kind"] == "none"      # câmeras virtuais aparecem como "none"
            if video:
                found.append([m["name"], ""])
    names = [n for n, _ in found]
    return [alt if names.count(n) > 1 and alt else n for n, alt in found]


def parse_modes(text: str) -> list[dict]:
    """Resoluções com 10 quadros/s ou mais, da melhor para a pior; em cada uma, prefere o formato nativo MJPEG."""
    best: dict[tuple, dict] = {}
    for m in _MODE.finditer(text):
        w, h, fps = int(m["w"]), int(m["h"]), float(m["fps"])
        kind = "codec" if m["kind"] == "vcodec" else "pix"
        rank = (fps >= MAX_FPS, m["fmt"] == "mjpeg", kind == "pix", fps)
        if fps < 10 or w < 320 or m["fmt"] == "unknown" or w > 3840:
            continue
        if (w, h) not in best or rank > best[w, h]["rank"]:
            best[w, h] = {"width": w, "height": h, "fps": f"{fps:g}", "kind": kind, "format": m["fmt"], "rank": rank}
    return [{k: v for k, v in m.items() if k != "rank"} for _, m in sorted(best.items(), key=lambda x: -x[0][0] * x[0][1])]


def devices() -> list[dict]:
    out = []
    for name in parse_devices(_ask("-list_devices", "true", "-f", "dshow", "-i", "dummy")):
        modes = parse_modes(_ask("-list_options", "true", "-f", "dshow", "-i", _dshow_name(name)))
        out.append({"name": name, "url": build(name),
                    "modes": [{"label": f"{m['width']}×{m['height']}", "height": m["height"], "url": build(name, m)}
                              for m in modes]})
    return out


def present(url: str) -> str:
    """"" se a webcam está ligada ao computador; senão, a mensagem. Não abre o aparelho (a luz não acende)."""
    name = parse(url)["name"]
    text = _ask("-list_devices", "true", "-f", "dshow", "-i", "dummy")
    return "" if f'"{name}"' in text else "webcam não encontrada: confira se está ligada na USB deste servidor"


def probe(url: str) -> tuple[dict | None, str]:
    """Abre a webcam e lê uma imagem. Com o FFmpeg: o ffprobe não aceita a escolha do formato (MJPEG) do DirectShow."""
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", *input_args(url), "-map", "0:v:0", "-frames:v", "1",
           "-f", "image2pipe", "-c:v", "ppm", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None, "a webcam não enviou imagem: confira o cabo USB e se outro programa a está usando"
    except FileNotFoundError:
        return None, "FFmpeg não encontrado"
    m = re.match(rb"P6\s+(\d+)\s+(\d+)\s", r.stdout[:40])
    if not m:
        lines = [ln for ln in r.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
        return None, friendly_error(lines) or (lines[-1] if lines else "a webcam não enviou imagem")
    return {"codec_name": "h264", "width": int(m[1]), "height": int(m[2])}, ""      # o servidor a converte para H.264


def friendly_error(lines: list[str]) -> str | None:
    """A causa vem no meio das mensagens do DirectShow (a última é genérica)."""
    text = "\n".join(lines).lower()
    if "could not find video device" in text or "could not enumerate video devices" in text:
        return "webcam não encontrada: confira se está ligada na USB deste servidor"
    if "already in use" in text or "could not run graph" in text or "could not runfilter" in text:
        return ("a webcam está em uso por outro programa ou o Windows bloqueou o acesso "
                "(Configurações → Privacidade → Câmera)")
    if "could not set video options" in text:
        return "a webcam não aceita esta resolução: escolha outra"
    if "parou de enviar" in text:
        return "a webcam parou de enviar vídeo: confira o cabo USB"
    return None
