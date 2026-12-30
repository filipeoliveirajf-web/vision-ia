# Notas da versão

## 2.0.13 — dezembro de 2026

Atualiza por cima da versão instalada, mantendo câmeras, gravações e usuários. **Atualize também o Cliente:** o botão de
desligar depende dele.

- **Gravações começa sempre do início.** A tela abre sem câmera escolhida e, ao sair dela, volta ao ponto inicial: os
  vídeos param e a próxima visita começa limpa. Quem chega por um alerta, uma placa ou um rosto continua caindo direto na
  câmera e no momento certos.
- **Botão de desligar fecha o programa.** Fecha todas as janelas do Vision IA naquele computador, com uma confirmação
  antes. As câmeras continuam gravando no servidor. Também aparece na tela de entrada.
- **Botão Logoff.** Sai da conta e volta à tela de entrada, para entrar com outro usuário. As janelas extras da conta
  anterior fecham junto.

## 2.0.12 — dezembro de 2026

Atualiza por cima da versão instalada, mantendo câmeras, gravações e usuários.

- **Nome no Gerenciador de Tarefas.** Os processos que recebem e gravam o vídeo das câmeras aparecem como **Vision IA –
  Vídeo**, em vez de *ffmpeg.exe*. São vários de propósito: cada câmera tem o seu, e o problema de uma não para as outras.
  Não os finalize por ali. Na aba *Detalhes* o arquivo continua se chamando `ffmpeg.exe`.

## 2.0.11 — dezembro de 2026

Atualiza por cima da versão instalada, mantendo câmeras, gravações e usuários.

- **Velocidade na linha do tempo.** O seletor voltava sozinho para 1x com a lista aberta, ficava bloqueado nas gravações do
  DVR/NVR e sumia nos quadros pequenos. Agora funciona nos três casos: 0,5x, 1x, 2x, 4x e 8x no mosaico e de 0,25x a 16x em
  *Gravações*.
- **Gravações do DVR/NVR em outra velocidade.** O Vision IA pede a velocidade ao próprio gravador. Se o aparelho não souber
  acelerar, o sistema avisa e a imagem avança aos saltos, no ritmo escolhido.
- **A linha do tempo começa sempre às 0h.** Ao abrir, a barra mostra o dia inteiro e a reprodução começa na primeira
  gravação a partir da meia-noite. Escolher outra data também começa às 0h desse dia. **Voltar ao vivo** continua no lugar.
- **Marcadores no menu do operador.** A lista de momentos marcados fica na barra lateral da interface simples, com
  **Abrir no mosaico**.
- **Câmeras que ficavam conectando e caindo.** Corrigidas quatro causas:
  - câmera que anuncia som e não envia: a gravação não era criada e a conexão acabava caindo. Agora grava sem som;
  - câmera com quadros-chave espaçados (H.264+/H.265+): a tela desistia antes de a imagem chegar e recomeçava do zero;
  - aparelho que recusa ou derruba a segunda conexão: depois de três quedas seguidas do fluxo extra, o sistema usa o
    principal e tenta o extra de novo em 5 minutos;
  - reconexão rápida (até 15 segundos) não aparece mais como *sem sinal*.
- **Câmeras → Saúde das câmeras** mostra as reconexões da última hora e o motivo da última. Senha errada, rede ruim e
  limite de conexões do aparelho continuam dependendo de ajuste no local, e agora dá para ver qual é o caso.

## 2.0.10 — dezembro de 2026

Atualiza por cima da versão instalada, mantendo câmeras, gravações e usuários.

- **Encerrar todos os alertas de uma vez**, no painel ao lado do mosaico e na tela Eventos: todos ou só os de câmera sem
  sinal. Eles continuam no histórico, com o nome de quem encerrou.
- **Câmera sem sinal não enche mais a lista.** Cada câmera tem no máximo um alerta novo aberto, que se encerra sozinho quando
  o sinal volta. Alerta que alguém já começou a atender fica como está.
- **Alertas e sons por tipo.** Para cada tipo (placa bloqueada, suspeita, liberada ou sem cadastro; pessoa bloqueada,
  suspeita ou liberada; cercas; câmera sem sinal…) dá para ligar ou desligar o aviso no canto, o pop-up e o som. O operador abre os ajustes
  pela engrenagem do painel de alertas. Vale para cada computador.
- **Placa sem cadastro não avisa nem toca.** Só bloqueadas, suspeitas, liberadas e as não autorizadas por regra. Câmera sem
  sinal avisa na tela, sem som. As leituras continuam todas na tela Placas.
- **Oito sons à escolha**, com botão para ouvir: sirene, sirene de dois tons, alarme rápido, buzina, bipe duplo,
  campainha, sino e aviso suave. Alerta mais grave toca mesmo logo depois de outro.
- As listas de placas agora se chamam **Liberada, Suspeita e Bloqueada** (antes Permitida, Monitorada e Bloqueada). Os
  cadastros não mudam.

## 2.0.9 — dezembro de 2026

Atualiza por cima da versão instalada, mantendo câmeras, gravações e usuários.

- **Analíticos na tela: quantos estão no local agora.** O número ao lado de cada pessoa (*#84*) era um código interno e
  parecia uma contagem; saiu. Cada quadro mostra embaixo **No local agora: 4 pessoas**, que sobe e desce conforme as
  pessoas entram e saem da imagem, e cada área mostra quantas estão dentro dela. Quem passou só é somado se houver uma
  **linha de contagem**: ela mostra quantos entraram e saíram hoje. Quem passa rápido é marcado já na primeira análise.
- **Linha do tempo mais baixa no mosaico.** Ocupa 60 pixels em vez de 96, com os horários dentro da barra, e sobra mais
  espaço para a imagem.
- **Categorias do cadastro de rosto: Liberado, Suspeito e Bloqueado.** No lugar de Conhecido, VIP e Atenção. *Suspeito* e
  *Bloqueado* geram alerta de prioridade alta. Quem era Conhecido aparece como Liberado e quem estava em Atenção, como
  Bloqueado; confira esses cadastros. Quem era VIP continua assim até alguém trocar.
- **Um registro por carro na lista de placas.** O farol fazia a mesma placa ser lida de dois jeitos em segundos (como
  GUM2720 e GLW2720), e cada um virava uma linha. Agora leituras com até 2 caracteres diferentes, na mesma câmera e em até
  10 segundos, ficam numa linha só, com a mais forte; a outra aparece embaixo (*Também lida como*) e a busca a encontra.
  Placa cadastrada nunca é trocada por uma parecida. Os registros antigos ficam como estão.

## 2.0.8 — dezembro de 2026

Mais versões do Windows, mosaicos do operador e mensagens mais claras. Atualiza por cima da versão instalada, mantendo câmeras,
gravações e usuários.

- **Mais versões do Windows.** O Servidor e a Central instalam do Windows 8.1 e do Server 2012 R2 em diante; o Cliente, do
  Windows 8 e do Server 2012 em diante. No 8.1 e no 2012 R2 a IA usa só o processador. Ver a tabela em *Instalação*.
- **Windows Server 2016 corrigido.** O instalador aceitava esse Windows, mas o FFmpeg não abria nele: sem vídeo e sem
  gravação. A montagem agora confere todos os programas e para se algum exigir um Windows mais novo.
- **Câmeras preenchendo o quadro.** As faixas pretas ao lado da imagem saíram do mosaico. Quem preferir a proporção original
  desmarca *Preencher quadros*, embaixo das câmeras. Câmera instalada em pé mantém a proporção, para não deformar.
- **Capturas de rosto só com qualidade.** Rosto borrado, de lado, pequeno ou escuro demais para comparar não é mais salvo.
  O botão *Apagar as sem qualidade*, em *Reconhecimento Facial → Capturas*, limpa os que já estavam guardados. Quem quiser
  a foto de todo mundo que passou, mesmo ruim, liga a opção nas configurações do reconhecimento facial.
- **Costas, nuca e braço não viram captura.** Todo rosto passa por uma segunda conferência antes de ser salvo ou comparado.
- **Captura mais rápida.** Quem vinha de longe ou de lado gastava as tentativas antes de o rosto ficar visível e demorava a
  ser pego, ou nem era. Agora só rosto bom conta como tentativa. A foto aparece na tela assim que é salva.
- **Salvar as configurações do reconhecimento facial** voltou a funcionar: o botão dava erro e nada era gravado.
- **Toda placa com foto.** Num minuto com muitos carros, as placas acima do limite de fotos por minuto ficavam registradas
  sem imagem. Agora a primeira foto de cada placa no dia é sempre guardada; o limite vale só para trocar por uma melhor.
- **Criar mosaico na interface simples.** O botão que desenha um formato próprio de mosaico só aparecia na interface
  completa. Agora o operador também o tem, na barra embaixo das câmeras; cada um vê só os mosaicos que criou.
- **Montar o mosaico sem trocar câmera.** Depois de arrastar uma câmera, o duplo clique na próxima vai para o quadro vazio
  seguinte, em vez de substituir a que acabou de ser colocada.
- **Senha da câmera fora das mensagens.** Quando uma câmera caía com um erro pouco comum, o quadro *Sem sinal* mostrava o
  texto técnico com o endereço, o usuário e a senha dela. Agora aparece só o motivo em português, no visual do sistema, e
  a senha também não vai mais para o arquivo de log. O que ficou no histórico de disponibilidade é limpo na atualização.
  Se alguém de fora pode ter visto essas mensagens, troque a senha das câmeras.
- **Linha do tempo só pelo botão.** Passar o mouse sobre a câmera não abre mais a linha do tempo: ela abre e fecha no
  botão *Linha do tempo* do quadro.
- **Confirmações com a cara do programa.** As perguntas (nome do mosaico, excluir, reiniciar e as demais, no Servidor e
  na Central) deixam de usar a caixa branca do navegador, que mostrava o endereço do servidor. Escolhas como a lista de
  uma placa viram uma caixa de opções, sem digitar.
- **Registro na Central pelo IP.** O código de registro leva também o IP da Central. Se o servidor não encontra o nome do
  computador dela na rede, usa o IP, no registro e depois. Vale para códigos gerados por uma Central 2.0.8.
- **Erros do registro em português claro.** Em vez de *getaddrinfo failed*, a tela diz o que conferir e o que digitar.

## 2.0.7 — dezembro de 2026

Desinstalar ficou mais fácil. Atualiza por cima da versão instalada; o banco de dados não muda.

- **Desinstalar pelo instalador.** Aberto num computador que já tem o programa, o instalador do Servidor, do Cliente ou
  da Central pergunta se é para instalar por cima ou desinstalar. Os caminhos de antes continuam: Aplicativos do
  Windows e o atalho *Desinstalar* no menu Iniciar.
- **Cliente sem sobras.** O desinstalador do Cliente pergunta se também deve apagar a lista de servidores, as
  preferências e o acesso salvo.
- **Servidor com a janela aberta.** A desinstalação fecha a janela do programa, que antes podia deixar arquivos para trás.
- **Servidor e Central no mesmo computador.** Atualizar ou desinstalar o Servidor não encerra mais processos da Central.

## 2.0.6 — dezembro de 2026

Senha de usuário mais simples. Atualiza por cima da versão instalada; o banco de dados não muda.

- **A senha que você digita é a que vale.** Ao criar um usuário, o administrador escolhe a senha e a pessoa entra direto
  com ela. A troca no primeiro acesso só é pedida se a opção for marcada.
- **Definir senha.** Substitui o *Redefinir senha*, que só gerava senhas temporárias: agora o administrador escolhe a nova
  senha, com as opções *Mostrar senha* e *Gerar uma senha*.
- **Primeiro acesso.** Quando a troca é pedida, a tela não exige mais digitar de novo a senha usada para entrar.

## 2.0.5 — dezembro de 2026

Uma foto por pessoa nas capturas de rosto. Atualiza por cima da versão instalada.

- **Só a melhor foto de cada pessoa.** Quem aparece várias vezes na mesma câmera fica numa captura só, com a foto mais de
  frente, inteira e nítida. As fotos borradas ou de lado da mesma passagem deixam de virar capturas separadas. A captura
  mostra o período e quantas vezes a pessoa passou.
- **Tempo de junção.** Por padrão, 30 minutos sem aparecer (e no máximo um dia). Muda em *Reconhecimento Facial →
  Configurações → Juntar capturas da mesma pessoa por (min)*.
- **Limpar as que já estão salvas.** *Reconhecimento Facial → Capturas → Juntar fotos repetidas* deixa a melhor de cada
  pessoa, por câmera e período, e apaga as outras. Capturas já conferidas por um operador não são trocadas. O botão
  aparece só para o administrador.

## 2.0.4 — dezembro de 2026

Webcam USB no servidor. Atualiza por cima da versão instalada; o banco de dados não muda.

- **Webcam USB como câmera.** Em *Câmeras → Nova câmera → Webcam USB (ligada neste servidor)*, escolha a webcam e a
  resolução numa lista. Ela grava, aparece ao vivo e funciona com os analíticos, placas e rostos como as outras. Precisa
  estar ligada no computador do servidor (Windows) e fechada nos outros programas. Sem som, até 15 quadros por segundo;
  a conversão do vídeo usa o processador. Conta como uma câmera na licença.

- **Central:** corrigido um caso raro em que uma câmera transferida entre servidores podia sumir da lista da Central.

## 2.0.3 — dezembro de 2026

Foto de cada rosto que passa. Atualiza por cima da versão instalada; o banco ganha uma tabela, sem perder dados.

- **Capturas de rosto.** Toda câmera com reconhecimento facial passa a guardar a foto de cada pessoa que passa, cadastrada
  ou não, como já acontece com as placas: uma foto por passagem, a mais nítida. Na aba *Reconhecimento Facial → Capturas* dá
  para comparar a foto com o cadastro, procurar outras passagens da mesma pessoa, cadastrar a pessoa com a foto e abrir a
  gravação do momento. A busca por foto também procura nas capturas.
- **Atenção ao atualizar:** a captura vem **ligada** nas câmeras que já usam reconhecimento facial e guarda também
  pessoas não cadastradas. As fotos ficam cifradas por 30 dias (ajustável) e não vão no backup. Para desligar: *Cercas e
  analíticos → câmera*. Atualize o aviso do local e o RIPD.
- **Rosto lido no fluxo principal** da câmera, em alta resolução. Usa mais processador; desligável por câmera.
- **Correção**: a tela de modelos de veículos sugeria treinar com um conjunto de imagens restrito a pesquisa acadêmica.

## 2.0.2 — dezembro de 2026

Menus, telas e documentação mais simples. Atualiza por cima da versão instalada; o banco de dados não muda.

- **Painel do servidor com um menu só.** Sai a troca entre os ambientes *Operação* e *Servidor*. Telas parecidas
  ficam juntas, com abas no alto: *Gravações · Marcadores*; *Fluxo · Mapa de calor · Movimentação*;
  *Veículos · Ajustes de veículos*; *Câmeras · Gravadores · Saúde das câmeras*; *Usuários · Auditoria*;
  *Servidor · Manutenção · Configurações*. Nomes em português (*Painel geral*, *Placas*, *Veículos*, *Fluxo*,
  *Mapa de calor*, *Licença*). Os endereços das telas (`#/cameras`, `#/servidores`…) continuam os mesmos.
  A interface simples do operador não muda.
- **Central com o menu em grupos** (*Infraestrutura*, *Acompanhamento*, *Administração*, *Operação*): de 18 entradas
  para 12, com *Servidores · Recursos · Mapa*, *Câmeras · Distribuição · Analíticos*,
  *Alertas · Eventos · Sincronização · Auditoria* e as três telas de configuração em abas.
- **Interface em português, inglês e espanhol** (servidor e Central). O sistema abre
  em português, qualquer que seja o idioma do Windows; o idioma é escolhido na tela de entrada ou em
  *Minha conta* e fica guardado em cada computador; datas e números seguem o idioma. Os nomes cadastrados não mudam.
  O reconhecimento facial foi conferido aba por aba nos dois idiomas novos. Ainda ficam em português: os documentos,
  o relatório de impacto (RIPD) gerado pelo módulo facial, as janelas próprias do Vision IA Cliente (lista de
  servidores e tela de espera) e o Gerador de Licenças.
- **Telas com menos informação repetida.** *Servidor* mostra o essencial (uso, estações, alertas e uma linha com o
  estado dos serviços) e guarda rede, certificado, testes de hardware, fotos em disco e desempenho interno em blocos
  recolhidos; o bloco de serviços abre sozinho quando há problema. O mesmo vale para os detalhes técnicos da IA, os
  ajustes avançados de veículos e o diagnóstico de aceleração do reconhecimento facial (antes a aba *Hardware*).
  Saem as cópias: backup fica só em *Manutenção*, estações só em *Servidor* e o mapa de calor só na aba dele. Sai
  também a tela *Atalhos*, que não tinha mais entrada no menu.
- **Textos legíveis**: eventos e auditoria mostram nomes no lugar de códigos internos.
- **Correções**: a lista de modelos e a troca da chave de criptografia do reconhecimento facial não apareciam em
  *Configurações*; o relatório de tratamento (LGPD) e o RIPD informavam um prazo de guarda maior que o aplicado; o
  arquivo de log guardava a credencial temporária de vídeo do operador da Central; a avaliação gerava alerta de
  vencimento desde o primeiro dia (agora, só na última semana).
- **Documentação por público**: índice em `docs/README.md`; guia de operação (uso diário, na ordem do menu) separado
  do guia de administração (configuração). Planos, pareceres e o diário de construção foram para `docs/historico`.
- **Instalador e pacotes de atualização sem os documentos internos** (histórico, guias do fornecedor e registros
  brutos dos testes de carga).
- **Sem promessa de capacidade não medida**: o guia de instalação e o README deixam de citar números com placa de
  vídeo que nunca foram medidos e apontam para `docs/desempenho/CAPACIDADE.md`.

## 2.0.1 — dezembro de 2026

Troca do par de chaves das licenças e Gerador de Licenças com a chave embutida. Atualiza por cima da 2.0.0 e da
1.3.3, como de costume.

- **Chave das licenças trocada.** A chave privada da versão anterior não estava disponível para o fornecedor;
  a 2.0.1 confere as licenças com uma chave nova. **Licenças emitidas com a chave antiga não valem na 2.0.1**:
  peça ao fornecedor uma licença nova (o código da instalação não muda).
- **Gerador de Licenças com a chave embutida**: o Gerador entregue ao fornecedor abre pronto para emitir, sem
  arquivo `chave_privada.pem`. O Gerador continua fora dos arquivos publicados.
- O banco não muda.

## 2.0.0 — dezembro de 2026

Primeira versão publicada da arquitetura distribuída: reúne as etapas D1 a D8 (as versões 1.5.0 a 1.9.0 não foram
publicadas separadamente; o que cada uma trouxe está logo abaixo). Atualiza por cima da 1.3.3: instale o novo
servidor por cima do anterior. Sem Central, o servidor continua funcionando sozinho como antes.

### D7 e D8

Sétima etapa da arquitetura distribuída (D7): **operação central**. A Central passa a definir a configuração, as
atualizações e o acesso aos painéis dos servidores, com verificação em duas etapas obrigatória e backups cifrados.
Inclui tudo da 1.9.0, que não chegou a ser publicada. Detalhes e testes em `docs/historico/ARQUITETURA_DISTRIBUIDA.md`
(seção 7.8).

**Banco:** migrações aditivas na Central (verificação em duas etapas, configuração dos servidores, pacotes e
implantações, perfil nos servidores). O banco do servidor não muda. Sem Central, só o backup cifrado muda (abaixo).

- **Verificação em duas etapas obrigatória na Central** para administradores e "Só leitura" (operadores conforme a
  política em *Segurança*): aplicativo autenticador, cadastro no primeiro acesso, 8 códigos de recuperação, o
  administrador zera a de quem perdeu o celular.
- **Backup cifrado da Central** (`.vcbk`, senha de backup): banco, certificados e configuração. Agenda diária,
  retenção, teste de restauração e restauração pelo atalho *Restaurar backup da Vision IA Central*.
- **Backup do servidor:** com senha de backup, o banco também vai cifrado no arquivo (antes só a chave ia cifrada).
- **Configuração dos servidores** definida na Central (backup automático, exigir HTTPS, limite de fotos por
  minuto), para todos ou por instalação. Servidor desligado recebe quando voltar; a tela mostra aplicada, pendente
  ou erro, com *Reenviar*.
- **Atualizações em lote** com o pacote `.vupd` do fornecedor: piloto, tamanho do lote, prazo, verificação de cada
  servidor depois de reiniciar e **reversão** do lote quando um falha; cancelar e reverter manualmente.
- **Painel do servidor pela Central:** cada usuário da Central tem um perfil nos servidores; *Abrir painel do
  servidor* entra direto, sem senha do servidor, com esse perfil. Mudar o perfil ou bloquear o usuário corta o
  acesso em todos os servidores.
- Comandos de console da Central (nova senha do admin, restaurar backup) funcionam também com o serviço parado.
- **Bancada de carga (D8)** de 32 a 1.024 câmeras para o servidor e para a Central, com relatório de capacidade por
  computador em `docs/desempenho/CAPACIDADE.md` (seção 7.9). Só números medidos.
- **Correção:** a Central aceitava no máximo 60 servidores conectados ao mesmo tempo (o 61º ficava tentando de novo
  sem aviso). Agora são 256 por padrão, configurável em `VISIONIA_CENTRAL_MAX_SERVIDORES`, com aviso no log perto do
  limite e o motivo mostrado no painel do servidor recusado.

### Incluído da 1.9.0 (não publicada separadamente)

Sexta etapa da arquitetura distribuída (D6): **operador multi-servidor**. O operador entra na Central e acompanha
as câmeras de todos os locais num catálogo só, com o vídeo vindo direto do servidor de cada local. Inclui tudo da
1.8.0, que não chegou a ser publicada. Detalhes e testes em `docs/historico/ARQUITETURA_DISTRIBUIDA.md` (seção 7.7).

**Banco:** migração aditiva na Central (papel operador, instalações e permissões do usuário, endereço para
operadores, foto do evento). O banco do servidor não muda. Sem Central, nada muda.

- **Papel Operador na Central:** instalações que acompanha (ou todas) e permissões (gravações, eventos, busca de
  placas, busca facial). Entra na mesma página da Central e vê só *Ao vivo*, *Busca* e *Gravações*.
- **Ao vivo:** catálogo por instalação e setor, sem saber qual servidor é qual; mosaico de 1, 4, 9 ou 16 salvo por
  operador; câmera de local fora do ar aparece com o motivo.
- **Vídeo direto:** a Central emite uma credencial curta, só de leitura, por servidor; o vídeo, as fotos e as
  gravações vêm direto do servidor do local por HTTPS. A Central não repassa vídeo.
- **Busca em todos os locais:** eventos, placas e rosto (com justificativa obrigatória, registrada na Central e
  em cada servidor; a foto não é guardada). Local fora do ar aparece como não pesquisado.
- **Revogação:** bloquear, alterar ou trocar a senha de um operador corta o vídeo aberto em até 30 segundos.
- **Endereço para operadores** em *Servidores › servidor*, quando as estações chegam ao servidor por outro
  endereço (VPN, nome).
- **Vision IA Cliente:** aceita a Central na lista (`https://central:37500`), confirma o certificado dela uma vez e
  aceita os servidores dos locais só com o certificado que a Central informa.
- *Configurações* da Central mostra a impressão digital do certificado da página, para conferir no Cliente.

### Incluído da 1.8.0 (não publicada separadamente)

Quinta etapa da arquitetura distribuída (D5): **License Manager**. Uma licença só para a Central, repartida em
**cotas assinadas** entre os servidores. Inclui tudo da 1.7.0, que não chegou a ser publicada. Detalhes e testes em
`docs/historico/ARQUITETURA_DISTRIBUIDA.md` (seção 7.6).

**Banco:** migração aditiva na Central (licenças, cotas por servidor e histórico das cotas emitidas). O banco do
servidor não muda. Quem não usa Central continua com a licença própria de cada servidor, como antes.

- **Licença de central:** o fornecedor emite para o **código da Central** (`VIC1-…`, em *Licenciamento* da
  Central) com câmeras, câmeras com IA, módulos, usuários e empresas por servidor, número de servidores e
  **tolerância** (dias que um servidor funciona sem falar com a Central; padrão 30).
- **Cotas por servidor:** a Central reparte câmeras, câmeras com IA e limites por módulo entre os servidores, sem
  passar do total, e assina uma cota para cada um. O servidor confere a assinatura sem internet.
- **Central fora do ar:** os servidores seguem funcionando até o fim da tolerância; a Central renova as cotas
  sozinha quando volta.
- **Transferir e ampliar:** passar câmeras de um servidor para outro (o aumento espera a redução ser confirmada) e
  instalar uma licença maior da mesma Central, que reemite todas as cotas.
- **Alertas:** licença vencendo, cota de servidor perto do fim do prazo, cota recusada e licença adulterada.
- **Distribuição de câmeras:** servidor com a licença cheia ou bloqueada não recebe câmeras; câmera transferida
  deixa de contar na licença da origem.
- **Gerador de Licenças:** aceita o código da Central no mesmo campo do código da instalação e emite a licença de
  central (servidores e dias sem a Central). Também por `scripts/licencas.py emitir-central`.
- A chave que assina as cotas (`licenca_central.pem`) fica na pasta dos certificados da Central: inclua essa
  pasta no backup. Sem ela, a Central ganha outro código e precisa de licença nova.

### Incluído da 1.7.0 (não publicada separadamente)

Quarta etapa da arquitetura distribuída (D4): **distribuição de câmeras e tarefas de IA** entre os servidores de
uma instalação, pela Central. Inclui tudo da 1.6.0, que não chegou a ser publicada. Detalhes e testes em
`docs/historico/ARQUITETURA_DISTRIBUIDA.md` (seção 7.5).

**Banco:** migração aditiva no servidor (duas colunas em câmeras: para onde foi transferida e quando) e na Central
(catálogo de câmeras, distribuição, transferências e sugestões). Sem Central, nada muda.

- **Transferir câmera** de um servidor para outro pela Central: o destino liga a câmera com a mesma configuração
  (endereços, senha, analíticos, zonas) e só depois a origem desliga. As gravações antigas ficam na origem; a
  câmera aparece lá como "transferida para …".
- **Modos manual, assistido e automático**, com limite de câmeras por servidor, capacidade da IA medida e reserva:
  servidor fora do ar, IA parada (placa de vídeo) ou IA acima do limite fazem a Central sugerir ou transferir
  câmeras, sem passar de nenhum limite.
- **Central — telas novas:** *Mapa de infraestrutura*, *Câmeras*, *Distribuição* e *Analíticos* (tarefas de IA de
  cada câmera com ritmo, prioridade, estado e erros).
- **Placas:** leituras por segundo configuráveis em *Analíticos* da câmera (antes fixo em 2 por segundo).
- A configuração das câmeras guardada na Central fica cifrada com uma chave na pasta dos certificados: inclua essa
  pasta no backup da Central.

### Incluído da 1.6.0 (não publicada separadamente)

Terceira etapa da arquitetura distribuída (D3): **funções por servidor**. Inclui tudo da 1.5.0, que não chegou a
ser publicada. Detalhes e testes em `docs/historico/ARQUITETURA_DISTRIBUIDA.md` (seção 7.4).

**Banco e configuração:** nada muda para quem atualiza — sem escolher nada, o servidor continua completo (vídeo,
gravação e IA). As funções ficam na tabela de configurações e em três linhas novas do `vision-ia.env`.

- **Funções deste servidor** (*Manutenção*): ligar e desligar vídeo, gravação, IA neste computador e atender a IA
  de outros servidores. Um servidor sem vídeo não abre câmeras; sem gravação, as câmeras seguem ao vivo e com
  analíticos sem gravar.
- **IA em outro servidor:** um servidor de vídeo e gravação pode usar a IA de um servidor com placa de vídeo pela
  rede local (TLS 1.3 com os certificados da Central; os dois servidores registrados na mesma Central; o servidor
  de IA autoriza cada servidor de vídeo). Todos os analíticos funcionam iguais. Se o servidor de IA cair, o vídeo
  e a gravação continuam e a IA volta sozinha.
- **Instalador:** tela *Componentes* (completo, vídeo com IA em outro servidor, servidor de IA), verificação de
  requisitos e porta da IA (TCP 37510) liberada no Firewall do Windows só no servidor de IA. Instalação
  silenciosa: `/FUNCOES=completo|video|ia`, `/IAREMOTA=endereço:porta`, `/IAPORTA=37510`.

### Incluído da 1.5.0 (não publicada separadamente)

Duas primeiras etapas da arquitetura distribuída (D1 e D2): **Central de Infraestrutura** opcional, que acompanha
vários servidores Vision IA num só lugar, e **sincronização confiável** de eventos, alertas e auditoria dos
servidores para ela. Detalhes e testes em `docs/historico/ARQUITETURA_DISTRIBUIDA.md` (seção 7). A 1.4.0 não foi publicada:
tudo o que ela trazia está aqui.

**Banco:** migrações aditivas no servidor (identificador global em câmeras, eventos e auditoria; fila de saída) e
na Central. Nada é apagado nem reescrito; sem Central registrada, o servidor funciona exatamente como antes.

- **Sincronização (D2):** com o servidor registrado numa Central, cada evento, alteração de atendimento e registro
  de auditoria entra numa fila no próprio banco do servidor e sobe em ordem; só sai da fila quando a Central
  confirma que gravou. Internet ou Central fora do ar: a fila guarda (até 500 mil itens ou 30 dias) e esvazia
  sozinha quando a conexão volta, **sem duplicar nada**. Eventos de reconhecimento facial apagados pela LGPD no
  servidor são apagados também na Central.
- **Central — telas novas:** *Eventos*, *Auditoria* (dos servidores e da própria Central), *Sincronização* (fila,
  atraso, reenvios, descartes e disponibilidade de cada servidor) e *Alertas* com os alertas dos servidores. Novos
  alertas automáticos: eventos chegando com atraso e dados descartados por tempo demais sem conexão. Detalhe do
  servidor com histórico de disponibilidade (24 h, 7 e 30 dias) e quedas.

- **Servidor:** nova área *Manutenção › Central de Infraestrutura* para registrar o servidor numa Central com um
  código de uso único. A conexão sai do servidor até a Central (gRPC com certificado dos dois lados); **sem Central,
  tudo continua como antes**. Migração aditiva: cada câmera ganha um identificador global.
- **Central:** painel global, instalações, servidores (inventário, câmeras, gráficos de uso, alertas e comandos),
  recursos, alertas automáticos, histórico de operações, usuários e configurações, com banco PostgreSQL.
- **Instalador da Central para Windows** (`VisionIA-Central-Setup-1.5.0.exe`, opcional): serviço *Vision IA
  Central* com o **PostgreSQL 17 oficial** embutido (banco próprio só em 127.0.0.1, senha gerada na instalação,
  parada limpa junto com o serviço), Firewall do Windows liberado nas portas 37500 (interface) e 37501 (servidores),
  atalhos de diagnóstico e de nova senha do admin. Atualizar por cima mantém banco, certificados e servidores.
  Instruções em `docs/INSTALACAO.md` (seção 1b).

## 1.3.3 — dezembro de 2026

Correção da **Nova janela** do monitoramento na interface simples do operador. Mesmo banco e mesma configuração.

**Como atualizar:** execute `VisionIA-Servidor-Setup-1.3.3.exe` por cima da instalação (a tela vem do servidor:
as estações não precisam reinstalar o Cliente). Portas e configurações continuam as mesmas.

- **Nova janela do operador abria quebrada.** Com a interface simples, a janela extra (*Nova janela*, multitelas)
  espremia o mosaico e a lista de câmeras numa faixa de cerca de 100 pixels à esquerda e o restante da tela ficava
  vazio: a regra de largura do menu da interface simples valia também para a janela extra, que não tem menu.
  Agora a janela extra ocupa a tela inteira, com a lista de câmeras, o mosaico e a barra de formatos.
- O teste automático do Vision IA Cliente no Windows passa a abrir a *Nova janela* também com um **operador na
  interface simples** e confere que o mosaico ocupa a largura da janela.

## 1.3.2 — dezembro de 2026

Instalação mais simples em rede (porta própria do Vision IA e Firewall do Windows liberado pelo instalador) e
placas e faces no painel do operador. Mesmo banco e mesma configuração.

**Como atualizar:** execute `VisionIA-Servidor-Setup-1.3.2.exe` por cima da instalação. **As portas de quem já usa
o sistema não mudam** (continuam as do arquivo `vision-ia.env`, normalmente 8080 e 8443): as estações seguem
conectando sem reconfigurar nada. Atualize também o Vision IA Cliente (`VisionIA-Cliente-Setup-1.3.2.exe`).

- **Porta própria nas instalações novas.** O servidor passa a ser instalado na porta **37080** (acesso das estações
  e do navegador) e **37443** (HTTPS), em vez das comuns 8080 e 8443, que costumam estar em uso por outros
  programas. Se a porta estiver ocupada naquele computador, o instalador **escolhe sozinho a seguinte livre** e a
  mostra na tela de configuração e na página final. As duas ficam gravadas em `vision-ia.env` (`VMS_PORT` e
  `VMS_HTTPS_PORT`). Docker e a execução pelo código-fonte continuam em 8080/8443.
- **Firewall do Windows liberado ao instalar, em qualquer tipo de rede.** O instalador já criava a regra, mas só
  para redes *privadas* e de *domínio*; como o Windows costuma marcar a rede como *Pública* por conta própria, as
  estações não conseguiam conectar até alguém mexer no firewall. Agora a regra das portas do servidor (TCP) e a da
  busca pelos clientes (UDP 37020) valem em **todos os tipos de rede**. Na atualização, as regras antigas são
  refeitas assim.
- **Atalho "Liberar o Vision IA no Firewall do Windows"** (menu Iniciar → Vision IA): refaz as regras com as portas
  atuais de `vision-ia.env`. Use depois de trocar a porta, ou se alguém apagou as regras.
- **Quem prefere restringir:** `/FIREWALL=privadas` no instalador mantém a liberação só em redes privadas e de
  domínio; `/FIREWALL=nao` não cria regra nenhuma. A escolha fica gravada (`VISIONIA_FIREWALL=` em `vision-ia.env`)
  e é respeitada nas próximas atualizações.
- **A página final do instalador diz o que aconteceu:** porta em uso e se ela ficou liberada no firewall. O
  *Diagnóstico do Vision IA* passa a listar as regras do firewall e como o Windows classifica cada rede.
- **Vision IA Cliente.** Ao adicionar um servidor pelo endereço, a porta sugerida passa a ser a 37080. Se o
  servidor não responder nela, o Cliente tenta a 8080 (servidores instalados antes da 1.3.2), e vice-versa, e
  guarda a que funcionou. *Procurar na rede* continua informando a porta certa sozinho.
- **Placas e Faces no painel do operador.** A interface simples do operador ganha **Placas** (capturas de placas
  do Vision LPR) e **Faces** (Reconhecimento Facial). O perfil **Operador de CFTV** passa a ter cadastro de pessoas e
  coleções e a **busca forense** (foto contra o histórico de ocorrências e identificação 1:N), além do monitoramento
  de faces que já tinha. Toda busca continua exigindo justificativa e fica na auditoria; revisão de
  correspondências, configurações e LGPD do módulo continuam com o administrador. Para tirar o cadastro ou a busca
  de um operador, negue a permissão no cadastro dele. Placas e Faces só aparecem com o módulo licenciado.
- **Mosaico salvo por operador.** O mosaico de cada janela de monitoramento (formato, câmeras de cada quadro,
  desenhos e qualidade) passa a ficar **no servidor, por usuário**: o operador encontra o mesmo mosaico ao entrar
  em qualquer estação, e cada operador tem o seu. Cada janela extra (*Nova janela*, multitelas) guarda o próprio.
  A cópia local da estação continua como reserva se o servidor não responder. Ao excluir o usuário, os mosaicos dele
  são apagados.
- **Nova janela no Vision IA Cliente.** O teste automático do Cliente no Windows passa a abrir a *Nova janela* do
  monitoramento (HTTP e HTTPS) e conferir que ela entra já logada e mostra o mosaico.
- **Servidor de uma empresa só.** Quem usa o Vision IA numa empresa (e não atendendo várias) deixa de ver a gestão
  de *Clientes*: some a tela Clientes, o seletor e a empresa ao lado do nome do usuário, e o botão do ambiente
  "Cliente" passa a se chamar **Operação**. As **Unidades** (locais e prédios das câmeras) ganham tela própria em
  Infraestrutura. Nada é apagado: com mais de uma empresa cadastrada, a gestão de clientes volta a aparecer
  sozinha, e `VMS_MULTIEMPRESA=1` (ou `0`) em `vision-ia.env` força o modo.
- **Servidor.** Uma verificação periódica de câmera cancelada (câmera removida ou parada) podia rodar mais uma vez
  logo depois do cancelamento; agora não roda.

**Atenção:** a liberação vale para o **Firewall do Windows**. Antivírus com firewall próprio, ou o firewall do
roteador para acesso de fora da rede, continuam precisando de liberação manual. Liberar em redes públicas significa
que, num computador ligado direto à internet, a porta do Vision IA fica alcançável de fora: use senha forte, a
verificação em duas etapas e, se for o caso, `/FIREWALL=privadas`.

## 1.3.1 — dezembro de 2026

Versão de correção sobre a 1.3.0, depois de uma revisão de prontidão para produção (análise estática do código,
bibliotecas sem vulnerabilidades conhecidas, registros do servidor no Windows). Mesmo banco e mesma configuração.

**Como atualizar:** execute o instalador completo `VisionIA-Servidor-Setup-1.3.1.exe` por cima da instalação (a
partir de qualquer versão). Quem já está na 1.3.0 também pode usar o pacote de atualização offline (`.vupd`) gerado
pelo fornecedor. Atualize também o Vision IA Cliente das estações (`VisionIA-Cliente-Setup-1.3.1.exe`): ele passa a
abrir direto o monitoramento.

### Tela do operador

- **Interface simples para o operador.** Quem usa o perfil **Operador de CFTV** passa a ver só o que precisa para
  vigiar e atender: **Monitoramento**, **Eventos** e **Reprodução**, num menu estreito que deixa a tela para o vídeo.
  Saem da tela dele o Dashboard, os módulos de IA, os cadastros e a engrenagem de Configurações. As permissões não
  mudam: muda só o que a tela mostra.
- **Alertas ao lado do mosaico.** No Monitoramento do operador, um painel à direita lista os alertas abertos, os mais
  graves primeiro, com foto, câmera e horário. Um clique abre o atendimento; o botão do olho traz a câmera do alerta
  para o mosaico. O alerta novo entra na hora e sai quando alguém atende. O painel recolhe para dar mais espaço ao vídeo.
- **Alertas também em tela cheia.** Com o mosaico em tela cheia, o pop-up de alerta, as notificações e a janela de
  atendimento não apareciam (ficavam atrás do vídeo). Agora acompanham o mosaico. Vale para todos os perfis.
- **Quem define a interface.** Em *Usuários*, cada perfil próprio pode marcar **Interface simples do operador**, e o
  cadastro de cada usuário tem o campo **Interface** (*Conforme o perfil*, *Simples* ou *Completa*). Para devolver a
  tela antiga a um operador, escolha *Completa* no cadastro dele. Quem administra usuários, perfis, licença ou o
  servidor usa sempre a completa.
- **Alertas sonoros e pop-ups são do computador, não do operador.** As preferências de alerta continuam em
  *Configurações* e valem para a estação: o administrador entra uma vez naquele computador e ajusta.
- **Vision IA Cliente abre direto o monitoramento.** Com a estação configurada (um servidor marcado para abrir
  sozinho, ou só um servidor na lista), o atalho do Cliente abre a tela do servidor sem passar pela lista de
  servidores. A lista (adicionar, editar, remover) fica no menu Iniciar, em **Servidores do Vision IA Cliente**, e no
  botão **Servidores** da tela de espera quando o servidor não responde.

### Servidor

- **Miniaturas do Dashboard que paravam de atualizar — correção.** Com a câmera mandando um quadro-chave por segundo
  (configuração comum), o pedido de miniatura do painel, que também é de um por segundo, podia cair sempre no meio
  segundo em que o quadro-chave ainda não é usado. A miniatura ficava parada na imagem antiga por dezenas de
  segundos. Agora o pedido espera o quadro-chave ficar pronto (no máximo meio segundo).
- **O Windows não suspende mais por inatividade com o servidor no ar.** Um computador suspenso para de gravar e de
  atender as estações. Agora o servidor pede ao Windows para ficar acordado enquanto roda (aparece em *Painel do
  servidor > Serviços internos > Suspensão do Windows*). Não impede a suspensão pedida por alguém (menu Iniciar, botão
  de energia, tampa do notebook). `VMS_MANTER_ACORDADO=0` desliga.
- **IA com duas ou mais placas de vídeo — correção.** Ao trocar as placas usadas pela IA em *Desempenho da IA*, o
  detector novo podia ficar até 30 s decidindo pela lista antiga de placas: nascia num processo só (sem o isolamento
  entre placas) e os processos das placas antigas ficavam abertos sem uso. Agora a divisão é relida na hora, as
  leituras de placas acompanham a troca e os processos sem uso são encerrados. Servidores com uma placa, ou só com o
  processador, não eram afetados.
- **Registro do servidor mais limpo no Windows.** Cada conexão fechada de forma abrupta por uma estação (aba fechada,
  rede que caiu) gerava um ERROR com rastreamento no registro, sem ser defeito. Não gera mais; os erros de verdade
  continuam registrados.

## 1.3.0 — dezembro de 2026

Versão da modernização (detalhes técnicos e testes de cada parte em [historico/MODERNIZACAO.md](historico/MODERNIZACAO.md)).
Mesma interface, mesmo banco e mesma configuração: câmeras, usuários, gravações e licença continuam.

**Como atualizar:** execute o instalador completo `VisionIA-Servidor-Setup-1.3.0.exe` por cima da instalação
(a partir da 1.2.0 ou anterior). A atualização offline (`.vupd`) não serve para chegar à 1.3: esta versão troca o
Python embutido e as bibliotecas. Atualize também o Vision IA Cliente nas estações.

### Vídeo
- Ao vivo direto no mosaico, sem recodificar no servidor (menos processador, menos atraso).
- Uma conexão só por fluxo de cada câmera (o fluxo extra também), menos carga na câmera e na rede.
- Queda de câmera percebida mais rápido; o ao vivo não trava mais ao conectar no meio do fluxo.
- Miniaturas do painel feitas do quadro-chave que o servidor já recebe, sem decodificar o vídeo das câmeras o tempo
  todo (com 6 miniaturas, de 28 % para 4 % de um núcleo do processador).
- Imagem e exportação de gravação sempre do horário pedido (antes, em casos raros, vinham de outro trecho).
- **Correção importante (Windows):** o FFmpeg do instalador não tem o codificador libx264, que o servidor usava no
  processador. Por isso, em servidores sem codificador de placa de vídeo aprovado, a conversão de câmeras H.265 para
  H.264 e a exportação com data e hora falhavam, e o teste de aceleração não gerava a amostra (a decodificação pela
  placa de vídeo nunca era aprovada). Agora o servidor usa o OpenH264 que vem no FFmpeg. Ao atualizar, rode
  *Testar aceleração agora* no Painel do servidor (ou espere o teste automático da primeira partida).
- A imagem Docker usa o mesmo FFmpeg 8.1.4 do Windows (antes, o 7.1 do Debian).

### Servidor
- Roda como **Serviço do Windows** (no lugar da tarefa agendada): inicia com o Windows, para em ordem e volta
  sozinho se cair (a 1ª volta em 1 s).
- Bem menos threads por câmera: com 128 câmeras, o servidor passou de cerca de 870 para cerca de 200 threads.
  A gravação, o ao vivo e os alertas de queda continuam iguais.
- A IA roda num processo separado: se ela cair, o ao vivo e a gravação continuam e a IA volta sozinha. Com duas
  ou mais placas de vídeo, cada placa tem o seu processo: se o driver de uma cair, as outras seguem analisando.
- Tempo até desistir de uma câmera que não responde configurável (`VMS_CAMERA_TIMEOUT_S`, padrão 10 s).
- Depois de uma queda, gravadores que sobraram são encerrados (nunca dois gravadores na mesma câmera).
- **Correção importante:** o limite de espaço das gravações (`VMS_MAX_STORAGE_GB`) e a limpeza com o disco quase
  cheio não funcionavam sem marcadores *manter* (desde a 0.13). Ao atualizar, a primeira manutenção apaga de uma vez
  as gravações acima do limite configurado (as mais antigas primeiro). O painel agora avisa se a limpeza falhar.

### IA
- Distribuição da carga entre as câmeras com prioridade por câmera; medição da capacidade do servidor; escolha das
  placas de vídeo usadas pela IA e limites por placa.
- IA no processador usa menos memória: cerca de 190 MB a menos por sessão do detector, com a mesma velocidade.
- Placas de vídeo de **qualquer fabricante** (NVIDIA, AMD, Intel) no Windows: a lista do *Desempenho da IA* usa a
  numeração do próprio DirectML e, sem escolha salva, a IA usa a placa com mais memória de vídeo (antes era a posição 0,
  que num computador com vídeo integrado podia ser o integrado). Reconhecimento facial também em placas AMD.

### Licença e segurança
- Distribuição da licença entre os clientes atendidos (câmeras e câmeras com IA por contrato).
- **HTTPS por padrão** (porta 8443) com o certificado fixado no Cliente; *Exigir HTTPS* opcional.
- Teste de restauração do backup (manual e semanal) e mapa dos dados pessoais (LGPD).
- Abrindo no Edge/Chrome sem o Cliente: o certificado do servidor é baixado no Painel do servidor (Rede) e instalado
  na estação, e o aviso de "não seguro" some. A chave nunca sai do servidor.
- Com certificado da empresa, o backup registra qual estava em uso e a restauração avisa para reinstalá-lo (a chave
  da empresa não vai no backup).
- Instaladores e programas prontos para a assinatura de código (Authenticode) assim que a empresa tiver o
  certificado de assinatura.
- **LGPD — apagamento automático novo:** cadastros de placa com validade vencida há mais de 90 dias e pedidos de
  titular encerrados há mais de 5 anos saem na limpeza diária (`VMS_PLATE_EXPIRED_RETENTION_DAYS`,
  `VMS_SUBJECT_REQUEST_RETENTION_DAYS`; `0` desliga). Ao atualizar, a primeira limpeza já apaga os que passaram do prazo.

### Instalação e suporte
- Python 3.13, FFmpeg 8.1.4 (versão estável) e bibliotecas em versões fixas, as mesmas testadas.
- `MANIFESTO.txt` na pasta do programa (versões e hashes de tudo o que foi instalado); o atalho *Diagnóstico* mostra a
  versão e confere os arquivos; o pacote de suporte leva o manifesto.
- Testado com 128 câmeras por 60 minutos (ver [desempenho](desempenho/README.md)). A capacidade de cada servidor
  (placa de vídeo de qualquer fabricante, câmeras de qualquer marca) é medida na própria instalação com o botão
  *Medir capacidade*.
