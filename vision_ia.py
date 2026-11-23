"""Inicializador do Vision IA (usado pelo serviço do Windows e também no Linux).

Uso:
    python vision_ia.py [--config ARQUIVO]           supervisor: mantém o servidor rodando
    python vision_ia.py [--config ARQUIVO] --worker  executa o servidor diretamente
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def setup_logging(name: str):
    from app import config

    handler = logging.handlers.RotatingFileHandler(
        config.LOGS_DIR / name, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stdout and sys.stdout.isatty():
        root.addHandler(logging.StreamHandler())
    return config


def run_worker():
    config = setup_logging("vision-ia.log")
    import uvicorn

    from app.main import app

    logging.getLogger("vms").info("Vision IA %s iniciando em %s:%s", config.VERSION, config.HOST, config.PORT)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_config=None, access_log=False)


def _kill_leftovers(log):
    """Windows: encerra FFmpeg desta instalação que tenham sobrado de uma execução anterior."""
    if os.name != "nt":
        return
    folder = str(ROOT / "ffmpeg")
    script = ("Get-Process ffmpeg, ffprobe -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.Path -and $_.Path.StartsWith('{folder}', 'OrdinalIgnoreCase') }} | "
              "ForEach-Object { $_.Id; Stop-Process -Id $_.Id -Force }")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        n = len([x for x in r.stdout.split() if x.strip().isdigit()])
        if n:
            log.warning("encerrados %s processos do FFmpeg que tinham sobrado", n)
    except Exception as e:  # noqa: BLE001
        log.warning("não foi possível verificar processos antigos do FFmpeg: %s", e)


def run_supervisor(config_path: str | None):
    """Reinicia o servidor se ele encerrar com erro (o Agendador do Windows nem sempre faz isso)."""
    config = setup_logging("supervisor.log")
    from app.winjob import kill_on_close_job

    log = logging.getLogger("vms.supervisor")
    _kill_leftovers(log)
    assign = kill_on_close_job()  # o servidor é encerrado junto com o supervisor
    cmd = [sys.executable, str(ROOT / "vision_ia.py"), "--worker"]
    if config_path:
        cmd += ["--config", config_path]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    failures = 0
    while True:
        started = time.time()
        log.info("iniciando servidor")
        # A saída do servidor vai para um arquivo: erros de inicialização ficam registrados
        console = open(config.LOGS_DIR / "servidor-console.log", "ab")
        proc = subprocess.Popen(cmd, cwd=str(ROOT), creationflags=flags, stdout=console, stderr=subprocess.STDOUT)
        console.close()
        assign(proc)
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            proc.wait(15)
            return
        if code == 0:
            log.info("servidor encerrado normalmente")
            return
        failures = 0 if time.time() - started > 300 else failures + 1
        delay = min(5 * 2 ** failures, 300)
        log.error("servidor encerrou com código %s; reiniciando em %ss", code, delay)
        time.sleep(delay)


def main():
    parser = argparse.ArgumentParser(description="Vision IA")
    parser.add_argument("--config", help="arquivo de configuração (CHAVE=valor)")
    parser.add_argument("--worker", action="store_true", help="executa o servidor sem supervisor")
    args = parser.parse_args()
    if args.config:
        os.environ["VMS_CONFIG"] = args.config
    if args.worker:
        run_worker()
    else:
        run_supervisor(args.config)


def _report_startup_error():
    """Grava o erro num arquivo quando o programa falha antes de configurar os logs."""
    import traceback

    cfg = None
    if "--config" in sys.argv:
        i = sys.argv.index("--config")
        cfg = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
    folder = Path(cfg).parent / "logs" if cfg else ROOT / "data" / "logs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "erro-inicializacao.log", "a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(sys.argv)}\n")
            traceback.print_exc(file=f)
    except OSError:
        pass
    traceback.print_exc()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        _report_startup_error()
        sys.exit(1)
