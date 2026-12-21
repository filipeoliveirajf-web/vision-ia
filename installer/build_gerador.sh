#!/usr/bin/env bash
# Monta o Gerador de Licenças do Vision IA (programa Windows, uso exclusivo do fornecedor).
# Não precisa de Python no computador do fornecedor: é um .exe portátil (.NET Framework 4.8).
# Requer aqui: mcs (mono-mcs). Uso: ./installer/build_gerador.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
. installer/comum.sh
BUILD="$ROOT/build/gerador"
STAGE="$BUILD/VisionIA-Gerador-de-Licencas"
rm -rf "$BUILD" && mkdir -p "$STAGE" "$ROOT/dist"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3

# Chave pública desta versão (a mesma que o servidor usa para conferir as licenças)
"$PY" - "$BUILD/GeradorLicencas.cs" <<'EOF'
import sys
pem = open("app/licenca_publica.pem").read().strip().replace("\r", "")
src = open("gerador/GeradorLicencas.cs", encoding="utf-8").read()
assert "__CHAVE_PUBLICA__" in src
open(sys.argv[1], "w", encoding="utf-8").write(src.replace("__CHAVE_PUBLICA__", pem.replace("\n", "\\n")))
EOF
"$PY" installer/make_icon.py "$BUILD/gerador.ico"
"$PY" -c "from PIL import Image; im=Image.open('web/img/logo.png'); im.resize((480, round(im.height*480/im.width)), Image.LANCZOS).save('$BUILD/logo.png', optimize=True)"

# Montagem do fornecedor: VISIONIA_CHAVE_EMBUTIDA=/caminho/chave_privada.pem embute a chave no .exe (o Gerador
# abre pronto para emitir). Nunca na CI nem num arquivo publicado: quem tiver esse .exe emite licenças.
EMBUTIR=()
if [ -n "${VISIONIA_CHAVE_EMBUTIDA:-}" ]; then
  [ -z "${CI:-}" ] || { echo "VISIONIA_CHAVE_EMBUTIDA não é aceita na CI" >&2; exit 1; }
  "$PY" scripts/licencas.py conferir-par --chave "$VISIONIA_CHAVE_EMBUTIDA"
  EMBUTIR=(-resource:"$VISIONIA_CHAVE_EMBUTIDA",chave_privada.pem)
  echo "chave privada EMBUTIDA no Gerador: não publique este arquivo"
fi

CACHE="$ROOT/build/windows/cache"; mkdir -p "$CACHE"
preparar_netfx "$CACHE"
EXE="$STAGE/VisionIA-Gerador-de-Licencas.exe"
mcs -target:winexe -platform:anycpu -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -r:"$REF/System.Numerics.dll" \
    -r:"$REF/System.Windows.Forms.dll" -r:"$REF/System.Drawing.dll" \
    -win32icon:"$BUILD/gerador.ico" -resource:"$BUILD/logo.png",logo.png ${EMBUTIR[@]+"${EMBUTIR[@]}"} \
    -out:"$EXE" "$BUILD/GeradorLicencas.cs"
"$ROOT/installer/assinar.sh" "$EXE"
{ printf '\xEF\xBB\xBF'; sed 's/$/\r/' gerador/LEIA-ME.txt; } > "$STAGE/LEIA-ME.txt"

OUT="$ROOT/dist/VisionIA-Gerador-de-Licencas.zip"
rm -f "$OUT"
(cd "$BUILD" && zip -q -r -9 "$OUT" "VisionIA-Gerador-de-Licencas")
ls -la "$EXE" "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
