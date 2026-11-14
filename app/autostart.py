"""Abrir a janela do Vision IA automaticamente quando alguém entra no Windows.

Cria (ou remove) um atalho na pasta "Inicializar" comum a todos os usuários:
C:\\ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\StartUp\\Vision IA.lnk
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from . import config

STATE_FILE = config.DATA_DIR / "autostart.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WAIT_SECONDS = 120  # logo após ligar o PC, o serviço pode demorar a responder


def supported() -> bool:
    return os.name == "nt"


def shortcut_path() -> Path:
    base = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "StartUp" / f"{config.APP_NAME}.lnk"


def status() -> dict:
    if not supported():
        return {"supported": False, "enabled": False, "fullscreen": False}
    enabled = shortcut_path().exists()
    fullscreen = False
    try:
        fullscreen = bool(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("fullscreen"))
    except (OSError, ValueError):
        pass
    return {"supported": True, "enabled": enabled, "fullscreen": fullscreen}


def _arguments(fullscreen: bool) -> str:
    args = f'"{config.ROOT / "abrir_vision_ia.py"}" --port {config.PORT} --aguardar {WAIT_SECONDS}'
    return args + (" --tela-cheia" if fullscreen else "")


def set_enabled(enabled: bool, fullscreen: bool = False) -> dict:
    if not supported():
        raise RuntimeError("Disponível apenas no Windows")
    lnk = shortcut_path()
    if enabled:
        lnk.parent.mkdir(parents=True, exist_ok=True)
        # Os valores vão por variáveis de ambiente: evita problemas com aspas e espaços nos caminhos
        env = {**os.environ,
               "VIA_LNK": str(lnk),
               "VIA_TARGET": str(Path(sys.executable).with_name("pythonw.exe")),
               "VIA_ARGS": _arguments(fullscreen),
               "VIA_ICON": str(config.ROOT / "vision-ia.ico"),
               "VIA_DIR": str(config.ROOT)}
        script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:VIA_LNK); "
                  "$s.TargetPath = $env:VIA_TARGET; $s.Arguments = $env:VIA_ARGS; "
                  "$s.IconLocation = $env:VIA_ICON; $s.WorkingDirectory = $env:VIA_DIR; "
                  "$s.Description = 'Monitoramento de cameras'; $s.Save()")
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           env=env, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        if r.returncode != 0 or not lnk.exists():
            raise RuntimeError((r.stderr or r.stdout or "falha ao criar o atalho").strip()[-300:])
    else:
        lnk.unlink(missing_ok=True)
    STATE_FILE.write_text(json.dumps({"fullscreen": bool(fullscreen)}), encoding="utf-8")
    return status()
