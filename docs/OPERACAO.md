# Operação

## Dashboard

Câmeras ativas, eventos do dia, alertas pendentes, tempo médio de resposta, pessoas e veículos do dia,
câmeras ao vivo, alertas inteligentes, movimentação por hora, mapa de calor e identificação (rostos e
placas). Cada operador só vê as câmeras e eventos do seu acesso.

## Monitoramento

Mosaicos de 1, 4, 6, 8, 9, 10, 13, 16, 25 e 36 câmeras, mosaicos próprios, favoritos, tour, HD/SD por
quadro, PTZ, janelas extras para outros monitores. Clique duplo amplia; botão direito abre as ações.

## Central de eventos

Menu Eventos. Cada ocorrência tem **categoria** (segurança, LPR, face, fluxo, dispositivos, sistema),
**prioridade** (crítica, alta, média, baixa), **situação** e **responsável**.

| Situação | Quando |
|---|---|
| Novo | Chegou e ninguém atendeu |
| Em atendimento | Um operador assumiu |
| Encaminhado | Passado para outra pessoa/equipe (com comentário) |
| Resolvido / Falso positivo / Encerrado | Finalizada (com o motivo) |

Na ocorrência: foto, vídeo do momento (reprodução), comentários, histórico de ações (quem fez o quê e
quando), assumir, encaminhar, mudar prioridade e encerrar. A fila mostra primeiro as abertas por
prioridade; "Só os meus" filtra as atribuídas ao usuário. Leituras informativas (placa de lista
permitida, rosto conhecido, cruzamento de linha) já nascem encerradas para não poluir a fila.

## Vision LPR (placas)

- **Leituras e cadastro**: histórico diário com busca tolerante a O/0, I/1, B/8, S/5; cadastro de
  placas com lista (permitida, monitorada, bloqueada, visitante), dono, modelo, cor, unidade e validade
  da autorização (vencida = "Autorização vencida").
- **Entradas e saídas**: cada câmera de LPR tem o sentido (entrada, saída ou ambos). A saída é ligada à
  última entrada da mesma placa e o tempo de permanência é calculado. "Veículos no local" lista quem
  entrou e não saiu.
- **Regras**: o que gera alerta (listas, câmeras, setor, sentido, prioridade). Ex.: "não cadastrados na
  entrada da garagem → prioridade alta".
- **Revisão**: leituras de baixa confiança para conferência humana. A correção fica registrada
  (original → corrigida, por quem) e reavalia as listas e as regras.

## Vision Face (reconhecimento facial)

Antes de cadastrar pessoas ou ligar o reconhecimento, o administrador precisa registrar a **política de
uso (LGPD)**: finalidade, base legal, encarregado, contato para o titular, prazos de retenção e aviso
no local. Sem a política o sistema recusa ligar o reconhecimento facial.

- O resultado é sempre uma **correspondência candidata** com a similaridade (%), nunca uma
  identificação definitiva.
- Com "validação humana" ligada (padrão), cada correspondência entra na fila de **validação**, onde o
  operador confirma ou rejeita (fica registrado).
- Cada cadastro tem base legal, finalidade, consentimento e validade; vencido, deixa de ser comparado e
  é apagado pela rotina diária.
- "Dados do titular" exporta tudo o que existe sobre a pessoa (cadastro, fotos e eventos) para atender
  pedidos de acesso; "Excluir" apaga cadastro, fotos e vetores faciais.

## Vision Flow (fluxo)

Relatório de entradas e saídas (linhas virtuais) por hora, dia, semana ou mês, por câmera, com pico,
saldo e gráfico; exporta em PDF, Excel e CSV.

## Vision Heatmap

Mapa de **circulação** (por onde as pessoas passam) ou de **permanência** (onde ficam paradas), por
período, com **comparação** lado a lado com outro período, total de pessoas e permanência média.

## Linha do tempo no mosaico e marcadores

A linha do tempo abre sozinha na parte de baixo do quadro quando o mouse passa sobre a câmera e fecha ao sair. Ela fica fixa ao clicar em "Linha do tempo" (clicar de novo fecha) ou enquanto uma gravação estiver sendo assistida.

Cada quadro do **Monitoramento** tem a sua própria linha do tempo, sem abrir outra tela. Passe o mouse sobre a
câmera e clique em **Linha do tempo**: os controles aparecem na parte de baixo do próprio quadro, e os outros
quadros continuam ao vivo (cada câmera pode estar em um horário diferente).

- **Controles:** reproduzir/pausar (também a barra de espaço), voltar e avançar 10 s, data e hora, velocidades
  0,5x, 1x, 2x, 4x e 8x, **Voltar ao vivo** e o indicador **AO VIVO** / **GRAVAÇÃO** / **SEM SINAL**.
- **Linha do tempo:** horas, trechos gravados (azul), períodos sem gravação (faixa escura), eventos (pontos
  vermelhos, amarelos e cinza por prioridade) e marcadores (bandeiras amarelas). Clique ou arraste para escolher o
  horário, arraste a régua de cima para andar no tempo, use a roda do mouse (ou **+ / −**) para mudar o zoom
  (10 min, 1 h, 6 h, 24 h). Clicar num evento abre a gravação 5 s antes dele.
- **Minimizar** deixa só uma barra fina; **tela cheia** amplia o quadro. Ampliar o quadro com duplo clique ou
  trocar o formato do mosaico mantém a reprodução.
- **Origem:** se a câmera também está num DVR/NVR, o botão **Origem** alterna entre as gravações do Vision IA e as
  do gravador. A reprodução do gravador é sempre em 1x (limitação do protocolo do aparelho).
- **Carregamento sob demanda:** só o trecho pedido é carregado (por dia na linha do tempo, por arquivo de 5 min no
  vídeo); o próximo trecho é preparado antes do fim do atual. Se a conexão cair, o sistema tenta de novo sozinho.
  Quando a gravação chega ao presente, o quadro volta ao vivo sozinho. Em períodos sem gravação, o sistema avisa e
  pula para a próxima gravação.
- **Precisão:** o horário de cada arquivo vem do relógio do servidor no momento em que o gravador abre o arquivo;
  a imagem exibida pode diferir 1 a 2 segundos (um intervalo de quadros-chave da câmera) do horário pedido.

**Marcadores.** O botão **Marcador** guarda o instante exato (ou o instante atual, se o quadro está ao vivo) com
título, categoria, descrição, operador e data de criação. Por padrão a gravação marcada **não é apagada** pela
limpeza automática (retenção e espaço em disco só a removem por último, se o disco encher). O módulo **Marcadores**
lista tudo com filtros por câmera, período, categoria, operador e texto; **Abrir no mosaico** coloca a câmera num
quadro e começa a reprodução no horário salvo. Cada operador edita e exclui os seus; quem tem a permissão
*markers.manage* (supervisores e administradores) mexe nos de todos. Criação, alteração e exclusão ficam na auditoria.

## Gravações em H.265 que não abrem no computador

Muitas câmeras (Intelbras, Hikvision) vêm configuradas em **H.265/H.265+**. O navegador e o Vision IA Cliente
(Edge/WebView2) normalmente não exibem H.265 no Windows. O Vision IA resolve sozinho: quando um trecho não abre,
o reprodutor avisa "Convertendo para H.264…" e pede ao servidor a versão compatível. O servidor converte em fluxo, a
partir do instante escolhido (o vídeo começa em 1 a 2 segundos), usando o codificador da placa de vídeo se ele
passou no teste de hardware, ou o processador. A gravação original não é alterada. O computador lembra quais
câmeras precisam disso e, nas próximas vezes, já pede direto a versão compatível.

- Avançar e retroceder funcionam normalmente; em velocidades acima de 2x a conversão pode não acompanhar.
- Até 6 conversões simultâneas por servidor. Para muitas estações assistindo gravações ao mesmo tempo, o ideal
  continua sendo configurar as câmeras em **H.264**.
- **Exportar trecho:** a opção *Compatível (H.264)* gera um arquivo que abre em qualquer computador e no WhatsApp.
  Ela já vem marcada para câmeras em H.265. Desmarcada, o arquivo sai no formato original da câmera.
- Se aparecer o aviso de que o Windows não tem o decodificador H.264, é uma edição "N" do Windows: instale o
  *Pacote de Recursos de Mídia* (Media Feature Pack) da Microsoft.

## Reprodução das gravações do DVR/NVR (Intelbras NVD, Hikvision)

Em **Reprodução**, escolha a câmera e, em "Gravações de", o **Gravador**. Funciona para:

- câmeras importadas em **Gravadores → Adicionar DVR/NVR**;
- câmeras cadastradas direto pelo endereço RTSP do gravador (Intelbras/Dahua
  `rtsp://usuário:senha@IP:554/cam/realmonitor?channel=N...`, Hikvision `/Streaming/Channels/N01`):
  o Vision IA reconhece o aparelho e o canal pelo próprio endereço.

A lista dos trechos gravados vem da API HTTP do gravador (CGI ou, nos firmwares Intelbras com o CGI
desligado, a mesma API da página web do aparelho). O vídeo vem pelo RTSP. Se a lista não puder ser lida
(porta HTTP diferente, API bloqueada), aparece o aviso e ainda dá para **clicar no horário** na linha do tempo
para assistir e exportar.

Se nada abrir: confira usuário e senha (os mesmos do ao vivo), a porta RTSP (554) e se o relógio do
gravador está certo (as gravações são pedidas pelo horário do aparelho).

## Dashboard (Painel)

Tela inicial do ambiente Cliente. Atualiza sozinha (intervalo definido pelo administrador, de 5 s a 5 min) e quando chega um evento.

- **Indicadores** (o administrador escolhe quais aparecem e a ordem): câmeras ativas, câmeras offline, eventos de hoje, alarmes pendentes, movimentações e veículos. Cada um mostra a variação contra ontem no mesmo horário e os últimos 7 dias.
  - *Movimentações* e *veículos* vêm do registro de atividade da IA, por isso só contam câmeras com análise ligada (a partir da 0.16).
  - *Alarmes pendentes* são os eventos de prioridade alta ainda sem reconhecimento (de qualquer dia).
- **Gráfico de eventos:** hoje (por hora), 7 dias ou 30 dias, com movimento, alarmes, veículos e total. **Distribuição** por categoria no mesmo período.
- **Câmeras em destaque:** uma principal ao vivo e miniaturas (as favoritas escolhidas em *Personalizar*, ou as primeiras online), com nome, localização e estado; abre o mosaico ou a Reprodução.
- **Últimos eventos:** miniatura, tipo, câmera, data/hora, prioridade, detalhes e acesso à gravação daquele momento (desabilitado quando não há gravação).
- **Saúde do sistema:** operadores veem só o estado (operacional / atenção / crítico), os motivos e a latência até o servidor. Quem tem a permissão *Ver saúde dos servidores* vê CPU, memória, disco, GPU, temperatura, processamento, fila da IA, FFmpeg e IA.
- **Personalizar** (permissão *Configurações do servidor*): indicadores, ordem, painéis, intervalo de atualização, período padrão e câmeras favoritas. A configuração fica no servidor e vale para todas as estações; é registrada na auditoria.
- A latência é medida pela própria estação (3 chamadas ao servidor) e o aviso de relógio aparece se a diferença passar de 2 s.
- Uso e memória da placa de vídeo aparecem para NVIDIA, AMD e Intel (contadores do Windows, os mesmos do Gerenciador de Tarefas; no Linux/Docker, NVIDIA via `nvidia-smi`). A temperatura da placa só aparece na NVIDIA. Com mais de uma placa, o painel destaca a de mais memória e indica quantas há.
- **Desempenho da IA → Placas de vídeo da IA** lista as placas de qualquer fabricante (NVIDIA, AMD, Intel) com o número
  que o acelerador usa. Sem escolha salva, a IA usa a placa com mais memória de vídeo. Para conferir a lista no
  servidor: na pasta do programa, `python\python.exe -m app.dxgi`.

## Perfis e permissões personalizados (Usuários)

Em **Usuários → Perfis de acesso** ficam os 7 perfis padrão (marcados *Padrão*, não editáveis) e os perfis
próprios da instalação.

- **Novo perfil**: dê um nome, escolha opcionalmente um perfil para começar e marque, uma a uma, as
  permissões (agrupadas por área, com "marcar todas" por grupo). **Duplicar** copia qualquer perfil para editar.
- Perfil próprio aparece no cadastro de usuário, em *Perfis personalizados*. A alteração vale **na hora**, inclusive
  para quem já está conectado (as permissões são conferidas no servidor a cada requisição).
- **Permissões individuais**: no cadastro do usuário, a seção *Permissões individuais* parte do perfil escolhido;
  marque ou desmarque para liberar ou bloquear algo só para aquela pessoa (aparece o selo *ajustado* na lista).
- Só quem tem a permissão **Criar e editar perfis de acesso** (`roles.manage`) mexe nos perfis.
- **Sem escalada de privilégio**: ninguém concede o que não possui, nem atribui um perfil com permissões acima das
  suas, nem edita quem tem mais poder. Perfil próprio nunca é superadministrador nem recebe a gestão de empresas.
- Perfil em uso não pode ser excluído (troque o perfil dos usuários antes). Tudo é registrado na auditoria
  (perfil criado, alterado com permissões liberadas/removidas e usuários afetados, excluído).

## Interface simples do operador (1.3.1)

O perfil **Operador de CFTV** abre numa tela enxuta, feita para vigiar e atender:

- **Menu:** Monitoramento, Eventos, Reprodução e, desde a 1.3.2, **Placas** (Vision LPR: capturas de placas,
  listas e entradas e saídas) e **Faces** (Reconhecimento Facial: monitoramento, histórico, cadastro de pessoas e
  coleções, identificação 1:N e busca forense). Placas e Faces só aparecem quando o módulo está licenciado. *Minha
  conta* (trocar a senha) abre clicando no nome, no alto. Não aparecem o Dashboard, Vision Vehicle, Flow, Heatmap,
  câmeras, usuários nem a engrenagem de Configurações; digitar o endereço de uma dessas telas leva de volta ao
  Monitoramento.
- **Faces do operador:** monitora, consulta e cadastra pessoas e faz a busca forense. Toda busca pede justificativa e
  fica na auditoria. Não revisa correspondências nem mexe nas configurações e na política LGPD do módulo. Para um
  operador que não deve cadastrar ou buscar, negue `face.manage`, `face.database` ou `face.forensics` no cadastro
  dele (*Usuários*) ou use um perfil próprio.
- **Painel de alertas** à direita do mosaico: alertas abertos (a mesma fila de atendimento da tela Eventos), os mais
  graves primeiro. Clique no alerta para abrir o atendimento (comentar, mudar a situação, ver a gravação). O botão do
  olho mostra a câmera do alerta no mosaico. O sino do painel recolhe e reabre a lista; o número é a quantidade de
  alertas abertos (vermelho quando há algum de prioridade alta).
- **Barra do mosaico** sem as opções técnicas (*Vídeo direto* e desenho de mosaico próprio). Formatos de mosaico,
  favoritos, tour, PTZ, *Nova janela* e *Tela cheia* continuam.
- **Em tela cheia** os alertas continuam aparecendo sobre o mosaico.

Quem decide a interface de cada pessoa é o administrador, em **Usuários**:

- no **perfil próprio**, a caixa *Interface simples do operador* (o perfil padrão Operador de CFTV já vem marcado;
  duplicar um perfil leva a escolha junto);
- no **cadastro do usuário**, o campo *Interface*: *Conforme o perfil*, *Simples (operador)* ou *Completa*. A lista de
  usuários mostra o selo *tela simples*.

A interface simples **não muda as permissões**: o que o usuário pode fazer continua definido pelo perfil e conferido
no servidor. Para restringir de verdade o acesso (por exemplo, tirar a reprodução), ajuste as permissões. Quem tem
permissão de administrar usuários, perfis, licença ou o servidor usa sempre a interface completa.

As preferências de alerta (quais eventos abrem pop-up, som, volume) valem **por computador** e ficam em
*Configurações*, que o operador não vê: o administrador entra uma vez na estação e ajusta.

**Vision IA Cliente na estação do operador.** Com um servidor marcado para abrir sozinho (ou só um servidor na
lista), o atalho do Cliente abre direto o monitoramento. A lista de servidores fica no menu Iniciar, em *Servidores
do Vision IA Cliente*, e no botão *Servidores* da tela de espera, quando o servidor não responde.

## Cercas e analíticos (regras por câmera)

Menu **Cercas e analíticos**. Em cima, as categorias: *Cercas virtuais*, *Linhas e contagem* (Vision Flow), *Placas* (Vision LPR), *Rostos* (Vision Face) e *Detecção geral*. À esquerda, as câmeras (busca, filtro ligadas/desligadas e interruptor). No centro, a imagem da câmera (atualiza sozinha enquanto *Ao vivo* está marcado) onde se desenha. À direita, os parâmetros. Embaixo, **Regras ativas** (todas as câmeras) e **Histórico de disparos**.

- **Desenhar:** *+ Área* e clique nos cantos (Enter, duplo clique ou clique no primeiro ponto fecha; Backspace ou botão direito desfaz o último ponto; Esc cancela). *+ Linha*: dois cliques. Depois é só **arrastar** os pontos, **arrastar o corpo** para mover, **duplo clique na borda** para criar um ponto e **Alt+clique** num ponto para apagá-lo. Uma câmera pode ter várias áreas e linhas (até 60 regras).
- **Parâmetros de cada regra:** nome, ativa/desativada, tipo (intrusão, permanência com segundos, lotação com limite; linha com sentido, contar e/ou alertar), tipos de objeto, sensibilidade (confiança mínima própria da regra), horário (inclusive passando da meia-noite) e dias da semana, prioridade do alerta e se aparece pop-up nas estações. Todo disparo é gravado em Eventos com foto.
- **Duplicar** (na mesma câmera) e **Copiar para outras câmeras** (as coordenadas são relativas à imagem, valem em qualquer resolução; confira o enquadramento). **Exportar/Importar** regras da câmera em arquivo JSON (acrescentar ou substituir); o servidor revalida tudo ao importar.
- **Regras ativas:** tabela de todas as câmeras com busca e filtros; selecione várias para **ligar, desligar, excluir ou copiar** de uma vez. Mostra, com dados reais, os alertas das últimas 24 h, quantos objetos estão dentro da área agora e as entradas/saídas das linhas.
- **Histórico de disparos:** foto, regra, câmera, data/hora e prioridade, com botão para abrir a **gravação** daquele momento. Filtros por câmera, regra, tipo e período.
- **Tudo é gravado no servidor** e vale para todas as estações. Se duas pessoas editam a mesma câmera, a segunda a salvar recebe um aviso em vez de sobrescrever a primeira; quando outra estação salva, a tela aberta se atualiza sozinha (ou avisa, se você tiver alterações pendentes).
- **Licenciamento:** áreas fazem parte do núcleo; linhas exigem *Vision Flow*, placas *Vision LPR* e rostos *Vision Face*. Categoria sem licença aparece com cadeado e o servidor recusa a gravação.
- Ações em lote, cópia, importação e exportação ficam na auditoria.

## Vision Vehicle (inteligência veicular)

- **Operador:** *Vision Vehicle* (menu Inteligência) lista passagens com foto, placa, marca, modelo, geração, cor, categoria e confiança, com filtros por marca, modelo, cor, categoria, placa, câmera e período. Clique no veículo para ver a cena, o recorte, a origem de cada dado, o histórico da placa e a gravação.
- **Servidor:** *Vision Vehicle: administração* liga/desliga o módulo, escolhe câmeras, limiares, retenção, consulta externa e modelos de IA; mostra fila, latência, falhas e uso de CPU/RAM/GPU.
- Marca/modelo/geração só aparecem após instalar um **pacote de modelo**; sem ele ficam "não identificado". Cor e categoria funcionam sem modelo.
- Divergência entre cadastro e imagem vira alerta de **conferência**, não acusação.
- Detalhes, formato do pacote, LGPD e limites: `docs/VISION_VEHICLE.md`.

## Reprodução (módulo Reprodução)

- **Filtros:** uma ou várias câmeras (até 16), data, horário inicial/final e origem (servidor Vision IA ou DVR/NVR).
  O "armazenamento local" é o disco do servidor: as estações Cliente nunca leem discos nem o banco diretamente.
- **Linha do tempo de 24 h** (uma faixa por câmera): azul = gravação, verde = movimento, vermelho = alarmes/eventos, roxo = marcadores.
  Roda do mouse (ou +/−) aproxima até 20 s; arrastar a régua desloca; arrastar o indicador busca o horário; campo "Ir para" aceita horas, minutos e segundos.
  Os botões **[ Início** e **Fim ]** marcam o trecho que será exportado.
- **Player:** reproduzir/pausar (espaço), ±10 s (setas), quadro a quadro (Shift + setas), 0,25x a 16x, captura de imagem, tela cheia, áudio do quadro selecionado, data/hora sobre o vídeo, grades de 1/4/9/16 câmeras sincronizadas pelo mesmo relógio.
  Se uma câmera não tem gravação no instante, o quadro diz isso e oferece "Ir para a próxima".
  Gravações H.265 são convertidas para H.264 em fluxo (veja a seção própria); nesse caso 8x/16x podem travar e, ao avançar quadro a quadro, a conversão recomeça do ponto pedido.
- **Busca inteligente:** movimento, pessoas, veículos, reconhecimento facial, placas (LPR), eventos de analíticos e alarmes, consultando os eventos realmente armazenados. **Movimento, pessoas e veículos vêm do registro de atividade da IA (blocos de 10 s), que só existe para câmeras com análise ligada e a partir da versão 0.16.** Os resultados viram a faixa "Momentos importantes" (miniatura, câmera, data/hora, tipo); clicar leva ao instante.
- **Exportação de evidências:** MP4 (uma ou várias câmeras; várias saem num ZIP com `manifesto.txt` e SHA-256) ou JPG, com data, hora e nome da câmera gravados na imagem.
  Permissões: `recordings.export` (vídeo), `snapshots.export` (imagem), `exports.history` (ver o histórico de todos; sem ela cada um vê só o seu). Cada exportação fica no histórico e na auditoria.
- DVR/NVR: reprodução só em 1x, sem quadro a quadro; exportação limitada a 30 minutos (o aparelho envia em tempo real).

## Hardware, aceleração de vídeo e fotos em disco (Painel do servidor)

**Hardware.** No ambiente *Servidor → Painel do servidor* aparecem processador, memória, placas de vídeo, versão do
FFmpeg, discos (com aviso se gravações e dados dividem o mesmo volume) e rede. **Testar aceleração agora** decodifica
um vídeo de amostra (720p, H.264) com cada recurso disponível — NVIDIA CUDA, Intel Quick Sync, Direct3D 11/DXVA —
e gera um vídeo com cada codificador (NVENC, Quick Sync, AMF). Cada item mostra *Aprovado* ou *Reprovado* com o
motivo que o FFmpeg deu. A linha do FFmpeg mostra também o codificador H.264 usado no processador quando nenhuma placa
foi aprovada (conversão de câmeras H.265 e exportação com data e hora): o FFmpeg do instalador usa o **OpenH264**
(o libx264 só existe em compilações GPL). **Regra:** com `VMS_HWACCEL=auto` (padrão no Windows) a placa de vídeo só é usada se o recurso
passou no teste deste computador; sem aprovação, o servidor decodifica no processador. O teste roda sozinho na
primeira partida e de novo quando o FFmpeg ou a placa de vídeo mudam. `VMS_HWACCEL=none` desliga a aceleração e um
valor explícito (ex.: `cuda`) fica como escolha do administrador. **Medir velocidade do disco** grava e lê um arquivo
temporário (128 MB) no disco das gravações e o apaga em seguida.

**Fotos (JPG).** O mosaico ao vivo nunca grava arquivo. Só quatro origens gravam fotos: eventos, placas, rostos
cadastrados e o fundo do mapa de calor (reescrito no máximo a cada 10 minutos). Todas passam pela política de
capturas: **limite de fotos por minuto, por câmera e por origem** (padrão 6; 0 = sem limite; eventos de prioridade
alta têm 3x o limite; cadastro de rosto e capturas manuais não são limitados). O painel mostra gravadas, descartadas
pela política e o volume por hora e por origem. Alterações do limite e testes de hardware ficam na auditoria.

## Relatórios

Eventos, leituras de placa, entradas/saídas, fluxo, disponibilidade das câmeras, resumo gerencial,
correções de placa e auditoria, por período, em **PDF, Excel (.xlsx) ou CSV**. Toda exportação fica
registrada na auditoria.

## Manutenção do servidor (1.1)

Tudo roda na rede local, sem nuvem. Ficam no **ambiente Servidor**: *Painel do servidor* (leitura, perfis com `servers.view`)
e *Manutenção* (somente o superadministrador).

**Serviços vigiados.** O servidor roda laços internos (manutenção das gravações, saúde e métricas, backup, resposta à
busca na rede) e verificações (banco, espaço em disco, leitores de câmera, motor de IA, identificação de veículos).
Se um laço morrer por erro, é **religado sozinho** com espera crescente (5 s, 10 s, 20 s… até 2 min); depois de 5
falhas seguidas desiste por 10 minutos e gera o alerta técnico *Serviço interno com problema* (e *recuperado* quando
volta). Um laço **travado** (vivo, sem sinal de vida) só é sinalizado: uma thread do Python não pode ser encerrada à
força com segurança. Quem reinicia o servidor inteiro quando ele cai é o supervisor do Windows (`vision_ia.py`):
na primeira queda ele sobe o servidor de novo em **1 s** (no teste de integração, as câmeras voltaram a gravar ~7 s
depois da queda); quedas seguidas esperam 5 s, 10 s, 20 s… até 5 minutos, e a contagem zera depois de 5 minutos no
ar. Ao subir, o servidor **encerra gravadores FFmpeg e o processo de IA que sobraram da queda anterior** (cada
processo filho leva a marca do servidor que o criou; só os de um servidor que já não existe são encerrados, e o
FFmpeg recebe primeiro o pedido de parada para fechar o segmento). No Windows o *job* do sistema já faz isso; a
limpeza cobre Linux/Docker e qualquer caso em que o *job* falhe. A **parada** do serviço não espera estações com a
tela aberta: conexões em andamento têm até 5 s para terminar e as notificações em tempo real são fechadas na hora.

**Limite de espaço das gravações.** A manutenção apaga as gravações mais antigas quando o total passa de
`VMS_MAX_STORAGE_GB` ou quando o disco fica abaixo do mínimo livre (as protegidas por marcador *manter* vão por
último). Se essa limpeza falhar, o painel mostra *limpeza das gravações com erro* e, se o total passar 15 % do
limite, *gravações acima do limite* — sinal de que o disco pode encher. (Versões 0.13.0 até esta tinham um erro que
impedia a limpeza quando não havia marcador *manter*; corrigido na Etapa 8.)
O painel mostra, para cada serviço: estado, detalhe, religações e tempo ligado; também as **estações conectadas**
(programa, usuário, endereço), a **rede** (endereços, HTTP/HTTPS, tráfego, tempo da API) e os **alertas técnicos** dos
últimos 7 dias.

**Backup.** Horário, quantidade guardada e uma **segunda cópia** (disco externo ou pasta de rede, caminho completo) são
configuráveis. Todo backup é **conferido** logo depois (zip íntegro e `PRAGMA integrity_check` no banco). Se falhar, ou
passar de 36 h sem backup, o painel avisa e o evento *Backup não concluído* é gerado. O botão *Verificar* confere
qualquer backup guardado; o botão *Testar restauração* restaura o backup numa pasta temporária (sem tocar nos dados em
uso) e confere banco, linhas de cada tabela, migrações, chave de cifragem, contratos, licença e certificado HTTPS.
*Fazer backup agora* já vem com *Testar a restauração em seguida* marcado: o backup recém-feito é restaurado em teste e
o resultado aparece na mesma tela (desmarque para só fazer e conferir o backup, mais rápido). O
backup automático faz esse teste sozinho uma vez por semana; se o teste falhar, ou passar de 35 dias sem um teste
bem-sucedido, o painel avisa e o evento *Teste de restauração do backup falhou* é gerado. A restauração de verdade continua pelo
terminal com o serviço parado (`vision_ia.py --restaurar`).

**HTTPS.** O painel de rede mostra a porta HTTPS (padrão 8443), a impressão digital do certificado (a mesma que o Cliente
mostra na primeira conexão) e a opção **Exigir HTTPS**: ligada, o HTTP passa a redirecionar a interface para o HTTPS e
recusa a API e o vídeo ao vivo (a própria máquina do servidor continua podendo usar HTTP). Ligue depois de atualizar os
Clientes.

**Atualização offline assinada.** O fornecedor gera um pacote `.vupd` (ver `LICENCIAMENTO_FORNECEDOR.md`). Em *Manutenção*
o superadministrador envia o arquivo; o servidor confere a **assinatura Ed25519** (a mesma chave das licenças, com
prefixo próprio), o **SHA-256 de cada arquivo**, a versão (precisa ser mais nova e atender à versão mínima) e os
**caminhos** (só `app`, `web`, `docs`, `scripts`, `models` e os dois iniciadores; nada de `..`, caminho absoluto,
executáveis ou DLL). Ao aplicar: backup do banco, cópia dos arquivos antigos (as 3 últimas versões ficam em
`data\atualizacoes`), troca de cada arquivo de forma atômica; se a cópia falhar no meio, volta tudo. Depois vem o
**reinício** (botão no painel; o supervisor sobe o servidor de novo, sem contar como falha).
- **Reverter**: devolve os arquivos da versão anterior (e remove os que a atualização criou); exige novo reinício.
- **Reversão automática**: se a versão atualizada cair duas vezes seguidas antes de completar ~3 minutos de uso, o
  supervisor restaura sozinho a versão anterior e o painel gera o alerta *Atualização revertida*. A lógica fica no
  próprio `vision_ia.py` (já em memória no supervisor), que só usa a biblioteca padrão: funciona mesmo que a
  atualização tenha quebrado um módulo do servidor.
- Atualização **não** troca o Python embutido, o FFmpeg nem executáveis: nesses casos use o instalador completo.
  Se o servidor não estiver sob o supervisor (ex.: execução manual), o painel avisa que o reinício é manual.

**Pacote de suporte.** Um `.zip` com versões, estado dos serviços, hardware, contagem de linhas por tabela, câmeras (sem
usuário, senha nem parâmetros do endereço), configuração com valores sensíveis ocultos, nomes (não valores) das
configurações guardadas, contagem de eventos e o final dos logs, onde senhas, tokens, `Authorization`, placas, CPF e
e-mails viram `***`. **Não inclui** banco, gravações, fotos, rostos, `secret.key` nem a licença. O LEIA-ME do pacote
lista o que entra e o que não entra. Cada geração fica na auditoria.
