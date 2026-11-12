#!/usr/bin/env bash
# Inicia o Vision IA. Acesse http://localhost:8080 no navegador.
set -euo pipefail
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
exec .venv/bin/python vision_ia.py "$@"
