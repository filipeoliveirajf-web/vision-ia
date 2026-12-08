# Vision IA: monitoramento de câmeras com analíticos embarcados

Software de monitoramento (VMS) próprio, escrito do zero. Os analíticos rodam **no servidor**, então
funcionam com **qualquer câmera** que entregue vídeo por RTSP/HTTP (Intelbras, Hikvision, Dahua, Axis,
genéricas ONVIF…), mesmo câmeras simples sem inteligência embarcada.

## Funcionalidades

| Recurso | Como funciona |
|---|---|
| Visualização | Mosaicos de 1, 4, 6, 8, 9, 10, 13, 16 e 25 câmeras (com quadros grandes e pequenos), lista de câmeras por grupo, arrastar e soltar, favoritos e tour automático; todas as câmeras por uma única conexão |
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
| Reconhecimento facial | Detecção, alinhamento e comparação com pessoas cadastradas; listas conhecido/VIP/bloqueado; alerta de desconhecido; cadastro a partir de um evento |
| Eventos | Tudo com foto, com filtros e busca (placa, nome…) |
| Alertas | Pop-up com foto (e botão "Ver ao vivo") para rostos e cercas virtuais, notificações no canto inferior direito, som e notificação do Windows; configurável em Sistema |
| Câmeras | Busca automática na rede (ONVIF e portas típicas), cadastro por IP, usuário e senha com o endereço RTSP montado sozinho (Intelbras/Dahua, Hikvision, Uniview, Axis) ou detectado pelo ONVIF |
| Usuários | Login, perfis administrador e operador |

## Servidor e Cliente

São dois instaladores:

| | Vision IA Servidor | Vision IA Cliente |
|---|---|---|
| Onde instalar | No computador que fica ligado com as câmeras (um por local) | Nos computadores dos operadores (quantos quiser) |
| O que faz | Grava, roda a IA, guarda eventos, usuários e cadastros | Conecta a um ou mais servidores e abre o monitoramento numa janela própria |
| Tamanho | ~180 MB (Python, FFmpeg e modelos de IA embutidos) | ~230 KB (usa o .NET e o Edge que já vêm no Windows) |
| Arquivo | `VisionIA-Servidor-Setup-<versão>.exe` | `VisionIA-Cliente-Setup-<versão>.exe` |

O Cliente:

- **Procurar na rede**: encontra sozinho os servidores Vision IA da rede local (UDP 37020). Se o servidor
  mudar de IP, o Cliente atualiza o endereço na próxima busca;
- **Adicionar**: informa IP (ou nome do computador) e porta, para servidores em outra rede ou VPN;
- mostra quais servidores estão no ar e a versão de cada um;
- abre cada servidor numa janela própria (Edge/Chrome em modo aplicativo), com login separado por servidor;
- **tela cheia** para monitores de vigilância e **abrir ao entrar no Windows** os servidores marcados
  (espera o servidor responder por até 3 minutos, caso ele ainda esteja ligando);
- a tela vem do servidor: ao atualizar o servidor, os clientes já recebem a interface nova, sem reinstalar.

No servidor, **Configurações → Servidor e estações** mostra o nome do servidor (editável), os endereços para
os clientes e as estações conectadas (computador, usuário, IP, desde quando).

Instalação silenciosa do Cliente em vários computadores:
`VisionIA-Cliente-Setup-<versão>.exe /S /SERVIDOR=192.168.0.10:8080 /AUTOABRIR=1 /TELACHEIA=1`.

## Instalação do Servidor no Windows

Baixe `VisionIA-Servidor-Setup-<versão>.exe` e execute (Windows 10 ou 11, 64 bits). Se já houver uma versão
anterior do Vision IA, ela é atualizada mantendo câmeras, usuários e gravações. O instalador:

- traz tudo embutido (Python, bibliotecas, FFmpeg e modelos de IA): não precisa instalar mais nada;
- pede a porta de acesso (padrão 8080) e a senha do usuário `admin`;
- registra o Vision IA como serviço: inicia junto com o Windows, sem janela, e reinicia sozinho em caso de falha;
- libera a porta (TCP) e a busca pelos clientes (UDP 37020) no firewall, só para redes privadas e de domínio;
- cria atalhos no menu Iniciar e na área de trabalho.

Acesse pelo navegador em `http://localhost:8080` ou, de outro computador da rede, `http://IP-DO-SERVIDOR:8080`.

| Onde | O quê |
|---|---|
| `C:\Program Files\Vision IA` | Programa |
| `C:\ProgramData\Vision IA` | Configuração (`vision-ia.env`), banco, gravações, fotos e logs (acesso só para administradores) |

Atalhos no menu Iniciar → Vision IA:

- **Vision IA**: abre no navegador.
- **Reiniciar serviço do Vision IA**: use após alterar `vision-ia.env`.
- **Iniciar Vision IA manualmente**: roda numa janela, mostrando erros na tela (útil se o serviço não subir).
- **Diagnóstico do Vision IA**: junta as informações e os logs num arquivo na Área de Trabalho para enviar ao suporte.

Logs em `C:\ProgramData\Vision IA\logs`: `instalacao.log` (registro do serviço), `supervisor.log`,
`servidor-console.log` e `vision-ia.log` (funcionamento).

Instalação silenciosa: `VisionIA-Servidor-Setup-<versão>.exe /S /PASSWORD=SenhaForte123 /PORT=8080`.
Sem `/PASSWORD`, uma senha é gerada e registrada em `C:\ProgramData\Vision IA\logs\vision-ia.log`.

No Windows a IA usa **DirectML**, que acelera com placas de vídeo NVIDIA, AMD ou Intel sem instalar drivers extras.

Para gerar os instaladores (a partir do Linux): `./installer/build_windows.sh` (requer `nsis`; para o Cliente,
também `mono-mcs` e as bibliotecas Windows Forms do Mono). Só o Cliente: `./installer/build_client.sh`. O workflow
`.github/workflows/windows-installer.yml` gera os dois e os testa num Windows de verdade a cada envio.

## Como rodar no Linux (desenvolvimento)

Requisitos: Python 3.10+ e FFmpeg instalados.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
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
| `VMS_DETECTOR_MODEL` | `yolox_s.onnx` | Use `yolox_tiny.onnx` para mais câmeras por servidor |
| `VMS_PLATE_COUNTRY` | BR | Correções de placa brasileira |
| `VMS_PORT` | 8080 | Porta do servidor web |

## Desempenho e hardware

A IA usa ONNX Runtime e aproveita automaticamente placa de vídeo NVIDIA (CUDA/TensorRT), DirectML no
Windows, OpenVINO (Intel) ou CoreML (Mac), quando instalados. Sem placa de vídeo, roda no processador.

Medido no ambiente de desenvolvimento (4 núcleos, sem placa de vídeo): detecção com `yolox_s` em
~77 ms por imagem, com `yolox_tiny` em ~28 ms, detecção de rosto em ~3 ms e leitura de placa em ~25 ms.
Com 5 câmeras a 4 análises/s cada, esse processador ficou no limite. Para dimensionar:

- Até ~4 câmeras com analíticos: processador de 4–8 núcleos.
- Mais câmeras: placa de vídeo NVIDIA (ex.: série RTX), ou `yolox_tiny` e menos análises por segundo.
- Gravação sem analíticos quase não usa CPU (só copia o vídeo).

## Licenças dos modelos de IA (verificar antes de vender)

O código deste projeto é seu. Os modelos de IA são de terceiros:

| Modelo | Uso | Licença declarada | Situação |
|---|---|---|---|
| YOLOX (Megvii) | Pessoas e veículos | Apache-2.0 | Permite uso comercial |
| YuNet (libfacedetection) | Detecção de rosto | Verificar | Confirmar no repositório de origem |
| EdgeFace (Idiap) | Reconhecimento facial | Verificar | Pode haver restrição comercial; confirmar ou trocar o modelo |
| open-image-models / fast-plate-ocr | Placas | MIT (código) | Confirmar a licença dos pesos e dados de treino |

Antes de comercializar, confirme cada licença. Se necessário, troque o modelo por um com licença
comercial: os modelos são arquivos `.onnx` substituíveis em `models/`.

## LGPD

Rosto é dado biométrico, considerado **dado pessoal sensível** pela LGPD. Para usar o reconhecimento
facial, tenha base legal (ex.: consentimento, prevenção a fraudes e segurança do titular), sinalize o
monitoramento, limite o acesso (perfis de usuário) e defina a retenção. Placas de veículos também são
dados pessoais quando associadas a pessoas.

## Estrutura

```
app/
  main.py        API e servidor web
  camera.py      leitura das câmeras, ao vivo e ciclo de vida
  recorder.py    gravação (FFmpeg), indexação e retenção
  analytics.py   regras: áreas, linhas, contagem, placas, rostos
  events.py      eventos com foto e envio em tempo real
  ai/            detector, rastreamento, rostos, placas
web/             interface (HTML/CSS/JS sem etapa de build)
scripts/         download dos modelos
```

## Próximos passos sugeridos

- Descoberta automática de câmeras ONVIF na rede e controle PTZ.
- Ao vivo em WebRTC (menor atraso e menos banda que o MJPEG atual).
- Gravação por evento e pré-alarme.
- Notificações (WhatsApp, Telegram, e-mail) e integração com cancelas/portões.
- Aplicativo para celular.
- Instalador para Windows e serviço do sistema.
