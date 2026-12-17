#!/usr/bin/env bash
# Gera as listas de versões exatas (com o hash de cada pacote) a partir das fontes:
#
#   requirements.txt                 -> requirements.lock                  (servidor Linux / Docker)
#   requirements-dev.txt             -> requirements-dev.lock              (testes e montagem)
#   installer/requirements-windows.txt -> installer/requirements-windows.lock (instalador do Windows)
#   installer/requirements-central.txt -> installer/requirements-central.lock (instalador da Central)
#
# As três usam AS MESMAS versões: o Windows é resolvido com as versões da lista dos testes como limite, então
# o que vai no instalador é o que passou nos testes (a única diferença é o ONNX Runtime para DirectML).
#
# Uso:
#   scripts/atualizar_versoes.sh            # mantém as versões atuais; só acrescenta o que faltar
#   scripts/atualizar_versoes.sh --novas    # procura versões novas (depois: rodar todos os testes)
#   scripts/atualizar_versoes.sh --conferir # só confere se as listas batem com as fontes (usado na CI)
#
# Requer o "uv" (pip install uv). Python alvo: o mesmo do instalador (PY_VERSION em installer/versoes.env).
set -euo pipefail
cd "$(dirname "$0")/.."
UV=${UV:-uv}
PYV=$(sed -n 's/^PY_VERSION=\([0-9]*\.[0-9]*\)\..*/\1/p' installer/versoes.env)
[ -n "$PYV" ] || { echo "não achei PY_VERSION em installer/versoes.env"; exit 1; }
MODE=${1:-}
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
LINUX=(--python-version "$PYV" --python-platform x86_64-manylinux_2_28 --generate-hashes --no-header --quiet)
WIN=(--python-version "$PYV" --python-platform x86_64-pc-windows-msvc --generate-hashes --no-header --quiet)

keep=()
if [ "$MODE" != "--novas" ]; then
    # versões atuais viram limite: nada muda sem pedir
    for f in requirements-dev.lock requirements.lock; do
        [ -s "$f" ] && grep -E '^[A-Za-z0-9]' "$f" | sed 's/ .*//' >> "$TMP/atuais.txt"
    done
    [ -s "$TMP/atuais.txt" ] && keep=(-c "$TMP/atuais.txt")
fi
head='# Gerado por scripts/atualizar_versoes.sh — não editar à mão. Fonte:'
"$UV" pip compile requirements-dev.txt ${keep[@]+"${keep[@]}"} "${LINUX[@]}" -o "$TMP/dev.lock"
grep -E '^[A-Za-z0-9]' "$TMP/dev.lock" | sed 's/ .*//' > "$TMP/testadas.txt"
"$UV" pip compile requirements.txt -c "$TMP/testadas.txt" "${LINUX[@]}" -o "$TMP/req.lock"
"$UV" pip compile installer/requirements-windows.txt -c "$TMP/testadas.txt" "${WIN[@]}" -o "$TMP/win.lock"
"$UV" pip compile installer/requirements-central.txt -c "$TMP/testadas.txt" "${WIN[@]}" -o "$TMP/central.lock"
if [ "$MODE" = "--conferir" ]; then
    # Compara pacote==versão (não os hashes: o PyPI pode ganhar arquivos novos para uma versão já publicada)
    pv() { grep -E '^[A-Za-z0-9]' "$1" | sed 's/ .*//' | sort; }
    bad=0
    for pair in "requirements-dev.lock:$TMP/dev.lock" "requirements.lock:$TMP/req.lock" \
                "installer/requirements-windows.lock:$TMP/win.lock" "installer/requirements-central.lock:$TMP/central.lock"; do
        f=${pair%%:*}; novo=${pair#*:}
        if ! diff <(pv "$f") <(pv "$novo") > "$TMP/diff"; then
            echo "!! $f não bate com a fonte:"; cat "$TMP/diff"; bad=1
        fi
    done
    [ $bad = 0 ] && echo "listas de versões em dia com as fontes"
    exit $bad
fi
{ echo "$head requirements-dev.txt (Python $PYV, Linux x86_64)"; cat "$TMP/dev.lock"; } > requirements-dev.lock
{ echo "$head requirements.txt (Python $PYV, Linux x86_64)"; cat "$TMP/req.lock"; } > requirements.lock
{ echo "$head installer/requirements-windows.txt (Python $PYV, Windows x64)"; cat "$TMP/win.lock"; } > installer/requirements-windows.lock
{ echo "$head installer/requirements-central.txt (Python $PYV, Windows x64)"; cat "$TMP/central.lock"; } > installer/requirements-central.lock
for f in requirements-dev.lock requirements.lock installer/requirements-windows.lock installer/requirements-central.lock; do
    echo "$f: $(grep -cE '^[A-Za-z0-9]' "$f") pacotes"
done
