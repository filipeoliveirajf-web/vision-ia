# Vision IA: monitoramento de câmeras com analíticos embarcados

Software de monitoramento (VMS) próprio, escrito do zero. Os analíticos rodam **no servidor**, então
funcionam com **qualquer câmera** que entregue vídeo por RTSP/HTTP (Intelbras, Hikvision, Dahua, Axis,
genéricas ONVIF…), mesmo câmeras simples sem inteligência embarcada.

## Funcionalidades

| Recurso | Como funciona |
|---|---|
| Visualização | Mosaicos de 1, 4, 6, 8, 9, 10, 13, 16, 25 e 36 câmeras (com quadros grandes e pequenos), lista de câmeras por grupo, arrastar e soltar, favoritos e tour automático; todas as câmeras por uma única conexão |
| Vídeo direto | O mosaico recebe o vídeo H.264 da câmera como ele chega, sem o servidor decodificar nem gerar imagens (menos processador no servidor, imagem mais fluida); caixas, cercas e linhas dos analíticos desenhadas na tela; volta sozinho para imagens JPEG quando o computador não toca o codec (ex.: H.265). Teste de carga com 8 a 128 câmeras em `scripts/teste_carga.py` ([docs/desempenho](docs/desempenho/README.md)) |
| Multitelas | Botão "Nova janela" abre mosaicos extras para arrastar a outros monitores (cada janela com mosaico próprio; reabre nas mesmas posições) |
| DVR/NVR | Adiciona todas as câmeras do gravador de uma vez com os nomes cadastrados nele (Intelbras/Dahua, Hikvision; outras marcas via ONVIF) e assiste/exporta as gravações do próprio aparelho (Intelbras/Dahua e Hikvision) |
| PTZ | Setas, zoom, foco, íris, velocidade e presets: comando nativo Intelbras/Dahua (também pelo canal do NVR), ISAPI Hikvision ou ONVIF, escolhido automaticamente |
| Qualidade | Por câmera: ao vivo automático (extra nos quadros pequenos, principal em HD nos grandes), sempre principal ou sempre extra; botão HD/SD em cada quadro; analíticos no fluxo extra ou principal |
| Mosaico próprio | Editor em grade: arraste para criar quadros grandes; fica salvo por usuário |
| Histórico de placas | Todas as leituras como texto, uma linha por placa por dia (primeira/última leitura, quantidade, câmeras, foto); busca ao digitar tolerante a O/0, I/1, B/8; exportação CSV |
| Gravação | Contínua, com FFmpeg copiando o vídeo da câmera sem recodificar (CPU mínima); trechos MP4 de 5 min, retenção por dias e/ou espaço |
| Reprodução | Linha do tempo por dia, com marcas dos eventos; exportação de trecho em MP4 |
| Cerca virtual | Áreas desenhadas na imagem: **intrusão**, **permanência** (tempo parado) e **lotação**; com horário de funcionamento |
| Linha virtual | Alerta de cruzamento e **contagem de fluxo** (entradas/saídas) por pessoa e tipo de veículo |
| Leitura de placas | Detector de placas + OCR, com correção para placas brasileiras (antiga e Mercosul); listas permitida/monitorada/bloqueada |
| Reconhecimento facial (1.2) | Detecção, qualidade (nitidez, luz, pose, oclusão), alinhamento, assinatura cifrada (AES-256-GCM), verificação 1:1, identificação 1:N, busca forense, revisão humana, coleções, histórico do titular; NVIDIA, Intel ou processador; menu Inteligência Artificial → Reconhecimento Facial |
| Eventos | Tudo com foto, com filtros e busca (placa, nome…) |
| Alertas | Pop-up com foto (e botão "Ver ao vivo") para rostos e cercas virtuais, notificações no canto inferior direito, som e notificação do Windows; configurável em Sistema |
| Câmeras | Busca automática na rede (ONVIF e portas típicas) e cadastro só com IP, usuário e senha: o endereço RTSP é **detectado direto na câmera, sem precisar de ONVIF** (testa os caminhos de ~30 fabricantes: Intelbras/Dahua, Hikvision, Ezviz, Uniview, TP-Link Tapo/VIGI, Reolink, Xiongmai/iCSee, genéricas chinesas, V380/Yoosee, Hanwha, Axis, Foscam, Vivotek, Milesight, Bosch, Panasonic, Grandstream…), montado pela marca escolhida, detectado pelo ONVIF ou digitado |
| Plataforma (0.12) | **Multiempresa** (empresas, unidades, prédio/pavimento/setor), **7 perfis** com permissões por módulo e acesso limitado por câmera, setor ou unidade, **MFA** (TOTP), política de senha, bloqueio por tentativas, sessões revogáveis e **auditoria** |
| Licenciamento | Licença assinada por instalação, sem internet, com módulos **CORE, FACE, LPR, FLOW e HEATMAP**, limites de câmeras/usuários/empresas e avaliação de 30 dias |
| Central de eventos | Categoria, prioridade, situação (novo, em atendimento, encaminhado, resolvido, falso positivo, encerrado), responsável, comentários e histórico |
| Vision LPR | Listas com validade, regras de alerta por câmera/setor/sentido, entradas e saídas com permanência, veículos no local, revisão e correção humana |
| Vision Face | Política LGPD obrigatória (finalidade e base legal por cadastro), correspondência candidata com validação humana, retenção automática, RIPD, pedidos do titular, exportação e exclusão segura; recursos licenciados DETECTION, VERIFICATION, IDENTIFICATION, TRACKING, ALERTS, FORENSICS e DATABASE |
| Vision Flow / Heatmap | Fluxo por hora, dia, semana e mês; mapa de circulação e de permanência com comparação de períodos |
| Relatórios | PDF, Excel e CSV (eventos, placas, entradas/saídas, fluxo, disponibilidade, resumo, auditoria) |
| Servidores e dispositivos | CPU, memória, disco, GPU, fila da IA, latência e disponibilidade das câmeras, alertas de infraestrutura, `/metrics` para Prometheus |
| Operação | Backup diário automático com teste semanal de restauração, HTTPS por padrão com certificado fixado no Cliente, Docker com Prometheus/Grafana, API documentada em `/api/docs` |

## Servidor e Cliente

São dois instaladores:

| | Vision IA Servidor | Vision IA Cliente |
|---|---|---|
| Onde instalar | No computador que fica ligado com as câmeras (um por local) | Nos computadores dos operadores (quantos quiser) |
| O que faz | Grava, roda a IA, guarda eventos, usuários e cadastros | Conecta a um ou mais servidores e abre o monitoramento numa janela própria |
| Tamanho | ~180 MB (Python, FFmpeg e modelos de IA embutidos; já inclui o programa) | ~2 MB (usa o .NET e o WebView2 que já vêm no Windows) |
| Arquivo | `VisionIA-Servidor-Setup-<versão>.exe` | `VisionIA-Cliente-Setup-<versão>.exe` |

O Cliente:

- **Procurar na rede**: encontra sozinho os servidores Vision IA da rede local (UDP 37020). Se o servidor
  mudar de IP, o Cliente atualiza o endereço na próxima busca;
- **Adicionar**: informa IP (ou nome do computador) e porta, para servidores em outra rede ou VPN;
- mostra quais servidores estão no ar e a versão de cada um;
- abre cada servidor numa **janela do próprio programa** (componente WebView2 do Windows, sem navegador, barra de
  endereço ou abas), com login separado por servidor; "Nova janela" (multitelas) abre outra janela do programa,
  F11 alterna a tela cheia e, se o servidor cair, a janela avisa e reconecta sozinha. Num Windows sem o WebView2
  (o Windows 11 já vem com ele; o instalador instala no Windows 10 se faltar), abre no Edge/Chrome em modo aplicativo;
- **tela cheia** para monitores de vigilância e **abrir ao entrar no Windows** os servidores marcados
  (espera o servidor responder por até 3 minutos, caso ele ainda esteja ligando);
- a tela vem do servidor: ao atualizar o servidor, os clientes já recebem a interface nova, sem reinstalar.

No servidor, **Configurações → Servidor e estações** mostra o nome do servidor (editável), os endereços para
os clientes e as estações conectadas (computador, usuário, IP, desde quando).

Instalação silenciosa do Cliente em vários computadores:
`VisionIA-Cliente-Setup-<versão>.exe /S /SERVIDOR=192.168.0.10:37080 /AUTOABRIR=1 /TELACHEIA=1`.

## Instalação do Servidor no Windows

Baixe `VisionIA-Servidor-Setup-<versão>.exe` e execute (Windows 10 ou 11, 64 bits). Se já houver uma versão
anterior do Vision IA, ela é atualizada mantendo câmeras, usuários e gravações. O instalador:

- traz tudo embutido (Python, bibliotecas, FFmpeg e modelos de IA): não precisa instalar mais nada;
- pede a senha do usuário `admin` e mostra a porta de acesso: a própria do Vision IA (37080) ou, se ela estiver
  em uso naquele computador, a seguinte livre (atualizações mantêm a porta que já estava configurada);
- registra o Vision IA como **Serviço do Windows** ("Vision IA", em `services.msc`): inicia junto com o Windows,
  sem janela; parar o serviço fecha as gravações e o banco em ordem; reinicia sozinho se cair ou se o servidor
  parar de responder por 2 minutos (se o serviço não puder ser registrado, usa uma tarefa agendada, como antes);
- libera as portas do servidor (TCP) e a busca pelos clientes (UDP 37020) no Firewall do Windows, em todos os
  tipos de rede (`/FIREWALL=privadas` restringe a redes privadas e de domínio; `/FIREWALL=nao` não cria regras);
- cria atalhos no menu Iniciar e na área de trabalho.

Use o atalho **Vision IA** (abre o programa, sem navegador). Também dá para acessar pelo navegador em
`http://localhost:PORTA` ou, de outro computador da rede, `http://IP-DO-SERVIDOR:PORTA` (a porta aparece na
página final do instalador e em `VMS_PORT`, no `vision-ia.env`).

| Onde | O quê |
|---|---|
| `C:\Program Files\Vision IA` | Programa |
| `C:\ProgramData\Vision IA` | Configuração (`vision-ia.env`), banco, gravações, fotos e logs (acesso só para administradores) |

Atalhos no menu Iniciar → Vision IA:

- **Vision IA**: abre o monitoramento no programa (janela própria, sem navegador); **Vision IA - tela cheia** para monitor de vigilância.
- **Reiniciar serviço do Vision IA**: use após alterar `vision-ia.env`.
- **Iniciar Vision IA manualmente**: roda numa janela, mostrando erros na tela (útil se o serviço não subir).
- **Diagnóstico do Vision IA**: junta as informações e os logs num arquivo na Área de Trabalho para enviar ao suporte.
- **Liberar o Vision IA no Firewall do Windows**: refaz as regras do firewall com as portas atuais (use depois de
  trocar a porta no `vision-ia.env`).

Logs em `C:\ProgramData\Vision IA\logs`: `instalacao.log` (registro do serviço), `servico.log` (Serviço do
Windows: partidas, paradas e reinícios controlados), `supervisor.log`, `servidor-console.log`, `vision-ia.log`
(funcionamento) e `vision-ia-ia.log` / `vision-ia-ia-console.log` (processo de IA).

Instalação silenciosa: `VisionIA-Servidor-Setup-<versão>.exe /S /PASSWORD=SenhaForte123` (opcionais: `/PORT=`,
`/HTTPSPORT=` e `/FIREWALL=todas|privadas|nao`).
Sem `/PASSWORD`, uma senha é gerada e registrada em `C:\ProgramData\Vision IA\logs\vision-ia.log`.

No Windows a IA usa **DirectML**, que acelera com placas de vídeo NVIDIA, AMD ou Intel sem instalar drivers extras.

Para gerar os instaladores (a partir do Linux): `./installer/build_windows.sh` (requer `nsis`; para o Cliente,
também `mono-mcs` e as bibliotecas Windows Forms do Mono). Só o Cliente: `./installer/build_client.sh`. O workflow
`.github/workflows/windows-installer.yml` gera os dois e os testa num Windows de verdade a cada envio.

## Como rodar no Linux (desenvolvimento)

Requisitos: Python 3.13 e FFmpeg instalados. Para servidores Linux, prefira o Docker (veja [docs/INSTALACAO.md](docs/INSTALACAO.md)).

```bash
python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.lock
./scripts/baixar_modelos.sh
VMS_ADMIN_PASSWORD=defina-uma-senha ./run.sh
```

Acesse `http://IP-DO-SERVIDOR:8080`. Na primeira execução é criado o usuário `admin` com a senha de
`VMS_ADMIN_PASSWORD` (se não informada, uma senha aleatória aparece no terminal).

Depois: **Câmeras → Adicionar câmera** (há modelos de endereço por marca e um botão para testar a
conexão) e **Analíticos** para desenhar áreas e linhas e ligar placas/rostos.

Dica: informe também o **fluxo secundário** da câmera. O ao vivo e os analíticos usam esse fluxo
menor, e a gravação usa o principal. Isso economiza muito processamento.

### Configurações (variáveis de ambiente)

| Variável | Padrão | Para que serve |
|---|---|---|
| `VMS_APP_NAME` | Vision IA | Nome exibido |
| `VMS_DATA_DIR` | `./data` | Banco, gravações e fotos |
| `VMS_RETENTION_DAYS` | 15 | Dias de gravação guardados |
| `VMS_MAX_STORAGE_GB` | 0 (sem limite) | Apaga as gravações mais antigas ao passar do limite |
| `VMS_SEGMENT_SECONDS` | 300 | Duração de cada arquivo de gravação |
| `VMS_CAMERA_TIMEOUT_S` | 10 | Segundos sem resposta da câmera até desistir da conexão (3 a 60). A queda aparece no painel ~5 s depois: menos é mais rápido, com risco de falso alarme em rede ruim |
| `VMS_EVENT_RETENTION_DAYS` | 180 | Dias de eventos, imagens e passagens de placas (cada empresa pode ter o próprio prazo) |
| `VMS_COUNT_RETENTION_DAYS` | 400 | Dias de contagens de fluxo |
| `VMS_AUDIT_RETENTION_DAYS` | 730 | Dias da trilha de auditoria |
| `VMS_PLATE_EXPIRED_RETENTION_DAYS` | 90 | Dias depois do vencimento em que o cadastro de placa com validade (dono, unidade) é apagado; sem validade não sai |
| `VMS_SUBJECT_REQUEST_RETENTION_DAYS` | 1825 | Dias que um pedido de titular encerrado (atendido/indeferido) fica como prova; em aberto não sai |
| `VMS_MIN_FREE_GB` | 0 (automático: 3% do disco, 2 a 50 GB) | Espaço livre mínimo: abaixo disso apaga as gravações mais antigas |
| `VMS_DETECTOR_MODEL` | (escolhido na tela) | Força um modelo; normalmente se escolhe em Configurações → Desempenho da IA |
| `VMS_AI_WORKERS` | 0 (automático) | Sessões do detector em paralelo (2 por placa de vídeo; no processador, 1 a cada 2 núcleos da IA) |
| `VMS_AI_BATCH` | 0 (automático) | Imagens por chamada (8 na placa de vídeo, 4 no processador) |
| `VMS_AI_GPUS` | (escolhido na tela; senão a primeira) | Placas de vídeo usadas pela IA, ex.: `0,1` (tem prioridade sobre a tela) |
| `VMS_AI_THREADS` | 0 (metade dos núcleos) | Núcleos do processador reservados para a IA |
| `VMS_LPR_WORKERS` | 0 (automático) | Leitores de placas em paralelo |
| `VMS_LPR_GPU` | auto | `0` força a leitura de placas no processador |
| `VMS_IA_PROCESSO` | 1 | IA num processo separado (se cair ou travar, só ela reinicia). `0` roda a IA dentro do servidor, como nas versões anteriores |
| `VMS_MANTER_ACORDADO` | 1 | No Windows, o servidor pede ao sistema para não suspender por inatividade enquanto está no ar (computador suspenso não grava). `0` deixa por conta do plano de energia |
| `VMS_IA_PROCESSO_POR_PLACA` | 1 | Com duas ou mais placas de vídeo na IA, um processo de IA para cada placa: se o driver de uma derrubar a IA, as outras continuam atendendo. `0` usa um processo só para todas |
| `VMS_IA_TRAVADA_S` | 120 | Segundos com uma análise parada para considerar a IA travada e reiniciá-la |
| `VMS_IA_MEMORIA_MAX_MB` | 0 (sem limite) | Memória do processo de IA que provoca um reinício controlado |
| `VMS_IA_DISTRIBUIR` | 1 | Divide o detector entre as câmeras por prioridade quando a IA chega no limite. `0` volta ao comportamento antigo (todas ficam lentas por igual e as análises atrasam) |
| `VMS_PLATE_COUNTRY` | BR | Correções de placa brasileira |
| `VMS_PORT` | 8080 (37080 nas instalações novas no Windows) | Porta do servidor web |

## Desempenho e hardware

A IA usa ONNX Runtime e aproveita automaticamente placa de vídeo NVIDIA (CUDA/TensorRT), DirectML no
Windows (NVIDIA, AMD ou Intel), OpenVINO (Intel) ou CoreML (Mac). Sem placa de vídeo, roda no processador.

Como o servidor aguenta muitas câmeras (versão 0.10):

- **Fila única com lotes**: as câmeras entregam as imagens numa fila; cada sessão da IA pega tudo o que
  estiver esperando (até 8 imagens na placa de vídeo) e roda de uma vez. Várias sessões rodam em paralelo
  e, com mais de uma placa de vídeo (`VMS_AI_GPUS`), o trabalho é dividido entre elas.
- **Leitura de placas em paralelo**, também na placa de vídeo (com teste inicial e volta automática ao
  processador se a placa de vídeo falhar).
- **Economia por movimento**: imagem parada não passa pelo detector (confere de novo a cada 2 s).
- **Vídeo decodificado só no ritmo necessário**: sem ninguém assistindo, só os quadros que a IA usa.
- **No limite, nada trava e nada atrasa** (Etapa 6): a capacidade do detector é medida ao vivo e só 85%
  dela é dividida entre as câmeras, por **prioridade** (alta, normal, baixa, nas regras da câmera). Cada
  câmera tem uma cota do detector; a conferência de movimento continua no ritmo pedido e o detector roda na
  hora quando a imagem muda e há cota. A fila fica curta e as análises saem sem atraso.
  Configurações → **Desempenho da IA** mostra a carga, a capacidade, o pedido das câmeras, as análises e a
  cota de cada câmera, **mede a capacidade** do servidor (imagens/s por lote, memória de vídeo por sessão,
  quantas câmeras cabem em cada ritmo), escolhe as **placas de vídeo** e as sessões por placa, a carga
  máxima, e permite trocar para o modelo **Rápido** (3 a 4 vezes mais leve) sem reiniciar.
- **Disco**: além dos dias de retenção, o servidor mantém um espaço livre mínimo apagando as gravações
  mais antigas (conferido a cada 30 s, como um DVR/NVR).

Medido no teste de carga (máquina de 4 núcleos Xeon 2,3 GHz, sem placa de vídeo, 100 câmeras simuladas com
principal 1080p H.264 3 Mbps e extra 640x360):

| Situação | Resultado |
|---|---|
| 100 câmeras só gravando | ~1 núcleo no total; ~16 MB de memória por câmera |
| 100 câmeras com IA a 5 análises/s (detector numa placa de vídeo simulada) | 400 a 440 de 500 análises/s, limitado pelos 4 núcleos; decodificar os 100 fluxos extras usa ~1,2 núcleo; servidor estável em ~1,2 GB |
| Detector no processador (YOLOX-S, 640 px) | ~10 imagens/s em 2 núcleos, ~18/s em 4 núcleos; YOLOX-Tiny rende 3 a 4 vezes mais |
| Custo do servidor por análise (fora a IA) | ~0,8 ms de processador |

Para dimensionar: cerca de 35 a 50 câmeras com todos os analíticos por servidor, com uma placa de vídeo
dedicada; para 100 câmeras, 2 a 3 servidores (o Vision IA Cliente abre vários ao mesmo tempo).
Gravação sem analíticos quase não usa processador (só copia o vídeo).

## Licenças dos modelos de IA (verificar antes de vender)

O código deste projeto é seu. Os modelos de IA são de terceiros:

| Modelo | Uso | Licença declarada | Situação |
|---|---|---|---|
| YOLOX (Megvii) | Pessoas e veículos | Apache-2.0 | Permite uso comercial |
| YuNet 320 (libfacedetection.train) | Detecção de rosto | BSD-3-Clause | Permite uso comercial |
| YuNet 2023mar (opencv_zoo) | Detecção de rosto (alternativa) | MIT | Permite uso comercial |
| SFace 2021dec (opencv_zoo) | Reconhecimento facial | Apache-2.0 | Permite uso comercial |
| open-image-models / fast-plate-ocr | Placas | MIT (código) | Confirmar a licença dos pesos e dados de treino |

Os modelos faciais têm o SHA-256 conferido pelo servidor (arquivo alterado é recusado). Modelos sem licença comercial (InsightFace, EdgeFace) não são distribuídos. Antes de comercializar, confirme cada licença. Se necessário, troque o modelo por um com licença
comercial: os modelos são arquivos `.onnx` substituíveis em `models/`.

## LGPD

Rosto é dado biométrico, considerado **dado pessoal sensível** pela LGPD. O Vision IA só liga o
reconhecimento facial depois de registrada a política de uso (finalidade, base legal, encarregado,
retenção), trata os resultados como correspondências candidatas com validação humana e permite
exportar e excluir os dados de cada titular. Detalhes em [docs/SEGURANCA_LGPD.md](docs/SEGURANCA_LGPD.md).

## Documentação

| Documento | Conteúdo |
|---|---|
| [docs/NOTAS_DA_VERSAO.md](docs/NOTAS_DA_VERSAO.md) | O que mudou em cada versão e como atualizar |
| [docs/INSTALACAO.md](docs/INSTALACAO.md) | Windows, Docker, código-fonte, HTTPS, variáveis, dados de demonstração |
| [docs/ADMINISTRACAO.md](docs/ADMINISTRACAO.md) | Empresas, usuários e perfis, senhas e MFA, licença, backup/restauração, monitoramento, auditoria |
| [docs/OPERACAO.md](docs/OPERACAO.md) | Dashboard, monitoramento, central de eventos, LPR, Face, Flow, Heatmap, relatórios |
| [docs/SEGURANCA_LGPD.md](docs/SEGURANCA_LGPD.md) | Controles de segurança e LGPD |
| [docs/ARQUITETURA.md](docs/ARQUITETURA.md) | Arquitetura, API e diferenças em relação ao prompt mestre |
| [docs/LICENCIAMENTO_FORNECEDOR.md](docs/LICENCIAMENTO_FORNECEDOR.md) | Emissão e controle de licenças (fornecedor) |
| [docs/PARECER_COMERCIAL.md](docs/PARECER_COMERCIAL.md) | Revisão geral 1.1.1 e prontidão para venda |
| [docs/vision_face/](docs/vision_face/README.md) | Reconhecimento facial 1.2: arquitetura, API, manuais, GPU, segurança, licenças, benchmark e avaliação |

Testes: `pip install --require-hashes -r requirements-dev.lock && python -m pytest`.
Versões: as listas `*.lock` (versão exata e hash de cada pacote) valem para os testes, o Docker e o instalador do
Windows; geradas por `scripts/atualizar_versoes.sh` a partir de `requirements*.txt` (ver docs/INSTALACAO.md).

## Estrutura

```
app/
  main.py          API: câmeras, ao vivo, gravações, analíticos, eventos, pessoas, placas
  api_acesso.py    login, MFA, usuários, empresas, unidades, licença, auditoria
  api_operacao.py  central de eventos, dispositivos, servidores, LPR, LGPD, relatórios, backup, /metrics
  acesso.py        perfis, permissões e escopo por empresa/setor/câmera
  licenca.py       licença assinada e módulos
  seguranca.py     cifra das credenciais, política de senha, TOTP, limites
  saude.py         métricas, latência, disponibilidade e alertas de infraestrutura
  camera.py, stream.py, recorder.py   captura, gravação e reconexão
  analytics.py, ai/                    analíticos e motor de IA
web/               interface (HTML/CSS/JS sem etapa de build)
client/            Vision IA Cliente (Windows, WebView2)
installer/         instaladores Windows (NSIS)
deploy/            Prometheus e Grafana (docker compose)
scripts/           modelos de IA, licenças (fornecedor), dados de demonstração
gerador/           Gerador de Licenças para Windows (fornecedor, sem Python)
tests/             testes automatizados (pytest)
docs/              manuais
```

## Próximos passos sugeridos

- Ao vivo em WebRTC (menor atraso e menos banda).
- PostgreSQL e vários servidores com failover para instalações muito grandes.
- Recuperação de senha por e-mail; notificações (WhatsApp, Telegram, e-mail) e integração com cancelas/portões.
- Gravação por evento e pré-alarme.
- Aplicativo para celular.
