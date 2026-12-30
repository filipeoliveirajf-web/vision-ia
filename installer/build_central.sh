#!/usr/bin/env bash
# Monta o instalador da Central de Infraestrutura do Vision IA para Windows (x64) a partir do Linux.
# Requisitos: python3 + pip (.venv), curl, unzip, makensis (pacote "nsis"), mcs (pacote "mono-mcs").
# Resultado: dist/VisionIA-Central-Setup-<versão>.exe
#
# Vai no instalador: Python oficial (NuGet), as bibliotecas de installer/requirements-central.lock, o código da
# Central (central/ e o protocolo app/protocolo), a identidade visual (web/style.css e imagens), o PostgreSQL
# oficial para Windows (só bin, lib e share) e o Serviço do Windows (VisionIA-Servico.exe --central).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD

# Versões fixas e hashes de tudo o que é baixado: installer/versoes.env
. installer/comum.sh
VERSION=$(python3 -c "import re;print(re.search(r'VERSAO = \"(.+?)\"', open('central/config.py').read()).group(1))")
BUILD=$ROOT/build/windows-central
STAGE=$BUILD/VisionIA-Central
CACHE=$ROOT/build/windows/cache   # mesmo cache de downloads do instalador do servidor
PIP=${PIP:-$ROOT/.venv/bin/pip}
command -v mcs >/dev/null || { echo "!! mcs (mono-mcs) não encontrado: o Serviço do Windows da Central não pode ser montado"; exit 1; }

echo ">> Vision IA Central $VERSION — montando em $STAGE"
rm -rf "$STAGE"
mkdir -p "$STAGE" "$CACHE" "$ROOT/dist"

# 1) Python oficial para Windows (pacote NuGet da Python Software Foundation)
NUPKG=$CACHE/python.$PY_VERSION.nupkg
baixar "https://api.nuget.org/v3-flatcontainer/python/$PY_VERSION/python.$PY_VERSION.nupkg" "$PY_SHA256" "$NUPKG"
rm -rf "$BUILD/nupkg" && mkdir -p "$BUILD/nupkg"
unzip -q "$NUPKG" 'tools/*' -d "$BUILD/nupkg"
mv "$BUILD/nupkg/tools" "$STAGE/python"
rm -rf "$STAGE/python/Lib/test" "$STAGE/python/Lib/idlelib" "$STAGE/python/Lib/tkinter" "$STAGE/python/include" \
       "$STAGE/python/Lib/ensurepip" "$STAGE/python/Lib/turtledemo"
SITE=$STAGE/python/Lib/site-packages
mkdir -p "$SITE"

# 2) Bibliotecas (rodas binárias do PyPI): versões exatas e hash de cada pacote, as mesmas dos testes
PYV=${PY_VERSION%.*}; PYV=${PYV/./}
grep -q "Python ${PY_VERSION%.*}, Windows" installer/requirements-central.lock \
    || { echo "!! installer/requirements-central.lock não é do Python ${PY_VERSION%.*}: rode scripts/atualizar_versoes.sh"; exit 1; }
"$PIP" install -q --upgrade --target "$SITE" --platform win_amd64 --python-version "${PY_VERSION%.*}" \
    --implementation cp --abi "cp$PYV" --only-binary=:all: --no-compile --require-hashes \
    -r installer/requirements-central.lock
# Runtime do Visual C++: ao lado do python.exe e dos programas do PostgreSQL (sem instalação separada)
echo "msvc-runtime==$MSVC_RUNTIME_VERSION --hash=sha256:$MSVC_RUNTIME_SHA256" > "$BUILD/msvc-runtime.txt"
rm -rf "$BUILD/wheels"
"$PIP" download -q --no-deps -d "$BUILD/wheels" --platform win_amd64 --python-version "${PY_VERSION%.*}" \
    --implementation cp --abi "cp$PYV" --only-binary=:all: --require-hashes -r "$BUILD/msvc-runtime.txt"
MSVC=$(ls "$BUILD"/wheels/msvc_runtime-*.whl | tail -1)
rm -rf "$BUILD/msvc" && mkdir -p "$BUILD/msvc" && unzip -q "$MSVC" -d "$BUILD/msvc"
cp --update=none "$BUILD"/msvc/*.data/data/*.dll "$STAGE/python/"
rm -rf "$SITE/bin" "$SITE"/*.data
find "$SITE" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$SITE" -name "*.pyi" -delete

# 3) PostgreSQL oficial para Windows (binários da EDB): só o que o servidor de banco e as ferramentas usam
PGZIP=$CACHE/postgresql-$PG_VERSION-windows-x64-binaries.zip
baixar "$PG_URL" "$PG_SHA256" "$PGZIP"
rm -rf "$BUILD/pg" && mkdir -p "$BUILD/pg"
unzip -q "$PGZIP" 'pgsql/bin/*' 'pgsql/lib/*' 'pgsql/share/*' 'pgsql/*.txt' -d "$BUILD/pg"
PG=$BUILD/pg/pgsql
# Fora: pgAdmin e StackBuilder (interfaces wxWidgets), símbolos de depuração, bibliotecas de importação e
# cabeçalhos de compilação de extensões
rm -f "$PG"/bin/wx*.dll "$PG"/bin/stackbuilder* "$PG"/bin/*.pdb "$PG"/lib/*.pdb "$PG"/lib/*.lib
rm -rf "$PG/lib/pgxs" "$PG/lib/pkgconfig"
for f in initdb.exe pg_ctl.exe postgres.exe psql.exe pg_dump.exe pg_restore.exe pg_isready.exe libpq.dll; do
    [ -s "$PG/bin/$f" ] || { echo "!! o pacote do PostgreSQL não tem bin/$f"; exit 1; }
done
mkdir -p "$STAGE/pgsql"
cp -r "$PG/bin" "$PG/lib" "$PG/share" "$STAGE/pgsql/"
cp --update=none "$BUILD"/msvc/*.data/data/*.dll "$STAGE"/python/vcruntime140*.dll "$STAGE/pgsql/bin/"

# 4) Programa: a Central, o protocolo dos servidores e a identidade visual do Vision IA
cp -r central "$STAGE/central"
mkdir -p "$STAGE/app" "$STAGE/web"
cp -r app/protocolo "$STAGE/app/protocolo"   # "app" sem __init__.py: só o protocolo, não o servidor
cp app/licenca_publica.pem "$STAGE/app/"      # D5: a Central confere a assinatura do fornecedor na licença de central
cp -r web/style.css web/favicon.png web/img web/i18n.js web/i18n web/dialogo.js "$STAGE/web/"
find "$STAGE/central" "$STAGE/app" -name "__pycache__" -type d -prune -exec rm -rf {} +
mkdir -p "$STAGE/scripts"
# Scripts PowerShell com BOM (o Windows PowerShell 5 lê arquivos sem BOM como ANSI)
for f in instalar_central.ps1 remover_central.ps1 porta_livre.ps1; do
    printf '\xEF\xBB\xBF' > "$STAGE/scripts/$f"; cat "installer/$f" >> "$STAGE/scripts/$f"
done
for f in installer/cmd-central/*.cmd; do sed 's/$/\r/' "$f" > "$STAGE/scripts/$(basename "$f")"; done

# 5) Ícone, licenças e avisos
"$ROOT/.venv/bin/python" installer/make_icon.py "$STAGE/vision-ia.ico"
"$ROOT/.venv/bin/python" installer/collect_licenses.py "$SITE" "$STAGE/licencas"
mkdir -p "$STAGE/licencas/PostgreSQL"
cp "$PG"/*.txt "$STAGE/licencas/PostgreSQL/"
{ printf '\xEF\xBB\xBF'; sed "s/{VERSION}/$VERSION/; s/{PG_VERSION}/$PG_VERSION/" installer/LICENCAS-central.txt; } > "$STAGE/LICENCAS.txt"

# 6) Serviço do Windows "Vision IA Central" (o mesmo programa do servidor, com --central)
preparar_netfx45 "$CACHE"
mkdir -p "$STAGE/servico"
sed "s/0\.9\.0\.0/$VERSION.0/g" servico/ServicoVisionIA.cs > "$BUILD/ServicoVisionIA.cs"
mcs -target:exe -platform:x64 -codepage:utf8 -optimize+ -nologo -nostdlib -noconfig \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.ServiceProcess.dll" \
    -win32icon:"$STAGE/vision-ia.ico" -out:"$STAGE/servico/VisionIA-Servico.exe" "$BUILD/ServicoVisionIA.cs"
"$ROOT/installer/assinar.sh" "$STAGE/servico/VisionIA-Servico.exe"

# Nada do que vai na Central (nem o PostgreSQL) pode exigir Windows 10: ela roda também no 8.1 e no Server 2012 R2
"$ROOT/.venv/bin/python" installer/windows_antigo.py conferir "$STAGE"

# 7) Manifesto: versões de tudo o que vai no instalador e o hash de cada arquivo
"$ROOT/.venv/bin/python" installer/manifesto.py "$STAGE" "Vision IA Central" "$VERSION" \
    "Python=$PY_VERSION (NuGet, SHA-256 $PY_SHA256)" "PostgreSQL=$PG_VERSION (EDB, SHA-256 do pacote $PG_SHA256)" \
    "Runtime do Visual C++=$MSVC_RUNTIME_VERSION" ".NET Framework (referências)=4.5 ($NETFX45_REF_VERSION)"

# 8) Instalador
{ printf '\xEF\xBB\xBF'; cat installer/vision-ia-central.nsi; } > "$BUILD/vision-ia-central.nsi"
OUT="$ROOT/dist/VisionIA-Central-Setup-$VERSION.exe"
SIGNDEF=(); [ -n "${VMS_ASSINATURA_PFX:-}" ] && SIGNDEF=(-DASSINAR="$ROOT/installer/assinar.sh")
makensis -V2 "${SIGNDEF[@]}" -DCOMUM="$ROOT/installer" -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT" "$BUILD/vision-ia-central.nsi"
"$ROOT/installer/assinar.sh" "$OUT"
ls -la "$OUT"
sha256sum "$OUT" | tee "$OUT.sha256"
