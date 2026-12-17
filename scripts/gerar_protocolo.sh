#!/usr/bin/env bash
# Gera o código Python do protocolo Central <-> servidores a partir de app/protocolo/agente.proto.
# Requer grpcio-tools (só para gerar; o servidor e a Central usam grpcio + protobuf).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
"$PY" -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. app/protocolo/agente.proto
echo "gerado: app/protocolo/agente_pb2.py e agente_pb2_grpc.py"
