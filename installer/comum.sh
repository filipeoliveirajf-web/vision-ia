# Funções comuns da montagem (carregado pelos scripts installer/build_*.sh). Lê as versões fixas.
# shellcheck shell=bash
# shellcheck source=installer/versoes.env
. "$(dirname "${BASH_SOURCE[0]}")/versoes.env"

# baixar URL SHA256 DESTINO — baixa (ou reaproveita o que já está no cache) e confere o hash.
# Arquivo com hash diferente nunca vai para o instalador: a montagem para com a explicação.
baixar() {
    local url=$1 sha=$2 dest=$3
    if [ -s "$dest" ] && echo "$sha  $dest" | sha256sum -c --quiet - 2>/dev/null; then return 0; fi
    rm -f "$dest"
    curl -sSfL --retry 6 --retry-delay 10 --retry-all-errors -o "$dest.part" "$url" || { echo "!! não consegui baixar $url"; rm -f "$dest.part"; return 1; }
    if ! echo "$sha  $dest.part" | sha256sum -c --quiet - 2>/dev/null; then
        echo "!! HASH DIFERENTE: $url"
        echo "   esperado $sha"
        echo "   recebido $(sha256sum "$dest.part" | cut -d' ' -f1)"
        echo "   a origem trocou o arquivo; confira e atualize installer/versoes.env"
        rm -f "$dest.part"; return 1
    fi
    mv "$dest.part" "$dest"
}

# Referências do .NET Framework 4.5 (Cliente e Serviço, do Windows 8 em diante) — define REF
preparar_netfx45() {
    local cache=$1
    baixar "https://api.nuget.org/v3-flatcontainer/microsoft.netframework.referenceassemblies.net45/$NETFX45_REF_VERSION/microsoft.netframework.referenceassemblies.net45.$NETFX45_REF_VERSION.nupkg" \
        "$NETFX45_REF_SHA256" "$cache/netfx45-ref.nupkg"
    mkdir -p "$cache/netfx45-ref" && unzip -oq "$cache/netfx45-ref.nupkg" -d "$cache/netfx45-ref"
    REF="$cache/netfx45-ref/build/.NETFramework/v4.5"
}

# Referências do .NET Framework 4.8 (Gerador) — define REF
preparar_netfx() {
    local cache=$1
    baixar "https://api.nuget.org/v3-flatcontainer/microsoft.netframework.referenceassemblies.net48/$NETFX_REF_VERSION/microsoft.netframework.referenceassemblies.net48.$NETFX_REF_VERSION.nupkg" \
        "$NETFX_REF_SHA256" "$cache/netfx48-ref.nupkg"
    rm -rf "$cache/netfx48-ref" && mkdir -p "$cache/netfx48-ref" && unzip -q "$cache/netfx48-ref.nupkg" -d "$cache/netfx48-ref"
    REF="$cache/netfx48-ref/build/.NETFramework/v4.8"
}
