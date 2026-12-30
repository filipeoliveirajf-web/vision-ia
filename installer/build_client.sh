#!/usr/bin/env bash
# Monta o instalador do Vision IA Cliente (pequeno: só o programa de conexão).
# Requer: mcs (mono-mcs + bibliotecas Windows Forms) e makensis. Uso: ./installer/build_client.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
. installer/comum.sh
VERSION=$(python3 -c "import re;print(re.search(r'VERSION = \"(.+?)\"', open('app/config.py').read()).group(1))")
BUILD="$ROOT/build/windows-cliente"
STAGE="$BUILD/VisionIA-Cliente"
rm -rf "$STAGE" && mkdir -p "$STAGE" "$ROOT/dist"
echo ">> Vision IA Cliente $VERSION — montando em $STAGE"

# Ícone (o mesmo do servidor)
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
"$PY" installer/make_icon.py "$STAGE/vision-ia.ico"

# Programa (.NET Framework 4.5 ou mais novo, presente do Windows 8 em diante)
sed "s/0\.9\.0\.0/$VERSION.0/g" client/VisionIACliente.cs > "$BUILD/VisionIACliente.cs"
cp client/JanelaApp.cs "$BUILD/JanelaApp.cs"
cp client/Certificado.cs "$BUILD/Certificado.cs"
# Logotipo embutido no programa (versão menor do web/img/logo.png)
"$PY" -c "from PIL import Image; im=Image.open('web/img/logo.png'); im.resize((600, round(im.height*600/im.width)), Image.LANCZOS).save('$BUILD/logo.png', optimize=True)"
# Compila contra as definições oficiais do .NET Framework 4.5 (pacote da Microsoft no NuGet):
# qualquer função que só exista no Mono vira erro aqui, e não no computador do cliente.
CACHE="$ROOT/build/windows/cache"; mkdir -p "$CACHE"
preparar_netfx45 "$CACHE"
# Janela própria: WebView2 SDK da Microsoft (NuGet, licença que permite redistribuir as DLLs)
WV2PKG="$CACHE/webview2.nupkg"
baixar "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$WEBVIEW2_VERSION/microsoft.web.webview2.$WEBVIEW2_VERSION.nupkg" \
    "$WEBVIEW2_SHA256" "$WV2PKG"
rm -rf "$CACHE/wv2" && mkdir -p "$CACHE/wv2" && unzip -q "$WV2PKG" -d "$CACHE/wv2"
WV2="$CACHE/wv2"
mcs -target:winexe -platform:x64 -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -r:"$REF/System.Windows.Forms.dll" \
    -r:"$REF/System.Drawing.dll" \
    -r:"$WV2/lib/net45/Microsoft.Web.WebView2.Core.dll" -r:"$WV2/lib/net45/Microsoft.Web.WebView2.WinForms.dll" \
    -win32icon:"$STAGE/vision-ia.ico" -resource:"$BUILD/logo.png",logo.png -out:"$STAGE/VisionIA-Cliente.exe" "$BUILD/VisionIACliente.cs" "$BUILD/JanelaApp.cs" "$BUILD/Certificado.cs"
"$ROOT/installer/assinar.sh" "$STAGE/VisionIA-Cliente.exe"
cp "$WV2/lib/net45/Microsoft.Web.WebView2.Core.dll" "$WV2/lib/net45/Microsoft.Web.WebView2.WinForms.dll" \
   "$WV2/runtimes/win-x64/native/WebView2Loader.dll" "$STAGE/"
# Instalador do WebView2 Runtime (só roda se o Windows ainda não tiver; o Windows 11 já vem com ele)
BOOT="$CACHE/MicrosoftEdgeWebview2Setup.exe"
[ -s "$BOOT" ] || curl -sSfL -o "$BOOT" "$WEBVIEW2_BOOTSTRAPPER_URL" || rm -f "$BOOT"
if [ -s "$BOOT" ]; then cp "$BOOT" "$STAGE/"; else echo "!! sem o instalador do WebView2 Runtime (só usa o que já houver no Windows)"; fi

{ printf '\xEF\xBB\xBF'; sed "s/{VERSION}/$VERSION/" client/LICENCAS.txt
  printf '\r\n\r\n==== Microsoft WebView2 SDK (Microsoft.Web.WebView2.*.dll, WebView2Loader.dll) ====\r\n\r\n'
  tr -d '\r' < "$WV2/LICENSE.txt" | sed 's/$/\r/'; } > "$STAGE/LICENCAS.txt"
# Nada do que vai no Cliente pode exigir Windows 10 (o instalador do Runtime é da Microsoft e escolhe a versão certa)
"$PY" installer/windows_antigo.py conferir "$STAGE"
BOOTSHA=$(sha256sum "$STAGE/MicrosoftEdgeWebview2Setup.exe" 2>/dev/null | cut -d' ' -f1 || true)
"$PY" installer/manifesto.py "$STAGE" "Vision IA Cliente" "$VERSION" "WebView2 SDK=$WEBVIEW2_VERSION" \
    "Instalador do WebView2 Runtime=${BOOTSHA:-não incluído}" ".NET Framework=4.5 ou mais novo (referências $NETFX45_REF_VERSION)"
{ printf '\xEF\xBB\xBF'; cat client/vision-ia-cliente.nsi; } > "$BUILD/vision-ia-cliente.nsi"
OUT="$ROOT/dist/VisionIA-Cliente-Setup-$VERSION.exe"
BOOTDEF=""; [ -s "$STAGE/MicrosoftEdgeWebview2Setup.exe" ] && BOOTDEF="-DWV2BOOT"
SIGNDEF=(); [ -n "${VMS_ASSINATURA_PFX:-}" ] && SIGNDEF=(-DASSINAR="$ROOT/installer/assinar.sh")
makensis -V2 $BOOTDEF "${SIGNDEF[@]}" -DCOMUM="$ROOT/installer" -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT" "$BUILD/vision-ia-cliente.nsi"
"$ROOT/installer/assinar.sh" "$OUT"
ls -la "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
