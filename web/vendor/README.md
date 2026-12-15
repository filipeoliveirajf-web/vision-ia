# Bibliotecas de terceiros usadas pela interface

| Arquivo | Projeto | Versão | Licença | Uso |
|---|---|---|---|---|
| `mpegts.js` | [mpegts.js](https://github.com/xqq/mpegts.js) (npm `mpegts.js`) | 1.8.2 | Apache-2.0 (`mpegts.js.LICENSE`; componentes internos em `mpegts.js.LICENSE.txt`) | Ao vivo direto: toca no navegador o vídeo H.264/H.265 da câmera repassado pelo servidor sem recodificar |

Os arquivos são servidos pelo próprio servidor (nada é baixado da internet durante o uso).
Para atualizar: `npm pack mpegts.js@<versão>`, copiar `dist/mpegts.js`, `dist/mpegts.js.LICENSE.txt` e `LICENSE`.
