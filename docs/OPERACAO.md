# Guia de operação

Uso diário do Vision IA, na ordem do menu. Cadastro de câmeras, regras, usuários, licença e servidor estão no
[guia de administração](ADMINISTRACAO.md). Cada pessoa só vê as telas e as câmeras que o perfil dela permite.

| Menu | O que tem |
|---|---|
| **Painel geral** | Indicadores do dia, câmeras em destaque, últimos eventos e saúde do sistema |
| **Monitoramento** | *Monitoramento* (mosaicos ao vivo), *Gravações* (abas Gravações e Marcadores) e *Eventos* |
| **Inteligência** | *Reconhecimento Facial*, *Placas*, *Veículos*, *Fluxo e circulação* (abas Fluxo, Mapa de calor e Movimentação) e *Relatórios* |

**Idioma.** A interface abre em **português** e também existe em **inglês e espanhol**. Escolha na tela de entrada (caixa abaixo de
*Esqueci minha senha*) ou em *Minha conta → Idioma*; a escolha fica guardada no computador. Datas e números seguem o
idioma escolhido. Nomes cadastrados (câmeras, pessoas, placas) não são traduzidos.

Telas com várias abas no alto (por exemplo *Gravações · Marcadores*) reúnem assuntos parecidos: a aba troca a tela
sem abrir outra.

## Painel geral

Câmeras ativas, eventos do dia, alertas pendentes, tempo médio de resposta, pessoas e veículos do dia,
câmeras ao vivo, alertas inteligentes, movimentação por hora, mapa de calor e identificação (rostos e
placas). Cada operador só vê as câmeras e eventos do seu acesso.

Primeira tela do menu. Atualiza sozinha (intervalo definido pelo administrador, de 5 s a 5 min) e quando chega um evento.

- **Indicadores** (o administrador escolhe quais aparecem e a ordem): câmeras ativas, câmeras offline, eventos de hoje, alarmes pendentes, movimentações e veículos. Cada um mostra a variação contra ontem no mesmo horário e os últimos 7 dias.
  - *Movimentações* e *veículos* vêm do registro de atividade da IA, por isso só contam câmeras com análise ligada.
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

## Sair e fechar

No alto, à direita: **Logoff** sai da conta e volta à tela de entrada, para entrar com outro usuário; o botão de **desligar**
fecha todas as janelas do Vision IA naquele computador (aparece no programa instalado, não no navegador). Fechar não para
a gravação, que é feita no servidor. Quem entrou com *Manter conectado neste computador* continua com a conta aberta ao
abrir o programa de novo; os outros precisam entrar outra vez.

## Monitoramento

Mosaicos de 1, 4, 6, 8, 9, 10, 13, 16, 25 e 36 câmeras, mosaicos próprios, favoritos, tour, HD/SD por
quadro, PTZ, janelas extras para outros monitores. Clique duplo amplia; botão direito abre as ações.

## Linha do tempo no mosaico e marcadores

Cada quadro do **Monitoramento** tem a sua própria linha do tempo, sem abrir outra tela. Passe o mouse sobre a
câmera e clique em **Linha do tempo**: os controles aparecem na parte de baixo do próprio quadro, e os outros
quadros continuam ao vivo (cada câmera pode estar em um horário diferente). Ela só abre por esse botão; clicar
de novo nele fecha. Ao abrir, a barra mostra o dia inteiro e a reprodução começa na primeira gravação a partir das 0h;
escolher outra data também começa às 0h desse dia. Câmera sem gravação de hoje continua ao vivo, com um aviso.

- **Controles:** reproduzir/pausar (também a barra de espaço), voltar e avançar 10 s, data e hora, velocidades
  0,5x, 1x, 2x, 4x e 8x (só na reprodução; ao vivo é sempre 1x), **Voltar ao vivo** e o indicador **AO VIVO** / **GRAVAÇÃO** / **SEM SINAL**.
- **Linha do tempo:** horas, trechos gravados (azul), períodos sem gravação (faixa escura), eventos (pontos
  vermelhos, amarelos e cinza por prioridade) e marcadores (bandeiras amarelas). Clique ou arraste para escolher o
  horário, arraste a régua de cima para andar no tempo, use a roda do mouse (ou **+ / −**) para mudar o zoom
  (10 min, 1 h, 6 h, 24 h). Clicar num evento abre a gravação 5 s antes dele.
- **Minimizar** deixa só uma barra fina; **tela cheia** amplia o quadro. Ampliar o quadro com duplo clique ou
  trocar o formato do mosaico mantém a reprodução.
- **Origem:** se a câmera também está num DVR/NVR, o botão **Origem** alterna entre as gravações do Vision IA e as
  do gravador. As velocidades valem para as duas (veja *Gravações do DVR/NVR* abaixo).
- **Carregamento sob demanda:** só o trecho pedido é carregado (por dia na linha do tempo, por arquivo de 5 min no
  vídeo); o próximo trecho é preparado antes do fim do atual. Se a conexão cair, o sistema tenta de novo sozinho.
  Quando a gravação chega ao presente, o quadro volta ao vivo sozinho. Em períodos sem gravação, o sistema avisa e
  pula para a próxima gravação.
- **Precisão:** o horário de cada arquivo vem do relógio do servidor no momento em que o gravador abre o arquivo;
  a imagem exibida pode diferir 1 a 2 segundos (um intervalo de quadros-chave da câmera) do horário pedido.

**Marcadores.** O botão **Marcador** guarda o instante exato (ou o instante atual, se o quadro está ao vivo) com
título, categoria, descrição, operador e data de criação. Por padrão a gravação marcada **não é apagada** pela
limpeza automática (retenção e espaço em disco só a removem por último, se o disco encher). A aba **Marcadores** (em *Gravações*)
lista tudo com filtros por câmera, período, categoria, operador e texto; **Abrir no mosaico** coloca a câmera num
quadro e começa a reprodução no horário salvo. Cada operador edita e exclui os seus; quem tem a permissão
*markers.manage* (supervisores e administradores) mexe nos de todos. Criação, alteração e exclusão ficam na auditoria.

## Gravações

A tela abre sem câmera: escolha uma ou mais em **Câmeras** e clique em **Pesquisar**. Ao sair dela, tudo volta ao início.

- **Filtros:** uma ou várias câmeras (até 16), data, horário inicial/final e origem (servidor Vision IA ou DVR/NVR).
  O "armazenamento local" é o disco do servidor: as estações Cliente nunca leem discos nem o banco diretamente.
- **Linha do tempo de 24 h** (uma faixa por câmera): azul = gravação, verde = movimento, vermelho = alarmes/eventos, roxo = marcadores.
  Roda do mouse (ou +/−) aproxima até 20 s; arrastar a régua desloca; arrastar o indicador busca o horário; campo "Ir para" aceita horas, minutos e segundos.
  Os botões **[ Início** e **Fim ]** marcam o trecho que será exportado.
- **Player:** reproduzir/pausar (espaço), ±10 s (setas), quadro a quadro (Shift + setas), 0,25x a 16x, captura de imagem, tela cheia, áudio do quadro selecionado, data/hora sobre o vídeo, grades de 1/4/9/16 câmeras sincronizadas pelo mesmo relógio.
  Se uma câmera não tem gravação no instante, o quadro diz isso e oferece "Ir para a próxima".
  Gravações H.265 são convertidas para H.264 em fluxo (veja a seção própria); nesse caso 8x/16x podem travar e, ao avançar quadro a quadro, a conversão recomeça do ponto pedido.
- **Busca inteligente:** movimento, pessoas, veículos, reconhecimento facial, placas (LPR), eventos de analíticos e alarmes, consultando os eventos realmente armazenados. **Movimento, pessoas e veículos vêm do registro de atividade da IA (blocos de 10 s), que só existe para câmeras com análise ligada.** Os resultados viram a faixa "Momentos importantes" (miniatura, câmera, data/hora, tipo); clicar leva ao instante.
- **Exportação de evidências:** MP4 (uma ou várias câmeras; várias saem num ZIP com `manifesto.txt` e SHA-256) ou JPG, com data, hora e nome da câmera gravados na imagem.
  Permissões: `recordings.export` (vídeo), `snapshots.export` (imagem), `exports.history` (ver o histórico de todos; sem ela cada um vê só o seu). Cada exportação fica no histórico e na auditoria.
- DVR/NVR: todas as velocidades, sem quadro a quadro; exportação limitada a 30 minutos (o aparelho envia em tempo real).

### Gravações em H.265 que não abrem no computador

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

### Gravações do DVR/NVR (Intelbras NVD, Hikvision)

Em **Gravações**, escolha a câmera e, em "Gravações de", o **Gravador**. Funciona para:

- câmeras importadas em **Câmeras → Gravadores → Adicionar DVR/NVR**;
- câmeras cadastradas direto pelo endereço RTSP do gravador (Intelbras/Dahua
  `rtsp://usuário:senha@IP:554/cam/realmonitor?channel=N...`, Hikvision `/Streaming/Channels/N01`):
  o Vision IA reconhece o aparelho e o canal pelo próprio endereço.

A lista dos trechos gravados vem da API HTTP do gravador (CGI ou, nos firmwares Intelbras com o CGI
desligado, a mesma API da página web do aparelho). O vídeo vem pelo RTSP. Se a lista não puder ser lida
(porta HTTP diferente, API bloqueada), aparece o aviso e ainda dá para **clicar no horário** na linha do tempo
para assistir e exportar.

**Velocidade.** Acima de 1x, o Vision IA pede ao gravador que envie o vídeo acelerado e confere, pelo relógio do próprio
vídeo, se ele obedeceu (cerca de 4 segundos). Se o aparelho não souber acelerar, aparece um aviso e a imagem avança aos
saltos: cada salto é um pedido novo ao gravador, e o intervalo entre as imagens depende do tempo que ele leva para
responder. A câmera lenta não depende do aparelho.

Se nada abrir: confira usuário e senha (os mesmos do ao vivo), a porta RTSP (554) e se o relógio do
gravador está certo (as gravações são pedidas pelo horário do aparelho).

## Eventos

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

## Reconhecimento facial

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

## Placas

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

## Veículos

- *Veículos* (menu Inteligência) lista passagens com foto, placa, marca, modelo, geração, cor, categoria e confiança, com filtros por marca, modelo, cor, categoria, placa, câmera e período. Clique no veículo para ver a cena, o recorte, a origem de cada dado, o histórico da placa e a gravação.
- A aba *Ajustes de veículos* (administradores) liga/desliga o módulo, escolhe câmeras, limiares, retenção, consulta externa e modelos de IA; mostra fila, latência, falhas e uso de CPU/RAM/GPU.
- Marca/modelo/geração só aparecem após instalar um **pacote de modelo**; sem ele ficam "não identificado". Cor e categoria funcionam sem modelo.
- Divergência entre cadastro e imagem vira alerta de **conferência**, não acusação.
- Detalhes, formato do pacote, LGPD e limites: [VISION_VEHICLE.md](VISION_VEHICLE.md).

## Fluxo e circulação

**Fluxo.** Relatório de entradas e saídas (linhas virtuais) por hora, dia, semana ou mês, por câmera, com pico,
saldo e gráfico; exporta em PDF, Excel e CSV.

**Mapa de calor.** Mapa de **circulação** (por onde as pessoas passam) ou de **permanência** (onde ficam paradas), por
período, com **comparação** lado a lado com outro período, total de pessoas e permanência média.

**Movimentação.** Pessoas e veículos por hora, a partir das câmeras com análise ligada.

## Relatórios

Eventos, leituras de placa, entradas/saídas, fluxo, disponibilidade das câmeras, resumo gerencial,
correções de placa e auditoria, por período, em **PDF, Excel (.xlsx) ou CSV**. Toda exportação fica
registrada na auditoria.

## Interface simples do operador

O perfil **Operador de CFTV** abre numa tela enxuta, feita para vigiar e atender:

- **Menu:** Monitoramento, Eventos, Gravações, Marcadores, **Placas** ( capturas de placas,
  listas e entradas e saídas) e **Faces** (reconhecimento facial: monitoramento, histórico, cadastro de pessoas e
  coleções, identificação 1:N e busca forense). Placas e Faces só aparecem quando o módulo está licenciado. *Minha
  conta* (trocar a senha) abre clicando no nome, no alto. Não aparecem o Painel geral, Veículos, Fluxo e circulação,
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
- **Encerrar todos** tira da lista, de uma vez, todos os alertas abertos ou só os de câmera sem sinal. Eles continuam no
  histórico. Alerta que chega depois de abrir a pergunta não é encerrado.
- **Engrenagem do painel** (*Alertas e sons*): aviso, pop-up e som de cada tipo de alerta, neste computador.
- **Barra do mosaico** sem a opção técnica *Vídeo direto*. Formatos de mosaico, *Criar mosaico* (desenhar um formato
  próprio), favoritos, tour, PTZ, *Nova janela* e *Tela cheia* continuam. Cada operador vê só os mosaicos que criou.
- **Em tela cheia** os alertas continuam aparecendo sobre o mosaico.

Quem escolhe a interface de cada pessoa é o administrador (veja *Usuários e perfis* no
[guia de administração](ADMINISTRACAO.md)).
