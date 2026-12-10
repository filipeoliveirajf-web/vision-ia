"""Abre o Vision IA como um programa do Windows, sem navegador.

Usa o programa Vision IA (programa/VisionIA-Cliente.exe, janela própria com o WebView2 do Windows).
Se ele faltar, usa o Microsoft Edge ou o Google Chrome em "modo aplicativo" e, sem nenhum dos dois,
o navegador padrão.

Uso: pythonw abrir_vision_ia.py [--port 8080] [--host localhost] [--tela-cheia]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import time
import urllib.request
import webbrowser
from pathlib import Path


def find_browser() -> str | None:
    names = [("Microsoft", "Edge", "msedge.exe"), ("Google", "Chrome", "chrome.exe")]
    bases = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for vendor, product, exe in names:
        for base in filter(None, bases):
            p = Path(base) / vendor / product / "Application" / exe
            if p.exists():
                return str(p)
    try:  # caminhos registrados no Windows
        import winreg

        for _, _, exe in names:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
                    with winreg.OpenKey(hive, key) as k:
                        p = winreg.QueryValue(k, None)
                    if p and Path(p).exists():
                        return p
                except OSError:
                    pass
    except ImportError:
        pass
    return None


def server_ready(url: str, seconds: float) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "api/info", timeout=3) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(1)
    return False


def message(text: str):
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "Vision IA", 0x30)
    except (ImportError, AttributeError, OSError):
        print(text)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--tela-cheia", action="store_true", help="abre em tela cheia (monitor de vigilância)")
    parser.add_argument("--aguardar", type=int, default=45, help="segundos de espera pelo serviço")
    args = parser.parse_args()
    url = f"http://{args.host}:{args.port}/"

    # Programa próprio: ele mesmo espera o serviço ligar e reconecta se cair
    program = Path(__file__).resolve().parent / "programa" / "VisionIA-Cliente.exe"
    if program.exists() and os.name == "nt":
        cmd = [str(program), "--abrir", f"{args.host}:{args.port}", "--nome", "Este computador"]
        if args.tela_cheia:
            cmd.append("--tela-cheia")
        try:
            subprocess.Popen(cmd, close_fds=True)
            return
        except OSError:
            pass

    # Logo após ligar o computador o serviço pode ainda estar iniciando
    if not server_ready(url, args.aguardar):
        message("O Vision IA não está respondendo.\n\n"
                "Aguarde um minuto e tente de novo. Se continuar, use o atalho "
                "'Reiniciar serviço do Vision IA' ou 'Diagnóstico do Vision IA' no menu Iniciar.")

    browser = find_browser()
    if not browser:
        webbrowser.open(url)
        return
    profile = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Vision IA" / "janela"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [browser, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
           "--no-default-browser-check", "--disable-features=Translate", "--window-size=1440,900",
           "--autoplay-policy=no-user-gesture-required"]  # alertas sonoros sem precisar clicar na janela
    if args.tela_cheia:
        cmd.append("--start-fullscreen")
    subprocess.Popen(cmd, close_fds=True)


if __name__ == "__main__":
    main()
