# Vision IA Server Core 2.0 — análise da arquitetura atual e plano de migração

> **Documento histórico.** Registro de como o sistema foi planejado e construído; pode citar telas, nomes e versões que já mudaram. Para usar o sistema, veja o [índice da documentação](../README.md).

Documento de planejamento. Nenhum código do Core 2.0 foi alterado ainda.

## 1. Como o servidor funciona hoje (versão 0.13.0)

| Parte | Arquivo | O que faz hoje |
|---|---|---|
| Conexão com a câmera | `stream.py` (`MainStream`) | **1 processo FFmpeg por câmera** no fluxo principal: grava em MP4 fragmentado **sem recodificar** (`-c:v copy`), segmentos de 5 min alinhados ao relógio, e repassa o mesmo vídeo em MPEG-TS (cópia) aos decodificadores locais. Fecha a conexão quando ninguém usa (`IDLE_STOP`). |
| Decodificação | `video.py` (`FFmpegReader`) | 1 FFmpeg por câmera para analítico/ao vivo, saída PPM por pipe (em memória), `-fpsmax`, largura máx. 1280, `-hwaccel` global (`VMS_HWACCEL`, "auto" no Windows) com queda para CPU se falhar. |
| Câmera | `camera.py` (`CameraWorker`/`CameraManager`) | 1 thread por câmera, supervisão e reconexão individuais, fps decodificado conforme uso (mosaico ou só IA), cache de JPEG **em memória**. |
| Mosaico | `main.py` `/api/live/ws` | 1 WebSocket por navegador, JPEG codificado **em memória** sob demanda, com limite de fps por quadro. Não grava nada em disco. |
| Analíticos | `analytics.py`, `ai/` | Fila e sessões paralelas (0.10), detecção por movimento (`MOTION_REFRESH`), fps por câmera. |
| Gravações | `recorder.py` | Indexa segmentos (30 s), retenção por dias, limite de espaço e espaço livre mínimo, proteção de marcadores (0.13). |
| Saúde | `saude.py`, `stats.py`, `/api/servers` | CPU, RAM, disco, GPU (nvidia-smi), fila de IA, métricas Prometheus, alertas (disco, sobrecarga). |
| Backup | `api_operacao.py` | Backup do banco, fotos e configurações. |

## 2. O que encontrei sobre os arquivos JPG

O mosaico **não** gera JPG em disco: as imagens ao vivo são codificadas em memória e enviadas pelo WebSocket. Os JPG
gravados em disco hoje vêm só de:

1. `events.save_snapshot` — **uma foto por evento** (intrusão, linha, permanência, lotação, placa, rosto). É a evidência.
   A placa já tem limite próprio (`plates_log.needs_snapshot`); os demais eventos não têm limite por câmera/minuto.
2. `faces/` — foto de cada pessoa cadastrada/rosto reconhecido.
3. `heatmaps/<câmera>.jpg` — um arquivo por câmera, **sobrescrito** a cada minuto (não acumula, mas é escrita periódica).

Ou seja: a "extração contínua de imagens" descrita no pedido não existe nesta versão. Se no servidor de vocês aparecem
muitos JPG, o mais provável é uma câmera com muitos eventos por minuto (cada um grava uma foto) ou outra pasta/versão
anterior. **Antes de mexer, o plano inclui um contador de JPG por origem e por hora** para provar de onde vêm.

## 3. O que já atende e o que falta

| Módulo do pedido | Situação | Falta implementar |
|---|---|---|
| 1 Hardware | RAM/CPU/disco/GPU(nvidia-smi) só como métrica | Serviço de detecção + **testes reais** (NVENC/QSV/D3D11VA com um quadro de teste), medir velocidade de disco e rede, perfil recomendado |
| 2 Stream Manager | Gerenciamento espalhado em `CameraManager`/`MainStream` (supervisão individual já existe) | Camada central: sessões, orçamento de conexões/decodificações, prioridades (substream no mosaico, principal na gravação), limites por recurso |
| 3 FFmpeg Optimizer | Gravação já é cópia; decodificação usa 1 processo por câmera | Perfis configuráveis (Econômico/Equilibrado/Máximo), decodificar só quando preciso, hwaccel por prova, medir CPU por processo FFmpeg |
| 4 Eliminação de JPG | Mosaico já em memória | **Política de captura** única (`capture_policy`): limite por câmera/tipo/hora, contador, todo JPG passa por ela; retenção própria das evidências |
| 5 Gravação | Segmentos 5 min, cópia, fragmentado, queda de energia segura | Segmento configurável 1–5 min na interface, verificação de integridade (arquivo truncado/zero), alinhamento de keyframe documentado, relatório de buracos |
| 6 Armazenamento | Retenção, espaço, proteção de marcadores | Separar gravações/evidências/snapshots/cache/temporários/logs, órfãos (arquivo sem registro e registro sem arquivo), histórico de exclusões, alerta de capacidade, nunca apagar desconhecidos |
| 7 Motor de IA | Fila/lotes/GPUs, fps por câmera, movimento | Prioridade por câmera crítica, prioridade por tipo de evento, limite de tarefas em andamento |
| 8 Saúde | Painel Servidores existe | JPG/hora, processos FFmpeg com CPU/RAM de cada um, taxa de gravação, tráfego de rede, cache/temporários, alertas de desconexão |
| 9 Escala | Servidor único | Dimensionador (calculadora por bitrate/codec/fps/analítico/rede) e **interface de nó de processamento** (contrato definido, sem exigir multi-servidor agora) |
| 10 Segurança | Auditoria, backup | Backup/versão das configurações de otimização, log de alterações, botão "reverter para o padrão anterior" |
| 11 Testes | Teste de carga 0.10 (100 câmeras simuladas) | Bateria 8/16/32/64 com medições |

## 4. Plano de migração (sem perder dados nem interromper gravações)

Princípios: tudo novo entra **desligado ou em modo "observar"**; as gravações e o banco atuais não são movidos nem
convertidos; cada fase tem reversão; nenhuma configuração de câmera é alterada.

- **Fase 0 — Medir (sem mudar comportamento).** Contador de JPG por origem/hora, medição de CPU/RAM por processo FFmpeg,
  detecção de hardware em modo leitura. Resultado: linha de base real do servidor.
- **Fase 1 — Hardware Detection + perfis.** Serviço de detecção; testes de NVENC/QSV/D3D11VA; escolha do `HWACCEL`
  só se o teste passar; perfis de processamento. Padrão = comportamento atual.
- **Fase 2 — Stream Manager.** Camada que passa a decidir abrir/fechar/priorizar sessões; `MainStream` e `FFmpegReader`
  continuam sendo os executores (reaproveita o que já foi testado). Limites e prioridades por recurso.
- **Fase 3 — Política de captura.** `capture_policy` central; `save_snapshot` e o heatmap passam por ela;
  limites configuráveis; evidências com retenção e proteção próprias.
- **Fase 4 — Gravação e armazenamento.** Segmento configurável, verificação de integridade, índice de órfãos,
  histórico de exclusões, separação por tipo, alertas de capacidade. Estrutura de pastas das gravações **não muda**
  (continua `<câmera>/<AAAAMMDD>/<HHMMSS>.mp4`, que a linha do tempo já usa).
- **Fase 5 — Motor de IA e saúde.** Prioridades e limites; painel com os novos indicadores e alertas.
- **Fase 6 — Escala e testes.** Dimensionador, contrato de nó de processamento, bateria 8/16/32/64,
  reinício do servidor e queda de uma câmera.

Cada fase vira uma versão (0.14 … 0.19) com instalador; atualização em cima da anterior preserva `data/` e o banco
(migrações só adicionam tabelas/colunas, como foi feito com `markers`).

## 5. Limites do que consigo validar aqui

O ambiente de desenvolvimento é Linux, sem GPU e sem Windows Server. Consigo medir de verdade: processos FFmpeg, CPU,
RAM, disco, JPG gerados, recuperação de queda de câmera e reinício do servidor, com câmeras RTSP simuladas (8/16/32/64).
**Não consigo provar** aqui: NVENC/Quick Sync/D3D11VA, velocidade real dos discos do cliente e desempenho com
câmeras reais. Essas verificações ficam implementadas como testes dentro do próprio servidor (rodam na máquina do
cliente antes de habilitar a aceleração) e como relatório gerado no Windows Server.

## 6. Decisões que preciso de você

1. Prosseguir com as fases 0 a 6 na ordem acima, entregando uma versão por fase?
2. Perfil padrão: manter exatamente o comportamento atual até você escolher outro (recomendado)?
3. Limite padrão de fotos de evento por câmera (sugestão: 6 por minuto, com contador de descartados)?
4. Segmento padrão da gravação: manter 5 min ou usar 2 min (mais arquivos, busca mais fina)?

## 7. Andamento

- **0.15.0** — fase 0 (detecção de hardware com testes reais, aceleração só depois de aprovada) e fase 3 (política
  de capturas JPG com contadores por origem/hora). Ainda falta nesta versão do plano: Stream Manager central
  (fases 1–2), que entra com o painel de saúde por câmera.
- Validado aqui: inventário, testes de decodificação/codificação (reprovam corretamente sem placa de vídeo), disco,
  limites de fotos, auditoria e painel. **Não validado aqui:** NVENC, Quick Sync e D3D11VA reais — este ambiente não tem
  GPU nem Windows; o primeiro teste real acontece no computador do cliente pelo botão *Testar aceleração agora*.
