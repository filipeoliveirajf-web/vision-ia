#!/usr/bin/env bash
# Monta o Gerador de Licenças do Vision IA (programa Windows, uso exclusivo do fornecedor).
# Não precisa de Python no computador do fornecedor: é um .exe portátil (.NET Framework 4.8).
# Requer aqui: mcs (mono-mcs). Uso: ./installer/build_gerador.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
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

CACHE="$ROOT/build/windows/cache"; mkdir -p "$CACHE"
REFPKG="$CACHE/netfx48-ref.nupkg"
[ -s "$REFPKG" ] || curl -sSfL -o "$REFPKG" \
    "https://api.nuget.org/v3-flatcontainer/microsoft.netframework.referenceassemblies.net48/1.0.3/microsoft.netframework.referenceassemblies.net48.1.0.3.nupkg"
[ -d "$CACHE/netfx48-ref/build" ] || { mkdir -p "$CACHE/netfx48-ref" && unzip -q -o "$REFPKG" -d "$CACHE/netfx48-ref"; }
REF="$CACHE/netfx48-ref/build/.NETFramework/v4.8"
EXE="$STAGE/VisionIA-Gerador-de-Licencas.exe"
mcs -target:winexe -platform:anycpu -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -r:"$REF/System.Numerics.dll" \
    -r:"$REF/System.Windows.Forms.dll" -r:"$REF/System.Drawing.dll" \
    -win32icon:"$BUILD/gerador.ico" -resource:"$BUILD/logo.png",logo.png -out:"$EXE" "$BUILD/GeradorLicencas.cs"
{ printf '\xEF\xBB\xBF'; sed 's/$/\r/' gerador/LEIA-ME.txt; } > "$STAGE/LEIA-ME.txt"

OUT="$ROOT/dist/VisionIA-Gerador-de-Licencas.zip"
rm -f "$OUT"
(cd "$BUILD" && zip -q -r -9 "$OUT" "VisionIA-Gerador-de-Licencas")
ls -la "$EXE" "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
