#!/usr/bin/env bash
# Monta o instalador do Vision IA Cliente (pequeno: só o programa de conexão).
# Requer: mcs (mono-mcs + bibliotecas Windows Forms) e makensis. Uso: ./installer/build_client.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION=$(python3 -c "import re;print(re.search(r'VERSION = \"(.+?)\"', open('app/config.py').read()).group(1))")
BUILD="$ROOT/build/windows-cliente"
STAGE="$BUILD/VisionIA-Cliente"
rm -rf "$STAGE" && mkdir -p "$STAGE" "$ROOT/dist"
echo ">> Vision IA Cliente $VERSION — montando em $STAGE"

# Ícone (o mesmo do servidor)
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
"$PY" installer/make_icon.py "$STAGE/vision-ia.ico"

# Programa (.NET Framework 4, presente no Windows 10/11)
sed "s/0\.9\.0\.0/$VERSION.0/g" client/VisionIACliente.cs > "$BUILD/VisionIACliente.cs"
# Compila contra as definições oficiais do .NET Framework 4.8 (pacote da Microsoft no NuGet):
# qualquer função que só exista no Mono vira erro aqui, e não no computador do cliente.
CACHE="$ROOT/build/windows/cache"; mkdir -p "$CACHE"
REFPKG="$CACHE/netfx48-ref.nupkg"
[ -s "$REFPKG" ] || curl -sSfL -o "$REFPKG" \
    "https://api.nuget.org/v3-flatcontainer/microsoft.netframework.referenceassemblies.net48/1.0.3/microsoft.netframework.referenceassemblies.net48.1.0.3.nupkg"
rm -rf "$CACHE/netfx48-ref" && mkdir -p "$CACHE/netfx48-ref" && unzip -q "$REFPKG" -d "$CACHE/netfx48-ref"
REF="$CACHE/netfx48-ref/build/.NETFramework/v4.8"
mcs -target:winexe -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -r:"$REF/System.Windows.Forms.dll" \
    -r:"$REF/System.Drawing.dll" -r:"$REF/System.Web.Extensions.dll" \
    -win32icon:"$STAGE/vision-ia.ico" -out:"$STAGE/VisionIA-Cliente.exe" "$BUILD/VisionIACliente.cs"

{ printf '\xEF\xBB\xBF'; sed "s/{VERSION}/$VERSION/" client/LICENCAS.txt; } > "$STAGE/LICENCAS.txt"
{ printf '\xEF\xBB\xBF'; cat client/vision-ia-cliente.nsi; } > "$BUILD/vision-ia-cliente.nsi"
OUT="$ROOT/dist/VisionIA-Cliente-Setup-$VERSION.exe"
makensis -V2 -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT" "$BUILD/vision-ia-cliente.nsi"
ls -la "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
