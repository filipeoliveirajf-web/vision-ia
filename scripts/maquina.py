"""Identificação do computador nos relatórios de desempenho (D8): o relatório de capacidade junta as medições por
hardware, então o modelo do processador tem de aparecer (``platform.processor()`` só diz "x86_64" no Linux)."""
from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path


def processador() -> str:
    try:
        if sys.platform.startswith("linux"):
            for linha in Path("/proc/cpuinfo").read_text().splitlines():
                if linha.startswith("model name"):
                    return linha.split(":", 1)[1].strip()
        if sys.platform == "win32":
            import winreg

            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                  text=True).stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return platform.processor() or platform.machine()


def maquina() -> dict:
    import psutil

    return {"sistema": f"{platform.system()} {platform.release()}", "processador": processador(),
            "nucleos_logicos": psutil.cpu_count(), "nucleos_fisicos": psutil.cpu_count(logical=False),
            "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "python": platform.python_version()}
