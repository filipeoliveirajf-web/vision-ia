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


def run_supervisor(config_path: str | None):
    """Reinicia o servidor se ele encerrar com erro (o Agendador do Windows nem sempre faz isso)."""
    config = setup_logging("supervisor.log")
    from app.winjob import kill_on_close_job

    log = logging.getLogger("vms.supervisor")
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


if __name__ == "__main__":
    main()
