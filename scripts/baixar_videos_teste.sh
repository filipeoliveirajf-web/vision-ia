#!/usr/bin/env bash
# Baixa os vídeos de teste (intel-iot-devkit/sample-videos, CC-BY-4.0) para testdata/.
# Usados pelos testes do reconhecimento facial e pela avaliação FAR/FRR (scripts/face_avaliacao.py).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p testdata
BASE=https://raw.githubusercontent.com/intel-iot-devkit/sample-videos/master
get() { [ -s "testdata/$1" ] || { echo "baixando $1"; curl -sSfL -o "testdata/$1" "$BASE/$1"; }
        echo "$2  testdata/$1" | sha256sum -c --quiet - || { echo "HASH INCORRETO: $1"; exit 1; }; }
get face-demographics-walking-and-pause.mp4 d88ab9aa03634f66f8815db3dc940e1cdd80b098440effb20882e814fd206bf5
get face-demographics-walking.mp4 91af68da819a9c0caab06c6c21414e6ebdb378ff28fee90e1f937165bc1007c6
echo "Vídeos de teste prontos."
