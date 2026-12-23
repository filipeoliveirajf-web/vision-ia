# Arquitetura técnica

Como o servidor é montado por dentro. Para instalar e usar, veja o [índice da documentação](README.md).

## Como o Vision IA é montado

```
 Serviço do Windows "Vision IA" (C#: parada controlada, recuperação, vigia de respostas)
   └── supervisor (vision_ia.py: reinicia o servidor, reversão automática de atualização)
         └── servidor (processo Python) ─────────────────────────────┐
                                                                     │ canal local autenticado +
 Câmeras / DVR / NVR ──RTSP/HTTP──► FFmpeg (1 conexão por fluxo)     │ memória compartilhada
                                      │            │           │     ▼
                             gravação MP4   cópia para os   cópia MPEG-TS     Processo de IA (separado)
                             (trechos 5 min) decodificadores direto para o    ONNX Runtime, filas com lote,
                                                 │          navegador         várias sessões/GPUs: detector,
                                                 ▼                            rostos, placas, veículos
                         rastreamento · cercas · linhas · regras · eventos ◄── resultados
                                                 │
                                                 ▼
   FastAPI (API REST + WebSocket de vídeo + SSE de eventos) ── SQLite (WAL) ── pasta de dados
     HTTP :8080 + HTTPS :8443 (mesmo processo; certificado fixado no Cliente)
        │                                                                     (banco, gravações,
        ├── Interface web (HTML/CSS/JS, sem framework)                         chaves, licença)
        ├── Vision IA Cliente (Windows, janela própria WebView2)
        └── /metrics (Prometheus) · /api/docs (OpenAPI)
```

Se o processo de IA cair ou travar, só ele é reiniciado (os modelos são recarregados sozinhos); o ao vivo, a
gravação e os eventos continuam. Com duas ou mais placas de vídeo, há um processo de IA por placa: os motores têm uma
parte em cada uma e, se uma cair, os pedidos passam na hora para as outras (`VMS_IA_PROCESSO_POR_PLACA`). Se o servidor travar, o Serviço do Windows percebe (sem resposta por 2 min)
e reinicia de forma controlada; se o próprio serviço cair, o Windows o reinicia.

Módulos principais (`app/`):

| Arquivo | Responsabilidade |
|---|---|
| `main.py` | Câmeras, ao vivo, gravações, analíticos, eventos, pessoas, placas, gravadores |
| `api_acesso.py` / `acesso.py` | Login, MFA, sessões, usuários, perfis/permissões, empresas, unidades, licença, auditoria |
| `api_operacao.py` | Central de eventos, dispositivos, servidores, LPR (regras/passagens/revisão), LGPD, fluxo, mapa de calor, relatórios, backups, `/metrics` |
| `licenca.py` | Licença assinada (Ed25519), avaliação, carência, módulos e limites |
| `contratos.py` | Contratos por empresa (assinados com a chave da instalação) e distribuição da licença entre os clientes: câmeras, câmeras com IA e módulos |
| `tls.py` | HTTPS: modo (duplo, só HTTPS, só HTTP), certificado próprio, impressão digital SHA-256 anunciada ao Cliente, "Exigir HTTPS" (middleware) |
| `manutencao.py` | Telas Servidor e Manutenção, backup verificado, teste de restauração, atualização, pacote de suporte, HTTPS no painel de rede |
| `seguranca.py` | Cifra AES-GCM das senhas das câmeras/gravadores, política de senha, TOTP, bloqueio por tentativas, limite de requisições |
| `saude.py` | Métricas do servidor e das câmeras, latência, disponibilidade, alertas de infraestrutura, retenção LGPD |
| `lpr_regras.py` | Listas, regras, sentido, entradas/saídas, correções |
| `relatorios.py` | Exportação PDF, Excel e CSV |
| `camera.py`, `stream.py`, `recorder.py` | Captura, gravação, reconexão e ao vivo direto (uma conexão por fluxo, dividida entre gravação, analíticos e navegador) |
| `analytics.py`, `ai/` | Analíticos e motor de IA |
| `ai/agenda.py` | Distribuição da capacidade da IA entre as câmeras: capacidade medida ao vivo, carga máxima, prioridade (alta/normal/baixa) e ritmo efetivo de cada câmera |
| `ai/capacidade.py` | Medição da capacidade do detector (imagens/s por lote, memória de vídeo por sessão) e dimensionamento (câmeras por ritmo de análise) |
| `ai/processo.py`, `ai/trabalhador.py` | Processo de IA separado: canal autenticado, memória compartilhada, vigia (queda, travamento, memória), reinício e recarga dos modelos |
| `servicos.py` | Laços de fundo vigiados e religados; verificações mostradas no painel do servidor |
| `servico/ServicoVisionIA.cs` | Serviço do Windows que hospeda o supervisor (job do Windows, parada controlada, vigia de respostas, estado em `servico-estado.json`) |

API documentada em `/api/docs` (Swagger), `/api/redoc` e `/api/openapi.json` (gerada a partir do código).

## Decisões de projeto (e por quê)

O documento pede uma pilha específica. A 0.12 estendeu o sistema que já existia e funciona (testado com
100 câmeras simuladas) em vez de reescrevê-lo. O que mudou e o que continua diferente:

| Prompt mestre | Vision IA 0.12 | Motivo / caminho |
|---|---|---|
| React + TypeScript | HTML/CSS/JS sem framework | A interface já existia, roda dentro da janela WebView2 e no navegador sem etapa de build. Trocar o framework não muda o que o usuário vê; pode ser feito depois, tela a tela, usando a mesma API |
| PostgreSQL | SQLite (modo WAL) | Instalação Windows sem serviço de banco separado; aguenta um servidor com 100+ câmeras. Para vários servidores gravando no mesmo banco, PostgreSQL passa a ser necessário (as consultas são SQL padrão; a troca é um projeto à parte) |
| Redis | Filas e cache em memória no próprio processo | Um servidor por instalação; Redis só faz sentido com vários processos/servidores |
| MinIO (armazenamento de objetos) | Arquivos MP4 em disco local ou de rede | Gravação contínua precisa de disco rápido local; MinIO pode ser usado como destino de arquivamento depois |
| NVIDIA DeepStream | ONNX Runtime (CUDA/TensorRT na NVIDIA, DirectML no Windows, OpenVINO na Intel, CPU) | DeepStream só roda em Linux com GPU NVIDIA; o Vision IA precisa rodar em Windows e em máquinas sem GPU. O ONNX Runtime usa a GPU NVIDIA pelo CUDA/TensorRT quando ela existe |
| go2rtc / WebRTC | FFmpeg + WebSocket: vídeo direto (MPEG-TS sem recodificar, tocado pelo mpegts.js) e JPEG como reserva | Desde a 1.3 o mosaico recebe o vídeo da câmera como ele chega (o servidor não decodifica nem gera JPEG para quem assiste); o JPEG continua para H.265 sem suporte no computador e para as telas de alerta. WebRTC reduziria mais a latência e é uma melhoria futura |
| Microsserviços | Serviço do Windows + supervisor + servidor + processo de IA separado | Separado onde traz benefício medido: a IA (código nativo e drivers de placa de vídeo) não derruba mais o ao vivo e a gravação. O resto continua num processo, mais simples de instalar e manter num servidor Windows |
| Docker/compose | Incluído (`Dockerfile`, `docker-compose.yml` com Prometheus e Grafana) | — |
| Prometheus | `/metrics` com token, regras de alerta e painel Grafana prontos | — |

Itens do documento que **não** foram feitos nesta versão:

- Recuperação de senha por **e-mail** (não há servidor de e-mail configurado): a recuperação é pelo
  administrador ou pelo console do servidor.
- Integrações externas (webhooks, controle de acesso/cancelas, WhatsApp/Telegram).
- Aplicativo móvel.
- Alta disponibilidade (vários servidores com failover) e armazenamento de objetos.

## Modelos de IA

Os modelos são de terceiros (YOLOX — Apache-2.0; detector/OCR de placas — MIT; YuNet — BSD-3/MIT; SFace —
Apache-2.0). O reconhecimento facial 1.2 está descrito em [vision_face/ARQUITETURA.md](vision_face/ARQUITETURA.md)
e o inventário de licenças em [vision_face/LICENCAS_MODELOS.md](vision_face/LICENCAS_MODELOS.md). Os resultados de reconhecimento
facial são **correspondências candidatas** sujeitas a validação humana, nunca identificação definitiva.

## Testes

- `pytest` (pasta `tests/`): login, bloqueio, MFA, política de senha, sessões, matriz de perfis,
  isolamento entre empresas e setores, cifra das senhas das câmeras, licença (adulteração, outra
  instalação, módulos, vencimento, limites), central de eventos, LPR, política LGPD, relatórios
  PDF/Excel/CSV, métricas, backup/restauração, HTTPS.
- `scripts/teste_integracao.py`: o sistema inteiro de ponta a ponta (supervisor, servidor, processo de IA, FFmpeg,
  câmeras simuladas) com falhas provocadas — câmera cai, FFmpeg da gravação morre, processo de IA morre, servidor
  morre — medindo a recuperação e os buracos na gravação. Roda na CI a cada envio.
- `scripts/teste_estabilidade.py`: muitas câmeras por horas (gravação com limite de espaço, mosaicos, analíticos,
  telas) medindo vazamentos, buracos na gravação e tempo de resposta. `scripts/teste_carga.py`: até quantas câmeras
  o servidor aguenta. Resultados em [desempenho/README.md](desempenho/README.md).
- GitHub Actions: listas de versões em dia → testes e teste de integração → imagem Docker (sobe o contêiner e confere
  login, licença, métricas e healthcheck) → instaladores Windows (com manifesto e `SHA256SUMS.txt`) e o instalador da
  1.2.0 → teste no Windows real (instala a 1.2.0, cadastra e grava, atualiza por cima, confere dados, gravações e o
  hash de cada arquivo; grava, roda a IA, abre a janela do programa e o Cliente, desinstala).

## Threads por câmera

Cada câmera usa threads só enquanto há trabalho:

| Thread | Quando existe |
|---|---|
| `main-N` (lê o fluxo principal e distribui para gravação, ao vivo e decodificador) | enquanto grava ou alguém usa o fluxo |
| `sub-N` (fluxo extra) | só enquanto alguém usa (ao vivo direto, analíticos) |
| `cam-N` (lê as imagens decodificadas) | só com vídeo para decodificar (alguém assistindo no modo imagem, ou analíticos ligados) |
| `ai-N` (análise) | só com os analíticos ligados |
| alimentação do decodificador | uma por decodificador local aberto |

Compartilhadas por todas as câmeras (`app/vigia.py`):

- `vigia-cameras`: verificações periódicas. Fluxo sem dados há 25 s, fechamento por falta de uso, pasta do dia
  seguinte, decodificador travado e câmera em espera (conferida a cada 1 s). Uma verificação nunca espera: o que
  demora (encerrar um processo, o ffprobe da câmera em espera, registrar queda ou volta) vai para uma thread curta.
- `vigia-stderr`: lê as mensagens de erro de todos os FFmpeg. No Windows usa `PeekNamedPipe` a cada 0,1 s (só lê
  o que já chegou); no Linux usa `selectors`. Quando o processo termina, `terminar()` lê o que sobrou antes de
  explicar a queda.

Antes eram duas threads a mais por processo FFmpeg (stderr e verificação), e `cam-N`, `ai-N` e `sub-N` existiam
sempre: cerca de 870 threads com 128 câmeras. Agora são 196 com 128 câmeras por 60 minutos (84 com 32
câmeras); o resultado medido está em [desempenho](desempenho/README.md).

## Placas de vídeo (qualquer fabricante)

- Windows: ONNX Runtime com **DirectML**, que roda em NVIDIA, AMD e Intel. O `device_id` do DirectML é a posição
  na lista do DXGI (`IDXGIFactory1::EnumAdapters1`); `app/dxgi.py` lê essa mesma lista (ctypes, sem dependências)
  para a tela *Desempenho da IA*, para a placa padrão (a de mais memória de vídeo) e para o reconhecimento facial
  (backends `nvidia`, `amd`, `intel`, `cpu`). Adaptadores da Microsoft (software, Hyper-V) ficam de fora.
- Docker/Linux: CUDA/TensorRT em NVIDIA, com `CUDA_DEVICE_ORDER=PCI_BUS_ID` (mesma numeração do `nvidia-smi`).
- Sem lista do DXGI (falha ou outro sistema), volta ao comportamento anterior (lista NVIDIA, placa 0).

## Versões fixas e montagem

- Uma só lista de versões para tudo: `requirements.txt` / `requirements-dev.txt` / `installer/requirements-windows.txt`
  são as fontes; `scripts/atualizar_versoes.sh` (uv) gera `requirements.lock`, `requirements-dev.lock` e
  `installer/requirements-windows.lock` com a versão exata e o hash de cada pacote. O Windows é resolvido com as versões
  da lista dos testes como limite: o que vai no instalador é o que passou nos testes (exceto o ONNX Runtime, que no
  Windows é o pacote DirectML). Instalação sempre com `pip --require-hashes`.
- Python 3.13 em todo lugar (CI, Docker `python:3.13.17-slim` pelo digest, Windows `3.13.17` do NuGet).
- `installer/versoes.env`: versão, URL e SHA-256 de cada download da montagem; `installer/comum.sh` (`baixar`) confere.
- `installer/manifesto.py`: `MANIFESTO.txt` e `arquivos.sha256` em cada instalador (diagnóstico e pacote de suporte).
- `config.RUNTIME_DESDE`: primeira versão com o runtime atual; pacotes `.vupd` não vão para instalações anteriores.


## Serviços internos, atualização e reinício (1.1)

- `app/servicos.py`: registro e vigia (a cada 10 s) dos laços e verificações do servidor; `app/manutencao.py` registra
  os serviços na subida (`manutencao.start`) e expõe o painel, o backup configurável/verificado, a atualização e o pacote
  de suporte; `app/atualizacao.py` confere, aplica e reverte pacotes `.vupd`.
- Código de saída **75** = "reinicie-me": o servidor sai com ele depois de um reinício pedido pelo painel; o supervisor
  (`vision_ia.py`) sobe de novo sem aumentar a espera e sem contar como falha. Código 0 encerra o supervisor.
- O supervisor define `VISIONIA_SUPERVISED=1` para o servidor, que assim sabe que o reinício será atendido.
- Queda do servidor: o supervisor sobe de novo em 1 s na primeira queda; quedas seguidas esperam 5, 10, 20... até
  5 min (`restart_delay`). Os filhos (FFmpeg, processo de IA) levam a marca do servidor que os criou
  (`VISIONIA_PROCESSO_DONO`, número e início do processo); ao subir, o servidor encerra os que são de um servidor
  que não existe mais (`app/winjob.py`). No Windows, o job do processo já encerra os filhos junto.
- Parada: as atualizações em tempo real (central de eventos) são encerradas assim que a parada começa e o servidor
  espera no máximo 5 s pelos pedidos em andamento (`GRACEFUL_SHUTDOWN`); depois fecha câmeras, banco e IA em ordem.
- `auto_rollback` (em `vision_ia.py`) restaura a versão anterior depois de 2 quedas seguidas de uma atualização ainda não
  confirmada (confirmação = 2 minutos no ar).

## Licença, HTTPS e backups

- **Distribuição da licença**: a soma das câmeras (e das câmeras com IA) contratadas pelos clientes não passa
  do que a licença libera; só aumentos que estourariam a soma são recusados (contratos antigos continuam
  valendo). Módulos só podem ser contratados se estiverem na licença. `GET /api/license/distribuicao`.
  O campo novo `max_cameras_ia` entra na assinatura do contrato só quando preenchido: assinaturas antigas
  continuam válidas.
- **HTTPS por padrão**: `vision_ia.py` sobe dois servidores uvicorn no mesmo processo (o de HTTPS sem
  `lifespan`, com soquete já aberto); se o HTTPS falhar, o servidor segue só em HTTP com aviso. `/api/info`
  e a descoberta pela rede anunciam `https_port` e `tls_sha256`. O Cliente (`client/Certificado.cs`) guarda a
  impressão digital na primeira conexão (confiança no primeiro uso) e depois só aceita aquele certificado:
  certificado diferente bloqueia, nunca volta para HTTP sozinho. `VMS_HTTPS=1` mantém o modo antigo (porta
  principal em HTTPS, com HSTS); `VMS_HTTPS=0` desliga.
- **Teste de restauração**: `manutencao.restore_drill` restaura o backup numa pasta temporária e confere
  integridade do banco, linhas de cada tabela (manifesto `tabelas` do `backup.json`), migrações, chave de
  cifragem, chaves do cadastro facial, assinaturas dos contratos, licença e certificado HTTPS. Roda sozinho
  uma vez por semana depois do backup automático; alerta se falhou ou se passou de 35 dias sem sucesso.
  A restauração usa as mesmas funções (`api_operacao.open_key` / `restore_files`).
- Mapa dos dados pessoais e prazos de retenção: [LGPD_MAPA_DE_DADOS.md](LGPD_MAPA_DE_DADOS.md).
