"""Inicializador do Vision IA (usado pelo serviço do Windows e também no Linux).

Uso: python vision_ia.py [--config ARQUIVO]
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description="Vision IA")
    parser.add_argument("--config", help="arquivo de configuração (CHAVE=valor)")
    args = parser.parse_args()
    if args.config:
        os.environ["VMS_CONFIG"] = args.config

    from app import config  # carrega o arquivo de configuração

    handler = logging.handlers.RotatingFileHandler(
        config.LOGS_DIR / "vision-ia.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stdout and sys.stdout.isatty():
        root.addHandler(logging.StreamHandler())

    import uvicorn

    from app.main import app

    logging.getLogger("vms").info("Vision IA %s iniciando em %s:%s", config.VERSION, config.HOST, config.PORT)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_config=None, access_log=False)


if __name__ == "__main__":
    main()
