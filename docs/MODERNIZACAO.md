# Modernização do Vision IA (a partir da 1.2.0)

Evolução do sistema existente, por etapas, sem reescrever nem remover funcionalidades. A versão estável
anterior fica preservada no branch `backup/v1.2.0` (commit `c9169ed`).

## Etapa 1 — Diagnóstico (resumo)

| Item | Situação encontrada |
|---|---|
| Estrutura | Servidor Python (`app/`, ~20 mil linhas), interface web sem build (`web/`), Cliente Windows em C# com WebView2 (`client/`), gerador de licenças em C# (`gerador/`), instalador NSIS + PowerShell (`installer/`), testes (`tests/`) e CI no GitHub (instala e testa no Windows real) |
| Servidor | Um processo Python (FastAPI/Uvicorn) com API, câmeras (threads), IA e gravação; supervisor `vision_ia.py` reinicia se cair; serviços de fundo vigiados por `servicos.py`; registrado no Windows como tarefa agendada (conta SYSTEM) |
| Comunicação | HTTP + WebSocket; TLS opcional; login scrypt, MFA (TOTP), sessões revogáveis, limite de tentativas; Cliente acha servidores por UDP |
| Banco | SQLite WAL, 38 tabelas, migração só por acréscimo (versão anterior continua lendo o banco depois de uma reversão) |
| Câmeras | RTSP/TCP, ONVIF; uma conexão no fluxo principal (grava + HD + placas); extra para ao vivo e IA, com troca automática para o principal |
| FFmpeg | Gravação `-c copy` em MP4 fragmentado; decodificação por processo FFmpeg com saída PPM; aceleração por GPU só depois de testada no computador |
| IA | Motor em lote compartilhado (ONNX Runtime), YOLOX, rastreador, cercas, linhas, LPR, veículos, Vision Face; economia por movimento |
| Licença | `.vlic` assinado (Ed25519), offline, módulos com vencimento próprio, limites de câmeras/IA/usuários/rostos; verificação no servidor |
| Gargalos | (1) tudo num processo: falha da IA pode afetar ao vivo/gravação; (2) **ao vivo decodificava e gerava JPEG no servidor para cada câmera assistida**; (3) imagens brutas pelo pipe; (4) nenhuma medição com 128 câmeras nem com GTX 1660 |
| Simulado/incompleto | Nada simulado encontrado na interface; marca/modelo de veículo sem modelo comercial incluído; script de dados de demonstração só para demonstração |

Riscos adicionais: versões das bibliotecas abertas (`>=`) — um build novo pode trazer versão incompatível sem aviso.

## Etapa 3 — Plano (o que fica e o que evolui)

Fica: Python/FastAPI no núcleo e na IA, SQLite (PostgreSQL só se houver vários servidores), interface web
atual (mesma identidade visual), Cliente WebView2 em C#, formato das licenças (as já emitidas continuam valendo).

Evolui, em etapas e com compatibilidade:

1. **Etapa 4 — motor de vídeo**: ao vivo direto (sem recodificar), uma conexão por fluxo, teste de carga com medição real.
2. **Etapa 5 — serviços**: IA em processos separados (o ao vivo e a gravação não dependem dela); Serviço do
   Windows em C# no lugar da tarefa agendada (supervisão, reinício controlado, monitoramento).
3. **Etapa 6 — IA**: distribuição da carga pelas câmeras conforme a medição; limites por placa de vídeo.
4. **Etapa 7 — licenciamento e segurança**: distribuição de câmeras/módulos dentro da licença pelo
   administrador (o total continua exigindo arquivo assinado pelo fornecedor), HTTPS por padrão com
   fixação do certificado no Cliente, revisão LGPD, teste de restauração.
5. **Etapas 8 e 9**: testes de integração e carga, instaladores.

## Etapa 4 — Motor de vídeo (concluída nesta versão)

### O que mudou

- **Ao vivo direto no mosaico.** O servidor repassa ao navegador o vídeo H.264 que já recebe da câmera
  (MPEG-TS por WebSocket, `/api/cameras/{id}/live/ts`), sem decodificar e sem gerar JPEG. O navegador
  toca com o mpegts.js (Apache-2.0, servido localmente em `web/vendor/`).
  - O desenho dos analíticos (caixas, cercas, linhas, contagem) passou a ser feito no navegador, sobre o
    vídeo, a partir de mensagens de texto pela conexão de ao vivo que já existia (`{"cam": id, "meta": true}`).
  - **Reserva automática**: se o navegador não tocar o codec (ex.: H.265 em computador sem suporte), o
    quadro volta sozinho para as imagens JPEG (como antes). Caixa "Vídeo direto" no rodapé do mosaico
    para desligar por computador.
  - Telas de alerta, painel e ampliação de evento continuam em JPEG (poucas câmeras ao mesmo tempo).
- **Uma conexão por fluxo.** O fluxo extra (substream) agora também tem uma conexão só por câmera,
  dividida entre os analíticos, os quadros pequenos e quantos computadores estiverem assistindo
  (antes cada uso abria a sua). Fecha sozinha alguns segundos depois de ninguém usar.
- **Codec de cada fluxo** identificado no próprio fluxo (tabela PMT) e informado no status da câmera
  (`codec_sd`, `codec_hd`), para a tela decidir entre vídeo direto e JPEG antes de tentar.
- **Correção: cópia do vídeo que parava ao conectar.** Ao entrar no meio do fluxo RTSP, os primeiros
  pacotes podem vir sem marca de tempo; o FFmpeg então parava de entregar a cópia para os
  decodificadores e o ao vivo (a gravação seguia), e a conexão era derrubada após 25 s, com buraco na
  gravação. Encontrado pelo teste de carga (1 câmera sem imagem em 16 e em 128) e reproduzido só com
  FFmpeg + mediamtx: 13 de 288 conexões simultâneas travavam. Agora esses pacotes são descartados só na
  cópia (`noise=drop=...`): 0 de 288, e nenhuma queda no teste de carga de 8 a 128 câmeras.
- **Queda detectada mais rápido.** Decodificador ligado a uma conexão que caiu encerra em ~6 s (antes
  esperava 20 s sem imagem).
- **Ferramenta de teste de carga** (`scripts/teste_carga.py`): mede o servidor com 8, 16, 32, 64 e 128
  câmeras nos cenários gravação, ao vivo JPEG, ao vivo direto, analíticos e completo (processador,
  memória, placa de vídeo e decodificador NVIDIA, quadros entregues, análises por segundo) e diz a
  maior quantidade que cada cenário aguentou. Ver [desempenho/README.md](desempenho/README.md).

### Arquivos

`app/stream.py`, `app/camera.py`, `app/main.py`, `web/shell.js`, `web/style.css`, `web/index.html`,
`web/vendor/` (novo), `scripts/teste_carga.py` (novo), `tests/test_ao_vivo_direto.py` (novo),
`scripts/baixar_videos_teste.sh` (endereço de download), `docs/ARQUITETURA.md`, `docs/desempenho/`.

### Compatibilidade

- Nenhuma mudança no banco, na licença ou na API existente (só rotas e campos novos).
- O caminho JPEG (`/api/live/ws`, `/api/cameras/{id}/live`) continua igual e é usado como reserva.
- Clientes antigos continuam funcionando (recebem JPEG).

### Testes realizados

- `pytest`: 242 testes passando (10 novos em `tests/test_ao_vivo_direto.py`: codec pela PMT, fila
  assíncrona, vídeo direto principal/extra sem decodificar, dois espectadores numa conexão só, login e
  permissão por câmera, desenho dos analíticos, queda do fluxo extra, filtro da cópia).
- Navegador (Chromium): mosaico 2×2 em HD e 3×3 em SD tocando vídeo direto com caixas e cerca
  desenhadas; câmera H.265 voltando sozinha para JPEG; queda da câmera ("Reconectando…") e volta
  sem trocar para JPEG; nenhum erro na página.
- Teste de carga de 8 a 128 câmeras: ver [desempenho/README.md](desempenho/README.md).

### Pendências desta etapa (para as próximas)

- **Medir no servidor com a GTX 1660** (`scripts/teste_carga.py --cenarios analiticos,completo`): só então
  dizer quantas câmeras terão analíticos e a quantos quadros por segundo. Também validar ali a
  decodificação pela placa (NVDEC) e, se compensar, a redução de tamanho na própria placa.
- H.265 no vídeo direto depende do computador do operador (Edge/WebView2 com decodificação H.265 por
  hardware); sem suporte o quadro usa JPEG, como antes.
- O Dashboard (painel) e as telas de alerta continuam em JPEG; avaliar miniaturas a partir do
  quadro-chave já recebido, sem decodificação contínua.
- Versões das bibliotecas ainda abertas (`>=`); fixar no instalador (Etapa 9).
