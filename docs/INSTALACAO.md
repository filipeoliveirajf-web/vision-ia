# Instalação do Vision IA

Há três formas de instalar o servidor. Os dados (banco, gravações, chaves, licença) ficam sempre numa
pasta de dados separada do programa, que é o que precisa de backup.

| Forma | Para quem | Pasta de dados |
|---|---|---|
| Instalador Windows (`VisionIA-Servidor-Setup-<versão>.exe`) | Uso normal, um servidor Windows de 64 bits (versões abaixo) | `C:\ProgramData\Vision IA` |
| Docker (`docker compose`) | Servidores Linux, ambientes com Prometheus/Grafana | volume `vision-ia-dados` (`/data` no contêiner) |
| Código-fonte (Linux/Windows com Python 3.13) | Desenvolvimento e testes | `data/` ou `VMS_DATA_DIR` |

## Versões do Windows (64 bits)

| Windows | Servidor | Central | Cliente |
|---|---|---|---|
| 11, 10, Server 2016, 2019, 2022 e 2025 | sim | sim | sim |
| 8.1 e Server 2012 R2 | sim, IA só no processador | sim | sim |
| 8 e Server 2012 | não | não | sim |
| 7, Server 2008 R2 e anteriores; qualquer um de 32 bits | não | não | não |

- **Testado de verdade** a cada versão: Windows Server 2022 e 2025. Nos outros, a montagem confere que nenhum programa do
  instalador exige uma função que falte no 8.1, mas a instalação completa não é testada neles.
- O 8, o 8.1, o Server 2012 e o 2012 R2 **não recebem mais correções de segurança** da Microsoft. Use-os só numa rede
  protegida e planeje a troca.
- No 8.1 e no 2012 R2 é preciso ter a atualização **KB2999226** (vem pelo Windows Update); o instalador avisa se faltar.
- No 8 dá para instalar de graça o 8.1, que aceita também o Servidor.

## 1. Windows (instalador)

1. Execute `VisionIA-Servidor-Setup-<versão>.exe` como administrador.
2. Defina a senha do usuário `admin` (mínimo 8 caracteres, letras e números). **Não existe senha
   padrão.** A senha só é usada para criar o primeiro usuário e é apagada do arquivo de configuração
   logo depois da primeira inicialização.
3. O serviço "Vision IA" inicia sozinho com o Windows. O atalho "Vision IA" abre o programa (janela
   própria, sem navegador).
4. Estações de operação: instale `VisionIA-Cliente-Setup-<versão>.exe`; o Cliente encontra o servidor
   na rede sozinho (porta UDP 37020) ou aceita o endereço digitado. Depois de configurada (um servidor
   marcado para abrir sozinho, ou só um na lista), o atalho do Cliente abre direto o monitoramento; a
   lista de servidores fica no menu Iniciar, em *Servidores do Vision IA Cliente*.

Instalação silenciosa: `VisionIA-Servidor-Setup-<versão>.exe /S /PASSWORD=SenhaForte2026`. Opções:
`/PORT=` (porta de acesso), `/HTTPSPORT=` (porta do HTTPS) e `/FIREWALL=todas|privadas|nao`.

### Desinstalar

Servidor, Cliente e Central têm desinstalador. Há três caminhos, todos com o mesmo resultado:

- **Configurações do Windows → Aplicativos**, escolha o programa e *Desinstalar*;
- **menu Iniciar**, na pasta do programa, atalho *Desinstalar*;
- **o próprio instalador** (a partir da 2.0.7): aberto num computador que já tem o programa, ele pergunta se é para
  instalar por cima ou desinstalar.

O programa, o serviço, os atalhos e as regras do Firewall são removidos. Os dados (gravações, cadastros, banco da
Central, lista de servidores do Cliente) só são apagados se você responder *Sim* à pergunta do desinstalador.
Em vários computadores, sem perguntas e mantendo os dados: `"C:\Program Files\Vision IA Cliente\Desinstalar.exe" /S`.

O Gerador de Licenças não é instalado: para removê-lo, apague a pasta dele, depois de guardar cópia de *Licenças
emitidas* e de `licencas-emitidas.csv`.

### Componentes: um servidor completo ou funções separadas

Na instalação nova, a tela *Componentes* pergunta o que o computador vai fazer:

- **Servidor completo** (padrão): câmeras, gravação e IA no mesmo computador — como sempre foi.
- **Servidor de vídeo e gravação, com a IA em outro servidor:** informe o endereço do servidor de IA
  (`192.168.0.20` ou `ia01:37510`), ou deixe para depois em *Manutenção › Funções deste servidor*.
- **Servidor de IA:** sem câmeras; atende a IA das câmeras de outros servidores pela porta **TCP 37510**, liberada
  no Firewall do Windows (regra "Vision IA (IA pela rede)").

Para a IA pela rede, **os dois servidores precisam estar registrados na mesma Central de Infraestrutura**
(seção 1b): a conexão usa os certificados emitidos por ela. Depois, no painel do servidor de IA, em *Manutenção ›
Funções deste servidor*, autorize o pedido de acesso do servidor de vídeo.

Antes de instalar, o instalador confere o mínimo da opção escolhida e avisa (dá para continuar mesmo assim):
memória (8 GB com IA, 4 GB sem), 4 núcleos, disco livre na pasta de dados (100 GB com gravação, 10 GB sem) e,
no servidor de IA, se há placa de vídeo. Isso não mede quantas câmeras cabem: meça depois em *Desempenho da IA ›
Medir capacidade*. O resultado fica em `C:\ProgramData\Vision IA\logs\instalacao.log`.

Instalação silenciosa: `/FUNCOES=completo|video|ia`, `/IAREMOTA=endereço:porta` (servidor de vídeo) e
`/IAPORTA=37510` (servidor de IA). **Atualizar por cima sem `/FUNCOES` mantém as funções**; com `/FUNCOES`, troca.
As funções ficam em `VMS_FUNCOES`, `VMS_IA_REMOTA` e `VMS_IA_PORTA` no `vision-ia.env`.

### Porta e Firewall do Windows

- **Instalação nova:** o servidor usa a porta própria do Vision IA, **37080**, e **37443** para o HTTPS. Se uma
  delas já estiver em uso por outro programa naquele computador, o instalador escolhe a seguinte livre. A porta
  aparece na tela de configuração (pode ser trocada) e na página final; fica em `VMS_PORT` e `VMS_HTTPS_PORT`, no
  arquivo `C:\ProgramData\Vision IA\vision-ia.env`.
- **Atualização:** as portas não mudam. Valem as do `vision-ia.env` (sem a linha, 8080 e 8443).
- **Firewall do Windows:** o instalador cria as regras "Vision IA" (TCP, as duas portas) e "Vision IA (busca na
  rede)" (UDP 37020), em **todos os tipos de rede** (privada, domínio e pública). Com `/FIREWALL=privadas` valem só
  em redes privadas e de domínio; com `/FIREWALL=nao` nenhuma regra é criada. A opção fica gravada em
  `VISIONIA_FIREWALL=` e vale nas atualizações seguintes.
- **Trocar a porta depois:** altere `VMS_PORT` (e `VMS_HTTPS_PORT`) no `vision-ia.env`, use *Reiniciar serviço do
  Vision IA* e depois *Liberar o Vision IA no Firewall do Windows* (menu Iniciar), que refaz as regras com as portas
  novas. Nas estações, o Cliente acha o servidor de novo em *Procurar na rede*.
- **Não cobre:** firewall de antivírus e o do roteador (acesso de fora da rede). O *Diagnóstico do Vision IA* lista
  as regras e como o Windows classifica cada rede.

**Atualização para a 1.3 (a partir da 1.2 ou anterior): use o instalador completo**, executado por cima da
instalação existente. Ele para o servidor, troca o programa e mantém câmeras, usuários, senhas, configuração e
gravações (tudo fica em `C:\ProgramData\Vision IA`). O que muda na 1.3:
- o servidor passa a rodar como **Serviço do Windows** (a tarefa agendada das versões anteriores é removida);
- o Python embutido passa da 3.12 para a **3.13** e as bibliotecas para as versões testadas da 1.3: por isso a
  atualização offline (`.vupd`) **não** serve para sair da 1.2 (ela não troca o Python); serve para as próximas
  versões 1.3.x;
- o FFmpeg passa a ser a versão estável **8.1.4**;
- o banco é migrado sozinho na primeira inicialização (faça um backup antes, por segurança).
Esse caminho (instalar a 1.2.0, cadastrar, gravar e atualizar por cima) é testado num Windows de verdade a cada
envio de código.

Atualização a partir da 0.11: execute o instalador novo por cima. O banco é migrado na primeira
inicialização (empresas, perfis, licença, eventos com prioridade e situação) e as senhas das
câmeras e gravadores que estavam em texto passam a ficar cifradas.

**Conferir a instalação.** Cada instalador leva o `MANIFESTO.txt` (versão, commit, componentes, bibliotecas e modelos
com o hash) e o `arquivos.sha256` (hash de cada arquivo). O atalho *Diagnóstico do Vision IA* mostra a versão e
lista arquivos faltando ou alterados; o pacote de suporte leva o `MANIFESTO.txt`.

## 1b. Central de Infraestrutura (opcional)

A Central acompanha vários servidores Vision IA num só lugar (situação, recursos, alertas, versões). **Quem tem um
servidor só não precisa dela.** Instale num computador Windows (versões na tabela acima) que fique
ligado e que os servidores dos outros locais alcancem pela rede (VPN, rede da empresa ou porta liberada no roteador).

1. Execute `VisionIA-Central-Setup-<versão>.exe` como administrador. Na página de configuração, confira o
   **endereço desta Central** (nome do computador ou IP pelo qual os servidores chegam a ele; pode ser trocado
   depois em *Configurações* da Central).
2. O instalador cria o serviço **Vision IA Central** (inicia com o Windows, conta do sistema), o banco PostgreSQL
   próprio (só aceita conexões do próprio computador) e libera no Firewall do Windows as portas **TCP 37500**
   (interface, HTTPS) e **TCP 37501** (canal dos servidores). Na primeira vez a criação do banco leva até alguns
   minutos.
3. Abra `https://localhost:37500` (atalho na Área de Trabalho). O navegador avisa que o certificado não é
   confiável: ele é da autoridade certificadora da própria Central. Entre com o usuário `admin` e a senha que está
   em `C:\ProgramData\Vision IA Central\senha-inicial.txt` (a página final do instalador mostra o arquivo); a troca
   da senha é pedida no primeiro acesso. Depois, apague o arquivo.
4. Em *Instalações*, crie a instalação (o local) e gere o **código de registro**. No servidor do local, em
   *Administração › Servidor › Manutenção › Central de Infraestrutura*, cole o código. A conexão sai do servidor até a Central: nada precisa
   ser aberto no firewall do servidor. O código leva o endereço da Central e os IPs dela: se o servidor não encontrar
   o nome na rede, usa o IP. Se nenhum servir (VPN, roteador), digite o endereço em *Endereço da Central*. Deixe o IP
   da Central fixo.

| O quê | Onde |
|---|---|
| Programa | `C:\Program Files\Vision IA Central` (Python, PostgreSQL 17 oficial para Windows, serviço) |
| Banco, certificados, configuração e logs | `C:\ProgramData\Vision IA Central` (só sistema e administradores) |
| Configuração | `central.env`: `VISIONIA_CENTRAL_PORTA` (37500), `VISIONIA_CENTRAL_PORTA_GRPC` (37501), `VISIONIA_CENTRAL_PG_PORTA` (37502, só 127.0.0.1), `VISIONIA_CENTRAL_ENDERECO`, `VISIONIA_CENTRAL_MAX_SERVIDORES` (256 servidores conectados ao mesmo tempo; a Central avisa no log ao chegar a 90%) |
| Logs | `logs\central.log`, `logs\servico.log`, `logs\postgresql.log`, `logs\instalacao.log` |

Atalhos no menu Iniciar (*Vision IA Central*): abrir a Central, reiniciar o serviço, **nova senha do admin** (gera
uma senha nova pelo console, com a Central no ar), diagnóstico (salva um relatório na Área de Trabalho) e pasta de
dados. Se uma das portas estiver ocupada, o instalador escolhe a seguinte livre.

Instalação silenciosa: `VisionIA-Central-Setup-<versão>.exe /S [/ENDERECO=central.empresa.local] [/PORTA=37500]
[/PORTAGRPC=37501] [/FIREWALL=todas|privadas|nao]`.

**Atualizar:** execute o instalador novo por cima. O serviço para (a Central fecha o banco de forma limpa), os
arquivos do programa são trocados e banco, certificados, usuários e servidores registrados continuam. **Desinstalar**
remove o serviço e as regras do firewall; os dados só são apagados se você confirmar (apagando, todos os servidores
precisam ser registrados de novo numa Central nova).

**Licença pela Central (opcional):** em *Licenciamento* da Central, copie o **código da Central**
(`VIC1-…`) e envie ao fornecedor. Instale o arquivo recebido na mesma tela e reparta câmeras e câmeras com IA entre
os servidores (*Definir cota*). Cada servidor recebe a cota pelo canal e funciona sem a Central pelo número de dias
da licença (tolerância); a Central renova as cotas sozinha. Sem licença de central, cada servidor continua com a
licença própria.

**Operadores pela Central:** em *Usuários* da Central, crie o usuário com a permissão
**Operador**, marque as instalações e o que ele pode além do ao vivo. No computador do operador, instale o **Vision
IA Cliente** e adicione a Central com o endereço `https://<central>:37500`; na primeira vez confira a impressão
digital mostrada com a de *Configurações › Certificados* da Central. O vídeo vem direto dos servidores dos locais
pela porta HTTPS deles (padrão 37443): as estações dos operadores precisam alcançar essa porta (rede da empresa ou
VPN). Se chegam por outro endereço, informe-o em *Servidores › servidor › Acesso dos operadores*.

**Verificação em duas etapas (a partir da 2.0.0):** no primeiro acesso, cada administrador cadastra o código no
aplicativo autenticador do celular (Google Authenticator, Microsoft Authenticator ou outro TOTP) e guarda os 8
códigos de recuperação. Sem isso nenhuma tela da Central abre. Quem perder o celular pede a outro administrador
*Usuários › usuário › Zerar verificação*.

**Cópia de segurança da Central:** em *Segurança*, defina a senha de backup (guarde-a fora da Central: sem ela o
backup não abre), a pasta (de preferência outro disco ou um compartilhamento) e a hora do backup diário; use
*Testar restauração* de vez em quando. Para restaurar, use o atalho **Restaurar backup da Vision IA Central** (para a Central,
pede o arquivo `.vcbk` e a senha e inicia de novo). Sem a 2.0.0, ou como cópia extra: com o serviço parado, copie a
pasta `C:\ProgramData\Vision IA Central` inteira (o banco, a chave da autoridade certificadora e a chave que assina
as cotas de licença, `licenca_central.pem`, estão nela; guarde a cópia em lugar protegido).

**Operação central (a partir da 2.0.0):** *Configuração dos servidores* define backup, HTTPS e limite de fotos de
todos os servidores (ou por instalação); *Atualizações* recebe o pacote `.vupd` do fornecedor e o aplica em lotes,
com piloto e reversão; em *Usuários*, o campo **Painel dos servidores** define com que perfil cada usuário entra
no painel de um servidor por *Servidores › servidor › Abrir painel do servidor* (o navegador precisa alcançar a
porta HTTPS do servidor, padrão 37443).

## 2. Docker

```bash
cp .env.example .env          # edite: senha do admin, token de métricas, fuso
docker compose up -d --build
docker compose logs vision-ia  # se a senha do admin ficou vazia, a senha gerada aparece aqui (uma vez)
```

Com Prometheus e Grafana:

```bash
docker compose --profile monitoramento up -d
```

- Interface: `http://SERVIDOR:8080` · Prometheus: `http://127.0.0.1:9090` (só local) ·
  Grafana: `http://SERVIDOR:3000` (usuário `admin`, senha de `GRAFANA_SENHA_ADMIN`), com o painel
  "Vision IA — servidor" já carregado.
- GPU NVIDIA: monte a imagem com `--build-arg ORT_PACKAGE="onnxruntime-gpu[cuda,cudnn]"` e descomente
  o bloco `deploy` no `docker-compose.yml` (precisa do NVIDIA Container Toolkit no hospedeiro).
- Busca automática de câmeras (ONVIF) e do servidor pelo Cliente usam multicast: em Linux, troque
  `ports` por `network_mode: host` no serviço `vision-ia`.
- Gravações em outro disco: monte o disco em `/data/recordings`.

## 3. Código-fonte

```bash
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock   # requirements-dev.lock para rodar os testes
./scripts/baixar_modelos.sh                       # modelos de IA (~130 MB)
VMS_ADMIN_PASSWORD='SenhaForte2026' .venv/bin/python vision_ia.py
```

Precisa do FFmpeg no sistema (`apt install ffmpeg`).

## 4. Montar e publicar os instaladores

Guia do fornecedor: [MONTAGEM_E_PUBLICACAO.md](MONTAGEM_E_PUBLICACAO.md).

## HTTPS

O servidor atende em duas portas:

- **HTTP na `VMS_PORT`**, para estações com o Vision IA Cliente antigo e para o próprio computador do servidor.
- **HTTPS na `VMS_HTTPS_PORT`**, que o Vision IA Cliente novo passa a usar sozinho.

As portas são 37080 e 37443 nas instalações novas pelo instalador do Windows (1.3.2 em diante) e 8080 e 8443 no
Docker, no código-fonte e nas instalações anteriores.

O certificado:

- Com `VMS_TLS_CERT` e `VMS_TLS_KEY` (arquivos PEM), usa o certificado da empresa.
- Sem eles, cria um certificado autoassinado em `<dados>/tls/` (válido por 5 anos, com o nome do computador e os
  IPs locais). Esse certificado entra no backup, com a chave privada cifrada. Restaurado o backup, as estações
  continuam reconhecendo o servidor.

Como o Cliente confia no certificado:

- O servidor anuncia a porta HTTPS e a impressão digital (SHA-256) do certificado em `/api/info` e na busca na rede.
- Na primeira conexão, o Cliente mostra a impressão digital. Confira com a que aparece em **Manutenção → Rede**, no
  servidor.
- Confirmada, ela fica fixada: daí em diante o Cliente só aceita esse certificado.
- Se outro computador se passar pelo servidor, ou se o servidor for reinstalado sem restaurar o backup, a conexão
  é bloqueada com um aviso. O Cliente nunca volta sozinho para HTTP.
- O próprio computador do servidor (`localhost`) continua em HTTP.

**Navegador (Edge/Chrome) sem o Cliente.** Com o certificado autoassinado, o navegador mostra um aviso de
certificado. Para tirar o aviso numa estação:

1. Em **Manutenção → Rede**, clique em *Baixar o certificado do servidor*. O arquivo leva só a parte pública, nunca
   a chave.
2. Instale o arquivo na estação em "Autoridades de Certificação Raiz Confiáveis". Pode ser com dois cliques no
   arquivo, em *Instalar certificado* → *Máquina local*, ou no Prompt de Comando como administrador:

   ```bash
   certutil -addstore -f Root VisionIA-<servidor>.crt
   ```

O certificado vale para o nome do computador do servidor e os IPs que ele tinha quando o certificado foi criado.
Com um certificado da empresa (`VMS_TLS_CERT`), emitido por uma autoridade em que as estações já confiam, nada
disso é preciso.

**Certificado da empresa e backup.** O backup leva o certificado autoassinado, com a chave cifrada. O certificado
da empresa e a chave dele ficam fora de propósito: eles são guardados por quem os emitiu e não devem circular em
cópias de backup. O backup registra a impressão digital do certificado em uso. Ao restaurar um backup feito com o
certificado da empresa, tanto o *Testar restauração* quanto o `--restaurar` avisam para configurar `VMS_TLS_CERT` e
`VMS_TLS_KEY` com os mesmos arquivos antes de ligar o servidor. Com outro certificado, as estações com o Cliente
bloqueiam a conexão.

Depois de atualizar o Cliente em todas as estações, ligue **Exigir HTTPS** em Manutenção → Rede (superadministrador).
Com isso:

- HTTP vindo da rede é recusado;
- páginas pedidas por HTTP são levadas para o endereço HTTPS;
- o próprio servidor e a consulta `/api/info` continuam liberados.

Modos de `VMS_HTTPS`:

| Valor | Comportamento |
|---|---|
| (vazio) | HTTP na 8080 + HTTPS na 8443 (padrão) |
| `1` | Só HTTPS, na própria `VMS_PORT` (como nas versões anteriores) |
| `0` | Só HTTP (desliga o HTTPS) |

Se a porta HTTPS estiver ocupada ou o certificado não abrir, o servidor registra o motivo no log, segue só com HTTP
e mostra o aviso em Manutenção → Rede.

O instalador libera as duas portas no Firewall do Windows, em todos os tipos de rede (veja *Porta e Firewall do
Windows*). No Docker, publique também a 8443
(`VISIONIA_PORTA_HTTPS`).

Navegadores mostram um aviso com o certificado autoassinado até ele ser marcado como confiável em cada estação. O
Vision IA Cliente não mostra esse aviso, porque confere a impressão digital.

O cookie de sessão obtido por HTTPS é `Secure`. O cabeçalho HSTS só é enviado quando o servidor é só HTTPS
(`VMS_HTTPS=1`): ele vale para o host em todas as portas e, no modo duplo, quebraria o HTTP da 8080 no navegador.

## Configuração (variáveis)

As variáveis ficam no `vision-ia.env` (Windows), no `.env` (Docker) ou no ambiente.

| Variável | Padrão | Uso |
|---|---|---|
| `VMS_PORT` | 8080 (37080 nas instalações novas pelo instalador do Windows) | Porta da interface e da API |
| `VMS_DATA_DIR` | `data/` | Pasta de dados |
| `VMS_ADMIN_PASSWORD` | (vazio: senha aleatória mostrada uma vez no log) | Senha do primeiro `admin` |
| `VMS_RETENTION_DAYS` / `VMS_MAX_STORAGE_GB` | 15 / 0 | Retenção das gravações |
| `VMS_HTTPS` | (vazio: HTTP + HTTPS) | `1` só HTTPS na `VMS_PORT`; `0` só HTTP |
| `VMS_HTTPS_PORT` | 8443 (37443 nas instalações novas pelo instalador do Windows) | Porta HTTPS do modo padrão |
| `VMS_TLS_CERT`, `VMS_TLS_KEY` | (vazio: autoassinado) | Certificado da empresa (PEM) |
| `VISIONIA_METRICS_TOKEN` | (vazio) | Token Bearer para o Prometheus ler `/metrics` |
| `VISIONIA_LIMITE_LOGIN` | 20 | Tentativas de login por minuto por IP |
| `VISIONIA_LIMITE_REQUISICOES` | 900 | Requisições à API por minuto por IP (vídeo não conta) |
| `VMS_DISCOVERY_PORT` | 37020 | Porta UDP da busca do servidor pelo Cliente (0 desliga) |
| `VMS_MULTIEMPRESA` | (vazio: automático) | `1` mostra a gestão de clientes (várias empresas); `0` esconde; vazio: aparece só com mais de uma empresa cadastrada |

## Dados de demonstração

Para apresentar o sistema sem câmeras reais:

```bash
python scripts/dados_demonstracao.py --dias 14
# Windows (com o serviço parado):
#   "C:\Program Files\Vision IA\python\python.exe" "C:\Program Files\Vision IA\scripts\dados_demonstracao.py" --config "C:\ProgramData\Vision IA\vision-ia.env"
python scripts/dados_demonstracao.py --remover
```

Tudo o que o script cria é **fictício** e marcado (`DEMO · ` nos nomes, `[DEMO]` nos eventos, placas
`DEM…`, donos "Pessoa fictícia N"). Não use em produção.

## Requisitos de hardware

Os números de capacidade que valem são só os **medidos**, no computador em que foram medidos:
[desempenho/CAPACIDADE.md](desempenho/CAPACIDADE.md). Até agora as medições foram feitas num servidor de 4 núcleos
sem placa de vídeo e com câmeras simuladas; ainda **não há medição com placa de vídeo nem com câmeras reais**. Para
dimensionar um cliente com analíticos, meça no hardware dele com `scripts/teste_carga.py` (veja
[desempenho/README.md](desempenho/README.md)) antes de prometer um número. Gravação sem analíticos quase não usa
processador (o vídeo é copiado, sem recodificar), e o disco das gravações deve ser separado do disco do sistema.
