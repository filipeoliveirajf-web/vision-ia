# Vision IA Distributed Enterprise — auditoria do sistema atual e plano de migração

> **Documento histórico.** Registro de como o sistema foi planejado e construído; pode citar telas, nomes e versões que já mudaram. Para usar o sistema, veja o [índice da documentação](../README.md).

Documento de partida do projeto de evolução arquitetural (dezembro de 2026, versão base **1.3.2**). Regra do
projeto: **evoluir o Vision IA existente**, sem recriar, sem apagar funções e sem trocar tecnologia sem motivo
técnico. Cada etapa abaixo é uma versão instalável por cima da anterior, com migração do banco, testes
automáticos e operação local independente.

---

## 1. Auditoria do sistema existente

### 1.1 Linguagens, frameworks e processos

| Parte | Tecnologia | Onde |
|---|---|---|
| Servidor | Python 3.13, FastAPI + Uvicorn (HTTP e HTTPS no mesmo processo), cerca de 17,7 mil linhas | `app/` |
| Supervisor | Python: reinicia o servidor, reverte atualização que não sobe | `vision_ia.py` |
| Serviço do Windows | C# (.NET Framework 4.8): parada controlada, vigia de respostas, job do Windows | `servico/` |
| Interface web | HTML/CSS/JavaScript sem framework e sem etapa de build (20 módulos) | `web/` |
| Cliente operador | C# WinForms + WebView2 (janela própria, vários servidores, certificado fixado) | `client/` |
| Instaladores | NSIS montado no Linux (`makensis`), scripts PowerShell de serviço, porta e firewall | `installer/` |
| CI | GitHub Actions: testes, Docker, montagem e instalação real num Windows (atualização, porta, firewall, Cliente) | `.github/workflows/` |
| Docker | `Dockerfile` + `docker-compose.yml` com Prometheus e Grafana | raiz |

### 1.2 Backend (`app/`)

- **API**: `main.py` (câmeras, ao vivo, gravações, analíticos, eventos, mosaicos), `api_acesso.py` (login, MFA,
  sessões, usuários, perfis, empresas, unidades, licença, auditoria), `api_operacao.py` (central de eventos,
  dispositivos, servidor, LPR, LGPD, fluxo, mapa de calor, relatórios, backups, `/metrics`), `face/api.py`.
- **Tempo real**: WebSocket de vídeo (`/api/cameras/{id}/live/ts`, MPEG-TS sem recodificar), WebSocket de
  desenhos dos analíticos e SSE de eventos.
- **Laços de fundo vigiados** (`servicos.py`, `vigia.py`): verificação de câmeras, retenção, métricas, backups.
- **Documentação da API** gerada do código em `/api/docs`.

### 1.3 Banco de dados

- **SQLite em modo WAL**, um arquivo por instalação (`app/db.py`), 38 tabelas: usuários, sessões, perfis,
  empresas, unidades, câmeras, gravadores, gravações (só o índice; o vídeo fica em arquivos MP4), eventos e notas,
  placas e passagens, veículos, pessoas e embeddings faciais (cifrados), coleções e correspondências faciais,
  marcadores, exportações, auditoria, histórico de licença, métricas do sistema, saúde das câmeras, mosaicos.
- Migrações aditivas no próprio `db.py` (colunas e tabelas novas na subida, sem apagar dados).
- Identificadores são **inteiros locais** (autoincremento): únicos só dentro da instalação.
- Vídeo **não** fica no banco (correto para o projeto). Fotos de evidência ficam em arquivos na pasta de dados.

### 1.4 Vídeo e FFmpeg

- FFmpeg 8.1 fixado por versão; **uma conexão por fluxo da câmera**, dividida entre gravação (trechos MP4 de
  5 min), analíticos (quadros em memória) e o ao vivo direto (cópia MPEG-TS para o navegador).
- Fluxo principal e secundário por câmera; reconexão automática com tempo de queda configurável.
- Decodificação por hardware testada na instalação (`hardware.py`: NVIDIA, Intel, AMD, DXGI no Windows).
- **JPG**: o problema dos milhares de arquivos JPG foi resolvido na 1.3 (quadros em memória, ao vivo sem JPEG).
  Imagens só são gravadas como evidência de evento, placa, rosto e miniatura do painel.
- Integrações: RTSP, ONVIF (descoberta e PTZ, `onvif.py`, `ptz.py`), DVR/NVR Intelbras e outros por RTSP e HTTP
  (`nvr.py`, `rtsp_detect.py`), reprodução de gravações do próprio gravador (`reproducao.py`).

### 1.5 Inteligência artificial

- **Processo de IA separado** (`ai/processo.py`, `ai/trabalhador.py`): canal local autenticado + memória
  compartilhada; se cair ou travar, só ele reinicia. Um processo por placa de vídeo, com failover entre placas.
- **ONNX Runtime** com CUDA/TensorRT (NVIDIA), DirectML (qualquer placa no Windows, ordem DXGI), OpenVINO (Intel)
  e CPU: placas diferentes em computadores diferentes já são aceitas.
- Módulos: detecção de pessoas e veículos, rastreamento, cercas e linhas (intrusão, permanência, aglomeração,
  contagem de fluxo), mapa de calor, LPR, Vision Vehicle (marca, modelo, cor, categoria), reconhecimento facial
  (detecção, qualidade, galeria, busca forense, LGPD) — pesos não comerciais não são distribuídos.
- **Agenda da IA** (`ai/agenda.py`, `ai/capacidade.py`): capacidade medida ao vivo, prioridade por câmera,
  ritmo efetivo por câmera. **Falta**: ritmo independente por analítico na mesma câmera (detecção, rosto, LPR).

### 1.6 Autenticação, permissões e segurança

- Login com senha (política de senha), **MFA TOTP**, bloqueio por tentativas, limite de requisições, sessões
  revogáveis, cookies seguros.
- **RBAC** por perfis com permissões finas (`acesso.py`, `perfis.py`) e escopo por empresa, unidade, setor e
  câmera.
- Senhas das câmeras cifradas (AES-GCM); embeddings faciais cifrados; auditoria de acessos, buscas, exportações e
  configurações; mapa de dados LGPD, pedidos do titular e apagamento automático.
- HTTPS por padrão com certificado autoassinado ou da empresa, **impressão digital fixada no Cliente**.

### 1.7 Licenciamento

- Licença JSON **assinada com Ed25519**; chave pública no servidor (`app/licenca_publica.pem`), chave privada só no
  Gerador de Licenças do fornecedor (fora do repositório).
- Vinculada ao **identificador da instalação**; módulos (FACE, LPR, ...) com vencimento próprio, limites de
  câmeras, câmeras com IA, usuários e empresas; avaliação, carência, histórico.
- Funciona **offline** (verificação local). Distribuição da licença entre empresas por contratos assinados com a
  chave da instalação (`contratos.py`).
- **Falta**: licença por servidor de uma instalação com vários servidores, central de licenças, transferência
  entre servidores.

### 1.8 Instalação, atualização e manutenção

- Instalador do Servidor (NSIS) com Python embutido, FFmpeg, modelos comerciais, serviço do Windows, porta própria
  (37080/37443) e Firewall do Windows; instalador do Cliente operador.
- Atualização por pacote assinado (`.vupd`), backup antes, **reversão automática** se a versão nova não subir.
- Backup verificado com teste de restauração; pacote de suporte; diagnóstico.
- Verificação de hardware (`hardware.py`): processador, memória, placas de vídeo, discos e velocidade, rede.

### 1.9 O que já é "distribuído" hoje

- O **Cliente** já conecta em vários servidores (lista de servidores, um perfil por servidor, busca na rede por
  UDP 37020), mas cada servidor é isolado: não há visão única nem gerência central.
- O servidor já se identifica (`server_id` em `/api/info`) e já mede o próprio hardware e a capacidade da IA.
- Não existe central, agente, registro de servidores, sincronização, mensageria nem identidade global.

---

## 2. O que o projeto pede × o que existe

| Item do projeto | Situação hoje | O que falta |
|---|---|---|
| Operação local independente | **Atende** (cada servidor é completo) | Manter assim em todas as etapas |
| Central (Control Plane) | Não existe | Novo componente "Central de Infraestrutura" |
| Agente local | Parcial (o servidor já mede hardware e saúde) | Registro seguro, heartbeat, fila offline, comandos |
| Funções por máquina (vídeo, IA, gravação, banco, armazenamento, gateway) | Tudo num servidor; IA já em processo separado | Funções ativáveis por servidor; IA remota pela rede |
| Distribuição de câmeras por capacidade | Agenda da IA dentro de um servidor | Gerenciador de atribuição entre servidores |
| Ritmo por analítico | Por câmera | Por analítico dentro da câmera |
| AI Task Manager | Parcial (agenda) | Tarefa com id, servidor, modelo, estado, erros |
| PostgreSQL | SQLite local | PostgreSQL **na central** (ver decisão 3.1) |
| Identificadores globais | Inteiros locais | UUID nas entidades que sobem para a central |
| gRPC/Protobuf, mTLS | HTTPS + JSON, certificado fixado | Canal central↔servidor com mTLS (ver 3.2) |
| Fila offline, idempotência, sequência | Não existe | Tabela de saída (outbox) com número de sequência |
| NATS JetStream, Redis | Não existe | Só na central, quando ela tiver mais de uma instância (3.3) |
| Licença distribuída | Licença por instalação | Licença da central + cotas assinadas por servidor (3.4) |
| Interface central (15 telas) | Não existe (há painel do servidor local) | Novo módulo web, mesma identidade visual |
| Operador com câmeras de vários servidores | Um servidor por janela | Catálogo único de câmeras via central |
| Instalador com escolha de funções | Instalador único do servidor | Componentes selecionáveis + instalador da Central |
| Testes de 32 a 1.024 câmeras | Teste de 128 câmeras simuladas | Bancada progressiva documentada (feita na D8, ver 7.9) |

---

## 3. Decisões de arquitetura (e por quê)

### 3.1 Banco: SQLite continua no servidor local; PostgreSQL na central

A instalação local precisa funcionar sem internet e sem a central, e hoje sobe sem nenhum serviço de banco à parte.
Trocar o SQLite local por PostgreSQL obrigaria cada site a manter um servidor de banco e criaria um ponto de falha
novo, sem ganho para um servidor só. Na **central** — muitas instalações, eventos em grande volume, consultas
globais — o PostgreSQL é necessário: particionamento mensal da tabela de eventos, índices globais, replicação.

Quando um site tiver **vários servidores gravando no mesmo banco** (função *Database Server*), esse banco do site
passa a ser PostgreSQL. As consultas do Vision IA já são SQL padrão; a troca é feita por uma camada de acesso que
aceita os dois.

### 3.2 Comunicação central ↔ servidores: gRPC + Protocol Buffers sobre TLS 1.3 com mTLS

- **Sempre o servidor local abre a conexão para a central** (saída). Funciona atrás de NAT e de firewall de
  empresa, sem abrir porta no site. A conexão é um fluxo gRPC bidirecional: o servidor manda heartbeat, métricas e
  eventos; a central manda comandos e configurações pelo mesmo canal.
- **mTLS**: cada servidor tem certificado próprio, emitido pela autoridade da central no registro (token de uso
  único). Revogar o certificado corta o servidor.
- A interface web e o Cliente continuam em **FastAPI (HTTP/WebSocket)**, como hoje.

### 3.3 Fila offline local; NATS e Redis só na central

- No servidor local, a fila persistente é uma **tabela de saída (outbox) no próprio SQLite**: cada evento, alteração
  ou registro de auditoria ganha um número de sequência e um UUID; só sai da fila quando a central confirma.
  Reenvio após queda não duplica (a central descarta UUID repetido). Nenhum serviço novo para instalar no site.
- Na central, **NATS JetStream** distribui o que chega entre as instâncias da central e **Redis** guarda o estado
  temporário (presença dos servidores, sessões), quando a central rodar em mais de uma instância. Com uma
  instância, a central funciona sem eles. Redis não tem versão oficial para Windows: a central com NATS/Redis é
  instalada em Linux (Docker) ou, no Windows, com o Valkey/Memurai — decisão de implantação.

### 3.4 Licenciamento distribuído sem levar a chave do fornecedor para a central

A chave privada do fornecedor **nunca** sai do Gerador de Licenças. O fornecedor emite uma **licença de central**
(assinada com a chave dele) que contém o total contratado (câmeras, servidores, módulos) e a chave pública da
central. A central então assina **cotas por servidor** com a chave própria. Cada servidor confere a cadeia
(fornecedor → central → cota) localmente, sem internet, com período de tolerância. É o mesmo princípio que já
funciona nos contratos por empresa (`contratos.py`). Servidores sem central continuam aceitando a licença de
instalação atual.

### 3.5 Identidade de câmera independente do servidor

Cada câmera ganha um **UUID global**. A atribuição "câmera → servidor de vídeo / servidor de IA / gravação" fica
numa tabela própria; mover a câmera muda a atribuição, não a identidade, e os eventos e gravações continuam ligados
a ela. A transferência para outro servidor **interrompe o vídeo por alguns segundos** (a conexão RTSP é refeita no
servidor novo); o sistema não promete continuidade sem corte.

### 3.6 Distribuição por capacidade real

O gerenciador usa as medidas que o Vision IA já faz — capacidade do detector por placa (imagens/s, memória de
vídeo), decodificação testada, uso de CPU/RAM/GPU, disco e rede — e não a quantidade de câmeras. Cada servidor tem
limites e reserva configuráveis; uma atribuição que passaria do limite é recusada, inclusive na redistribuição
automática depois de uma queda.

---

## 4. Plano de migração em etapas

Cada etapa é uma versão instalável por cima da anterior, com backup antes da migração, reversão automática e
testes na CI do Windows. **Um servidor que nunca for ligado a uma central continua funcionando exatamente como
hoje.**

| Etapa | Versão | Entrega | Testes principais |
|---|---|---|---|
| D1 | 1.4.0 | **Identidade e registro.** UUID global em servidores, câmeras, eventos e auditoria (migração aditiva). Componente *Central* (FastAPI + PostgreSQL) com autoridade certificadora. Agente local dentro do servidor: registro por token de uso único, certificado mTLS, canal gRPC de saída, heartbeat, inventário de hardware e serviços. Telas: Dashboard global, Instalações, Servidores, Monitoramento de recursos | Central + 2 servidores na CI; central fora do ar; queda e volta do canal; certificado revogado; servidor sem central igual a hoje |
| D2 | 1.5.0 | **Sincronização confiável.** Outbox com sequência e confirmação; eventos, alertas e auditoria sobem para a central sem duplicar; eventos particionados por mês no PostgreSQL; alertas de falha e histórico de disponibilidade. Telas: Alertas, Auditoria, Sincronização | Internet caindo com eventos acontecendo; reenvio sem duplicar; ordem preservada; banco da central fora |
| D3 | 1.6.0 | **Funções por servidor.** Funções ativáveis (vídeo, IA, gravação, armazenamento, gateway, agente); servidor de IA atendendo câmeras de outro servidor pela rede; instalador com escolha de componentes e instalador da Central; verificação de requisitos | Vídeo num servidor e IA em outro; IA remota caindo (o vídeo continua); instalação de cada combinação |
| D4 | 1.7.0 | **Distribuição de câmeras e tarefas de IA.** Tabela de atribuição; modos automático, manual e assistido; transferência de câmera e de analítico; limites e reserva; AI Task Manager (tarefa, servidor, modelo, prioridade, ritmo, estado, erros); ritmo por analítico na câmera. Telas: Mapa de infraestrutura, Câmeras, Distribuição, Analíticos | Servidor cheio recusa; queda de servidor redistribui sem passar do limite; falha de GPU; transferência |
| D5 | 1.8.0 | **License Manager.** Licença de central, cotas assinadas por servidor, transferência e expansão, tolerância offline; Gerador de Licenças emite licença de central. Tela: Licenciamento | Licença offline; central fora por dias; cota excedida; transferência; cadeia de assinatura adulterada |
| D6 | 1.9.0 | **Operador multi-servidor.** Catálogo único de câmeras (instalação, setor, nome), vídeo direto do servidor certo com credencial emitida pela central; busca de eventos, placas e rosto (autorizada) em todos os servidores; o Cliente conecta na central | Operador vê câmeras de 2 servidores sem saber qual; permissões por instalação; servidor fora |
| D7 | 2.0.0 | **Operação central.** Configurações sincronizadas, atualizações controladas por lote com reversão, usuários e permissões centrais, MFA obrigatório na central, backups cifrados. Telas: Usuários e permissões, Atualizações, Segurança | Atualização em lote com reversão; configuração aplicada com servidor offline (chega depois) |
| D8 | contínua | **Bancada de carga** 32, 64, 128, 256, 512 e 1.024 câmeras simuladas (e reais quando houver), com relatório de capacidade por hardware. Nenhum número de capacidade é anunciado sem bancada | Relatório publicado em `docs/desempenho/` |

Ordem pensada para que cada etapa já tenha uso real: depois da D1 a central já mostra todos os servidores e o
hardware deles; depois da D2 já recebe todos os alertas mesmo com internet instável.

---

## 5. Limites do que consigo validar neste ambiente

- A CI tem **um** computador Windows por execução: os testes de vários servidores rodam como processos separados
  na mesma máquina (e em Linux), com portas e pastas diferentes. Rede entre cidades, NAT real e internet caindo são
  simulados (corte do canal, atraso, perda).
- Não há placa de vídeo na CI: falha de GPU é simulada no processo de IA (como já é hoje).
- Carga acima de 128 câmeras depende de hardware de bancada; os testes progressivos ficam prontos para rodar no
  seu servidor, e o relatório só é escrito com medidas reais. A D8 mediu até 1.024 câmeras neste ambiente
  (4 núcleos, 15,7 GB, sem placa de vídeo); servidores de produção precisam da própria medição (ver 7.9).

## 6. Decisões que dependem de você

1. **Onde a Central roda**: decidido — **Windows** (PostgreSQL para Windows; sem Redis/NATS até precisar de mais
   de uma instância).
2. **Quem é dono das instalações**: decidido — **uma empresa só** com vários locais (não integrador com vários
   clientes na mesma central). Todos os usuários da Central são da mesma empresa e o acesso é separado por
   instalação (como na D6); a D7 não cria separação por cliente. O campo opcional **Cliente** das instalações
   continua existindo, só informativo. O servidor local continua em modo de empresa única.

## 7. Andamento

| Etapa | Situação |
|---|---|
| Auditoria e plano | Concluídos (este documento) |
| D1a — Central, agente e registro | **Pronta no código e testada** (ver abaixo) |
| D1b — instalador da Central no Windows | **Pronta e testada** na CI do Windows (instalação, servidor registrado, atualização por cima, desinstalação; ver 7.2) |
| D2 — sincronização confiável | **Pronta no código e testada** (ver 7.3) |
| D3 — funções por servidor | **Pronta no código e testada** (ver 7.4) |
| D4 — distribuição de câmeras e tarefas de IA | **Pronta no código e testada** (ver 7.5) |
| D5 — License Manager | **Pronta no código e testada** (ver 7.6) |
| D6 — operador multi-servidor | **Pronta no código e testada** (ver 7.7) |
| D7 — operação central | **Pronta no código e testada** (ver 7.8) |
| D8 — bancada de carga | **Pronta e medida neste ambiente** (ver 7.9) |

D1 e D2 saem juntas na versão **1.5.0** (a 1.4.0 não chegou a ser publicada); a D3 entra na **1.6.0**, que inclui
tudo da 1.5.0; a D4 entra na **1.7.0**, que inclui tudo da 1.6.0; a D5 entra na **1.8.0**, que inclui tudo
da 1.7.0; a D6 entra na **1.9.0**, que inclui tudo da 1.8.0; a D7 entra na **2.0.0**, que inclui tudo da
1.9.0. A D8 entra também na **2.0.0**, publicada em dezembro de 2026 (a primeira versão publicada desde a 1.3.3).

### 7.1 O que a D1a entrega

**Central de Infraestrutura** (`central/`, `python -m central`):

- Banco **PostgreSQL** com migrações versionadas e protegidas por trava (`schema_versao`, `pg_advisory_xact_lock`);
  métricas particionadas por mês (partições criadas com dois meses de antecedência; a retenção, 90 dias por padrão,
  apaga partições inteiras, sem `DELETE` linha a linha).
- **Autoridade certificadora própria** (ECDSA P-256, 20 anos) e certificado da Central (825 dias, renovado sozinho
  60 dias antes de vencer ou quando o endereço muda). A chave da AC fica só no computador da Central (permissão
  restrita); **a chave do fornecedor de licenças não passa pela Central**.
- **Registro do servidor**: o administrador cria uma instalação e gera um **código de registro** de uso único
  (validade de 1 hora a 30 dias; guardado só como hash). O código leva o endereço da Central e a **impressão digital
  da AC**: o servidor baixa a AC, confere a impressão e só então manda o pedido de certificado (chave gerada no
  próprio servidor; a chave privada nunca sai dele). O registro vai por HTTPS; o canal de dados, por gRPC.
- **Canal gRPC com TLS dos dois lados (mTLS)** na porta 37501: aberto sempre pelo servidor (nada precisa ser aberto
  no firewall do servidor). A Central confere, a cada conexão, se o certificado é o último emitido para aquele
  servidor e se não foi revogado. Mensagens com número de sequência e confirmação.
- Recebe **inventário** (sistema, processador, memória, placas de vídeo, discos, redes, serviços, câmeras com
  identificador global, aceleração de IA) e **métricas** a cada 15 s (CPU, memória, disco, GPU, câmeras on-line,
  quadros por segundo, fila de IA, rede, serviços com falha).
- **Alertas automáticos** que abrem e fecham sozinhos: servidor sem comunicação (90 s), disco ≥ 92%, memória ≥ 95%,
  serviço interno com falha, câmeras sem imagem. **Comandos** para o servidor (nesta etapa: atualizar inventário),
  guardados em fila até ele voltar.
- **Interface web** (HTTPS, porta 37500), com a identidade visual do Vision IA: Painel global, Instalações (com o
  código de registro), Servidores (detalhe com inventário, câmeras, alertas, comandos e gráficos de 1 hora a
  30 dias), Recursos, Alertas, Operações (histórico de tudo o que foi feito), Usuários (administrador ou só
  leitura) e Configurações. Senha inicial gerada na instalação e troca obrigatória no primeiro acesso; senhas com
  scrypt; sessão em cookie `HttpOnly`/`Secure`/`SameSite=Strict`; bloqueio temporário após senhas erradas.

**Servidor Vision IA** (agente local, `app/agente.py`):

- *Manutenção › Central de Infraestrutura*: colar o código, ver o estado da conexão, registrar de novo ou desligar.
- O agente roda como mais um serviço vigiado do servidor (*central*, não crítico). **Sem Central, ou com ela fora
  do ar, o servidor funciona exatamente como antes**; o agente tenta de novo sozinho (espera de 2 s a 60 s).
- Migração aditiva no SQLite: cada câmera ganha um **identificador global** (UUID v4) preenchido nas câmeras
  existentes e gerado por gatilho nas novas; o servidor ganha um identificador próprio.

**Testes** (`tests/test_central.py`, PostgreSQL real numa pasta temporária; obrigatórios na CI):
migrações repetidas e partições; código de uso único, vencido, de outro servidor e com impressão digital falsa;
servidor Vision IA completo registrando, conectando e enviando inventário e métricas; comando executado pelo
servidor; **Central fora do ar** (o servidor continua atendendo, a Central marca o servidor sem comunicação e abre
alerta sem duplicar, e o servidor **reconecta sozinho** quando ela volta, fechando o alerta); segundo servidor
falando o protocolo direto; certificado de outra AC recusado; **certificado revogado recusado**; certificado antigo
recusado depois de novo registro; permissões da interface (só leitura não altera nada) e bloqueio de senha;
desligar da Central; migração do identificador das câmeras num banco da versão anterior.

Também conferido num navegador de verdade (Chromium): troca da senha inicial, criação de instalação, código gerado
na Central e colado na tela de Manutenção do servidor, servidor conectado, gráficos com dados reais e dica ao passar
o mouse, comando concluído, todas as telas e largura de celular sem rolagem lateral.

### 7.2 O que a D1b entrega

**Instalador da Central** (`installer/build_central.sh`, `installer/vision-ia-central.nsi`):

- Leva o Python oficial, as bibliotecas de `installer/requirements-central.lock` (mesmas versões dos testes), o
  código da Central com o protocolo do servidor (`app/protocolo`, sem o servidor de vídeo e IA) e o **PostgreSQL 17
  oficial para Windows** (binários da EDB; versão, endereço e SHA-256 fixos em `installer/versoes.env`, conferidos a
  cada montagem; só `bin`, `lib` e `share`, sem pgAdmin, StackBuilder, documentação e cabeçalhos). O fluxo
  *PostgreSQL para Windows (conferir versão)* da CI procura a versão mais nova da série, baixa e mostra as linhas
  para o `versoes.env`.
- **PostgreSQL próprio** (`central/postgres_local.py`): sem `VISIONIA_CENTRAL_BANCO`, a Central cria o banco na
  primeira vez (`initdb`, usuário `visionia`, senha aleatória em `banco.senha` só para sistema e administradores,
  `scram-sha-256`), aceita conexões **só de 127.0.0.1** na porta 37502, sobe com `pg_ctl` junto com a Central e para
  com `pg_ctl stop -m fast` quando ela para. Banco que ficou rodando depois de uma parada brusca é reaproveitado;
  `postmaster.pid` velho é removido. Os comandos de console (`--senha-admin`, `--migrar`, `--restaurar-backup`)
  usam o banco da Central em execução e não o desligam; com o serviço parado, sobem o banco eles mesmos e, como o
  `pg_ctl` de um administrador roda sem o grupo Administradores, a conta de quem roda o comando ganha acesso à pasta
  de dados e aos logs só enquanto o banco roda por ele (`tests/test_postgres_local_console.py`).
- **Serviço do Windows** *Vision IA Central*: o mesmo programa do serviço do servidor com `--central` (parada
  controlada pelo arquivo de parada, recuperação pelo Windows, vigia de respostas em `https://127.0.0.1:37500/api/saude`).
- Firewall do Windows nas portas 37500 e 37501 (todas as redes por padrão; `/FIREWALL=privadas` ou `nao`), portas
  livres escolhidas na instalação nova, atalhos (abrir, reiniciar, nova senha do admin, diagnóstico), atualização por
  cima mantendo os dados e desinstalação que remove serviço, regras e processos.

**Testes:** `tests/test_central_banco_proprio.py` (Central com PostgreSQL próprio de verdade: cria, só 127.0.0.1,
senha errada recusada, parada pelo arquivo do serviço com o banco desligado, volta com os dados, senha do admin pelo
console sem derrubar a Central, parada brusca e reaproveitamento); `tests/test_instalador_central.py` (portas,
serviço, scripts e bibliotecas iguais em todos os lugares); `tests/test_servico_windows.py` (modo `--central`). Na
**CI do Windows** (job `test-central`): instala a Central, confere serviço, firewall, banco só em 127.0.0.1 e
permissões dos segredos; troca a senha inicial; cria instalação e código; **instala um servidor Vision IA e o registra
na Central** até aparecer on-line com inventário; reinicia o serviço conferindo a parada limpa do banco e a volta do
servidor; redefine a senha pelo console; **atualiza por cima** conferindo que AC, senha do banco e servidor continuam;
desinstala.

### 7.3 O que a D2 entrega

**No servidor** (`app/sincronizacao.py`, migração `sync_150` em `app/db.py`, tudo aditivo):

- **Fila de saída (outbox) no próprio SQLite** (`sync_outbox`), alimentada por **gatilhos do banco** na mesma
  transação da gravação — nenhum caminho do código escapa: evento novo; alteração de atendimento, prioridade,
  revisão, título ou dados de um evento (inclusive a **anonimização da LGPD**); registro de auditoria; e evento de
  **reconhecimento facial apagado** (pedido do titular ou retenção da LGPD), que apaga também a cópia da Central.
  A retenção comum de eventos no servidor não apaga nada na Central (ela tem retenção própria).
- Os gatilhos só agem com o servidor **registrado numa Central**; sem Central nada é enfileirado. Desligar da
  Central esvazia a fila.
- Eventos e auditoria ganham **identificador global (UUID v4)** por gatilho; registros antigos recebem o seu no
  primeiro envio (a atualização não varre tabelas grandes).
- O agente manda **lotes de até 200 itens em ordem**, no máximo 4 sem confirmação. O conteúdo é lido na hora do
  envio (o estado mais recente; o mesmo evento alterado várias vezes no lote vai uma vez). Cada item só sai da fila
  quando a Central confirma a mensagem do lote. Queda: o que não foi confirmado é reenviado na próxima conexão.
- **Sem internet**, a fila guarda até 500 mil itens ou 30 dias (`VISIONIA_SYNC_MAX_PENDENTES`,
  `VISIONIA_SYNC_MAX_DIAS`); passou disso, descarta os mais antigos, conta, e a Central recebe a contagem e abre
  alerta. O servidor nunca enche o disco por causa da Central.
- Compatibilidade: a Central 1.5 anuncia o recurso na abertura do canal (`BoasVindas`); com uma **Central 1.4**,
  o servidor não manda a fila (ela confirmaria sem gravar) e só manda métricas, como antes.

**Na Central** (migração 2 do PostgreSQL):

- Tabelas `eventos` e `auditoria` **particionadas por mês** (partição criada na hora para eventos de meses passados
  que chegam depois de muito tempo fora; retenção de 365 e 730 dias apagando partições inteiras).
- **Sem duplicar**: chave pelo identificador global; reenvio de algo já gravado é contado como *reenvio ignorado*;
  evento já gravado só muda se o atendimento, a prioridade, a revisão ou os dados mudaram; um servidor não altera
  evento de outro. Dados inválidos (identificador malformado, tipo desconhecido de versão mais nova) são ignorados
  sem travar a fila.
- **Lote inteiro numa transação e confirmação só depois do commit.** Se o banco da Central falhar no meio, nada do
  lote fica gravado, a Central **não confirma** e encerra o canal com `UNAVAILABLE` ("banco da Central
  indisponível"): o servidor guarda tudo e reenvia a partir dali quando o banco volta. A confirmação continua
  valendo como "tudo até aqui está gravado".
- **Histórico de disponibilidade** (`conexoes`): cada período conectado, com o motivo do fim; porcentagem de 24 h,
  7 e 30 dias (medida desde o início do histórico) e lista de quedas.
- **Alertas novos**: eventos chegando com atraso (item mais antigo na fila há mais de 10 min,
  `VISIONIA_CENTRAL_ATRASO_SYNC`; fecha sozinho quando a fila esvazia) e dados descartados no servidor (fica aberto
  até alguém marcar como visto).
- **Telas**: *Alertas* (infraestrutura e, à parte, os eventos de prioridade alta/crítica dos servidores, com a
  situação do atendimento feito no servidor); *Eventos* (filtros por período, servidor, prioridade, situação e
  busca; detalhe de cada evento; paginação sem pular empates); *Auditoria* (dos servidores e da Central — a antiga
  tela Operações virou a aba "Na Central"); *Sincronização* (fila de cada servidor, item mais antigo, último lote e
  atraso, recebidos, reenvios ignorados, descartados, disponibilidade); no detalhe do servidor, cartões de
  sincronização e de disponibilidade com as quedas. A foto do evento continua no servidor local.

**Testes** (`tests/test_sincronizacao.py`, PostgreSQL real; obrigatórios na CI):
gatilhos, limites e montagem do lote; migração num banco da versão anterior; Central gravando lote repetido sem
duplicar, em ordem, com partição de dois meses atrás criada na hora e identificador inválido ignorado; alteração e
apagamento LGPD propagados; alertas de atraso e de descarte; **internet caindo com eventos acontecendo** (250 eventos
e auditoria durante a queda chegam todos, uma vez, na ordem, e a queda aparece na disponibilidade);
**confirmação perdida** (a Central gravou mas a conexão caiu antes de confirmar: reenvio sem duplicar); **banco da
Central fora do ar** (o servidor mostra o motivo, guarda tudo e envia quando o banco volta); **Central antiga sem o
recurso** (nada é mandado e nada se perde); API das telas novas. As telas foram conferidas num navegador de verdade.

### 7.4 O que a D3 entrega

**Funções por servidor** (`app/funcoes.py`; guardadas na tabela `settings`, sem migração de banco):

| Função | O que liga | Observação |
|---|---|---|
| Vídeo | câmeras, ao vivo, analíticos | sem ela o servidor não abre câmeras e recusa cadastrar (409) |
| Gravação | gravação contínua e por evento | exige vídeo; desligada, as câmeras continuam ao vivo e com analíticos |
| IA neste computador | o processo de IA local | |
| Atender a IA de outros servidores | a IA pela rede (porta TCP 37510 por padrão) | exige IA neste computador |
| IA remota | as câmeras daqui usam a IA de outro servidor | exige vídeo; não combina com "atender outros" |

A Central mostra as funções reais de cada servidor (armazenamento = gravação; gateway = vídeo; banco e agente
sempre presentes quando registrado). As funções vêm da instalação (`VMS_FUNCOES`, `VMS_IA_REMOTA`,
`VMS_IA_PORTA`) e mudam em *Manutenção › Funções deste servidor*; valem no próximo início (botão de reiniciar na
própria tela). Se o arquivo de configuração mudar (reinstalação com outra escolha), vale o do arquivo.

**IA pela rede** (`app/ai/rede.py`): o servidor de vídeo usa a mesma interface do processo de IA local, e por
isso todos os analíticos (detecção, placas, faces, veículos, capacidade) funcionam iguais com a IA em outro
computador.

- **Segurança:** TLS 1.3 com certificado dos dois lados, emitido pela AC da Central (os dois servidores precisam
  estar registrados na mesma Central). O servidor de vídeo confere que o certificado do servidor de IA foi emitido
  pela AC e fixa o identificador dele na primeira conexão (trocar a máquina no endereço é recusado). O servidor de
  IA **só atende servidores autorizados** no painel dele (pedido de acesso → Autorizar/Recusar; Revogar derruba a
  conexão na hora). Tudo isso fica na auditoria.
- **Formato próprio sem pickle** (JSON + buffers de números), sem execução de código vindo da rede; caminhos de
  modelos presos às pastas do servidor de IA. O servidor de IA usa o **próprio plano** (placa de vídeo e modelos
  dele) e divide o mesmo motor entre vários servidores de vídeo. Modelos de veículos treinados no servidor de
  vídeo são enviados uma vez (identificados por SHA-256) e guardados no servidor de IA.
- **Banda:** a imagem vai sem compressão com perdas, cortando só as bordas de enchimento (letterbox): cerca de
  **0,29 MB por análise** com o modelo leve e **0,69 MB** com o modelo de 640 em câmera 16:9 — na ordem de
  **9 a 22 Mbit/s por câmera a 4 análises/s** antes da economia por movimento. Para dezenas de câmeras, rede
  gigabit dedicada entre os servidores.
- **Queda:** com o servidor de IA fora do ar, as câmeras seguem ao vivo e gravando, os analíticos ficam parados
  (o painel mostra "IA remota indisponível — o vídeo e a gravação continuam") e a conexão volta sozinha
  (1 s, 2 s, 5 s… até 60 s), sem reiniciar nada.

**Instalador:** nova tela *Componentes* (servidor completo; vídeo e gravação com IA em outro servidor; servidor
de IA), opções silenciosas `/FUNCOES=completo|video|ia`, `/IAREMOTA=endereço:porta`, `/IAPORTA=37510`,
**verificação de requisitos** da opção escolhida (memória, processador, disco e placa de vídeo, com aviso e
opção de continuar) e liberação da porta da IA no Firewall do Windows só no servidor de IA (regra
"Vision IA (IA pela rede)", removida ao trocar de função ou desinstalar). Atualizar por cima sem escolher
mantém as funções. O instalador da Central já existe desde a D1b.

**Testes** (`tests/test_ia_rede.py`, `tests/test_instalador_funcoes.py`; CI do Windows):
combinações válidas e inválidas de funções; servidor sem vídeo não abre câmeras e sem gravação não grava;
**vídeo num servidor e IA em outro** (dois servidores de verdade, em processos separados, registrados numa Central
real: pedido de acesso, autorização, resultado da IA igual ao local, placas, faces e veículos, revogação);
outro computador no endereço e cliente sem certificado da Central recusados; **IA remota caindo** (o servidor de
IA é encerrado: vídeo e gravação continuam, o painel avisa; ele volta e as detecções retornam sozinhas);
formato sem pickle, corte sem perda e caminhos presos. Na CI do Windows, **instalação de cada combinação**:
servidor de IA (porta 37510 aberta e liberada, câmera recusada), atualização para servidor de vídeo com IA
remota (regra da IA removida, câmeras aceitas), volta ao completo, atualização sem escolha mantendo as funções e
desinstalação sem regras.

**Medição (não é capacidade suportada):** no mesmo computador de 4 núcleos, sem placa de vídeo, servidor de IA e
de vídeo ligados pela rede local da própria máquina, 8 análises simultâneas por 15 s:

| Modelo | IA pela rede | IA local | Bytes por análise |
|---|---|---|---|
| YOLOX tiny | 39,5 análises/s (mediana 202 ms, p95 217 ms) | 39,8/s (200 ms, 217 ms) | 292 KB |
| YOLOX S | 11,0 análises/s (mediana 738 ms, p95 792 ms) | 10,7/s (774 ms, 806 ms) | 691 KB |

Ou seja, o protocolo não acrescenta custo visível quando a rede não é o gargalo. Isso **não** mede uma rede real
entre dois computadores nem um servidor de IA com placa de vídeo; a capacidade de cada instalação continua sendo
medida no próprio servidor (*Desempenho da IA › Medir capacidade*).

### 7.5 O que a D4 entrega

**Catálogo de câmeras na Central** (migração 3 do PostgreSQL, aditiva): cada câmera pelo identificador global,
com o servidor em que roda agora, imagem, gravação, analíticos, carga que pede à IA (análises/s), prioridade e
as **tarefas de IA** (detecção, placas, faces) com modelo, ritmo pedido, ritmo que coube na divisão da IA, ritmo
conseguido nos últimos 10 s, estado (rodando, limitada, sem imagem, sem IA, erro, parada), último erro e tempo da
última análise. Vem do inventário que cada servidor já manda.

**Configuração das câmeras na Central:** o servidor só manda a configuração completa (endereços com senha,
analíticos, zonas) a uma Central que anuncia o recurso `distribuicao`, pelo canal mTLS. Na Central ela fica
**cifrada** (Fernet) com uma chave guardada na pasta dos certificados (`cameras.chave`), fora do banco: o banco
e os comandos guardados nele nunca têm a senha legível; ela só é aberta na hora de enviar ao servidor de destino.
**Faça backup dessa pasta junto com o banco** (sem a chave, as configurações guardadas não abrem, e as câmeras
voltam a ser enviadas pelos servidores na próxima conexão).

**Limites e capacidade:** por servidor, o máximo de câmeras (definido na Central) e a **capacidade da IA medida no
próprio servidor** (ao vivo ou pelo *Medir capacidade*). Nenhum número é presumido: sem limite de câmeras
definido, o servidor não recebe câmeras automaticamente; sem capacidade medida, não recebe câmeras com
analíticos. A **reserva** (padrão 20%) fica livre para picos.

**Modos** por instalação: *manual* (só quem opera transfere), *assistido* (a Central sugere, um administrador
aplica ou descarta) e *automático* (a Central transfere sozinha). Câmeras **fixas** nunca saem por decisão
automática. A Central age quando:

- um servidor fica sem comunicação além da **tolerância** (padrão 5 min): todas as câmeras dele;
- a IA de um servidor para além da tolerância (placa de vídeo que falhou sem voltar, IA remota fora do ar): as
  câmeras com analíticos;
- a IA passa do teto (por exemplo, voltou só no processador depois de perder a placa de vídeo): as de menor
  prioridade, até voltar ao teto.

O planejamento coloca primeiro as câmeras de maior prioridade e cada uma no destino que fica menos ocupado;
**nenhum destino passa do limite de câmeras nem da capacidade medida menos a reserva**. O que não couber fica num
alerta com o motivo. Destino que recusou uma câmera não é tentado de novo para ela por 30 minutos.

**Transferência em duas fases** (comandos pelo canal, guardados e reenviados até concluir, idempotentes):
`camera.importar` no destino (mesma configuração, licença do destino conferida, auditoria "câmera recebida da
Central") e, **só depois de o destino confirmar**, `camera.liberar` na origem (a câmera é desligada e marcada
"transferida para …"; as gravações antigas continuam lá). Com a origem fora do ar, o pedido espera por ela. Destino
sem resposta em 10 minutos: transferência falha e alerta. A cópia antiga na origem não toma a câmera de volta no
catálogo; se alguém religar à mão, a Central alerta "câmera ativa em dois servidores".

**Ritmo por analítico:** detecção (0,2 a 30 análises/s), placas (leituras por segundo, 0 = acompanha a detecção;
antes era fixo em 2/s) e faces (0,2 a 25/s), mais a prioridade da câmera na divisão da IA — no próprio servidor
(*Analíticos* da câmera) ou pela Central (`camera.ritmo`).

**Telas da Central:** *Mapa de infraestrutura* (servidores de cada instalação com funções, câmeras/limite, IA
pedida/capacidade com a reserva marcada, situação da IA e câmeras), *Câmeras* (catálogo, transferir com o motivo
de cada destino que não pode receber, fixar), *Distribuição* (modo, reserva, tolerância, limites, sugestões e
histórico de transferências) e *Analíticos* (gerenciador das tarefas de IA, com ajuste de ritmo e prioridade).
Mudanças ficam no histórico de operações da Central e na auditoria do servidor.

**Testes** (`tests/test_distribuicao_servidor.py`, `tests/test_distribuicao_central.py`,
`tests/test_distribuicao_ponta.py`): **servidor cheio recusa**; limite de câmeras não definido e IA não medida
recusam; **queda de servidor redistribui sem passar do limite** (prioridade alta primeiro, a que não cabe vira
alerta, o ciclo seguinte não repete); **destino que recusa** (licença cheia) falha com alerta e não é tentado de
novo; **falha de GPU** (IA "falhou" e "IA remota fora") no modo assistido vira sugestão, aplicada vira
transferência, e vence quando a IA volta; câmera fixa fica; configuração nunca legível no banco; **transferência de
ida e volta com um servidor Vision IA de verdade** pelo canal gRPC (desligar na origem, religar com a senha
íntegra, ritmo de placas e prioridade aplicados, comando inválido recusado); no servidor: receber, liberar e
receber de volta sem duplicar; recusas (URL apontando para arquivos do servidor, identificador inválido, licença
cheia, servidor sem vídeo); ritmo de placas limitando as leituras.

**Limites desta etapa:** a Central não move gravações antigas (ficam na origem); não há balanceamento contínuo por
equilíbrio de carga (só reação a queda, falha de IA e IA acima do teto, além das transferências manuais). Não
foi medida com centenas de câmeras: a bancada de carga é a D8 (ver 7.9; a redistribuição em si não entra na bancada).

### 7.6 O que a D5 entrega

**Cadeia de assinatura** (`app/protocolo/cadeia_licenca.py`, o mesmo código no servidor e na Central): a chave
Ed25519 do fornecedor assina a **licença de central** (`vision-ia-licenca-central/1`); a Central assina com a
própria chave Ed25519 (`certificados/licenca_central.pem`) uma **cota** (`vision-ia-cota/1`) para cada servidor.
O servidor confere a cadeia inteira **sem internet**: assinatura do fornecedor, chave da Central dentro da
licença, assinatura da cota, servidor e instalação de destino, número de sequência e prazo.

**Código da Central:** `VIC1-` seguido da chave pública da Central (43 caracteres), mostrado em *Licenciamento* da
Central com o identificador curto `VIC-XXXX-XXXX-XXXX`. O fornecedor emite a licença de central para esse código
(Gerador de Licenças, no mesmo campo do código da instalação, ou `scripts/licencas.py emitir-central`). Uma
licença emitida para outra Central é recusada na instalação.

**Licença de central:** cliente, plano, módulos (com vencimento e limites por módulo), câmeras, câmeras com IA,
usuários e empresas por servidor, **número de servidores** e **tolerância** (dias que um servidor funciona sem
falar com a Central; padrão 30, de 1 a 365).

**Cotas:** em *Licenciamento* da Central, o administrador reparte câmeras, câmeras com IA e os limites por módulo
entre os servidores (usuários e empresas valem para cada servidor, copiados da licença). A soma nunca passa do
total da licença. A conta é **conservadora**: enquanto uma cota antiga ainda puder valer num servidor (não
confirmada e não vencida), o saldo considera o maior dos dois valores; só quando o servidor confirma a cota nova
(ou a remoção) a anterior deixa de contar. Assim um servidor fora do ar não permite somar mais do que foi
contratado.

**No servidor:** a cota vale como licença enquanto estiver no prazo (`valida_ate` = emissão + tolerância). A
Central renova as cotas sozinha (a cada 20 h, `VISIONIA_CENTRAL_RENOVAR_COTAS_H`); **com a Central fora por dias,
o servidor segue até o fim da tolerância**. Cota mais antiga que a atual (número de sequência menor) é recusada,
mesmo depois de trocar a licença. Cota vencida ou inválida: se o servidor tiver licença própria válida, volta a
ela com um aviso; senão fica em "cota vencida"/"cota inválida", e o que a licença limita (como cadastrar câmeras) fica bloqueado. A tela
*Licenciamento* do servidor mostra a Central, o número da cota e o prazo.

**Transferência e expansão:** *Transferir* tira de um servidor e põe em outro. A redução sai na hora; o aumento
no destino espera a origem confirmar (ou a cota antiga dela vencer) e é aplicado sozinho. **Expansão:** uma
licença nova da mesma Central (mais câmeras, mais servidores, outro vencimento) substitui a anterior e todas as
cotas são reemitidas; uma licença menor que o já repartido é recusada com o motivo. Remover a cota de um servidor
(ou o servidor sair da Central) devolve o saldo quando ele confirma a remoção.

**Alertas:** licença vencendo (30 dias; alta a 7 dias), cota de um servidor perto do fim do prazo sem renovar
(menos de 3 dias), cota recusada por um servidor (com o motivo) e licença adulterada no banco da Central (nenhuma
cota é emitida com ela). A distribuição de câmeras da D4 passa a respeitar a licença do destino: servidor com a
licença cheia ou bloqueada não recebe câmeras, e câmeras transferidas para outro servidor deixam de contar na
licença da origem.

**Banco:** migração 4 da Central (aditiva): licenças instaladas, cotas por servidor e histórico das cotas emitidas.
O banco do servidor não muda (a cota fica num arquivo ao lado da licença). Faça backup da pasta dos certificados
da Central: a chave `licenca_central.pem` está nela e o código da Central depende dela (outra chave = outra
Central = licença nova).

**Testes** (`tests/test_licenca_central.py`, `tests/test_licenca_central_servidor.py`,
`tests/test_licenca_ponta.py`): código e instalação (licença de outra Central, adulterada, vencida, repetida);
**cota excedida** (soma acima da licença, servidores além do limite, módulo não contratado); **transferência**
(pendente até a origem confirmar, aplicada depois); expansão, redução recusada e renovação; **licença offline e
Central fora por dias** (cota válida até a tolerância, vencida bloqueia, licença própria volta com aviso);
**cadeia de assinatura adulterada** (licença, cota, chave da Central trocada, cota para outro servidor, sequência
antiga); licença adulterada no banco da Central; API e permissões (usuário de leitura não altera); recusa de
destino na distribuição; script do fornecedor; e **de ponta a ponta com um servidor Vision IA de verdade** pelo
canal gRPC (cota aplicada e confirmada, transferência aguardando e aplicada, cota de outro servidor recusada com
alerta, remoção devolvendo o saldo).

**Limites desta etapa:** um sistema que roda no computador do cliente pode, em tese, ser modificado por quem é
administrador da máquina; a cadeia impede licenças e cotas falsas ou alteradas, não substitui o contrato.

### 7.7 O que a D6 entrega

**O operador entra na Central** (mesma página, papel **Operador**) e vê só a operação: *Ao vivo*, *Busca* e, com a
permissão, *Gravações*. O administrador da Central vê essas telas também, abaixo das de infraestrutura. O papel
"Só leitura" continua só com a infraestrutura.

**Catálogo único:** as câmeras de todas as instalações que o operador acompanha, agrupadas por instalação e setor,
sem nada que identifique o servidor (cada servidor aparece para a tela só como uma chave opaca). O mosaico (1, 4, 9
ou 16) fica salvo por operador no computador. Câmera de servidor fora do ar aparece com o motivo
("sem comunicação com o local").

**Vídeo direto do servidor certo:** a Central **não repassa vídeo**. Ela assina com uma chave Ed25519 própria
(`certificados/credenciais.pem`; a pública vai a cada servidor na abertura do canal mTLS) uma **credencial curta**
por servidor (`VC1.…`, 15 minutos) com o operador, as câmeras daquele servidor que ele pode ver e as permissões de
leitura. O navegador abre o vídeo (`/api/live/ws`), as fotos dos eventos, a linha do tempo e as gravações direto no
servidor, por HTTPS, com essa credencial no endereço. O servidor (`app/credencial_central.py`) confere: assinatura
da Central em que está registrado, destinatário (ele mesmo), validade (no máximo 1 hora, com 5 minutos de folga de
relógio), câmeras e permissões (só leitura: ao vivo, gravações, eventos, placas e rosto; nada que altere). Vídeo já
aberto continua enquanto a credencial não for revogada, até 12 horas. Cada credencial nova fica na auditoria do
servidor como "nome (Central)".

**Como as estações chegam ao servidor:** pelo endereço de rede que o servidor informa no inventário, ou pelo
**Endereço para operadores** definido em *Servidores › servidor* (nome ou IP e, se preciso, a porta HTTPS). Servidor
sem HTTPS não oferece vídeo direto (aparece indisponível com o motivo). A tela mostra a impressão digital do
certificado do servidor, que a Central conhece pelo inventário.

**Busca em todos os servidores:** *Eventos* (os já sincronizados na Central, com a foto vindo do servidor),
*Placas* e *Rosto*. Placas e rosto vão pelo canal a cada servidor com câmeras nas instalações do operador; a Central
espera até 20 segundos e junta as respostas. Servidor fora do ar aparece como "fora do ar" (não pesquisado), sem
resposta a tempo como "sem resposta". A **busca por rosto exige justificativa** (mínimo 10 caracteres), fica no
histórico da Central (quem, quando e por quê) e na auditoria de cada servidor; **a foto não é guardada** em lugar
nenhum (o pedido é apagado do banco da Central assim que a busca termina). Os resultados de rosto são por
similaridade, com o aviso para confirmar pela evidência.

**Permissões por instalação:** em *Usuários*, o operador recebe as instalações (ou todas, inclusive as criadas
depois) e o que pode além de assistir ao vivo: assistir gravações, ver eventos, busca de placas, busca facial por
foto. Alterar, bloquear, trocar a senha ou mudar as instalações de um operador **revoga as credenciais já emitidas
em todos os servidores** (vídeo aberto para em até 30 segundos; servidor fora do ar recebe a revogação quando
voltar).

**Vision IA Cliente:** a Central entra na mesma lista de servidores (endereço `https://central:37500` ou só
`central:37500`: o Cliente reconhece). No primeiro acesso ele mostra a impressão digital do certificado da Central
(a mesma de *Configurações* da Central) para o operador confirmar uma vez; depois só aceita esse certificado. Os
certificados dos servidores dos locais são informados pela própria tela da Central à janela do Cliente, que aceita
cada servidor **só com o certificado que a Central informou** (outro certificado é recusado). No navegador comum,
na primeira vez em cada computador, o quadro mostra **Abrir servidor** para aceitar o certificado do servidor do
local.

**Banco:** migração 5 da Central (aditiva): papel "operador", instalações e permissões do usuário, endereço para
operadores do servidor e o nome da foto do evento. No servidor, nenhuma mudança no banco (a chave pública da Central
fica no estado do agente e as revogações num arquivo ao lado).

**Testes** (`tests/test_credencial_central.py`, `tests/test_operador_central.py`, `tests/test_operador_ponta.py`):
credencial aceita só para as câmeras listadas, com CORS para a tela da Central; recusas (outro servidor, vencida,
prazo longo, relógio adiantado, outra Central, adulterada, formato inválido, chave trocada, servidor desligado da
Central); permissões fora da leitura ignoradas e pedidos que alteram recusados; revogação cortando vídeo já aberto;
catálogo, permissões por instalação, papel "Só leitura" sem operação; servidor fora do ar e busca espalhada; busca
facial com justificativa; e **de ponta a ponta com dois servidores Vision IA de verdade** (processos separados,
HTTPS próprio, instalações diferentes): o operador vê as câmeras dos dois sem saber qual é qual, recebe as imagens
direto de cada um (certificado conferido com o anunciado pela Central), a linha do tempo vem com CORS, a auditoria
de cada servidor registra o operador, a credencial de um servidor não vale no outro, o operador de uma instalação
não recebe nada da outra, e com um servidor derrubado as câmeras dele ficam indisponíveis, a busca avisa "fora do
ar" e o vídeo do outro continua. Na CI do Windows, o **Vision IA Cliente** abre a Central, fixa o certificado dela,
entra como operador, vê só a operação e recebe o vídeo do servidor instalado na mesma máquina; uma Central salva com
outro certificado é bloqueada. A tela foi conferida no Chromium (mosaico com câmeras de dois servidores, busca com
um local fora do ar, servidor inacessível com "Abrir servidor").

**Limites desta etapa:** a credencial vai no endereço (o vídeo do navegador não leva cabeçalhos): ela é curta, só
de leitura e de um servidor; os registros de acesso do servidor a mostram. Gravações do gravador (DVR/NVR) não
entram na tela da Central nesta etapa (só os trechos gravados pelo Vision IA). A decisão "uma empresa ou
integrador" (seção 6), tomada depois desta etapa (uma empresa só), não muda o que ela entrega.

### 7.8 O que a D7 entrega

**Verificação em duas etapas obrigatória na Central.** Administradores e usuários "Só leitura" sempre usam código
de aplicativo autenticador (TOTP, o mesmo código do servidor, em `app/protocolo/totp.py`); operadores também, a
não ser que o administrador desligue em *Segurança*. Quem ainda não cadastrou entra numa sessão que só serve para o
cadastro (nenhuma tela abre antes). Cada código vale uma vez; 8 códigos de recuperação de uso único; o
administrador zera a verificação de quem perdeu o celular. O segredo fica cifrado no banco (AES-256-GCM, chave em
`certificados/segredos.key`).

**Backup cifrado da Central** (`.vcbk`): banco inteiro (`pg_dump`), certificados (autoridade certificadora, chave
das credenciais, chave dos segredos) e configuração, cifrados com a senha de backup (scrypt + AES-256-GCM em blocos
de 4 MB, com bloco final marcado: arquivo cortado é recusado). Agenda diária, quantos manter, backup agora, **teste
de restauração** (decifra, confere o manifesto e restaura num banco temporário contando as linhas) e restauração
pelo console (`restaurar_backup_central.cmd`, com a Central parada; a pasta de certificados anterior fica ao lado
como `certificados.antes-…`).

**Backup do servidor com o banco cifrado.** Com senha de backup definida, o `vms.db` vai no zip como
`vms.db.cifrado` (mesmo formato em blocos, chave própria de cada arquivo derivada da chave mestra); a conferência,
o teste de restauração e a restauração pelo terminal decifram. Sem senha, nada muda.

**Configuração dos servidores definida na Central** (tela *Configuração dos servidores*): backup automático (com
hora, quantos manter e senha opcional, guardada cifrada na Central e enviada só pelo canal mTLS), exigir HTTPS e
limite de fotos por minuto. Vale para todos os servidores ou por instalação (a instalação substitui a chave
inteira). Cada servidor recebe um comando `config.aplicar` com só as chaves definidas; o que a Central não define
continua sendo do servidor. **Servidor desligado recebe quando voltar** (os comandos pendentes são reenviados na
reconexão; uma mudança nova substitui a anterior que ainda não tinha chegado). A tela mostra por servidor:
aplicada, pendente, erro (com a mensagem e o botão *Reenviar*) ou sem configuração. No painel do servidor, os
campos definidos aparecem com a marca "definido pela Central".

**Atualizações em lote com reversão** (tela *Atualizações*): o administrador envia o pacote `.vupd` do fornecedor
(o mesmo da atualização offline), que a Central confere (assinatura do fornecedor e SHA-256 de cada arquivo) antes
de aceitar. A implantação escolhe os servidores (ou todos os que precisam), o tamanho do lote, **piloto** (um
servidor sozinho primeiro), prazo e se **reverte o lote** quando um falha. Servidores já na versão ou abaixo da
versão mínima do pacote ficam de fora, com o motivo. Cada servidor baixa o pacote da Central por HTTPS (token do
comando, certificado da AC da Central), confere de novo, faz backup, aplica e reinicia; a Central espera ele voltar
na versão nova e manda **verificar** (versão, banco, serviços essenciais). Falha, prazo vencido ou servidor que
voltou sozinho na versão antiga interrompem a implantação; com *reverter o lote*, os servidores já atualizados do
lote voltam para a versão anterior. Também dá para cancelar (o que já foi fica) e reverter tudo manualmente. Uma
implantação em andamento por vez.

**Usuários e permissões centrais nos servidores.** Em *Usuários* da Central, cada administrador ou usuário "Só
leitura" recebe um **perfil nos painéis dos servidores** (Superadministrador, Administrador da empresa, Supervisor
de segurança, Analista, Auditor, Somente leitura ou Sem acesso; os perfis são os do próprio servidor). Em
*Servidores › servidor*, **Abrir painel do servidor** emite uma credencial assinada pela Central (2 minutos, uso
único, para aquele servidor); a página `central-entrar.html` do servidor a troca por uma sessão de até 8 horas do
usuário local `nome@central` com esse perfil (criado ou atualizado na hora, senha aleatória que ninguém conhece).
Mudar o perfil, desativar ou excluir o usuário na Central desativa o `nome@central` em todos os servidores
(desligados recebem quando voltarem). Recusas ficam na auditoria do servidor ("login_central_recusado").

**Banco:** migrações aditivas 6 a 9 da Central (verificação em duas etapas, configuração dos servidores, pacotes e
implantações, perfil nos servidores). No servidor, nenhuma mudança de esquema (o estado da configuração da Central
fica no estado do agente; os usuários `@central` são usuários comuns).

**Testes:** `tests/test_seguranca_central.py` (cadastro obrigatório, código reusado recusado, recuperação, zerar,
política dos operadores, backup cifrado sem conteúdo legível, senha errada, arquivo cortado, teste de restauração e
restauração); `tests/test_manutencao.py` (banco cifrado no backup do servidor e restauração pelo terminal);
`tests/test_config_central.py` (o servidor aplica só o que veio; **servidor fora do ar recebe a configuração quando
volta**, a instalação substitui a global, recusa com erro e *Reenviar*); `tests/test_atualizacao_central.py`
(pacote adulterado recusado; **de ponta a ponta com um servidor Vision IA de verdade**: baixa, aplica, reinicia,
verifica e conclui, e uma verificação que falha reverte; lotes com piloto e falha revertendo o lote; prazo,
servidor que voltou sozinho, cancelar e reverter); `tests/test_painel_central.py` (perfil levado ao servidor,
credencial de uso único, outro servidor, vencida, adulterada, revogação ao mudar o perfil e ao desativar);
`tests/test_postgres_local_console.py`. Na CI do Windows: login na Central com código, operador com verificação no
Cliente, backup cifrado com teste de restauração e restauração pelo console, configuração da Central aplicada no
servidor instalado na mesma máquina e painel do servidor aberto pela Central. As telas foram conferidas no Chromium.

**Limites desta etapa:** a atualização em lote leva o que o `.vupd` leva (código, telas, documentos); mudanças no
Python embutido, FFmpeg ou executáveis continuam exigindo o instalador completo. A atualização de ponta a ponta foi
testada no Linux com um servidor de verdade; no Windows, a aplicação do `.vupd` e o reinício pelo serviço são os
mesmos da atualização offline já testada na CI. O painel aberto pela Central precisa que o navegador alcance o
HTTPS do servidor (como o vídeo dos operadores na D6).

### 7.9 O que a D8 entrega

**Bancada de carga do servidor** (`scripts/teste_carga.py`): etapas padrão 32, 64, 128, 256, 512 e 1.024 câmeras.
Uma etapa em que o servidor para de responder fica registrada como acima do limite (em vez de derrubar o teste), o
teste espera o servidor voltar e, no fim, encerra o servidor e todos os FFmpeg que ele abriu, mesmo com erro.

**Bancada da Central** (`scripts/bancada_central.py`): servidores simulados que falam o protocolo de verdade
(registro com código de instalação, certificado, canal gRPC com TLS mútuo, inventário, métricas, lotes de eventos,
respostas aos comandos), em quantidade crescente até 1.024 câmeras. Mede processador e memória da Central e do
PostgreSQL, atraso dos eventos (do evento no servidor até gravado na Central), tempo das telas da Central, uma
rajada de eventos de todas as câmeras, uma configuração enviada a todos os servidores e a queda e volta de todos
os servidores juntos, conferindo que nenhum evento se perde nem duplica.

**Relatório de capacidade por hardware** (`scripts/relatorio_capacidade.py` → `docs/desempenho/CAPACIDADE.md`):
junta todos os relatórios por computador (modelo do processador, núcleos, memória, placa de vídeo) e mostra só a
capacidade medida, com link para o relatório de origem; "≥ N" quando nenhuma etapa estourou (o limite real não foi
medido).

**Resultados medidos neste ambiente** (Intel Xeon 2,30 GHz, 4 núcleos, 15,7 GB, sem placa de vídeo; detalhes em
`docs/desempenho/README.md`):

| | Capacidade medida | Observação |
|---|---|---|
| Servidor, só gravação | 256 câmeras (69,8% do processador) | 512 e 1.024 não medidas: o teste parou na etapa seguinte |
| Servidor, gravação + mosaico direto de todas | 128 câmeras (60,4%) | Com 256, o servidor parou de responder e foi encerrado por falta de memória (limite do contêiner de teste) |
| Central, 64 servidores × 16 câmeras | ≥ 1.024 câmeras (Central + PostgreSQL 7,1%) | Eventos p95 0,24 s; telas p95 85 ms |
| Central, 256 servidores × 4 câmeras | ≥ 1.024 câmeras (10,1%) | Todos reconectados em 5 s depois da queda de todos |
| Central, 20 eventos por câmera/min (343/s) | ≥ 1.024 câmeras (10,4%) | 44 mil eventos, nenhum perdido ou duplicado |

**Correção encontrada pela bancada.** O canal gRPC da Central tinha um limite fixo de **60 servidores conectados
ao mesmo tempo**; o 61º era recusado (RESOURCE_EXHAUSTED) e ficava tentando de novo sem aparecer em lugar nenhum.
Agora o limite vem de `VISIONIA_CENTRAL_MAX_SERVIDORES` (padrão **256**; a Central reserva uma linha de execução
por servidor conectado mais uma folga), a Central registra no log quantos aceita e avisa quando chega a 90% do
limite (no máximo uma vez por hora), e o servidor recusado mostra no painel que a Central está no limite e qual
variável mudar.

**Testes:** `tests/test_bancada.py` (relatório de capacidade com relatórios de exemplo: agrupamento por hardware,
"≥ N", etapa que já começa acima do limite, medições antigas sem modelo do processador, pasta vazia; e a bancada
da Central de verdade com **66 servidores**, acima do antigo limite de 60: todos conectados, eventos gravados sem
perda, rajada, configuração aplicada em todos e reconexão).

**Limites desta etapa:** nada aqui foi medido com câmeras reais, placa de vídeo ou analíticos em volume (o
ambiente não tem placa de vídeo); o servidor e a Central de produção precisam da própria medição antes de
qualquer número de capacidade ser prometido a um cliente. A bancada da Central roda os servidores simulados no
mesmo computador e não mede vídeo passando pela Central (o vídeo dos operadores vai direto do servidor, D6).
Acima de 256 servidores conectados, aumente `VISIONIA_CENTRAL_MAX_SERVIDORES` e meça.
