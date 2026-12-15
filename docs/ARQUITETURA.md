# Arquitetura e diferenças em relação ao prompt mestre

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
        │                                                                     (banco, gravações,
        ├── Interface web (HTML/CSS/JS, sem framework)                         chaves, licença)
        ├── Vision IA Cliente (Windows, janela própria WebView2)
        └── /metrics (Prometheus) · /api/docs (OpenAPI)
```

Se o processo de IA cair ou travar, só ele é reiniciado (os modelos são recarregados sozinhos); o ao vivo, a
gravação e os eventos continuam. Se o servidor travar, o Serviço do Windows percebe (sem resposta por 2 min)
e reinicia de forma controlada; se o próprio serviço cair, o Windows o reinicia.

Módulos principais (`app/`):

| Arquivo | Responsabilidade |
|---|---|
| `main.py` | Câmeras, ao vivo, gravações, analíticos, eventos, pessoas, placas, gravadores |
| `api_acesso.py` / `acesso.py` | Login, MFA, sessões, usuários, perfis/permissões, empresas, unidades, licença, auditoria |
| `api_operacao.py` | Central de eventos, dispositivos, servidores, LPR (regras/passagens/revisão), LGPD, fluxo, mapa de calor, relatórios, backups, `/metrics` |
| `licenca.py` | Licença assinada (Ed25519), avaliação, carência, módulos e limites |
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

## Diferenças em relação ao prompt mestre (e por quê)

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
- GitHub Actions: testes → imagem Docker (sobe o contêiner e confere login, licença, métricas e
  healthcheck) → instaladores Windows → teste no Windows real (instala, grava, roda a IA, abre a
  janela do programa e o Cliente, desinstala).


## Serviços internos, atualização e reinício (1.1)

- `app/servicos.py`: registro e vigia (a cada 10 s) dos laços e verificações do servidor; `app/manutencao.py` registra
  os serviços na subida (`manutencao.start`) e expõe o painel, o backup configurável/verificado, a atualização e o pacote
  de suporte; `app/atualizacao.py` confere, aplica e reverte pacotes `.vupd`.
- Código de saída **75** = "reinicie-me": o servidor sai com ele depois de um reinício pedido pelo painel; o supervisor
  (`vision_ia.py`) sobe de novo sem aumentar a espera e sem contar como falha. Código 0 encerra o supervisor.
- O supervisor define `VISIONIA_SUPERVISED=1` para o servidor, que assim sabe que o reinício será atendido.
- `auto_rollback` (em `vision_ia.py`) restaura a versão anterior depois de 2 quedas seguidas de uma atualização ainda não
  confirmada (confirmação = 2 minutos no ar).
