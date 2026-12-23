# Modernização do Vision IA (a partir da 1.2.0)

> **Documento histórico.** Registro de como o sistema foi planejado e construído; pode citar telas, nomes e versões que já mudaram. Para usar o sistema, veja o [índice da documentação](../README.md).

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
5. **Etapas 8 e 9**: testes de integração e carga (Etapa 8 concluída), instaladores.

## Etapa 4 — Motor de vídeo (concluída)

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
  maior quantidade que cada cenário aguentou. Ver [desempenho/README.md](../desempenho/README.md).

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
- Teste de carga de 8 a 128 câmeras: ver [desempenho/README.md](../desempenho/README.md).

### Pendências desta etapa (para as próximas)

- ~~Medir no servidor com a GTX 1660~~ → a medição passou a ser feita em cada instalação, com qualquer placa
  (ver *Placas de vídeo de qualquer fabricante*, no fim). Com `scripts/teste_carga.py --cenarios analiticos,completo`
  se decide quantas câmeras terão analíticos e a quantos quadros por segundo. Também validar ali a
  decodificação pela placa (NVDEC) e, se compensar, a redução de tamanho na própria placa.
- H.265 no vídeo direto depende do computador do operador (Edge/WebView2 com decodificação H.265 por
  hardware); sem suporte o quadro usa JPEG, como antes.
- ~~O Dashboard (painel) e as telas de alerta continuam em JPEG; avaliar miniaturas a partir do
  quadro-chave já recebido, sem decodificação contínua~~ → resolvido depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*).
- ~~Versões das bibliotecas ainda abertas (`>=`)~~ → fixadas na Etapa 9.

## Etapa 5 — Serviços (concluída)

### O que mudou

- **IA num processo separado** (`app/ai/processo.py` no servidor, `app/ai/trabalhador.py` no processo de IA).
  As sessões do ONNX Runtime (detector de pessoas e veículos, detector de rostos e assinatura facial, leitura
  de placas e modelos de veículos) saíram do processo do servidor. O servidor continua fazendo a preparação
  das imagens, o rastreamento, as regras, os eventos e o banco; só a inferência vai para o outro processo.
  - **Por quê**: o ONNX Runtime e os drivers das placas de vídeo rodam código nativo; uma falha ali
    (driver que cai, memória da placa esgotada, travamento numa chamada) derrubava ou travava o servidor
    inteiro, inclusive o ao vivo e a gravação.
  - **Queda**: detectada em até 1 s; as análises daquele instante são puladas (sem erro no log a cada
    quadro), o processo é reiniciado com espera crescente (1 s, 2 s, 5 s… até 1 min) e os modelos são
    recarregados sozinhos. Os mesmos objetos do detector continuam valendo (nada precisa ser recriado).
  - **Travamento**: sem sinal de vida por 20 s, ou uma análise parada há mais de 120 s
    (`VMS_IA_TRAVADA_S`), o processo é encerrado e reiniciado.
  - **Memória**: limite opcional (`VMS_IA_MEMORIA_MAX_MB`) com reinício controlado (não conta como queda).
  - **Placa de vídeo instável**: 3 quedas em 10 minutos com modelo na placa → a IA passa para o
    processador até o servidor ser reiniciado, com aviso no painel.
  - **Comunicação segura**: canal local (pipe nomeado no Windows, soquete Unix no Linux; nunca a rede)
    autenticado por chave aleatória de 256 bits criada a cada início e entregue pela entrada padrão (não
    aparece na linha de comando). Imagens por memória compartilhada com nome aleatório. O processo de IA
    só atende fábricas de sessão e funções de uma lista fixa; simulação de falhas só com
    `VMS_IA_DIAGNOSTICO=1` (testes).
  - **Monitoramento**: novo item "Processo de IA" nos serviços do painel do servidor (estado, memória,
    reinícios, queda recente) e linha "Processo de IA" no desempenho da IA. Logs próprios:
    `vision-ia-ia.log` e `vision-ia-ia-console.log` (mensagens nativas de CUDA/DirectML).
  - **Compatibilidade**: `VMS_IA_PROCESSO=0` volta ao modo anterior (IA dentro do servidor). O motor
    ganhou uma descrição das sessões (`SessionSpec`/`motor()`) com a mesma interface do `BatchEngine`;
    o uso antigo com função (ex.: `scripts/face_avaliacao.py`) continua funcionando.
- **Serviço do Windows em C#** (`servico/ServicoVisionIA.cs`, `servico\VisionIA-Servico.exe`) no lugar da
  tarefa agendada:
  - hospeda o supervisor que já existia (`vision_ia.py`: reinício do servidor e reversão automática de
    atualização continuam iguais), com todos os processos num job do Windows (nada sobra se o serviço cair);
  - **parada controlada**: o serviço cria o arquivo de parada, o servidor fecha como num Ctrl+C
    (câmeras, gravações, banco, processo de IA) e o supervisor não reinicia; só força depois de 45 s.
    Antes, parar a tarefa agendada matava os processos;
  - **vigia de respostas**: pergunta `/api/info` a cada 20 s; sem resposta por 2 minutos (depois dos 5
    minutos iniciais), reinicia tudo de forma controlada e registra o motivo (o supervisor só percebia
    quando o servidor *terminava*, não quando travava);
  - **recuperação pelo Windows** se o próprio serviço cair (5 s, 15 s, 1 min), início automático;
  - registro em `servico.log` e no Visualizador de Eventos; estado em `servico-estado.json`, mostrado no
    painel do servidor;
  - instalação: `instalar_servico.ps1` registra o serviço; se não conseguir, usa a tarefa agendada como
    antes. `remover_servico.ps1` remove os dois (atualização a partir de versões antigas). Atalhos de
    reiniciar, iniciar manualmente, restaurar backup e diagnóstico funcionam com os dois.

### Arquivos

Novos: `app/ai/processo.py`, `app/ai/trabalhador.py`, `servico/ServicoVisionIA.cs`,
`tests/test_processo_ia.py`, `tests/test_servico_windows.py`.
Alterados: `app/ai/engine.py`, `app/ai/detector.py`, `app/ai/plates.py`, `app/ai/vehicles.py`,
`app/face/deteccao.py`, `app/face/reconhecimento.py`, `app/face/servico.py`, `app/analytics.py`,
`app/camera.py`, `app/config.py`, `app/main.py`, `app/manutencao.py`, `vision_ia.py`, `web/app.js`,
`web/manutencao.js`, `installer/build_windows.sh`, `installer/instalar_servico.ps1`,
`installer/remover_servico.ps1`, `installer/cmd/*.cmd`, `.github/workflows/windows-installer.yml`,
`tests/conftest.py`, `README.md`, `docs/ARQUITETURA.md`, `docs/desempenho/`.

### Compatibilidade

- Nenhuma mudança no banco, na licença, na API existente ou na interface (só campos novos no status).
- Resultados da IA idênticos nos dois modos (mesmas caixas, testado).
- Docker: `docker-compose.yml` já reserva 1 GB de memória compartilhada; no Linux o uso é limitado a
  metade do espaço livre em `/dev/shm` (o que passar vai pelo canal).

### Testes realizados

- `pytest`: suíte completa (ver o número no relatório da etapa), com 14 testes novos: resultado igual ao
  modo antigo; queda do processo (reinicia, recarrega, o mesmo detector volta a funcionar, análises
  puladas em menos de 5 s); congelamento sem sinal de vida; análise travada; troca para o processador após
  3 quedas com placa de vídeo; reinício controlado por memória; só funções da lista; canal recusa chave
  errada; leitura de placas no processo de IA; modo antigo; **câmera gravando com analíticos enquanto a
  IA cai: o vídeo continua, o FFmpeg da gravação é o mesmo e as análises voltam sozinhas**; parada pedida
  pelo serviço (o servidor fecha em ordem e o supervisor não reinicia); compilação do serviço contra as
  definições do .NET Framework 4.8.
- Teste de carga (8 câmeras, processador): custo do isolamento ~2,5% nas análises e ~13 MB, dentro da
  variação. Ver [desempenho/README.md](../desempenho/README.md).
- CI no Windows real (a cada envio): serviço registrado com início automático e recuperação; o processo
  de IA é derrubado e volta sem a câmera parar de gravar; o painel identifica o serviço; parada controlada
  sem processos sobrando; o serviço volta depois de reiniciar.

### Pendências desta etapa (para as próximas)

- ~~Medir no servidor com a GTX 1660~~ → medido em cada instalação (ver o fim deste documento). O processo de IA
  usa a placa como antes; a troca automática para o processador só acontece se a placa derrubar a IA.
- ~~Um processo de IA por placa de vídeo~~ → resolvido depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*).
- ~~O teste de modelo de veículos na instalação do pacote (`_selftest`) ainda roda no servidor~~ → resolvido depois
  da Etapa 9 (roda no processo de IA).

## Etapa 6 — IA: distribuição da carga e limites por placa (concluída)

### O que mudou

- **Distribuidor de carga da IA** (`app/ai/agenda.py`). Antes, quando o detector chegava no limite, todas
  as câmeras ficavam igualmente lentas e a fila do detector crescia: as análises saíam cada vez mais
  atrasadas em relação ao vídeo (uma cerca virtual avisava segundos depois da invasão). Agora:
  - a **capacidade do detector é medida ao vivo** (imagens por segundo ÷ fração do tempo ocupado, com
    média móvel); antes de haver carga, vale a medição de capacidade (abaixo). Nada é presumido sobre a
    placa de vídeo;
  - só uma parte da capacidade é distribuída (**carga máxima**, padrão 85%, ajustável de 50% a 95%): a
    fila fica curta e as análises saem sem atraso;
  - cada câmera recebe uma **cota do detector** (a parte cara), dividida por **prioridade** (alta, normal,
    baixa, pesos 4:2:1) com justiça máx-mín ponderada: ninguém recebe mais do que pediu, quem pede pouco é
    atendido inteiro e as sobras vão para quem pediu mais. A demanda de cada câmera é o ritmo pedido vezes a
    fração das análises em que a imagem mudou (economia por movimento);
  - a cota é um **balde de fichas** por câmera: a conferência de movimento continua no ritmo pedido (quase
    de graça) e, quando a imagem muda e há ficha, o detector roda na hora; sem ficha, a análise reaproveita
    o último resultado. Sem a economia por movimento, o ritmo das análises passa a ser a própria cota (e a
    câmera decodifica só o que vai analisar);
  - cota mínima de uma imagem a cada 5 s: nenhuma câmera some da análise;
  - câmeras sem imagem (fora do ar, conectando) não ocupam parte da capacidade;
  - sem carga suficiente para medir, ou com folga, cada câmera recebe exatamente o que pediu (igual a antes).
  - `VMS_IA_DISTRIBUIR=0` volta ao comportamento anterior (saída de emergência e comparação).
- **Prioridade por câmera** nas regras de analíticos (Detecção geral → "Prioridade quando a IA estiver no
  limite"). Campo novo `prioridade` na configuração de analíticos da câmera (JSON já existente; sem
  mudança de banco: câmeras antigas ficam com "normal").
- **Medição de capacidade** (`app/ai/capacidade.py`, botão "Medir capacidade" no Desempenho da IA, só
  administradores). Cria as mesmas sessões do detector (mesmo modelo, placas e número de sessões) **no
  processo de IA** e mede, para cada tamanho de lote, imagens por segundo, tempo do lote (mediana e 95%),
  o tempo de uma imagem sozinha e a **memória de vídeo por sessão** em cada placa (nvidia-smi). Guarda em
  `ia_capacidade.json` por modelo, acelerador e placas, registra se havia câmeras analisando (o resultado
  sai menor que a capacidade livre) e calcula o **dimensionamento**: até quantas câmeras cabem a 1, 2, 5 e
  10 análises por segundo, com e sem a economia por movimento observada.
- **Limites por placa de vídeo** (Desempenho da IA): escolher quais placas NVIDIA a IA usa e quantas
  sessões por placa (1 a 4; mais sessões, mais memória de vídeo — a medição mostra quanto cada sessão usa).
  Trocar recria o detector sem reiniciar o servidor. `VMS_AI_GPUS` e `VMS_AI_WORKERS` no arquivo de
  configuração continuam tendo prioridade (a tela mostra que estão definidos lá). Antes, usar uma segunda
  placa exigia editar o arquivo de configuração.
- **Painel**: capacidade do detector (ao vivo ou medida), pedido das câmeras e quanto está reservado,
  aviso "IA no limite" com quantas câmeras tiveram o detector limitado; na tabela de câmeras, a prioridade,
  as análises feitas / efetivas / pedidas e o detector por segundo com a cota.
- **Teste de carga** (`scripts/teste_carga.py`): mede a espera na fila do detector (atraso das análises),
  o uso do detector e o resultado por prioridade; opções `--prioridades 25,50,25`, `--sem-distribuicao` e
  `--rotulo`.

### Arquivos

Novos: `app/ai/agenda.py`, `app/ai/capacidade.py`, `tests/test_agenda_ia.py`.
Alterados: `app/camera.py`, `app/analytics.py`, `app/desempenho.py`, `app/ai/runtime.py`,
`app/ai/trabalhador.py` (função `capacidade.medir` na lista), `app/config.py`, `app/main.py`,
`web/app.js`, `web/cercas.js`, `web/style.css`, `scripts/teste_carga.py`, `docs/`.

### Compatibilidade

- Banco, licença e API existente sem mudança (rotas novas: `GET /api/ai/capacidade`,
  `POST /api/ai/capacidade/medir`; campos novos em `/api/ai/settings` e no status).
- Com folga, o comportamento é idêntico ao anterior (cada câmera no ritmo pedido).
- Configurações antigas de desempenho (`desempenho.json`) continuam valendo; os campos novos têm padrão.

### Testes realizados

- `pytest`: suíte completa, 282 testes passando, com 26 testes novos: divisão por peso,
  máx-mín, 128 câmeras gastando exatamente o orçamento, prioridade, imagem parada, cota mínima, saída de
  câmeras, capacidade desconhecida/medida/ao vivo (suavização, sondagem, aquecimento), balde de fichas, análise sem
  ficha reaproveitando o resultado, prioridade na configuração, configurações de carga e placas (validação,
  recriação do detector), plano com placas e sessões escolhidas, medição no processador e **pelo botão no
  processo de IA**, recusa de modelo fora da pasta, dimensionamento, permissão, e **duas câmeras reais com
  a IA no limite** (a de prioridade alta fica com mais detector; a de baixa roda o detector só na cota e
  continua conferindo a imagem; sem economia por movimento o ritmo vira a cota).
- Teste de carga com prioridades, antes e depois: ver [desempenho/README.md](../desempenho/README.md)
  (duas rodadas de cada: espera média na fila do detector de 540–634 ms para 277–299 ms; detector
  alta/baixa ~2:1, antes 1:1; análises de 2,6–2,8 para 3,8–4,0 por câmera). A primeira versão (dividir as
  análises) foi medida, saiu pior e foi trocada.
- CI do Windows pegou um caso que o Linux não mostrou: a primeira execução do detector (aquecimento) é
  lenta e a estimativa ao vivo começava baixa demais, limitando até uma câmera sozinha; com o detector
  limitado o uso ficava abaixo do mínimo e a estimativa não se corrigia. Corrigido: o aquecimento (15 s)
  é ignorado, a estimativa vale com qualquer uso e o tempo da análise usa relógio de alta resolução.
- Painel conferido no navegador (capacidade, medição, dimensionamento, carga máxima, prioridade).
- Correção encontrada pelos testes: câmeras sem imagem entravam na divisão e tiravam capacidade das outras.
- Testes rodados no Linux; a CI do Windows roda a cada envio.

### Pendências desta etapa (para as próximas)

- ~~Medir no servidor com a GTX 1660~~ → botão Medir capacidade e teste de carga com `--prioridades` em cada
  instalação, com qualquer placa (ver o fim deste documento). A medição já mostra a memória de vídeo por sessão para escolher as sessões por placa.
- ~~Um processo de IA por placa de vídeo~~ → resolvido depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*). A divisão da carga continua
  como aqui; o ganho é o isolamento: a queda do driver de uma placa não para a IA das outras.
- Rostos e placas têm leitores próprios e não entram na divisão do detector (rostos já têm ritmo próprio
  por câmera e fila limitada).
- Visto em 1 de 6 rodadas da suíte completa (não se repetiu): `test_reproducao` (quadro de gravação em
  horário sem gravação) respondeu 500 em vez de 404; código de gravações não alterado nesta etapa. Investigar
  na Etapa 8 (provável número de câmera reaproveitado com gravações da câmera apagada).

## Etapa 7 — Licenciamento e segurança (concluída)

### O que mudou

- **Distribuição da licença entre os clientes** (empresas atendidas por uma central). Antes, cada contrato
  podia liberar qualquer número de câmeras: a soma dos contratos passava da licença sem aviso e o limite só
  aparecia ao ligar a câmera. Agora:
  - a soma das câmeras contratadas pelos clientes não passa do que a licença libera; ao salvar um contrato
    que estouraria, a mensagem diz quanto ainda está disponível para aquele cliente. Só **aumentos** que
    estourariam são recusados: contratos antigos continuam valendo como estão;
  - campo novo **câmeras com IA contratadas** por cliente (limite próprio de câmeras com analíticos,
    conferido ao ligar regras de análise numa câmera), também somado contra a licença;
  - módulos que a licença não libera não podem ser contratados (aparecem desmarcados e travados);
  - painel **Distribuição entre os clientes** na página da licença: licença, distribuídas e livres, para
    câmeras e câmeras com IA, cliente por cliente (`GET /api/license/distribuicao`).
- **HTTPS por padrão com certificado fixado no Cliente**. Antes, o HTTPS era só uma opção do arquivo de
  configuração que trocava a porta principal (e o Cliente não sabia conferir o certificado próprio). Agora:
  - o servidor atende **HTTP na 8080 e HTTPS na 8443 ao mesmo tempo** (mesmo processo, certificado próprio
    gerado na primeira subida); se o HTTPS não subir, o servidor continua em HTTP e avisa no painel;
  - `/api/info` e a descoberta pela rede anunciam a porta HTTPS e a **impressão digital SHA-256** do
    certificado;
  - o **Vision IA Cliente** passa a usar HTTPS sozinho: na primeira conexão mostra a impressão digital e
    guarda (confiança no primeiro uso). Na própria máquina do servidor o Cliente continua em HTTP. Depois só aceita **aquele**
    certificado: se mudar, a conexão é bloqueada com aviso (o padrão do aviso é "Não") e **nunca volta para
    HTTP sozinho**. Se só a porta HTTPS mudou e o certificado é o mesmo, o Cliente se corrige;
  - **Exigir HTTPS** no painel de rede (Manutenção): HTTP passa a redirecionar a interface para o HTTPS e
    recusa a API e o vídeo ao vivo por HTTP; a própria máquina do servidor continua podendo usar HTTP;
  - o certificado próprio entra no **backup** (a chave privada vai cifrada com a chave da instalação) e
    volta na restauração: os Clientes não precisam aceitar certificado novo depois de restaurar;
  - instalador abre a 8443 no firewall; Docker publica a 8443. `VMS_HTTPS=1` mantém o comportamento antigo
    (porta principal em HTTPS, com HSTS); `VMS_HTTPS=0` desliga o HTTPS.
- **Teste de restauração do backup**. Antes, o backup era conferido (arquivo íntegro, banco abrindo), mas
  nunca restaurado de verdade. Agora o botão **Testar restauração** (e o backup automático, uma vez por
  semana) restaura numa pasta temporária, sem tocar nos dados em uso, e confere: integridade completa do
  banco, linhas de cada tabela contra o manifesto gravado no backup, migrações desta versão, chave de
  cifragem abrindo os dados cifrados, chaves do cadastro facial, assinaturas dos contratos, licença,
  certificado HTTPS e fotos do cadastro facial. Alerta no painel e evento "restauração falhou" se o
  último teste falhou, se nunca houve teste ou se passou de 35 dias sem sucesso.
- **LGPD**: marcadores de vídeo (não protegidos) e exportações passam a seguir os prazos de retenção (antes
  ficavam para sempre); cache de consultas de veículos apagado depois do prazo configurado. Novo
  [mapa dos dados pessoais](../LGPD_MAPA_DE_DADOS.md): o que é guardado, onde, por quanto tempo, quem vê e
  como é apagado.

### Arquivos

Novos: `client/Certificado.cs`, `docs/LGPD_MAPA_DE_DADOS.md`, `tests/test_https.py`.
Alterados: `app/contratos.py`, `app/cercas.py`, `app/db.py`, `app/tls.py`, `app/config.py`, `app/server.py`,
`app/main.py`, `app/saude.py`, `app/manutencao.py`, `app/api_operacao.py`, `app/seguranca.py`,
`app/face/cripto.py`, `app/veiculos.py`, `app/events.py`, `vision_ia.py`, `client/VisionIACliente.cs`,
`client/JanelaApp.cs`, `web/plataforma.js`, `web/manutencao.js`, `installer/build_client.sh`,
`installer/instalar_servico.ps1`, `Dockerfile`, `docker-compose.yml`, `.github/workflows/windows-installer.yml`,
testes e `docs/`.

### Compatibilidade

- Banco: uma coluna nova (`companies.max_cameras_ia`), adicionada pela migração automática; vazia = sem
  limite próprio. Assinaturas de contratos antigos continuam válidas (o campo novo só entra na assinatura
  quando preenchido).
- A porta 8080 continua em HTTP: navegadores, integrações e Clientes antigos seguem funcionando. Clientes
  novos passam para HTTPS sozinhos. "Exigir HTTPS" fica desligado até o administrador ligar (depois de
  atualizar os Clientes).
- `servidores.txt` do Cliente ganhou duas colunas no fim (porta HTTPS e certificado); arquivos antigos são
  lidos normalmente e Clientes antigos ignoram as colunas novas.
- Backups antigos (sem manifesto de tabelas, sem certificado) continuam restaurando; o teste de restauração
  avisa o que não dá para conferir neles. A restauração pelo atalho funciona igual.

### Testes realizados

- `pytest`: suíte completa, 304 testes passando, com 22 testes novos e 2 ampliados: distribuição da licença (soma,
  câmeras com IA, módulo fora da licença, assinatura antiga), teste de restauração de ponta a ponta, chave
  trocada e linhas faltando, teste semanal depois do backup automático, restauração pelo terminal igual a
  antes, retenção de marcadores, exportações e cache de veículos, e 15 de HTTPS (modos, impressão digital,
  par certificado/chave, anúncio no `/api/info`, Exigir HTTPS para HTTP/HTTPS/WebSocket/máquina local,
  API de administração, certificado no backup e na restauração, **servidor real com HTTP e HTTPS juntos e
  parada controlada**, HSTS só no modo antigo).
- Cliente compilado e testado contra o servidor real (Linux/mono): leitura do anúncio por HTTP, conexão
  HTTPS com a impressão digital, certificado errado bloqueado, porta HTTPS trocada corrigida sozinha,
  servidor sem HTTPS deixando o Cliente fixado bloqueado (sem voltar para HTTP), Cliente sem fixação.
- CI do Windows: passo novo abre a janela do Cliente por HTTPS com o certificado fixado e confere que um
  certificado errado no `servidores.txt` bloqueia a conexão.
- Telas conferidas no navegador: distribuição da licença, campo de câmeras com IA no contrato, teste de
  restauração, HTTPS e Exigir HTTPS no painel de rede.
- Correção de teste: `test_painel_indicadores_reais` falhava nos primeiros minutos depois da meia-noite
  (também no código antigo); o teste agora desloca o relógio nesse horário.

### Pendências desta etapa (para as próximas)

- ~~Sem o WebView2 (abrindo no Edge/Chrome), o navegador mostra o aviso de certificado próprio~~ → resolvido depois
  da Etapa 9: o certificado (só a parte pública) é baixado no Painel do servidor e instalado na estação (ver *Pendências resolvidas depois da Etapa 9*).
- ~~Certificado da empresa (`VMS_TLS_CERT`/`VMS_TLS_KEY`) não entra no backup~~ → decidido depois da Etapa 9: continua
  fora (a chave da empresa não viaja em backups), mas o backup registra qual certificado estava em uso e a
  restauração avisa para reinstalá-lo (ver *Pendências resolvidas depois da Etapa 9*).
- ~~Pedidos do titular (`face_requests`) e os donos das listas de placas não têm apagamento automático~~ → resolvido
  depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*).
- ~~"Fazer backup agora" não roda o teste de restauração sozinho~~ → resolvido depois da Etapa 9 (opção *Testar a
  restauração em seguida*, marcada por padrão).
- ~~O segundo servidor (HTTPS) usa uma função interna do uvicorn~~ → versão fixada na Etapa 9 (0.57.0 nos três
  arquivos de versões) e protegida por teste (`tests/test_https.py::test_servidor_real_atende_http_e_https`, servidor
  real atendendo HTTP e HTTPS): uma troca de versão que quebre a função reprova a CI.
- Etapa 8: investigar `test_reproducao` (500 em vez de 404, visto uma vez) — resolvido na Etapa 8.

## Etapa 8 — Testes de integração e desempenho (concluída)

### O que mudou

- **Teste de integração do sistema inteiro** (`scripts/teste_integracao.py`). Sobe o Vision IA como na
  instalação (supervisor → servidor → processo de IA e FFmpeg) com câmeras simuladas, confere o que o
  operador usa (HTTP e HTTPS com o certificado anunciado, cadastro, ao vivo, analítico com evento e imagem,
  atualização em tempo real, gravação, imagem da gravação, exportação, marcador, backup com teste de
  restauração, parada sem processos órfãos) e **provoca falhas** medindo a recuperação: câmera cai e volta,
  FFmpeg da gravação morre, processo de IA morre, servidor morre sem aviso. Os buracos na gravação são
  medidos pela duração real dos arquivos. Roda na CI a cada envio (passo novo no Linux, relatório anexado).
- **Teste de estabilidade** (`scripts/teste_estabilidade.py`): 128 câmeras por 60 minutos com limite de
  espaço, mosaicos ao vivo, analíticos e as telas consultando a API; mede memória, threads, arquivos
  abertos, processador, buracos na gravação, tempo de resposta e o espaço contra o limite.
- **Defeitos encontrados pelos testes e corrigidos**:
  - **Limpeza por espaço nunca rodava** sem marcadores *manter* (desde a 0.13.0): a consulta tinha um erro
    de SQL que a manutenção engolia. Com limite de espaço ou disco quase cheio, as gravações cresciam até o
    disco encher e a gravação parar (no teste de 128 câmeras: 22 GB com limite de 12 GB em 25 minutos).
    Agora apaga as mais antigas (as protegidas por último) e o painel mostra *limpeza das gravações com
    erro* ou *gravações acima do limite* se algo assim voltar a acontecer.
  - **Gravadores órfãos depois de uma queda do servidor** (Linux/Docker): o FFmpeg continuava rodando e o
    servidor novo abria outro, ficando dois gravadores por câmera. Cada processo filho leva a marca do
    servidor que o criou (`VISIONIA_PROCESSO_DONO`); ao subir, o servidor encerra os de servidores que já não
    existem (FFmpeg recebe o pedido de parada antes, para fechar o segmento). No Windows o *job* do sistema
    já fazia isso; a limpeza fica como segunda proteção.
  - **Supervisor demorava** 5 a 10 s para subir o servidor depois da primeira queda: agora 1 s, e espera
    crescente (5 s, 10 s… até 5 min) só para quedas seguidas. Servidor de volta em 3,8 s (antes 12,6 s);
    câmeras gravando 6,8 s depois da queda (antes 15,6 s).
  - **Parada do serviço travava** enquanto uma estação tinha a central de eventos aberta (a conexão em tempo
    real nunca terminava). Agora as notificações em tempo real são fechadas na hora e conexões em andamento
    têm até 5 s.
  - **Reprodução com falha intermitente** (`test_reproducao`, 500 em vez de 404): o fim de cada trecho
    gravado vinha da data do arquivo, que podia "esticar" o trecho por horas e apontar a imagem e a
    exportação para o arquivo errado. Agora o fim é limitado pelo início do trecho seguinte e pela duração
    máxima de um segmento, e a exportação descarta trechos que terminam antes do início pedido.

### Arquivos

Novos: `scripts/teste_integracao.py`, `scripts/teste_estabilidade.py`, `tests/test_resiliencia.py`,
`docs/desempenho/teste_integracao_*.{md,json}`, `docs/desempenho/teste_estabilidade_*.{md,json}`.
Alterados: `app/recorder.py`, `app/reproducao.py`, `app/winjob.py`, `app/main.py`, `app/events.py`,
`app/manutencao.py`, `vision_ia.py`, `tests/test_reproducao.py`, `.github/workflows/windows-installer.yml`,
`docs/desempenho/README.md`, `docs/ARQUITETURA.md`, `docs/OPERACAO.md`.

### Compatibilidade

- Nada muda no banco, na configuração, nas licenças nem na interface. Gravações já indexadas com o fim
  "esticado" são corrigidas na próxima reindexação; as novas já entram certas.
- A limpeza por espaço passa a funcionar: em instalações com `VMS_MAX_STORAGE_GB` ou disco quase cheio, a
  primeira manutenção depois da atualização pode apagar de uma vez as gravações acima do limite (as mais
  antigas primeiro, as protegidas por último), que é o comportamento configurado.
- A marca nos processos filhos é só uma variável de ambiente; FFmpeg e o processo de IA não mudam.

### Testes realizados

- `pytest`: suíte completa, **313 testes passando**, com 9 novos: fim do trecho gravado limitado (data do
  arquivo não estica o trecho; limite pelo trecho seguinte), gravador de um servidor que caiu é encerrado ao
  subir, marca herdada pelos processos filhos, supervisor volta em 1 s na primeira queda e espera crescente
  depois, **parada com 3 estações na central de eventos** (servidor real, < 15 s e sem estouro do tempo de
  parada), limite de espaço apaga as mais antigas (com e sem marcador *manter*; falha sem a correção) e erro
  da limpeza aparecendo no painel.
- **Teste de integração** (`scripts/teste_integracao.py`, 4 câmeras, [relatório](../desempenho/teste_integracao_20261216_0113.md)):
  13 verificações passando. Câmera caída percebida em 14,6 s e gravando 4,6 s depois da volta; gravador
  novo em 2 s; processo de IA novo em 1,5 s sem interromper ao vivo e gravação; servidor de volta em 3,8 s,
  câmeras gravando 6,8 s depois da queda, sessão do operador mantida e um gravador por câmera; parada em
  0,7 s sem órfãos. Passa a rodar na CI.
- **Teste de estabilidade** (`scripts/teste_estabilidade.py`, [relatório](../desempenho/teste_estabilidade_20261216_0253.md)):
  128 câmeras por 60 minutos, todas as verificações passando: 128 no ar e gravando o tempo todo, um gravador
  por câmera, nenhum buraco na gravação, limite de espaço de 12 GB respeitado (máximo 12,3 GB), memória do
  servidor 629 → 652 MB (+27 MB/h), IA estável em 231 MB, threads e arquivos abertos estáveis, API com p95
  entre 47 e 305 ms e nenhum erro, parada em 1 s. Detalhes em [desempenho](../desempenho/README.md).
- Computador de desenvolvimento: 4 núcleos, 15,7 GB, sem placa de vídeo; câmeras simuladas pelo mediamtx.

### Pendências desta etapa (para as próximas)

- ~~Medir no servidor real (GTX 1660, câmeras Intelbras)~~ → o Vision IA não fica preso a uma placa nem a uma marca
  de câmera; a medição é feita em cada instalação (ver o fim deste documento). Os testes desta etapa rodaram num
  computador de desenvolvimento só com processador (4 núcleos), com câmeras simuladas.
- ~~Queda de câmera é percebida em ~15 s~~ → configurável depois da Etapa 9 (`VMS_CAMERA_TIMEOUT_S`) (ver *Pendências resolvidas depois da Etapa 9*).
- ~~O servidor usa ~6–7 threads por câmera (cerca de 870 com 128 câmeras)~~ → resolvido depois da Etapa 9: 196
  threads com 128 câmeras (ver *Threads por câmera*, no fim deste documento).
- Cliente WebView2 testado só na CI do Windows (não entra no teste de integração no Linux).
- ~~Fixar a versão do uvicorn~~ → fixada na Etapa 9 e protegida por teste.
- ~~Das etapas anteriores: aviso de certificado no Edge/Chrome sem o Cliente, certificado da empresa fora do
  backup, apagamento automático de `face_requests`, um processo de IA por placa, autoteste do módulo de
  veículos~~ → todos resolvidos depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*).

## Etapa 9 — Compilação e versão instalável (concluída)

### O que mudou

- **Uma só lista de versões, a mesma dos testes.** Antes, cada lugar instalava versões diferentes: os testes usavam
  as mais novas que o pip achasse (ex.: FastAPI 0.168, uvicorn 0.57), o instalador do Windows tinha outras fixadas à
  mão (FastAPI 0.162, uvicorn 0.54) e várias soltas (ONNX Runtime DirectML, dependências indiretas), e o Docker
  pegava as mais novas no dia da montagem. Agora `scripts/atualizar_versoes.sh` gera, a partir das fontes
  (`requirements*.txt`), três listas com a **versão exata e o hash de cada pacote**: `requirements-dev.lock`
  (testes e montagem), `requirements.lock` (Linux/Docker) e `installer/requirements-windows.lock`, esta resolvida com
  as versões dos testes como limite. Tudo instala com `pip --require-hashes`; a CI confere que as listas batem com as
  fontes. Única diferença inevitável: no Windows o ONNX Runtime é o pacote DirectML (1.24.4; o comum, 1.32.0).
- **Python 3.13 em todo lugar.** O Windows usava o 3.12.10, que não recebe mais versões binárias com correções, e os
  testes rodavam no 3.13. Agora o instalador leva o **3.13.17** (NuGet da Python Software Foundation) e o Docker usa
  `python:3.13.17-slim` fixado pelo digest.
- **Downloads da montagem com versão e hash** (`installer/versoes.env`, conferidos por `installer/comum.sh`): Python,
  **FFmpeg 8.1.4** (versão estável; antes era a "master" do dia, que mudava a cada montagem), runtime do Visual C++,
  WebView2 SDK e referências do .NET. Os modelos de IA passam a ter todos o hash conferido (antes só os faciais).
  Arquivo trocado na origem para a montagem; a CI guarda os downloads em cache.
- **Manifesto em cada instalador**: `MANIFESTO.txt` (versão, commit, componentes, 39 bibliotecas, modelos e
  programas com hash) e `arquivos.sha256` (hash de cada um dos ~4.200 arquivos). O atalho *Diagnóstico* mostra a
  versão e lista arquivos faltando ou alterados; o pacote de suporte leva o manifesto. A CI publica `SHA256SUMS.txt`
  e os manifestos junto dos instaladores.
- **Versão 1.3.0** e [notas da versão](../NOTAS_DA_VERSAO.md).
- **Atualização offline protegida**: `config.RUNTIME_DESDE` (1.3.0) é a primeira versão com o runtime atual. O gerador
  de `.vupd` usa essa versão como mínima e recusa uma menor (uma 1.2.x aceitaria um pacote da 1.3, que não leva o
  Python nem as bibliotecas novos, e quebraria até a reversão automática).
- **Teste de atualização 1.2.0 → 1.3.0 num Windows de verdade** (CI): monta o instalador da 1.2.0 (branch
  `backup/v1.2.0`), instala, cadastra câmera e usuário e grava; instala a 1.3.0 por cima e confere tarefa agendada
  trocada pelo Serviço do Windows, senha do administrador, usuário criado na 1.2.0 entrando, câmera, gravações feitas
  na 1.2.0 na linha do tempo e abrindo, e o hash de cada arquivo instalado. Depois seguem os testes que já existiam.
- **Correções**: a atualização apaga a pasta do FFmpeg antes de copiar (DLLs de outra versão não sobram); o pacote de
  suporte mostrava o ONNX Runtime como ausente no Windows (o nome do pacote lá é outro).

### Arquivos

Novos: `requirements.lock`, `requirements-dev.lock`, `installer/requirements-windows.lock`, `installer/versoes.env`,
`installer/comum.sh`, `installer/manifesto.py`, `scripts/atualizar_versoes.sh`, `docs/NOTAS_DA_VERSAO.md`.
Alterados: `app/config.py`, `app/manutencao.py`, `scripts/fornecedor_gerar_atualizacao.py`, `scripts/baixar_modelos.sh`,
`installer/build_windows.sh`, `installer/build_client.sh`, `installer/build_gerador.sh`, `installer/vision-ia.nsi`,
`installer/cmd/diagnostico.cmd`, `installer/requirements-windows.txt`, `client/vision-ia-cliente.nsi`,
`requirements-dev.txt`, `Dockerfile`, `.github/workflows/windows-installer.yml`, `tests/test_manutencao.py`, `README.md`,
`docs/INSTALACAO.md`, `docs/LICENCIAMENTO_FORNECEDOR.md`, `docs/ARQUITETURA.md`.

### Compatibilidade

- Banco, configuração, licenças, interface e pasta de dados não mudam. A atualização para a 1.3 é pelo instalador
  completo por cima (testado a partir da 1.2.0); o `.vupd` fica para as versões 1.3.x.
- O Python embutido muda de 3.12 para 3.13 e o FFmpeg de "master" para 8.1.4: conferido pela CI no Windows
  (gravação, ao vivo, analíticos, placas, processo de IA, parada, Cliente, janela própria, HTTPS).
- `requirements.txt` continua sendo a fonte (com faixas de versão); quem instalava por ele continua podendo, mas o
  recomendado passa a ser o `.lock`.

### Testes realizados

- `pytest`: suíte completa, **313 testes passando**, instalada pela lista com hash (`requirements-dev.lock`); testes
  ampliados: gerador de `.vupd` usa `RUNTIME_DESDE` como versão mínima, recusa uma menor e aceita só com
  `--aceitar-runtime-antigo`; pacote de suporte com o `MANIFESTO.txt` e o ONNX Runtime listado.
- Montagem local completa (Linux → instaladores Windows) com tudo fixado: 4.160 arquivos, `arquivos.sha256` conferido;
  a lista do Windows instalada com `pip --require-hashes --platform win_amd64` como na montagem.
- Os 6 modelos que não tinham hash baixados de novo da origem: hashes iguais aos dos arquivos em uso.
- CI (GitHub Actions), todos os passos passando:
  - listas de versões em dia com as fontes; testes e teste de integração com as listas com hash;
  - imagem Docker com a base fixada pelo digest e `requirements.lock` (contêiner sobe, login, licença, métricas,
    healthcheck);
  - instaladores 1.3.0 com `MANIFESTO.txt` (Python 3.13.17, FFmpeg 8.1.4, 39 bibliotecas) e `SHA256SUMS.txt`;
  - instalador da 1.2.0 montado a partir do `backup/v1.2.0`;
  - Windows Server 2022: **1.2.0 instalada** (tarefa agendada), câmera gravando e usuário criado → **1.3.0 instalada
    por cima**: versão 1.3.0, tarefa agendada trocada pelo Serviço do Windows, senha do administrador e usuário da
    1.2.0 entrando, câmera mantida, gravação feita na 1.2.0 na linha do tempo e abrindo, **4.162 arquivos conferidos,
    nenhum diferente**; depois, ao vivo, gravação, analíticos (detector com lote, placas), queda e volta do processo de
    IA, parada e reinício do serviço, Cliente, janela própria, HTTPS com certificado fixado, Gerador de Licenças e
    desinstalação.

### Pendências desta etapa (para as próximas)

- **Assinatura de código** (Authenticode): ~~sem assinatura~~ → pronta depois da Etapa 9 (ver *Pendências resolvidas depois da Etapa 9*). Falta só a
  empresa comprar o certificado de assinatura e cadastrá-lo nos segredos do GitHub; sem ele os instaladores saem
  sem assinatura e o Windows mostra "editor desconhecido" (SmartScreen).
- O FFmpeg fixado vem de uma compilação diária, que sai do ar em semanas; a CI guarda o arquivo em cache. A troca pela
  compilação de fim de mês foi avaliada depois da Etapa 9 e **adiada para a de 31/12/2026** (ver *Pendências resolvidas depois da Etapa 9*).
- O instalador do WebView2 Runtime (Microsoft) não tem versão fixa (só existe o mais recente); o hash fica no manifesto.
- ~~O FFmpeg do Docker vem do Debian (7.1), não o 8.1.4 do Windows~~ → resolvido depois da Etapa 9 (mesma
  compilação 8.1.4 LGPL, pelo `installer/versoes.env`).
- ~~Medição no servidor real (GTX 1660, câmeras Intelbras)~~ → feita em cada instalação, com qualquer placa e câmera
  (ver a seção seguinte).

## Placas de vídeo de qualquer fabricante (depois da Etapa 9)

O Vision IA não fica preso a uma placa de vídeo nem a uma marca de câmera. A medição que estava pendente "no servidor
real com a GTX 1660 e câmeras Intelbras" deixou de ser uma pendência ligada a um equipamento: a capacidade é medida em
cada instalação (*Desempenho da IA → Medir capacidade*, `scripts/teste_carga.py`, `scripts/teste_estabilidade.py`),
com a placa e as câmeras daquele cliente. Câmeras já eram de qualquer marca (famílias RTSP de mais de 20 fabricantes,
ONVIF, gravadores Intelbras/Dahua e Hikvision); nada mudou ali.

Revisando as placas, apareceu um defeito para quem não usa uma única NVIDIA:

| Antes | Problema | Agora |
|---|---|---|
| A lista de placas do *Desempenho da IA* vinha do `nvidia-smi` | Com DirectML (Windows), placas AMD e Intel não apareciam; e o número mostrado era o do `nvidia-smi`, não o do DirectML | Lista lida com a mesma chamada do Windows que o DirectML usa (DXGI, `app/dxgi.py`), para qualquer fabricante, com o número que o DirectML entende |
| Sem escolha salva, a IA usava a placa 0 | Num computador com vídeo integrado + placa dedicada, a 0 pode ser o integrado | Usa a placa com mais memória de vídeo; a tela marca a placa realmente em uso |
| Reconhecimento facial: NVIDIA, Intel ou processador | Placa AMD caía para o processador | Opção **AMD** (DirectML); ordem automática NVIDIA → AMD → Intel → processador |
| Número da placa do rosto pela posição na lista do Windows (WMI) | A ordem do WMI não é garantidamente a do DirectML | Número pelo DXGI (com a lista do Windows só se o DXGI não responder) |
| CUDA numerava "a mais rápida primeiro" | Com duas NVIDIA diferentes, o número podia não bater com o `nvidia-smi` do painel | `CUDA_DEVICE_ORDER=PCI_BUS_ID` (mesma ordem do `nvidia-smi`) |

Os adaptadores da Microsoft (Basic Render, Basic Display, vídeo do Hyper-V) não aparecem para a IA. Diagnóstico no
servidor: `python\python.exe -m app.dxgi` na pasta do programa lista as placas na ordem do DirectML.

**Testes:** `tests/test_placas.py` (vídeo integrado Intel na posição 0 + Radeon na 1 + adaptador de software: a tela
lista Intel e AMD com os números do DirectML; sem escolha a IA usa a Radeon; o adaptador de software é recusado; o
rosto usa a Radeon e, se ela falhar, o integrado; AMD sem DirectML cai para o processador). Na CI do Windows, um passo
lista os adaptadores pelo DXGI no Python instalado e confere que a lista da IA é a mesma.

**Uso em tempo real de qualquer placa:** o uso (%) e a memória de vídeo em uso vêm dos mesmos contadores do
Gerenciador de Tarefas do Windows (*GPU Engine* e *GPU Adapter Memory*, lidos pela API PDH, sem abrir programas),
casados com a placa pelo LUID do DXGI. Valem para NVIDIA, AMD e Intel no painel do servidor, no *Desempenho da IA* e na
medição de capacidade (memória por sessão com o número do DirectML). O uso da placa é o do motor mais ocupado (3D,
cópia, decodificação de vídeo...), como no Gerenciador de Tarefas. O painel mostra primeiro a placa de mais memória.
Testes: `tests/test_placas.py` (contadores simulados de uma Radeon e de um vídeo integrado Intel); na CI do Windows, a
consulta nativa é aberta e lida no Python instalado.

**Pendente:** temperatura só para NVIDIA (`nvidia-smi`); o Windows não publica a temperatura de AMD e Intel num
contador.

## Pendências resolvidas depois da Etapa 9

**Apagamento automático (LGPD).** A limpeza diária (`saude.prune_personal`, chamada por `prune_operational`) passou a
apagar:

- cadastros de placa **com validade** vencida há mais de 90 dias (`VMS_PLATE_EXPIRED_RETENTION_DAYS`): saem o dono, a
  unidade e o veículo. Cadastros sem validade (moradores, bloqueios permanentes) continuam até alguém excluir;
- pedidos de titular **encerrados** (atendidos ou indeferidos) há mais de 5 anos (`VMS_SUBJECT_REQUEST_RETENTION_DAYS`),
  prazo usado como prova do atendimento. Pedidos em aberto nunca saem sozinhos.

A auditoria registra só a quantidade apagada, por empresa, sem placa nem nome. Valor `0` desliga cada item. Teste:
`tests/test_auditoria.py::test_retencao_lgpd_placas_vencidas_e_pedidos_encerrados`.

**Backup agora com teste de restauração.** *Fazer backup agora* ganhou a opção *Testar a restauração em seguida*
(marcada por padrão; `POST /api/backup/agora?testar=1`): o backup recém-feito é restaurado numa pasta temporária, com as
mesmas conferências do botão *Testar restauração*, e o resultado aparece na tela e na auditoria. Teste:
`tests/test_manutencao.py` (restauração do backup recém-feito).

**Defeito encontrado: H.264 no processador no Windows (existia desde antes da modernização).** O FFmpeg do instalador
do Windows é a compilação LGPL (`--disable-libx264`), mas o servidor chamava o `libx264` em três lugares:

| Onde | Efeito no Windows |
|---|---|
| Amostra do *Testar aceleração* (`hardware._make_sample`) | a amostra não era gerada, nenhum decodificador era testado e, com `VMS_HWACCEL=auto`, a decodificação pela placa de vídeo **nunca** era aprovada |
| Versão compatível das gravações H.265 (`compat.encoder`) | sem codificador de placa aprovado (por causa da linha acima, quase sempre), a conversão falhava |
| Exportação com data e hora ou em H.264 (`compat.export_args`) | idem |

Agora `hardware.cpu_h264()` lê os codificadores do FFmpeg instalado e usa, nesta ordem, `libx264` (compilações GPL,
como a do Debian), `libopenh264` (vem dentro do FFmpeg do instalador) ou `h264_mf` (Media Foundation do Windows). O
painel mostra qual está em uso. A imagem Docker passou a usar a mesma compilação 8.1.4 LGPL do Windows
(`FFMPEG_LINUX_URL`/`FFMPEG_LINUX_SHA256` em `installer/versoes.env`), então o Docker exercita o mesmo caminho.

**Testes:** `tests/test_infra.py` (escolha do codificador conforme o FFmpeg; com `VMS_TEST_FFMPEG_LGPL` apontando
para o FFmpeg LGPL de Linux, gera a amostra, exporta e converte de verdade — passou aqui com a compilação 8.1.4). Na CI
do Windows, um passo novo roda o *Testar aceleração* (a amostra precisa ser gerada), exporta 6 s com data e hora
(conferindo H.264 com o `ffprobe`) e pede a versão compatível de um trecho; no Docker, confere a versão do FFmpeg e
gera a amostra sem libx264.

**Resultado na CI (16/12/2026):**

- Windows, com o FFmpeg do instalador: *Testar aceleração* gerou a amostra com `libopenh264` (antes não gerava).
  CUDA, Quick Sync, D3D11 e DXVA2 foram testados e reprovados, como esperado numa máquina sem placa de vídeo, com o
  motivo do FFmpeg. A exportação de 6 s com data e hora saiu em H.264 (130 KB) e a versão compatível de um trecho
  saiu com 72 KB.
- Contadores de placa de vídeo: a consulta PDH abriu os três contadores. Foram lidas 45 instâncias de motor, e o LUID
  casou com o adaptador listado pelo DXGI.
- Docker: FFmpeg `n8.1.4-24-ge1b5b997de` dentro da imagem; a amostra H.264 foi gerada com `libopenh264`, sem libx264.

**Threads por câmera.** Antes, cada processo FFmpeg tinha duas threads só para ele: uma para ler as mensagens de erro
e outra para as verificações. Além disso, `cam-N`, `ai-N` e `sub-N` existiam sempre, mesmo sem uso. Eram cerca de 870
threads com 128 câmeras. Agora:

- `app/vigia.py` tem duas threads compartilhadas por todas as câmeras:
  - `vigia-stderr` lê as mensagens de todos os FFmpeg, com `selectors` no Linux e `PeekNamedPipe` no Windows;
  - `vigia-cameras` roda as verificações periódicas: fluxo parado, fechamento por falta de uso, pasta do dia
    seguinte, decodificador travado e câmera em espera.
- Nenhuma verificação espera. O que demora (encerrar um processo, o ffprobe da câmera em espera) vai para uma thread
  curta.
- A leitura das imagens, a análise e o fluxo extra só têm thread enquanto alguém usa: ao vivo no modo imagem,
  analíticos ligados ou fluxo extra assistido.
- Comportamento igual ao de antes, inclusive a explicação da queda com as últimas mensagens do FFmpeg.

Detalhes em [ARQUITETURA.md](../ARQUITETURA.md#threads-por-câmera).

| Medição (`scripts/teste_estabilidade.py`, mesmo computador da Etapa 8) | Threads do servidor |
|---|---:|
| 32 câmeras, 5 min, antes | 258 |
| 32 câmeras, só com as threads compartilhadas | 140 |
| 32 câmeras, também sem threads paradas | 84 |
| 128 câmeras, 60 min, Etapa 8 | 866 |
| **128 câmeras, 60 min, agora** ([relatório](../desempenho/teste_estabilidade_20261216_1102_threads.md)) | **196** |

Na execução de 128 câmeras por 60 minutos:

- 128 câmeras no ar e gravando em todas as amostras, um gravador por câmera e nenhum buraco na gravação;
- limite de 12 GB respeitado (máximo 12,3 GB);
- arquivos abertos estáveis (675 → 673);
- memória do servidor +39 MB/h (571 → 604 MB, crescendo cada vez menos), abaixo do limite de 60 MB/h;
- tempo de resposta da API (p95) entre 48 e 327 ms;
- parada em 1,2 s, sem processos sobrando.

Testes:

- `tests/test_vigia.py`:
  - 12 processos escrevendo 1 MB de mensagens cada, sem travar e com a última linha recebida;
  - última linha sem quebra;
  - tarefa que para sozinha, que sobrevive a erro e que não roda duas vezes ao mesmo tempo;
  - fluxo extra sem uso não fica com thread;
  - 6 câmeras gravando somam no máximo 8 threads.
- Suíte completa: 334 passando.
- Na CI do Windows, um passo novo confere o `PeekNamedPipe`. Passou em 16/12/2026:
  - 8 processos com 1 MB de mensagens cada, sem travar;
  - a mensagem de erro real do FFmpeg chegou;
  - o servidor com a câmera de teste ficou com 30 threads.
- Os demais passos do Windows, como gravação, atualização 1.2.0 → 1.3.0 e exportação, também passaram com a mudança.

**Memória do processo de IA (encontrado na medição acima e resolvido).** No teste de 60 minutos com 128 câmeras, a
verificação *Memória do processo de IA estável* falhou: a reta calculada deu +138 MB/h. A série mostrava outra coisa:

- a memória subiu uma vez, de 403 para 552 MB, aos 17 minutos;
- depois ficou parada em 552 MB por 43 minutos.

A causa:

- O processo de IA carrega só o detector, e desde a Etapa 9 usa a versão em lote (`yolox_s_lote.onnx`), que analisa
  até 4 imagens por chamada. A Etapa 8 rodou antes dessa versão existir, com uma imagem por vez, e por isso ficava em
  231 MB.
- No processador, o ONNX Runtime guarda um "padrão de memória" para cada tamanho de lote já visto. A memória da sessão
  sobe até o maior lote e fica lá. O degrau aos 17 minutos foi o primeiro lote de 4.
- Não é vazamento: medido isoladamente, o detector vai a 505–547 MB no primeiro lote de 4 e não passa disso, mesmo
  voltando a lotes menores. A memória compartilhada com o servidor ficou em 10 MB o tempo todo.

Medição do `yolox_s_lote` no processador (2 threads, máquina livre, três rodadas alternadas):

| Sessão | Memória no pico | Lote de 4 (ms por imagem) |
|---|---:|---:|
| Com o padrão de memória (antes) | 547 MB | 112–121 |
| **Sem o padrão de memória (agora)** | **356 MB** | **103–110** |

**Correção:**

- As sessões do detector no processador (`app/ai/runtime.py`) passam a desligar o padrão de memória, como já
  acontecia no DirectML. Isso também vale para a sessão que cai para o processador quando a placa de vídeo falha.
- Cada sessão economiza ~190 MB sem perder velocidade. Em servidores só com processador e mais núcleos, o Vision IA
  abre várias sessões (uma a cada 2 threads da IA), então a economia se multiplica.

**Verificação do teste de estabilidade:** um degrau único (um cache chegando ao tamanho máximo) não deve reprovar o
teste, mas um vazamento deve. Agora a regra é:

- se a reta passa do limite e a segunda metade do período tem pelo menos 10 minutos, o teste olha só a segunda
  metade;
- passa se ali o crescimento for no máximo metade do limite (*degrau, depois estável*);
- reprova se continuar crescendo.

Conferido assim:

- relatório anterior: degrau aprovado (+0,0 MB/h na segunda metade);
- vazamento simulado de 100 MB/h: reprovado (*continua crescendo*);
- testes curtos continuam com a regra da reta inteira.

**Resultado** ([relatório](../desempenho/teste_estabilidade_20261216_1255_memoria-ia.md), 128 câmeras por 60 min, mesmas
condições): **todas as verificações passaram.**

- processo de IA: 327 → 351 MB (+6,2 MB/h, média de 346 MB contra 506 MB), com o mesmo uso de processador (105 % de
  um núcleo);
- servidor: 567 → 588 MB (+20,9 MB/h);
- 196 threads;
- nenhum buraco na gravação;
- API com p95 entre 47 e 298 ms;
- parada em 1,3 s.

Testes:

- `tests/test_runtime_ia.py`: sessão no processador sem o padrão de memória, com lotes de tamanhos diferentes. O teste
  falha sem a correção.
- Suíte completa: 335 passando.

### Demais pendências fechadas (16/12/2026)

**Um processo de IA por placa de vídeo.** Com duas ou mais placas na IA, cada placa tem o seu processo de IA
(`VMS_IA_PROCESSO_POR_PLACA`, padrão `1`; `0` volta a um processo só). Com uma placa, ou só com o processador, nada
muda.

- Cada motor (detector, rostos) tem uma parte em cada placa, com a sua fatia das sessões. Cada pedido vai para a
  parte menos ocupada que estiver em ordem.
- Se o driver de uma placa derrubar ou travar o processo dela, os pedidos daquele momento passam na hora para as
  outras placas. Nenhuma análise falha por isso. Só aquele processo reinicia, recarrega os modelos e volta a
  receber trabalho.
- A troca para o processador depois de 3 quedas em 10 minutos vale só para a placa que caiu.
- A leitura de placas tem leitores em cada processo e se reveza entre eles. Os modelos de veículos rodam no primeiro
  processo em ordem. Soltar o modelo de teste vai para todos.
- Dentro do processo de uma placa, tudo usa só ela (`VMS_IA_PLACA`): o plano, as sessões sem placa escolhida e os
  leitores de placas. O registro de cada um vai para `vision-ia-ia-placaN.log`.
- No painel, *Processo de IA* mostra a situação de cada placa. O diagnóstico aponta a placa com problema e avisa que
  as outras continuam atendendo.

Testes em `tests/test_processo_ia.py`, com duas placas simuladas no processador:

- `test_queda_de_uma_placa_nao_para_as_outras`: 3 threads analisam sem parar (detector e leitura de placas) e o
  processo da placa 1 cai. Resultado: nenhuma análise falhou e o resultado do detector não mudou. O processo da placa
  0 não reiniciou e manteve o mesmo pid. O da placa 1 voltou, recarregou o modelo e voltou a receber análises.
- `test_troca_para_o_processador_so_na_placa_que_caiu`: 3 quedas da placa 1. Resultado: só ela passou para o
  processador, e o detector seguiu atendendo pela placa 0 durante cada reinício.
- `test_sem_divisao_com_uma_placa_ou_desligado`.
- Suíte completa depois de todos os itens desta seção: 344 passando, 1 pulado.

Num servidor com duas placas de verdade, o que muda é só quem roda as sessões (um processo para cada placa). O
caminho dos pedidos é o mesmo do teste.

Também corrigido: quando o processo de IA caía no meio de um envio, o erro do canal ficava preso num ciclo de
referências até o coletor de lixo passar. Isso gerava avisos `BufferError` no registro.

**Tempo para perceber a queda de câmera (`VMS_CAMERA_TIMEOUT_S`).**

- Padrão de 10 s, aceita de 3 a 60.
- O FFmpeg desiste da conexão depois desse tempo sem resposta: `-timeout` no RTSP e `-rw_timeout` nos demais. O
  mesmo vale para o ffprobe da câmera em espera.
- Conexão aberta, mas sem vídeo: a queda é declarada com o valor + 15 s (25 s no padrão).
- Teste (`tests/test_vigia.py`): uma câmera que aceita a conexão e nunca responde. Com o valor 3, o FFmpeg desistiu
  em 2 a 8 s.

**Miniaturas do painel a partir do quadro-chave.** As miniaturas do painel (Dashboard) não decodificam mais o vídeo
da câmera o tempo todo.

- Se a câmera já está sendo decodificada, a miniatura usa a imagem pronta.
- Se não está, o servidor guarda o último quadro-chave do fluxo que já recebe e o converte em JPEG no máximo a cada
  2 s: um FFmpeg curto, de um quadro só.
- Medido com 6 miniaturas abertas:
  - uso do processador: de 28 % para 4 % de um núcleo;
  - nenhuma câmera decodificando o vídeo;
  - conversão de um quadro-chave com o FFmpeg LGPL do instalador: 43 ms em H.264 e 65 ms em H.265.
- Testes em `tests/test_ao_vivo_direto.py`.

**Autoteste do pacote de modelo de veículos no processo de IA.**

- O teste do pacote, feito ao instalar o modelo, roda no processo de IA. Um modelo defeituoso que derrube o ONNX
  Runtime derruba só o processo de IA, que volta sozinho, e não o servidor.
- Depois do teste, o processo solta o modelo. No Windows, a pasta não muda de nome com o arquivo aberto.
- Teste: `tests/test_veiculos.py::test_autoteste_do_pacote_roda_no_processo_de_ia`, que falha sem a mudança.

**Certificado do servidor no Edge/Chrome (sem o Cliente).**

- `GET /api/tls/certificado.crt` entrega só a parte pública do certificado, nunca a chave.
- A rota fica aberta mesmo com *Exigir HTTPS*, para a estação conseguir baixá-lo pela primeira vez.
- No Painel do servidor, em Rede, o link aparece quando o certificado é o próprio do servidor, junto com o comando para
  instalar na estação: `certutil -addstore -f Root`.
- Testes em `tests/test_https.py`. Com o servidor real, o teste baixa o certificado e faz uma chamada HTTPS com
  verificação estrita. Outro teste confirma que a chave nunca vai junto.
- Na CI do Windows:
  - sem o certificado instalado, o `Invoke-WebRequest` para `https://localhost` falha;
  - instalado com o `certutil`, passa;
  - no fim, o certificado é removido.

  Passou em 16/12/2026: *certificado instalado na estação, HTTPS aceito pelo Windows sem aviso*.

**Certificado da empresa e backup (decisão).** O certificado da empresa (`VMS_TLS_CERT`/`VMS_TLS_KEY`) continua fora do
backup: a chave da empresa não deve viajar em cópias de segurança. O que mudou:

- o backup registra qual certificado estava em uso (origem e impressão digital);
- a restauração avisa para reinstalar o certificado da empresa;
- o teste de restauração mostra esse aviso no lugar da conferência do certificado.

Testes: `tests/test_https.py::test_backup_com_certificado_da_empresa_avisa_na_restauracao`.

**Assinatura de código (Authenticode).** Pronta, à espera do certificado da empresa.

- `installer/assinar.sh` assina com o `osslsigncode` no Linux os seguintes arquivos:
  - o programa e o instalador do Servidor;
  - o Serviço;
  - o Cliente e o instalador dele;
  - o Gerador de licenças;
  - os desinstaladores, pelo `!uninstfinalize` do NSIS, assinados antes de entrar no instalador.
- A assinatura leva carimbo de tempo, para continuar válida depois que o certificado vencer.
- Para ligar: cadastrar nos segredos do repositório `ASSINATURA_PFX_BASE64` (o `.pfx` em base64) e
  `ASSINATURA_SENHA`. O passo a passo está em [INSTALACAO.md](../INSTALACAO.md#assinatura-de-código-authenticode).
- Sem os segredos, a montagem segue sem assinar e com aviso.
- A CI testa a assinatura a cada envio, com um certificado temporário. Resultado em 16/12/2026, no Linux:
  - o instalador de teste e o desinstalador dele foram assinados;
  - o carimbo de tempo da DigiCert foi verificado;
  - deu *Signature verification: ok*.
- No Windows, a CI confere a assinatura do instalador e do `Desinstalar.exe` instalado com
  `Get-AuthenticodeSignature`. Passou em 16/12/2026: os dois estavam assinados pelo certificado de teste. O status
  ficou *UnknownError*, o esperado para um certificado de teste em que o Windows não confia. Os instaladores reais
  ficaram *NotSigned*, como devem ficar sem o certificado da empresa.

**FFmpeg de compilação de fim de mês (decisão: esperar a de 31/12).**

- A compilação de fim de mês disponível da série 8.1, de 30/11/2026 (`n8.1.3-1018-g945159fc5b`), foi comparada com a
  fixada hoje (`n8.1.4-24-ge1b5b997de`, compilação diária de 15/12).
- Faltam nela 45 correções. Entre elas estão a de um vazamento de referência de quadros no `ffmpeg_filter` e
  correções de vazamento no `movenc` (gravação MP4), que pesam num servidor que grava 24 horas por dia.
- Por isso a troca fica para a compilação de 31/12/2026 (`autobuild-2026-12-31-…`), que vem depois da fixada.
- A compilação diária de 15/12 sai do ar por volta de 27/12. Até a troca, a CI usa a cópia guardada em cache.
- Para trocar: atualizar `FFMPEG_VERSION`, `FFMPEG_URL`, `FFMPEG_SHA256`, `FFMPEG_LINUX_URL` e `FFMPEG_LINUX_SHA256`
  em `installer/versoes.env`, todos para a mesma compilação.

**Continuam pendentes porque dependem de terceiros ou do ambiente:**

- comprar o certificado de assinatura de código;
- trocar o FFmpeg quando sair a compilação de 31/12;
- o instalador do WebView2 Runtime não tem versão fixa: a Microsoft só publica o mais recente;
- o H.265 no vídeo direto depende da decodificação por hardware da estação;
- o Cliente WebView2 só é testado na CI do Windows;
- a temperatura da placa de vídeo só é lida na NVIDIA.

## Versão 1.3.1 — revisão de prontidão para produção (17/12/2026)

Depois da 1.3.0 publicada, o código passou por uma varredura para uso em produção.

**O que foi verificado:**

- Análise estática de `app/`, `scripts/` e `vision_ia.py` (pyflakes e regras de defeitos do ruff): nenhum nome
  indefinido nem defeito real. Sobrou um `import` sem uso, removido.
- Vulnerabilidades conhecidas nas bibliotecas fixadas (`pip-audit` em `requirements.lock` e
  `installer/requirements-windows.lock`): nenhuma.
- Sintaxe dos 17 arquivos JavaScript da interface.
- Funcionalidades simuladas ou incompletas (`TODO`, "em breve", "simulado") no servidor e na interface: nenhuma.
- Cabeçalhos de segurança, cookie de sessão e bloqueio de tentativas de login: já estavam em ordem.
- Registro do servidor na CI do Windows, linha a linha, à procura de erros e avisos inesperados.

**O que foi corrigido:**

- **Troca de placas com um processo de IA por placa.** A lista de placas com processo próprio fica em cache por 30 s.
  O detector é recriado na hora em que o administrador troca as placas, e decidia pela lista antiga. Efeitos: o
  detector novo nascia num processo só, sem o isolamento entre placas, e os processos das placas antigas ficavam
  abertos sem uso. Agora:
  - criar um motor relê o plano (`group_devices(refresh=True)`);
  - a leitura de placas consulta os processos a cada uso;
  - `processo.prune()` encerra o processo que ficou sem placa e sem modelos.

  Teste: `tests/test_processo_ia.py::test_troca_de_placas_pelo_administrador` (duas placas → uma → duas, com o cache
  ainda válido).
- **Ruído no registro do Windows.** O asyncio registrava como ERROR, com rastreamento, cada conexão fechada de forma
  abrupta pela estação (`ConnectionResetError` em `_call_connection_lost`). Apareceu duas vezes no registro da CI.
  `main.quiet_disconnects` registra essas quedas como depuração e deixa os demais erros como estavam. Teste em
  `tests/test_infra.py`.
- **Suspensão do Windows por inatividade.** Nada impedia o Windows de suspender um servidor montado num computador
  comum, e suspenso ele não grava. `app/energia.py` faz o pedido `ES_SYSTEM_REQUIRED` enquanto o servidor roda e o
  desfaz ao parar (`VMS_MANTER_ACORDADO`, padrão `1`). O painel mostra o item *Suspensão do Windows*. Teste em
  `tests/test_infra.py`; na CI do Windows, o painel precisa mostrar o item em ordem e o passo imprime o
  `powercfg /requests`.
- **Miniatura do Dashboard parada (achado ao rodar a suíte antes de publicar).** O teste
  `test_miniatura_do_quadro_chave_sem_decodificar` falhava em parte das execuções, também no código da 1.3.0. Causa:
  `keyframe()` só entrega o quadro-chave 0,5 s depois de ele chegar, e `thumb()` desistia quando caía nessa espera.
  Com um quadro-chave por segundo e um pedido por segundo, os dois ritmos casavam e todo pedido desistia: a segunda
  miniatura levava de 16 a 48 s (medido), ou não vinha nos 30 s do teste. Na CI passava quando o encaixe era outro.
  `CameraWorker._settled_keyframe` espera o que falta (fora do laço do servidor) e, para câmeras com quadro-chave a
  cada menos de 0,5 s, usa o mais recente. Depois da correção: 4,2 s em seis execuções seguidas. Teste novo, sem
  depender de sorte: `test_miniatura_nao_para_com_quadro_chave_no_ritmo_do_painel`.

**Interface simples do operador (pedido do cliente: o operador acessa só o básico para ver e receber alertas).**

- **Como é decidido.** `acesso.user_interface()` devolve `simples` ou `completa`: vale o campo `users.interface`
  (exceção por usuário), senão o do perfil (`ROLES["operador"]["interface"]` ou `perfis.interface`), senão a completa.
  Quem tem `users.manage`, `roles.manage`, `settings.manage`, `companies.manage` ou `license.manage` fica sempre na
  completa, para ninguém se trancar fora da administração. `/api/me` informa em `interface`. Duas colunas novas
  (`users.interface`, `perfis.interface`), criadas pela migração automática; nada muda nas permissões nem na API.
- **Na tela** (`web/shell.js`): `simpleUI()` troca o menu por `SIMPLE_NAV` (Monitoramento, Eventos, Reprodução),
  esconde os demais módulos em `moduleState` (o endereço de uma tela escondida volta à tela de entrada) e a tela de
  entrada passa a ser o Monitoramento (`homeModule`). No mosaico, `alertRail()` mostra a fila de atendimento
  (`/api/events-queue`) ao lado do vídeo, atualizada a cada evento recebido, e `focusCam()` traz a câmera do alerta.
  O visual é o mesmo do sistema (mesmas cores e componentes), com o menu em faixa estreita.
- **Alertas em tela cheia** (`web/alerts.js`): com um elemento em tela cheia o navegador só desenha o que está dentro
  dele. `overlayHost()` e o ouvinte de `fullscreenchange` levam o pop-up, as notificações, a janela de atendimento e
  as mensagens para dentro do mosaico e os devolvem à página ao sair. Era um defeito para todos os perfis.
- **Vision IA Cliente** (`client/VisionIACliente.cs`, `client/JanelaApp.cs`): sem argumentos, abre os servidores
  marcados ou o único da lista; `--servidores` abre a lista; a tela de espera ganhou o botão *Servidores*. O
  instalador cria o atalho *Servidores do Vision IA Cliente*.
- **Testes.** `tests/test_perfis.py::test_interface_simples_do_operador` (padrão do perfil, exceção por usuário,
  perfil próprio, cópia, administrador nunca na simples, API sem mudança). Teste de uso no navegador (Playwright,
  35 verificações, todas aprovadas): menu do operador, telas de configuração inacessíveis pelo endereço, alerta novo
  no painel e no pop-up, câmera do alerta no mosaico, atendimento, painel recolhido, alertas em tela cheia, e o
  administrador trocando a interface de um usuário. Na CI do Windows, o passo do Cliente confere que o atalho abre o
  monitoramento e que `--servidores` abre a lista.
- **O que não foi testado aqui:** o botão *Servidores* da tela de espera do Cliente (só compilado; a CI não derruba
  o servidor com a janela aberta).

## Versão 1.3.2 — porta própria e Firewall do Windows (17/12/2026)

Pedido de campo: instalar e as estações já conectarem, sem alguém ter de abrir porta no firewall nem brigar com
outro programa que usa a 8080.

**O que havia:** o instalador pedia a porta (padrão 8080), deixava o HTTPS na 8443 e criava a regra do firewall só
para os perfis *privado* e *domínio*. O Windows classifica redes novas como *públicas* por padrão, então em muitos
computadores a regra existia e não valia.

**O que mudou:**

- **Portas** (`installer/vision-ia.nsi`, `installer/porta_livre.ps1`): instalação nova usa 37080/37443. A escolha é
  feita abrindo a porta de verdade (pega também as faixas reservadas pelo Windows); ocupada, vale a seguinte livre.
  `VMS_PORT` e `VMS_HTTPS_PORT` vão para o `vision-ia.env`. Atualização lê as duas do arquivo e não as altera
  (sem a linha: 8080 e 8443, os padrões do servidor, que não mudaram em `app/config.py`).
- **Firewall** (`installer/liberar_firewall.ps1`, chamado por `instalar_servico.ps1` e pelo atalho
  `liberar_firewall.cmd`): regras em todos os perfis de rede, com as portas lidas do `vision-ia.env` quando não
  informadas; opção `todas | privadas | nao` gravada em `VISIONIA_FIREWALL=`. O arquivo é regravado em Latin-1,
  que devolve cada byte como estava. A página final do instalador confere pelo `netsh` se a regra existe.
- **Cliente** (`client/VisionIACliente.cs`): `Net.DefaultPort` 37080 e `Net.LegacyPort` 8080; sem resposta numa, o
  primeiro contato (antes de haver certificado confirmado) tenta a outra e só troca se quem responde é um servidor
  Vision IA, e o mesmo quando o código dele já é conhecido. Com certificado fixado nada muda.
- **Testes.** `tests/test_instalador_portas.py` (portas iguais no instalador, no Cliente e na documentação; arquivos
  novos no pacote). Na CI do Windows: a atualização da 1.2.0 mantém 8080/8443 e a regra passa a valer em todas as
  redes; o Cliente acha o servidor salvo na outra porta padrão; e uma **instalação nova com a 37080 ocupada**
  termina na 37081, com HTTPS na 37443, regras conferidas (portas, perfis, ativa, entrada), busca na rede e atalhos
  na porta certa, as três opções do firewall e a desinstalação removendo as regras.
- **O que não foi testado:** a tela de configuração do instalador (a CI instala em modo silencioso), firewalls de
  terceiros e uma estação de outra máquina atravessando o firewall (a CI tem um computador só; a regra é conferida
  pelo que o Windows registra, não por uma conexão de fora).

**Placas e Faces no painel do operador (mesma versão).** Pedido: o operador precisa das capturas de placas, do
cadastro e do monitoramento de faces e da busca forense sem sair da interface simples.

- `web/shell.js`: `SIMPLE_NAV` ganhou `placas` e `pessoas`, com rótulos curtos (`short`: *Placas*, *Faces*) no menu
  estreito. Na interface simples, um módulo sem licença some em vez de aparecer com cadeado.
- `app/acesso.py`: o perfil `operador` ganhou `face.database`, `face.manage` e `face.forensics`. Isso desfaz uma
  decisão anterior ("operador não tem cadastro nem buscas"), a pedido. As salvaguardas que ficam: justificativa
  obrigatória e auditoria em toda busca 1:N e forense, licença do recurso FORENSICS, isolamento por empresa e acesso
  por câmera; negar a permissão por usuário ou usar perfil próprio. Atualizados o texto do RIPD gerado
  (`app/face/lgpd.py`) e `docs/vision_face/SEGURANCA.md`.
- **Testes.** `tests/test_face.py::test_15_permissoes_do_operador_e_da_leitura` (operador consulta o cadastro e faz a
  busca 1:N com justificativa, é recusado sem ela e não abre as configurações; *Somente leitura* continua sem
  cadastro e sem busca). No navegador (Playwright, 24 verificações aprovadas): menu do operador com as cinco telas,
  sem cadeado; Placas e Faces abrindo; abas Monitoramento, Histórico, Pessoas (com cadastrar), Coleções e
  Verificação e busca (com a busca forense), sem Revisão, Configurações e LGPD; endereços de outras telas voltando
  ao Monitoramento; administrador com os nomes completos.
