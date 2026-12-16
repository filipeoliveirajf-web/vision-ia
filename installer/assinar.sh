#!/usr/bin/env bash
# Assinatura de código (Authenticode) dos programas e instaladores do Vision IA, com o certificado da empresa.
#
# Uso: installer/assinar.sh ARQUIVO.exe [...]
#   VMS_ASSINATURA_PFX      certificado de assinatura de código (.pfx/.p12, com a chave). Sem ele, nada é assinado
#                           (o Windows mostra "editor desconhecido") e a montagem segue, com um aviso.
#   VMS_ASSINATURA_SENHA    senha do .pfx
#   VMS_ASSINATURA_CARIMBO  servidor de carimbo de tempo (padrão: DigiCert). Com o carimbo, a assinatura continua
#                           válida depois que o certificado vencer.
#   VMS_ASSINATURA_OBRIGATORIA=1  falha se não houver certificado (montagem de versão para clientes).
# Requer: osslsigncode (pacote "osslsigncode"). Assina no lugar e confere a assinatura de cada arquivo.
set -euo pipefail

if [ -z "${VMS_ASSINATURA_PFX:-}" ]; then
    if [ "${VMS_ASSINATURA_OBRIGATORIA:-0}" = "1" ]; then
        echo "ERRO: assinatura obrigatória, mas VMS_ASSINATURA_PFX não foi definido" >&2
        exit 1
    fi
    for f in "$@"; do echo "AVISO: sem certificado de assinatura; não assinado: $(basename "$f")"; done
    exit 0
fi
[ -s "$VMS_ASSINATURA_PFX" ] || { echo "ERRO: certificado não encontrado: $VMS_ASSINATURA_PFX" >&2; exit 1; }
command -v osslsigncode >/dev/null || { echo "ERRO: osslsigncode não instalado" >&2; exit 1; }

CARIMBO="${VMS_ASSINATURA_CARIMBO-http://timestamp.digicert.com}"
for f in "$@"; do
    tmp="$f.assinando"
    args=(sign -pkcs12 "$VMS_ASSINATURA_PFX" -pass "${VMS_ASSINATURA_SENHA:-}" -h sha256
          -n "Vision IA" -i "https://github.com/filipeoliveirajf-web/vision-ia")
    [ -n "$CARIMBO" ] && args+=(-ts "$CARIMBO")
    ok=0
    for tentativa in 1 2 3; do  # o carimbo de tempo é um serviço externo: tenta de novo se falhar
        rm -f "$tmp"
        if osslsigncode "${args[@]}" -in "$f" -out "$tmp" >/dev/null; then ok=1; break; fi
        sleep $((tentativa * 5))
    done
    [ "$ok" = 1 ] || { rm -f "$tmp"; echo "ERRO: não foi possível assinar $f" >&2; exit 1; }
    mv "$tmp" "$f"
    # Confere que a assinatura ficou no arquivo (a cadeia até uma raiz confiável quem confere é o Windows)
    osslsigncode extract-signature -in "$f" -out "$tmp.p7" >/dev/null 2>&1 \
        || { echo "ERRO: $f ficou sem assinatura" >&2; exit 1; }
    rm -f "$tmp.p7"
    echo "assinado: $(basename "$f")"
done
