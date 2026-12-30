# Guia de administração

Configuração do Vision IA: câmeras, regras, usuários, licença e servidor. O uso diário (mosaicos, gravações, eventos,
placas, rostos) está no [guia de operação](OPERACAO.md); a instalação, em [INSTALACAO.md](INSTALACAO.md).

| Menu | O que tem |
|---|---|
| **Câmeras** | *Câmeras* (abas Câmeras, Gravadores e Saúde das câmeras) e *Cercas e analíticos* |
| **Administração** | *Usuários e auditoria*, *Unidades*, *Licença* e *Servidor* (abas Servidor, Manutenção e Configurações) |
| **Suporte** | *Minha conta*, *Ajuda* e *Sobre* |

O menu esconde o que o perfil não pode usar, mas a proteção de verdade são as permissões, conferidas no servidor.

## Câmeras, unidades e locais

- **Câmeras**: cadastro com IP, usuário e senha (o endereço RTSP é detectado), busca na rede e importação de todas as
  câmeras de um DVR/NVR na aba *Gravadores*. Cada câmera tem unidade, prédio, pavimento, setor, área, finalidade,
  localização e observações; o setor limita o acesso de operadores e entra nas regras de placas.
- **Webcam USB**: fabricante *Webcam USB (ligada neste servidor)*. A lista mostra as webcams ligadas no computador do
  servidor (só Windows) e as resoluções de cada uma. Um programa de cada vez usa a webcam: feche Teams, Zoom e Câmera do
  Windows. Se aparecer *acesso bloqueado*, libere em *Configurações do Windows → Privacidade → Câmera* (inclusive para
  aplicativos da área de trabalho). Sem som, até 15 quadros por segundo; a conversão para H.264 usa o processador, então
  prefira 720p. A webcam não pode ser transferida para outro servidor pela Central.
- **Saúde das câmeras**: latência e disponibilidade (%) de cada câmera, o motivo quando está sem sinal e as
  reconexões da última hora (quantas e por quê). Muitas reconexões com a câmera ligada: veja o motivo. *Limite de conexões*:
  feche outros programas que usam a câmera ou o DVR, ou deixe só o fluxo principal. *Tempo esgotado* ou *encerrou a
  conexão*: confira cabo, Wi-Fi, fonte e a banda da rede.
- **Unidades** (*Administração → Unidades*): locais e prédios (matriz, filial, condomínio…).

## Cercas e analíticos

Menu **Cercas e analíticos**. Em cima, as categorias: *Cercas virtuais*, *Linhas e contagem* (Vision Flow), *Placas* (Vision LPR), *Rostos* (Vision Face) e *Detecção geral*. À esquerda, as câmeras (busca, filtro ligadas/desligadas e interruptor). No centro, a imagem da câmera (atualiza sozinha enquanto *Ao vivo* está marcado) onde se desenha. À direita, os parâmetros. Embaixo, **Regras ativas** (todas as câmeras) e **Histórico de disparos**.

Na imagem ao vivo, *Mostrar analíticos* traz **No local agora** (quantas pessoas e veículos a câmera vê neste momento), a
quantidade dentro de cada área e, nas linhas de contagem, quantos entraram e saíram hoje. Sem linha, ninguém é somado na
tela. Pessoa escondida atrás de outra não é vista pela câmera e não entra no número.

- **Desenhar:** *+ Área* e clique nos cantos (Enter, duplo clique ou clique no primeiro ponto fecha; Backspace ou botão direito desfaz o último ponto; Esc cancela). *+ Linha*: dois cliques. Depois é só **arrastar** os pontos, **arrastar o corpo** para mover, **duplo clique na borda** para criar um ponto e **Alt+clique** num ponto para apagá-lo. Uma câmera pode ter várias áreas e linhas (até 60 regras).
- **Parâmetros de cada regra:** nome, ativa/desativada, tipo (intrusão, permanência com segundos, lotação com limite; linha com sentido, contar e/ou alertar), tipos de objeto, sensibilidade (confiança mínima própria da regra), horário (inclusive passando da meia-noite) e dias da semana, prioridade do alerta e se aparece pop-up nas estações. Todo disparo é gravado em Eventos com foto.
- **Duplicar** (na mesma câmera) e **Copiar para outras câmeras** (as coordenadas são relativas à imagem, valem em qualquer resolução; confira o enquadramento). **Exportar/Importar** regras da câmera em arquivo JSON (acrescentar ou substituir); o servidor revalida tudo ao importar.
- **Regras ativas:** tabela de todas as câmeras com busca e filtros; selecione várias para **ligar, desligar, excluir ou copiar** de uma vez. Mostra, com dados reais, os alertas das últimas 24 h, quantos objetos estão dentro da área agora e as entradas/saídas das linhas.
- **Histórico de disparos:** foto, regra, câmera, data/hora e prioridade, com botão para abrir a **gravação** daquele momento. Filtros por câmera, regra, tipo e período.
- **Tudo é gravado no servidor** e vale para todas as estações. Se duas pessoas editam a mesma câmera, a segunda a salvar recebe um aviso em vez de sobrescrever a primeira; quando outra estação salva, a tela aberta se atualiza sozinha (ou avisa, se você tiver alterações pendentes).
- **Licenciamento:** áreas fazem parte do núcleo; linhas exigem *Vision Flow*, placas *Vision LPR* e rostos *Vision Face*. Categoria sem licença aparece com cadeado e o servidor recusa a gravação.
- Ações em lote, cópia, importação e exportação ficam na auditoria.

## Usuários e perfis

| Perfil | Pode |
|---|---|
| Superadministrador | Tudo, inclusive empresas, licença, backup e configurações do servidor |
| Administrador da empresa | Tudo dentro da própria empresa (câmeras, usuários, analíticos, LGPD, relatórios) |
| Supervisor de segurança | Operação completa, regras de LPR, exportação, atribuir ocorrências |
| Operador de CFTV | Ao vivo, reprodução, PTZ, atender ocorrências, revisar leituras de placa |
| Analista | Relatórios, fluxo, mapa de calor, eventos (sem ao vivo) |
| Auditor | Auditoria, relatórios, licença, usuários (somente leitura) |
| Somente leitura | Painel, ao vivo e eventos |

A matriz completa aparece em *Administração → Usuários e auditoria* → "Ver o que cada perfil pode fazer". Além do perfil, cada
usuário pode ter o acesso às câmeras limitado por **câmeras**, **setores** ou **unidades**.

### Perfis próprios e permissões individuais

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

### Interface simples do operador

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

### Senhas e acesso

- Mínimo de 8 caracteres, com letras e números; não pode conter o nome do usuário nem ser uma senha
  comum. Senhas guardadas com scrypt (nunca em texto).
- 5 senhas erradas em 10 minutos bloqueiam o usuário (e o IP) por 5 minutos.
- **Verificação em duas etapas (MFA)**: em Minha conta, com qualquer aplicativo autenticador
  (TOTP). Gera 8 códigos de recuperação de uso único.
- Sessões: 12 horas (30 dias com "manter conectado"); o usuário vê e encerra as suas sessões em
  Minha conta; o administrador pode encerrar as de outros. Desativar um usuário encerra as sessões.
- **Esqueci a senha**: o administrador escolhe outra em Usuários → Definir senha. A pessoa entra direto com ela; a
  troca no primeiro acesso só é pedida se o administrador marcar essa opção. Se o único administrador perder o acesso, no próprio servidor use o atalho
  **Redefinir senha de usuário do Vision IA** (menu Iniciar) ou `vision_ia.py --redefinir-senha admin`.
  Esse atalho gera uma senha temporária, que vale para um acesso, desliga o MFA do usuário e encerra as sessões dele.

## Licença

Menu *Administração → Licença*. Sem licença a instalação funciona 30 dias em avaliação (todos os módulos,
até 16 câmeras e 10 usuários).

1. Copie o **código da instalação** (`VIA-XXXX-XXXX-XXXX`) e envie ao fornecedor.
2. Instale o arquivo `.vlic` recebido. A licença é verificada **sem internet** (assinatura digital).
3. Módulos: **CORE** (câmeras, monitoramento, eventos, usuários, relatórios), **FACE**, **LPR**,
   **FLOW** (contagem/fluxo) e **HEATMAP**. Módulo não licenciado aparece no menu como "não
   contratado" e a API responde 402.
4. Vencida a licença, há 7 dias de carência com aviso; depois os módulos param (o CORE continua
   mostrando as câmeras ao vivo, mas não permite alterar cadastros).

## Servidor: hardware, aceleração e fotos

**Hardware.** Em *Administração → Servidor* aparecem processador, memória, placas de vídeo, versão do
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
alta têm 3x o limite; a primeira foto de cada placa no dia não conta no limite; cadastro de rosto e capturas manuais não são limitados). O painel mostra gravadas, descartadas
pela política e o volume por hora e por origem. Alterações do limite e testes de hardware ficam na auditoria.

## Saúde do servidor

- *Administração → Servidor*: CPU, memória, disco, GPU, temperatura, câmeras online, fila e atraso da IA,
  tempo de resposta da API, com histórico.
- *Câmeras → Saúde das câmeras*: saúde, latência e disponibilidade (%) de cada câmera nos últimos 7 dias.
- O próprio servidor gera alertas de disco quase cheio, sobrecarga, atraso da IA e câmera sem sinal.
- `/metrics` no formato Prometheus (token `VISIONIA_METRICS_TOKEN` ou sessão com acesso a servidores);
  o `docker-compose.yml` traz Prometheus, regras de alerta e um painel do Grafana prontos.

## Manutenção do servidor

Tudo roda na rede local, sem nuvem. Ficam em **Administração → Servidor**: a aba *Servidor* (leitura, perfis com
`servers.view`) e a aba *Manutenção* (somente o superadministrador).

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
limite, *gravações acima do limite* — sinal de que o disco pode encher.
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

**Atualização offline assinada.** O fornecedor gera um pacote `.vupd` (guia interno do fornecedor). Em *Manutenção*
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

## Backup e restauração

- Automático todos os dias às 03:30, guardando os 14 mais recentes em `<dados>/backups/`.
- Manual: *Administração → Servidor → Manutenção* → "Fazer backup agora" (com "Testar a restauração em seguida", marcado por padrão),
  ou `vision_ia.py --backup`.
- O backup contém o banco, a chave de cifra (`secret.key`), a licença, as configurações e os cadastros
  faciais e o certificado HTTPS próprio (a chave dele vai cifrada). **Não contém as gravações** (copie a
  pasta `recordings` à parte, se precisar).
- **Testar restauração** (ao lado de cada backup) restaura numa pasta temporária e confere se o backup
  volta inteiro; o backup automático faz esse teste uma vez por semana.
- **Guarde os backups fora do servidor**: sem o `secret.key`, as senhas das câmeras gravadas no banco
  não podem ser lidas.
- Restaurar: no Windows, atalho **Restaurar backup do Vision IA** (para o serviço, restaura e inicia de
  novo); em outros casos, com o serviço parado, `vision_ia.py --restaurar ARQUIVO.zip`. O banco atual é
  guardado como `vms.antes-da-restauracao_<data>.db`.
- Docker: `docker compose run --rm vision-ia python vision_ia.py --backup` e, com o serviço parado,
  `docker compose run --rm -v "$PWD:/restaurar" vision-ia python vision_ia.py --restaurar /restaurar/ARQUIVO.zip`.

## Auditoria

*Administração → Usuários e auditoria → Auditoria* registra login (com sucesso e falha), logout, troca de senha, MFA, criação/alteração/
remoção de usuários, câmeras, gravadores, pessoas, placas, regras, licença, exportações de vídeo e de
relatórios, backups e ações nas ocorrências, com usuário, IP, data e detalhes. A auditoria também pode
ser exportada em Relatórios.

## Várias empresas na mesma instalação (opcional)

Por padrão o Vision IA atende **uma empresa** e o menu mostra *Unidades*. Para um mesmo servidor atender várias
empresas (por exemplo, uma empresa de monitoramento com vários clientes), ligue `VMS_MULTIEMPRESA=1` (veja
[INSTALACAO.md](INSTALACAO.md#configuração-variáveis)): *Unidades* dá lugar a *Clientes*, e cada empresa passa a ter
as suas câmeras, gravadores, pessoas, placas, regras, eventos e usuários, sem enxergar os dados das outras (a API filtra
tudo pelo usuário; os testes automatizados conferem isso). O superadministrador troca a empresa em uso no seletor do
topo da tela.

**Contratos.** Cada cliente tem contrato com plano, valor, ativação e vencimento, câmeras
contratadas, servidores autorizados, limite de armazenamento, retenção, módulos de IA, responsável e contato.
Ampliar de 32 para 64 câmeras ou contratar um módulo novo é abrir o contrato, alterar e salvar: vale na hora, sem
reinstalar, e fica no histórico do cliente (quem, quando, valores antes e depois). Os limites do contrato nunca passam do
que a **licença da instalação** (arquivo .vlic assinado pelo fornecedor) permite: a **soma** das câmeras (e das câmeras
com IA) contratadas por todos os clientes também não passa da licença, e módulos fora da licença não podem ser
contratados. Ao salvar um contrato que estouraria, a tela diz quanto ainda está disponível para aquele cliente; o
painel *Distribuição entre os clientes* (Licença) mostra licença, distribuídas e livres. Para ir além, o
fornecedor emite uma licença ampliada, que se instala em *Licença* também sem reinstalar.

**Situações.** *Ativo*; *carência* (7 dias após o vencimento); *vencido* (cadastros bloqueados até renovar; gravação e
imagem ao vivo continuam); *suspenso* e *cancelado* (os usuários do cliente perdem o acesso na hora e as sessões
são encerradas; o servidor continua gravando). Reativar libera de novo.

**Integridade.** Os campos do contrato são assinados com a chave secreta do servidor. Se o banco for alterado fora do
sistema, a assinatura não confere: o cliente fica *inconsistente*, os cadastros dele são bloqueados e o aviso aparece
para o administrador.
