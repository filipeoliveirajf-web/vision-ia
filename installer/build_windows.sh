#!/usr/bin/env bash
# Monta o instalador do Vision IA para Windows (x64) a partir do Linux.
# Requisitos: python3 + pip, curl, unzip, makensis (pacote "nsis").
# Resultado: dist/VisionIA-Setup-<versão>.exe
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD

# Versões fixas e hashes de tudo o que é baixado: installer/versoes.env
. installer/comum.sh
VERSION=$(python3 -c "import re;print(re.search(r'VERSION = \"(.+?)\"', open('app/config.py').read()).group(1))")
BUILD=$ROOT/build/windows
STAGE=$BUILD/VisionIA
CACHE=$BUILD/cache
PIP=${PIP:-$ROOT/.venv/bin/pip}

echo ">> Vision IA $VERSION — montando em $STAGE"
rm -rf "$STAGE"
mkdir -p "$STAGE" "$CACHE" "$ROOT/dist"

# 1) Python oficial para Windows (pacote NuGet da Python Software Foundation)
NUPKG=$CACHE/python.$PY_VERSION.nupkg
baixar "https://api.nuget.org/v3-flatcontainer/python/$PY_VERSION/python.$PY_VERSION.nupkg" "$PY_SHA256" "$NUPKG"
rm -rf "$CACHE/nupkg" && mkdir -p "$CACHE/nupkg"
unzip -q "$NUPKG" 'tools/*' -d "$CACHE/nupkg"
mv "$CACHE/nupkg/tools" "$STAGE/python"
rm -rf "$STAGE/python/Lib/test" "$STAGE/python/Lib/idlelib" "$STAGE/python/Lib/tkinter" "$STAGE/python/include" \
       "$STAGE/python/Lib/ensurepip" "$STAGE/python/Lib/turtledemo"
SITE=$STAGE/python/Lib/site-packages
mkdir -p "$SITE"

# 2) Bibliotecas para Windows (rodas binárias do PyPI): versões exatas e hash de cada pacote, as mesmas dos testes
PYV=${PY_VERSION%.*}; PYV=${PYV/./}
grep -q "Python ${PY_VERSION%.*}, Windows" installer/requirements-windows.lock \
    || { echo "!! installer/requirements-windows.lock não é do Python ${PY_VERSION%.*}: rode scripts/atualizar_versoes.sh"; exit 1; }
"$PIP" install -q --upgrade --target "$SITE" --platform win_amd64 --python-version "${PY_VERSION%.*}" \
    --implementation cp --abi "cp$PYV" --only-binary=:all: --no-compile --require-hashes \
    -r installer/requirements-windows.lock
# Runtime do Visual C++ (DLLs ao lado do python.exe, sem exigir instalação separada)
echo "msvc-runtime==$MSVC_RUNTIME_VERSION --hash=sha256:$MSVC_RUNTIME_SHA256" > "$BUILD/msvc-runtime.txt"
rm -rf "$CACHE/wheels"
"$PIP" download -q --no-deps -d "$CACHE/wheels" --platform win_amd64 --python-version "${PY_VERSION%.*}" \
    --implementation cp --abi "cp$PYV" --only-binary=:all: --require-hashes -r "$BUILD/msvc-runtime.txt"
MSVC=$(ls "$CACHE"/wheels/msvc_runtime-*.whl | tail -1)
rm -rf "$CACHE/msvc" && mkdir -p "$CACHE/msvc" && unzip -q "$MSVC" -d "$CACHE/msvc"
cp --update=none "$CACHE"/msvc/*.data/data/*.dll "$STAGE/python/"
rm -rf "$SITE/bin" "$SITE"/*.data
find "$SITE" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$SITE" -name "*.pyi" -delete
# sympy/mpmath vêm com o ONNX Runtime mas só servem para ferramentas de conversão (não são usados aqui)
rm -rf "$SITE"/sympy "$SITE"/sympy-*.dist-info "$SITE"/mpmath "$SITE"/mpmath-*.dist-info "$SITE"/isympy.py "$SITE"/share

# 3) FFmpeg para Windows (build LGPL)
FFZIP=$CACHE/ffmpeg-$FFMPEG_VERSION-win64-lgpl-shared.zip
baixar "$FFMPEG_URL" "$FFMPEG_SHA256" "$FFZIP"
rm -rf "$CACHE/ffmpeg" && mkdir -p "$CACHE/ffmpeg" && unzip -q "$FFZIP" -d "$CACHE/ffmpeg"
mkdir -p "$STAGE/ffmpeg"
cp "$CACHE"/ffmpeg/*/bin/ffmpeg.exe "$CACHE"/ffmpeg/*/bin/ffprobe.exe "$CACHE"/ffmpeg/*/bin/*.dll "$STAGE/ffmpeg/"
# Este FFmpeg pede uma função que falta no Windows 8.1, no Server 2012 R2 e no Server 2016 (ver o script)
"$ROOT/.venv/bin/python" installer/windows_antigo.py corrigir "$STAGE/ffmpeg"
# Nome no Gerenciador de Tarefas: sem isto a lista mostra só "ffmpeg.exe", um por câmera
"$ROOT/.venv/bin/python" installer/nome_no_windows.py "$STAGE/ffmpeg/ffmpeg.exe" "Vision IA – Vídeo" "$FFMPEG_VERSION"
"$ROOT/.venv/bin/python" installer/nome_no_windows.py "$STAGE/ffmpeg/ffprobe.exe" "Vision IA – Verificação de vídeo" "$FFMPEG_VERSION"
cp "$CACHE"/ffmpeg/*/LICENSE.txt "$STAGE/ffmpeg/LICENSE.txt" 2>/dev/null || true

# 4) Programa, interface e modelos de IA
./scripts/baixar_modelos.sh >/dev/null
# Detectores que aceitam lote (precisa do pacote "onnx" só aqui na montagem)
"${PYTHON:-$ROOT/.venv/bin/python}" scripts/modelo_em_lote.py || python3 scripts/modelo_em_lote.py || true
cp -r app web vision_ia.py abrir_vision_ia.py "$STAGE/"
find "$STAGE/app" -name "__pycache__" -type d -prune -exec rm -rf {} +
mkdir -p "$STAGE/models" "$STAGE/scripts"
# Leva a versão com lote do detector quando existir (o sistema usa a sem lote se faltar)
for m in yolox_s yolox_tiny; do
    if [ -s "models/${m}_lote.onnx" ]; then cp "models/${m}_lote.onnx" "$STAGE/models/"; else cp "models/$m.onnx" "$STAGE/models/"; fi
done
cp models/face_detection_yunet.onnx models/face_detection_yunet_2023mar.onnx models/face_recognition_sface_2021dec.onnx \
   models/yolo-v9-t-384-license-plates-end2end.onnx models/yolo-v9-t-640-license-plates-end2end.onnx models/cct_xs_v2_global.onnx \
   models/cct_xs_v2_global_plate_config.yaml "$STAGE/models/"

# Scripts PowerShell com BOM (o Windows PowerShell 5 lê arquivos sem BOM como ANSI)
for f in instalar_servico.ps1 remover_servico.ps1 liberar_firewall.ps1 porta_livre.ps1 definir_funcoes.ps1 \
         verificar_requisitos.ps1; do
    printf '\xEF\xBB\xBF' > "$STAGE/scripts/$f"; cat "installer/$f" >> "$STAGE/scripts/$f"
done

# Atalhos de apoio (.cmd com quebras de linha do Windows)
for f in installer/cmd/*.cmd; do sed 's/$/\r/' "$f" > "$STAGE/scripts/$(basename "$f")"; done
# Dados de demonstração (fictícios) e manuais
cp scripts/dados_demonstracao.py "$STAGE/scripts/"
cp -r docs "$STAGE/docs"
# guias internos do fornecedor e o histórico de construção não vão para o cliente
rm -rf "$STAGE/docs/LICENCIAMENTO_FORNECEDOR.md" "$STAGE/docs/MONTAGEM_E_PUBLICACAO.md" "$STAGE/docs/historico"
find "$STAGE/docs" -name '*.log' -delete

# 5) Ícone, licenças e avisos
"$ROOT/.venv/bin/python" installer/make_icon.py "$STAGE/vision-ia.ico"
"$ROOT/.venv/bin/python" installer/collect_licenses.py "$SITE" "$STAGE/licencas"
{ printf '\xEF\xBB\xBF'; sed "s/{VERSION}/$VERSION/" installer/LICENCAS.txt; } > "$STAGE/LICENCAS.txt"
cp README.md "$STAGE/LEIA-ME.md"

# 6) Programa Vision IA (janela própria, sem navegador) — o mesmo do instalador do Cliente
if command -v mcs >/dev/null; then
    "$ROOT/installer/build_client.sh"
    mkdir -p "$STAGE/programa"
    CL="$ROOT/build/windows-cliente/VisionIA-Cliente"
    cp "$CL/VisionIA-Cliente.exe" "$CL/Microsoft.Web.WebView2.Core.dll" "$CL/Microsoft.Web.WebView2.WinForms.dll" \
       "$CL/WebView2Loader.dll" "$CL/vision-ia.ico" "$STAGE/programa/"
    [ -s "$CL/MicrosoftEdgeWebview2Setup.exe" ] && cp "$CL/MicrosoftEdgeWebview2Setup.exe" "$STAGE/programa/"
    cp "$CACHE/wv2/LICENSE.txt" "$STAGE/licencas/Microsoft.Web.WebView2-LICENSE.txt"
    # Serviço do Windows (no lugar da tarefa agendada): parada controlada, recuperação e vigia de respostas
    preparar_netfx45 "$CACHE"
    mkdir -p "$STAGE/servico"
    sed "s/0\.9\.0\.0/$VERSION.0/g" servico/ServicoVisionIA.cs > "$BUILD/ServicoVisionIA.cs"
    mcs -target:exe -platform:x64 -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
        -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.ServiceProcess.dll" \
        -win32icon:"$STAGE/vision-ia.ico" -out:"$STAGE/servico/VisionIA-Servico.exe" "$BUILD/ServicoVisionIA.cs"
    "$ROOT/installer/assinar.sh" "$STAGE/servico/VisionIA-Servico.exe"
else
    echo "AVISO: mcs (mono-mcs) não encontrado; sem o programa (abre no Edge/Chrome), sem o instalador do Cliente e sem o Serviço do Windows (usa a tarefa agendada)."
fi

# Nada do que vai no instalador pode exigir Windows 10: o servidor roda também no 8.1 e no Server 2012 R2
"$ROOT/.venv/bin/python" installer/windows_antigo.py conferir "$STAGE"

# 7) Manifesto: versões de tudo o que vai no instalador e o hash de cada arquivo (conferência no suporte)
BOOTSHA=$(sha256sum "$STAGE/programa/MicrosoftEdgeWebview2Setup.exe" 2>/dev/null | cut -d' ' -f1 || true)
"$ROOT/.venv/bin/python" installer/manifesto.py "$STAGE" "Vision IA Servidor" "$VERSION" \
    "Python=$PY_VERSION (NuGet, SHA-256 $PY_SHA256)" "FFmpeg=$FFMPEG_VERSION LGPL (SHA-256 do pacote $FFMPEG_SHA256)" \
    "Runtime do Visual C++=$MSVC_RUNTIME_VERSION" "WebView2 SDK=$WEBVIEW2_VERSION" \
    "Instalador do WebView2 Runtime=${BOOTSHA:-não incluído}" ".NET Framework (referências)=4.5 ($NETFX45_REF_VERSION)"

# 8) Instalador
{ printf '\xEF\xBB\xBF'; cat installer/vision-ia.nsi; } > "$BUILD/vision-ia.nsi"
OUT="$ROOT/dist/VisionIA-Servidor-Setup-$VERSION.exe"
SIGNDEF=(); [ -n "${VMS_ASSINATURA_PFX:-}" ] && SIGNDEF=(-DASSINAR="$ROOT/installer/assinar.sh")
makensis -V2 "${SIGNDEF[@]}" -DCOMUM="$ROOT/installer" -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT" "$BUILD/vision-ia.nsi"
"$ROOT/installer/assinar.sh" "$OUT"
ls -la "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"

