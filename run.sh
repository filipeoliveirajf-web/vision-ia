#!/usr/bin/env bash
# Inicia o servidor. Acesse http://localhost:8080 no navegador.
set -euo pipefail
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
exec .venv/bin/uvicorn app.main:app --host "${VMS_HOST:-0.0.0.0}" --port "${VMS_PORT:-8080}"
