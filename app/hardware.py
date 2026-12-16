"""Detecção do hardware do servidor e validação da aceleração de vídeo (Server Core 2.0, fase 0).

Regra central: nenhuma aceleração por placa de vídeo é ligada sem ter sido TESTADA neste computador.
O teste decodifica (e, para codificação, gera) um vídeo de amostra com o mesmo comando usado em produção;
só o que passou entra em `hwaccel()`. Sem teste ou sem aprovação, o servidor usa o processador.
O resultado fica em `data/hardware.json` e é refeito sozinho quando muda o FFmpeg ou a placa de vídeo.
"""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import config

log = logging.getLogger("vision-ia")

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FILE = config.DATA_DIR / "hardware.json"

# Ordem de preferência para decodificar (a primeira que passar no teste é usada)
DECODE_ORDER_WIN = ["cuda", "qsv", "d3d11va", "dxva2"]
DECODE_ORDER_LINUX = ["cuda", "qsv", "vaapi"]
ENCODERS = ["h264_nvenc", "hevc_nvenc", "h264_qsv", "hevc_qsv", "h264_amf", "h264_vaapi"]
# H.264 no processador, na ordem de preferência. O FFmpeg do instalador do Windows (e o do Docker) é a compilação
# LGPL, que NÃO tem o libx264: usa o OpenH264 (Cisco, BSD) que vem dentro dele; o h264_mf (Media Foundation do
# Windows) fica de reserva. O libx264 só existe em compilações GPL (ex.: o FFmpeg do Debian).
CPU_H264 = ("libx264", "libopenh264", "h264_mf")
CPU_H264_ARGS = {
    # tipo de uso -> opções: "fluxo" (conversão ao vivo, latência baixa), "arquivo" (exportação), "amostra" (teste)
    "libx264": {"fluxo": ["-preset", "superfast", "-tune", "zerolatency", "-crf", "25", "-maxrate", "4M",
                          "-bufsize", "8M"],
                "arquivo": ["-preset", "faster", "-crf", "23"], "amostra": ["-preset", "ultrafast"]},
    "libopenh264": {"fluxo": ["-b:v", "3M", "-maxrate", "4M", "-allow_skip_frames", "1"],
                    "arquivo": ["-b:v", "6M", "-maxrate", "8M"], "amostra": ["-b:v", "2M"]},
    "h264_mf": {"fluxo": ["-b:v", "3M", "-scenario", "live_streaming"], "arquivo": ["-b:v", "6M"],
                "amostra": ["-b:v", "2M"]},
}
_cpu_h264: list = []          # [nome] depois da primeira consulta ao FFmpeg ("" = nenhum)
# Mensagens do FFmpeg que indicam que a aceleração não foi aplicada, mesmo com código de saída 0
_FALLBACK_MARKS = ("device creation failed", "failed setup for format", "no device available",
                   "hardware is lacking", "failed to create", "cannot load", "not supported by", "no such device",
                   "failed to initialise", "failed to initialize", "unable to", "error while opening")

_lock = threading.Lock()
_testing = False


def _run(cmd: list[str], timeout: float = 20) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "tempo esgotado"
    except OSError as e:
        return -2, "", str(e)


# ---------------------------------------------------------------------------- inventário
def _cpu_name() -> str:
    if os.name == "nt":
        rc, out, _ = _run(["powershell", "-NoProfile", "-Command",
                           "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"], 15)
        if rc == 0 and out.strip():
            return out.strip()
    else:
        try:
            for line in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def _nvidia() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    rc, out, _ = _run([exe, "--query-gpu=name,memory.total,driver_version,index",
                       "--format=csv,noheader,nounits"], 8)
    gpus = []
    for line in out.strip().splitlines() if rc == 0 else []:
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 4:
            try:
                vram = float(p[1])
            except ValueError:
                vram = None
            gpus.append({"name": p[0], "vendor": "nvidia", "vram_mb": vram, "driver": p[2], "index": p[3]})
    return gpus


def _windows_gpus() -> list[dict]:
    rc, out, _ = _run(["powershell", "-NoProfile", "-Command",
                       "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion "
                       "| ConvertTo-Json -Compress"], 20)
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    gpus = []
    for g in data if isinstance(data, list) else [data]:
        name = g.get("Name") or ""
        low = name.lower()
        vendor = ("nvidia" if "nvidia" in low else "intel" if "intel" in low
                  else "amd" if ("amd" in low or "radeon" in low) else "outro")
        ram = g.get("AdapterRAM")
        gpus.append({"name": name, "vendor": vendor, "vram_mb": round(ram / 1048576) if isinstance(ram, (int, float))
                     and ram > 0 else None, "driver": g.get("DriverVersion") or "", "index": None})
    return gpus


def _linux_gpus() -> list[dict]:
    exe = shutil.which("lspci")
    if not exe:
        return []
    rc, out, _ = _run([exe], 8)
    gpus = []
    for line in out.splitlines() if rc == 0 else []:
        if re.search(r"VGA compatible|3D controller|Display controller", line):
            name = line.split(": ", 1)[-1].strip()
            low = name.lower()
            vendor = ("nvidia" if "nvidia" in low else "intel" if "intel" in low
                      else "amd" if ("amd" in low or "radeon" in low) else "outro")
            gpus.append({"name": name, "vendor": vendor, "vram_mb": None, "driver": "", "index": None})
    return gpus


def gpus() -> list[dict]:
    found = _windows_gpus() if os.name == "nt" else _linux_gpus()
    nv = _nvidia()
    if nv:  # nvidia-smi traz memória e driver exatos
        found = [g for g in found if g["vendor"] != "nvidia"] + nv
    return found


def _ffmpeg_info() -> dict:
    rc, out, err = _run([config.FFMPEG, "-hide_banner", "-version"], 10)
    if rc != 0:
        return {"ok": False, "version": "", "hwaccels": [], "encoders": []}
    version = (out.splitlines() or [""])[0]
    rc2, o2, _ = _run([config.FFMPEG, "-hide_banner", "-hwaccels"], 10)
    accels = [x.strip() for x in o2.splitlines()[1:] if x.strip()] if rc2 == 0 else []
    rc3, o3, _ = _run([config.FFMPEG, "-hide_banner", "-encoders"], 15)
    enc = [e for e in ENCODERS if re.search(rf"\b{e}\b", o3)] if rc3 == 0 else []
    return {"ok": True, "version": version, "hwaccels": accels, "encoders": enc}


def cpu_h264() -> str | None:
    """Codificador H.264 por software disponível neste FFmpeg (consulta uma vez)."""
    if not _cpu_h264:
        rc, out, _ = _run([config.FFMPEG, "-hide_banner", "-encoders"], 15)
        found = [e for e in CPU_H264 if rc == 0 and re.search(rf"\b{e}\b", out)]
        _cpu_h264.append(found[0] if found else "")
        log.info("codificador H.264 no processador: %s", found[0] if found else "nenhum")
    return _cpu_h264[0] or None


def cpu_h264_args(kind: str) -> list[str]:
    """-c:v e opções do codificador H.264 por software para o uso pedido (fluxo, arquivo ou amostra)."""
    name = cpu_h264() or "libx264"   # sem nenhum, o FFmpeg dá o erro claro de codificador ausente
    return ["-c:v", name, *CPU_H264_ARGS[name][kind]]


def disks() -> list[dict]:
    import psutil

    out = []
    parts = [p.mountpoint for p in psutil.disk_partitions(all=False)]
    for label, path in {"gravações": config.RECORDINGS_DIR, "dados": config.DATA_DIR}.items():
        try:
            u = shutil.disk_usage(path)
        except OSError:
            continue
        real = str(Path(path).resolve())
        vol = max((m for m in parts if real.startswith(m)), key=len, default="")
        out.append({"uso": label, "caminho": str(path), "volume": vol, "total_gb": round(u.total / 1e9, 1),
                    "livre_gb": round(u.free / 1e9, 1),
                    "usado_pct": round(100 * (u.total - u.free) / u.total, 1) if u.total else None})
    if len(out) == 2 and out[0]["volume"] == out[1]["volume"]:
        out[0]["alerta"] = "Gravações e dados estão no mesmo volume; o ideal é separar."
    return out


def network() -> list[dict]:
    import psutil

    ifs = []
    stats = psutil.net_if_stats()
    for name, st in stats.items():
        if not st.isup or name.lower().startswith(("lo", "loopback")):
            continue
        ifs.append({"nome": name, "velocidade_mbps": st.speed or None, "mtu": st.mtu})
    return ifs


def detect() -> dict:
    import psutil

    vm = psutil.virtual_memory()
    return {
        "so": f"{platform.system()} {platform.release()}",
        "cpu": {"modelo": _cpu_name(), "nucleos_fisicos": psutil.cpu_count(logical=False),
                "threads": psutil.cpu_count(logical=True)},
        "ram": {"total_gb": round(vm.total / 1073741824, 1), "livre_gb": round(vm.available / 1073741824, 1)},
        "gpus": gpus(),
        "ffmpeg": _ffmpeg_info(),
        "discos": disks(),
        "rede": network(),
    }


# ---------------------------------------------------------------------------- testes reais
def _make_sample(path: str) -> str:
    """Vídeo H.264 de 2 s (720p) gerado pelo próprio FFmpeg. Devolve o erro, se houver."""
    rc, _, err = _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                       "testsrc2=size=1280x720:rate=15", "-t", "2", *cpu_h264_args("amostra"),
                       "-pix_fmt", "yuv420p", "-g", "15", path], 30)
    return "" if rc == 0 and os.path.exists(path) else (err.strip().splitlines() or ["não gerou a amostra"])[-1]


def test_decoder(accel: str, sample: str) -> dict:
    """Decodifica a amostra com o MESMO modo usado em produção (-hwaccel X). Reprovado em qualquer falha."""
    t0 = time.time()
    rc, _, err = _run([config.FFMPEG, "-hide_banner", "-loglevel", "warning", "-hwaccel", accel, "-i", sample,
                       "-f", "null", "-"], 25)
    low = err.lower()
    bad = next((m for m in _FALLBACK_MARKS if m in low), "")
    ok = rc == 0 and not bad
    msg = "" if ok else ((err.strip().splitlines() or ["falhou"])[0][:200] if err.strip() else f"código {rc}")
    return {"ok": ok, "ms": round((time.time() - t0) * 1000), "erro": msg}


def test_encoder(enc: str) -> dict:
    t0 = time.time()
    rc, _, err = _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                       "testsrc2=size=1280x720:rate=15", "-t", "1", "-c:v", enc, "-f", "null", "-"], 25)
    ok = rc == 0
    return {"ok": ok, "ms": round((time.time() - t0) * 1000),
            "erro": "" if ok else (err.strip().splitlines() or ["falhou"])[0][:200]}


def _signature(info: dict, gp: list[dict]) -> str:
    return "|".join([info.get("version", ""), ",".join(sorted(g["name"] for g in gp)),
                     ",".join(sorted(g.get("driver") or "" for g in gp))])


def run_tests() -> dict:
    """Detecta e TESTA a aceleração. Pode levar alguns segundos; use em segundo plano ou sob demanda."""
    global _testing
    with _lock:
        _testing = True
        try:
            hw = detect()
            ff = hw["ffmpeg"]
            result = {"testado_em": time.time(), "assinatura": _signature(ff, hw["gpus"]), "decodificadores": {},
                      "codificadores": {}, "amostra": ""}
            if not ff["ok"]:
                result["amostra"] = "FFmpeg não encontrado"
            else:
                order = DECODE_ORDER_WIN if os.name == "nt" else DECODE_ORDER_LINUX
                tmp = tempfile.mkdtemp(prefix="vision_hw_")
                try:
                    sample = os.path.join(tmp, "amostra.mp4")
                    err = _make_sample(sample)
                    if err:
                        result["amostra"] = err
                    else:
                        for a in order:
                            if a in ff["hwaccels"]:
                                result["decodificadores"][a] = test_decoder(a, sample)
                            else:
                                result["decodificadores"][a] = {"ok": False, "ms": 0,
                                                                "erro": "este FFmpeg não inclui o recurso"}
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                for e in ff["encoders"]:
                    result["codificadores"][e] = test_encoder(e)
            result["recomendado"] = next((a for a, r in result["decodificadores"].items() if r["ok"]), "none")
            result["codificador_processador"] = cpu_h264() or ""
            result["hardware"] = hw
            try:
                FILE.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
            _reset_cache()
            return result
        finally:
            _testing = False


def testing() -> bool:
    return _testing


_cache: dict | None = None


def _reset_cache():
    global _cache
    _cache = None


def last_result() -> dict | None:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return _cache


def hwaccel() -> str:
    """Aceleração de decodificação a usar agora. 'none' = processador.

    VMS_HWACCEL=none desliga; um valor explícito (ex.: cuda) é respeitado como escolha do administrador;
    'auto' só usa o que foi aprovado no teste deste computador.
    """
    cfg = (config.HWACCEL or "none").lower()
    if cfg in ("none", "0", "off", ""):
        return "none"
    if cfg != "auto":
        return cfg
    r = last_result()
    return (r or {}).get("recomendado", "none") or "none"


def ensure_tested(background: bool = True) -> None:
    """Chamado na partida: testa se ainda não há resultado ou se o FFmpeg/placa mudou."""
    if (config.HWACCEL or "").lower() != "auto":
        return
    r = last_result()
    if r:
        try:
            current = _signature(_ffmpeg_info(), gpus())
        except Exception:
            return
        if r.get("assinatura") == current:
            return
    if background:
        threading.Thread(target=run_tests, daemon=True, name="hardware-test").start()
    else:
        run_tests()


# ---------------------------------------------------------------------------- velocidade do disco
def disk_speed(path: str | None = None, size_mb: int = 128) -> dict:
    """Mede escrita/leitura sequencial no disco das gravações com um arquivo temporário próprio."""
    base = Path(path) if path else config.RECORDINGS_DIR
    free = shutil.disk_usage(base).free
    size_mb = max(16, min(size_mb, 1024))
    if free < (size_mb * 3) * 1048576:
        return {"ok": False, "erro": "espaço livre insuficiente para o teste"}
    f = base / f".visionia_speedtest_{os.getpid()}.tmp"
    chunk = os.urandom(1 << 20)
    try:
        t0 = time.time()
        with open(f, "wb") as fh:
            for _ in range(size_mb):
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        w = time.time() - t0
        try:  # descarta o cache do sistema para a leitura medir o disco (Linux)
            fd = os.open(f, os.O_RDONLY)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            os.close(fd)
        except (AttributeError, OSError):
            pass
        t1 = time.time()
        with open(f, "rb") as fh:
            while fh.read(1 << 20):
                pass
        r = time.time() - t1
        return {"ok": True, "caminho": str(base), "tamanho_mb": size_mb,
                "escrita_mb_s": round(size_mb / max(w, 1e-3), 1), "leitura_mb_s": round(size_mb / max(r, 1e-3), 1),
                "nota": "No Windows a leitura pode vir do cache do sistema e aparecer mais rápida que o disco."
                if os.name == "nt" else ""}
    except OSError as e:
        return {"ok": False, "erro": str(e)}
    finally:
        try:
            f.unlink()
        except OSError:
            pass
