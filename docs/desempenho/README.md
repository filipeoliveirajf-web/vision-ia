# Testes de carga, integração e estabilidade

Três testes, cada um com um objetivo (todos sobem uma instância própria do Vision IA, com pasta de dados
temporária e portas livres, e câmeras simuladas pelo [mediamtx](https://github.com/bluenviron/mediamtx/releases),
licença MIT):

| Teste | Pergunta que responde | Script |
|---|---|---|
| Carga | Até quantas câmeras este servidor aguenta em cada cenário? | `scripts/teste_carga.py` |
| Integração | O sistema inteiro funciona de ponta a ponta e se recupera sozinho das falhas? | `scripts/teste_integracao.py` |
| Estabilidade | Com muitas câmeras por horas, algo cresce, vaza, atrasa ou para? | `scripts/teste_estabilidade.py` |
| Bancada da Central | Até quantas câmeras e servidores a Central acompanha neste computador? | `scripts/bancada_central.py` |

A capacidade medida de cada computador fica reunida em **[CAPACIDADE.md](CAPACIDADE.md)** (gerado por
`scripts/relatorio_capacidade.py` a partir dos relatórios desta pasta). **Nenhum número de capacidade do Vision IA
vale sem um relatório de bancada** no hardware em questão.

## Teste de carga e dimensionamento

`scripts/teste_carga.py` mede o servidor com quantidades crescentes de câmeras e diz até quantas cada
cenário aguenta dentro dos limites. **O dimensionamento de uma instalação deve vir desta medição, feita
no servidor de produção** (mesmo processador, mesma placa de vídeo, mesmas câmeras), e não de estimativas.

## Como rodar

O teste sobe uma instância própria do Vision IA (pasta de dados temporária, outra porta, licença de teste
válida só dentro dela). Não mexe na instalação em uso, mas disputa processador e placa de vídeo com ela:
rode fora do horário de operação ou num servidor ainda não instalado.

Câmeras simuladas (precisa do [mediamtx](https://github.com/bluenviron/mediamtx/releases), licença MIT):

```
python scripts/teste_carga.py --mediamtx C:\ferramentas\mediamtx.exe
```

Câmeras reais (só leitura; um arquivo com `rtsp_principal;rtsp_extra` por linha):

```
python scripts/teste_carga.py --cameras-arquivo cameras.txt --etapas 16,32,64,128
```

Etapas padrão: 32, 64, 128, 256, 512 e 1.024 câmeras (para na primeira acima do limite). Se o servidor deixar
de responder durante uma etapa, ela fica registrada como acima do limite e o teste espera até 3 min ele voltar.
Opções úteis: `--etapas 8,16,32,64,128`, `--cenarios gravacao,ao_vivo_direto,analiticos`,
`--analiticos-fps 5`, `--mosaico-fps 8`, `--limite-cpu 80`, `--hwaccel cuda`, `--testar-tudo`
(não para no primeiro resultado acima do limite). O relatório sai em `docs/desempenho/`
(`teste_carga_<data>.md` e `.json`).

## Cenários

| Cenário | O que roda |
|---|---|
| `gravacao` | Gravação contínua de todas as câmeras, ninguém assistindo |
| `ao_vivo_jpeg` | Gravação + um mosaico com todas as câmeras pelo caminho JPEG (servidor decodifica e gera imagens) |
| `ao_vivo_direto` | Gravação + um mosaico com todas as câmeras pelo vídeo direto (servidor só repassa o vídeo) |
| `analiticos` | Gravação + detecção de pessoas e veículos em todas as câmeras |
| `completo` | Gravação + analíticos + mosaico pelo vídeo direto |

Uma etapa fica **dentro do limite** quando: processador do computador abaixo do limite (80%), todas as
câmeras no ar e gravando, ao vivo com pelo menos 80% dos quadros pedidos (JPEG) ou todas as câmeras com
vídeo (direto), análises com pelo menos 80% do pedido em todas as câmeras e memória da placa de vídeo
abaixo de 90%.

## Dimensionar cada servidor (qualquer placa, qualquer câmera)

A capacidade depende da placa de vídeo, do processador e das câmeras de cada instalação; não há um servidor de
referência. Não presuma que uma placa de 6 GB (por exemplo, uma GTX 1660) processa todos os analíticos em todas as
câmeras: meça na própria instalação.

1. **Desempenho da IA → Medir capacidade**: imagens/s por lote em cada placa escolhida e memória de vídeo por sessão.
   Funciona com NVIDIA, AMD e Intel no Windows (DirectML) e com NVIDIA no Docker (CUDA/TensorRT). As placas aparecem
   com o número que o próprio acelerador usa (ordem do DirectML no Windows; do `nvidia-smi` com CUDA).
2. `scripts/teste_carga.py --cenarios analiticos,completo` com as câmeras do cliente (qualquer marca: RTSP, ONVIF,
   gravadores Intelbras/Dahua e Hikvision) para decidir quantas câmeras terão analíticos, a quantos quadros por
   segundo, e se é preciso uma segunda placa. Com NVIDIA, o relatório mostra o uso da placa, do decodificador de
   vídeo (NVDEC) e da memória de vídeo em cada etapa; com AMD e Intel, acompanhe pelo Gerenciador de Tarefas.
3. `scripts/teste_estabilidade.py` pela duração combinada com o cliente, antes de entregar.

## Resultados registrados

Os relatórios de cada execução ficam nesta pasta. O de 15/12/2026 ([teste_carga_20261215_1424.md](teste_carga_20261215_1424.md))
foi medido no ambiente de desenvolvimento (4 núcleos, 15 GB, **sem placa de vídeo**), com câmeras simuladas
(1080p + 360p H.264, 15 q/s). Serve para comparar os caminhos do ao vivo; **não serve para dimensionar**
um servidor de produção com placa de vídeo.

| Câmeras | Só gravação | Mosaico em JPEG (antigo) | Mosaico em vídeo direto (novo) |
|---:|---|---|---|
| 8 | 0,06 núcleo | 0,49 núcleo | 0,12 núcleo |
| 16 | 0,11 núcleo | 1,02 núcleo | 0,22 núcleo |
| 32 | 0,20 núcleo | 1,95 núcleo | 0,42 núcleo |
| 64 | 0,40 núcleo | 3,11 núcleos — **não aguentou** (1,2 de 8 quadros/s) | 0,82 núcleo |
| 128 | 0,75 núcleo | (não testado: já estourou em 64) | 1,59 núcleo (50% de 4 núcleos), todas com vídeo |

- Analíticos só no processador (sem GPU): com 8 câmeras a 5 análises/s ficou em ~2,7 por câmera (o
  detector no processador é o limite). Ligar o vídeo direto ao mesmo tempo **não reduziu** as análises
  (2,74 sem e 2,76 com). A capacidade de analíticos precisa ser medida no servidor com a placa de vídeo.
- Memória medida como memória exclusiva dos processos (servidor + FFmpeg): 4,5 GB com 128 câmeras
  gravando e no mosaico direto.

### IA em processo separado (Etapa 5)

Mesmo computador, 8 câmeras, 5 análises/s pedidas, 60 s de medição por cenário
([processo separado](teste_carga_20261215_1547_ia-processo.md), [no próprio servidor](teste_carga_20261215_1549_ia-local.md),
este com `VMS_IA_PROCESSO=0`). O processador e a memória somam o servidor, o processo de IA e os FFmpeg.

| Cenário | IA no processo separado (padrão) | IA no próprio servidor (antigo) |
|---|---|---|
| Analíticos | 2,55 análises/s por câmera · 1,95 núcleo · 761 MB | 2,62 · 1,93 núcleo · 748 MB |
| Completo (+ mosaico direto) | 2,71 · 1,96 núcleo · 768 MB | 2,78 · 1,90 núcleo · 756 MB |

Custo do isolamento: ~2,5% nas análises e ~13 MB de memória, dentro da variação entre medições
(a Etapa 4 mediu 2,74 e 2,76 com o mesmo código). As imagens vão por memória compartilhada; o tempo
por análise é o mesmo nos dois modos (~100 ms no processador, medido à parte).

### Distribuição da IA por prioridade (Etapa 6)

Mesmo computador (4 núcleos, sem placa de vídeo), 8 câmeras pedindo 5 análises/s, IA no limite, 2 câmeras
de prioridade alta, 4 normais e 2 baixas (`--prioridades 25,50,25`), economia por movimento ligada, 60 s
de medição, duas rodadas de cada modo (relatórios da primeira: [sem distribuição](teste_carga_20261215_1656_sem-distribuicao.md),
comportamento anterior com `VMS_IA_DISTRIBUIR=0`; [com distribuição](teste_carga_20261215_1731_com-distribuicao.md), padrão).

| | Sem distribuição (antes) | Com distribuição (padrão) |
|---|---|---|
| Espera na fila do detector (média) | 540 e 634 ms | 299 e 277 ms |
| Espera no pior trecho de 10 s | 667 e 831 ms | 651 e 579 ms |
| Análises por câmera (conferência da imagem) | 2,79 e 2,60 de 5 | 3,84 e 3,96 de 5 |
| Detector por câmera: alta / normal / baixa | 0,92 / 0,92 / 0,90 e 0,77 / 0,78 / 0,79 por s | 1,12 / 0,80 / 0,57 e 1,16 / 0,77 / 0,55 por s |
| Detector no total | 7,3 e 6,2 imagens/s | 6,6 e 6,5 imagens/s |
| Processador · memória | 47,8% · 759 MB | 48,7% · 760 MB |

- **Atraso médio das análises cai pela metade**: só 85% da capacidade medida é distribuída, a fila fica
  mais curta. O pior trecho melhora menos: neste computador o limite é o processador inteiro (8 vídeos +
  IA em 4 núcleos), e a capacidade do detector oscila com a decodificação.
- **Prioridade respeitada**: as câmeras de prioridade alta recebem cerca de 2 vezes o detector das de
  prioridade baixa (pesos 4:2:1; a diferença real é menor porque o vídeo tem trechos parados, em que a
  câmera não pede o detector). Antes, todas recebiam o mesmo.
- **Mais análises**: o detector é que é dividido (balde de fichas por câmera), não as análises. A
  conferência de movimento continua no ritmo pedido e, quando a imagem muda e há ficha, o detector roda na
  hora. A primeira versão desta etapa dividia as análises e ficou **pior** neste teste (1,31 análises/s por
  câmera, porque com análises espaçadas quase toda imagem muda e precisa do detector); o desenho foi
  trocado antes da entrega por causa dessa medição.
- Em cada servidor com placa de vídeo, repita com `--prioridades 25,50,25` e compare com `--sem-distribuicao`, e use
  o botão **Medir capacidade** (Desempenho da IA) para ver imagens/s por lote e a memória de vídeo por sessão.

### Bancada de carga do servidor (D8)

Mesmo tipo de computador (Intel Xeon 2,30 GHz, 4 núcleos, 15,7 GB, **sem placa de vídeo**), câmeras simuladas
1080p + 360p, etapas de 32 a 1.024 ([relatório](teste_carga_20261218_2310_d8-servidor.md)):

| Câmeras | Só gravação | Gravação + mosaico em vídeo direto |
|---:|---|---|
| 32 | 7,3% do processador · 646 MB | 15,6% · 1,1 GB |
| 64 | 13,8% · 1,3 GB | 32,3% · 2,1 GB |
| 128 | 28,7% · 2,4 GB | 60,4% · 4,2 GB |
| 256 | 69,8% (pico 84,4%) · 4,6 GB — dentro do limite | **não aguentou**: o servidor parou de responder |

- Com 256 câmeras no mosaico direto, o servidor deixou de responder à API e o sistema operacional encerrou o
  processo por falta de memória (o ambiente de teste tem limite de memória por contêiner; o processo passou de
  6 GB). O teste esperou 3 min, o servidor não voltou e as medições pararam: **512 e 1.024 câmeras não foram
  medidas neste computador**, nem só gravando.
- Capacidade medida aqui: **256 câmeras só gravando** e **128 com o mosaico de todas ao vivo**. Não vale para
  outro computador: um servidor de produção com mais núcleos e memória precisa da própria medição.

## Bancada da Central (D8)

`scripts/bancada_central.py` mede a Central de Infraestrutura com servidores simulados que falam o protocolo de
verdade: cada um se registra com código de instalação, recebe certificado, abre o canal gRPC com TLS mútuo, envia
inventário de câmeras, métricas a cada 15 s e lotes de eventos, e responde aos comandos da Central. A Central e o
PostgreSQL são os mesmos da instalação (um PostgreSQL temporário só da bancada, ou `--banco`).

```
python scripts/bancada_central.py
python scripts/bancada_central.py --cameras-por-servidor 4 --nome servidores-pequenos
python scripts/bancada_central.py --etapas 256,1024 --eventos-por-camera-min 20 --nome eventos-intensos
```

Cada etapa (32 a 1.024 câmeras): conecta os servidores, aquece 20 s, mede 60 s enquanto consulta as telas da
Central (painel, servidores, câmeras, mapa, eventos, sincronização, alertas), espera as filas esvaziarem, manda
uma **rajada** de eventos de todas as câmeras juntas e uma **mudança de configuração** para todos os servidores.
No fim, **todos os servidores caem e voltam juntos**. Uma etapa fica dentro do limite com: atraso dos eventos
p95 ≤ 5 s, telas p95 ≤ 1 s, Central + PostgreSQL ≤ 80% do processador, todos os servidores conectados, nenhum
evento perdido ou duplicado, rajada e configuração confirmadas no prazo. Os servidores simulados rodam no mesmo
computador e disputam o processador com a Central: numa instalação real os números são melhores.

Resultados neste computador (Intel Xeon 2,30 GHz, 4 núcleos, 15,7 GB), todas as etapas dentro do limite:

| Bancada | 1.024 câmeras em | Central + PostgreSQL | Atraso dos eventos p95 | Telas p95 | Rajada (5 eventos × 1.024 câmeras) | Configuração a todos | Todos reconectados |
|---|---|---:|---:|---:|---:|---:|---:|
| [Padrão](bancada_central_20261218_2326_padrao.md) (16 câmeras/servidor, 2 eventos/câmera/min) | 64 servidores | 7,1% | 0,24 s | 85 ms | 3,6 s | 0,9 s | 0,9 s |
| [Servidores pequenos](bancada_central_20261218_2336_servidores-pequenos.md) (4 câmeras/servidor) | 256 servidores | 10,1% | 0,23 s | 187 ms | 5,6 s | 2,4 s | 5,0 s |
| [Eventos intensos](bancada_central_20261218_2339_eventos-intensos.md) (20 eventos/câmera/min, 343 eventos/s) | 64 servidores | 10,4% | 0,24 s | 101 ms | 1,5 s | 1,4 s | 0,7 s |

- Em todas as rodadas, **todos os eventos gerados foram gravados uma vez** (17 mil, 17 mil e 44 mil), inclusive
  os reenviados depois da queda de todos os servidores.
- **Correção encontrada pela bancada:** a Central aceitava no máximo **60 servidores conectados ao mesmo tempo**
  (o 61º era recusado em silêncio e ficava tentando de novo). O limite agora é configurável,
  `VISIONIA_CENTRAL_MAX_SERVIDORES` (padrão 256), a Central avisa no log ao chegar a 90% dele e o servidor recusado
  mostra o motivo no painel. Na rodada de 256 servidores a Central ficou no limite padrão: **acima de 256
  servidores, aumente o limite e meça**.
- A tela de sincronização e o mapa são as mais lentas com muitos servidores (p95 de 114 e 103 ms com 64
  servidores; 252 e 165 ms com 256 servidores), sempre longe do limite de 1 s.
- A capacidade da Central passou de 1.024 câmeras em todas as rodadas (nenhuma etapa estourou): **o limite real
  não foi medido**. Para mais câmeras, rode com `--etapas 2048,4096` no computador da Central.

## Teste de integração (Etapa 8)

```
python scripts/teste_integracao.py --mediamtx C:\ferramentas\mediamtx.exe
```

Sobe o Vision IA como na instalação (supervisor → servidor → processo de IA e FFmpeg), com 4 câmeras
simuladas (uma por caminho no mediamtx, para derrubar uma sozinha) e trechos de gravação de 30 s, e
confere o que o operador usa: servidor em HTTP e HTTPS (certificado igual ao anunciado), cadastro, ao vivo
direto em todas as câmeras, analítico gerando evento (também pela atualização em tempo real) com a imagem,
gravação, imagem da gravação e exportação (duração e hash), marcador, backup com teste de restauração e
parada sem processos órfãos. Depois provoca as falhas de operação e mede a recuperação:

| Falha provocada | O que precisa acontecer |
|---|---|
| Câmera cai e volta | queda percebida, evento de câmera fora do ar, volta e grava sozinha |
| FFmpeg da gravação morre | gravador novo, sem duplicado, gravação continua |
| Processo de IA morre | ao vivo e gravação sem interrupção; IA nova e detector rodando de novo |
| Servidor morre sem aviso | supervisor sobe de novo, sessão do operador mantida, um gravador por câmera, ao vivo volta sozinho |

Os buracos na gravação são medidos pela **duração real de cada arquivo** (ffprobe), não pela linha do tempo,
e só podem aparecer em volta das falhas provocadas. Roda também na CI a cada envio (Linux).

Resultado de 16/12/2026 ([relatório](teste_integracao_20261216_0113.md)), mesmo computador de desenvolvimento:

| Falha | Recuperação |
|---|---|
| Câmera cai e volta | queda percebida em 14,6 s (com evento); gravando de novo 4,6 s depois que o sinal voltou |
| FFmpeg da gravação morre | gravador novo em 2 s; 3,5 s sem gravar |
| Processo de IA morre | processo novo em 1,5 s; ao vivo e gravação sem interrupção |
| Servidor morre | de volta em 3,8 s; câmeras gravando 6,8 s depois da queda; 3,5 s sem gravar |

O teste encontrou três defeitos, corrigidos nesta etapa (o servidor que caía deixava os gravadores rodando
e cada câmera passava a ter dois; o supervisor esperava 5 a 10 s para subir de novo; a parada esperava as
estações fecharem a central de eventos) — ver [MODERNIZACAO.md](../historico/MODERNIZACAO.md#etapa-8--testes-de-integração-e-desempenho-concluída).

## Teste de estabilidade (Etapa 8)

```
python scripts/teste_estabilidade.py --mediamtx C:\ferramentas\mediamtx.exe --cameras 128 --minutos 60
```

Muitas câmeras por muito tempo, como num dia de operação: todas gravando com **limite de espaço** (a
limpeza automática apaga as mais antigas sob carga), duas estações com mosaico de 16 câmeras (ao vivo
direto), analíticos em algumas câmeras e as telas pedindo o que pedem (painel, central de eventos e tempo
real, linha do tempo, imagem da gravação). Mede memória, threads e arquivos abertos ao longo do tempo
(tendência por hora depois do aquecimento), processador, câmeras no ar e gravando, um gravador por câmera,
buracos na gravação de cada câmera (duração real dos arquivos, lidos antes da limpeza), tempo de resposta da
API e o espaço usado contra o limite. Opções: `--minutos`, `--aquecimento`, `--limite-gb`, `--kbps` (taxa do
fluxo principal simulado), `--mosaico`, `--analiticos`, `--limite-crescimento-mb`, `--limite-p95-ms`.
Um degrau de memória que depois para (um cache chegando ao tamanho máximo) não reprova o teste. Se a reta passa do
limite, o teste olha a segunda metade do período, desde que ela tenha pelo menos 10 minutos: reprova só se a memória
continuar crescendo ali.

Resultado de 16/12/2026 ([relatório](teste_estabilidade_20261216_0253.md)): **128 câmeras por 60 minutos**
no computador de desenvolvimento (4 núcleos, 15,7 GB, **sem placa de vídeo**), câmeras simuladas 1080p a
1000 kbit/s + 360p, trechos de 60 s, limite de 12 GB, 2 estações × 16 câmeras ao vivo, analíticos em 4
câmeras. Todas as verificações passaram:

| Medida | Resultado |
|---|---|
| Câmeras no ar e gravando | 128 de 128 em todas as amostras; todas gravando 5 s depois do cadastro |
| Gravadores | sempre 128 (um por câmera) |
| Buracos na gravação | nenhum (60 trechos por câmera, duração real) |
| Limite de espaço (12 GB) | máximo 12,3 GB; a limpeza apagou as mais antigas o teste inteiro |
| Memória do servidor | 629 → 652 MB depois do aquecimento (+27 MB/h, abaixo do limite de 60 MB/h) |
| Memória do processo de IA | 231 MB, estável |
| Threads / arquivos abertos do servidor | 866 / 829, estáveis |
| Processador | servidor 45 % de um núcleo, FFmpeg 54 %, IA 105 % (sem placa de vídeo); máquina 69 % |
| Tempo de resposta da API (p95) | painel 62 ms, eventos 47 ms, câmeras 112 ms, linha do tempo 49 ms, imagem da gravação 305 ms; nenhum erro |
| Parada | 1,0 s, nenhum processo sobrando |

Os FFmpeg somam ~8,2 GB de memória residente (~64 MB por gravador, contando as bibliotecas compartilhadas
em cada processo, então o uso real é menor): para 128 câmeras, prever **16 GB de RAM** no servidor.

A primeira execução encontrou o defeito mais grave da etapa: **a limpeza por espaço nunca rodava** sem
marcadores *manter* (22 GB com limite de 12 GB em 25 minutos; numa instalação real, o disco enche e a
gravação para). Corrigido; a segunda execução acima segurou o limite. O relatório da segunda execução foi
reavaliado com a janela de gravação corrigida no próprio teste (o trecho ainda em gravação no fim contava
como buraco — ver nota no relatório).

**Depois das threads compartilhadas** ([relatório](teste_estabilidade_20261216_1102_threads.md), mesmas condições,
60 minutos): o servidor passou de **866 para 196 threads** com 128 câmeras (detalhes em
[ARQUITETURA.md](../ARQUITETURA.md#threads-por-câmera)). As demais verificações do servidor continuaram passando:

- câmeras no ar e gravando, sem buraco na gravação;
- limite de espaço respeitado;
- arquivos abertos estáveis (675 → 673);
- memória do servidor 571 → 604 MB (+39 MB/h);
- API com p95 entre 48 e 327 ms;
- parada em 1,2 s.

A verificação da memória do **processo de IA** falhou nessa execução, e a causa foi encontrada:

- A memória subiu uma vez, de 403 para 552 MB aos 17 minutos, e ficou parada até o fim.
- O degrau foi o primeiro lote de 4 imagens do detector: no processador, o ONNX Runtime guardava um plano de memória
  para o maior lote já visto.
- Com o plano desligado (mesma velocidade), a execução seguinte passou em tudo
  ([relatório](teste_estabilidade_20261216_1255_memoria-ia.md)):
  - processo de IA em 327 → 351 MB (média de 346 MB contra 506 MB);
  - servidor em 567 → 588 MB (+21 MB/h);
  - 196 threads;
  - nenhum buraco na gravação.

Detalhes em [MODERNIZACAO.md](../historico/MODERNIZACAO.md), no fim.

Este computador não tem placa de vídeo, e a IA rodou no processador. Com placa de vídeo (de qualquer fabricante)
e as câmeras do cliente, a medição é feita em cada instalação (ver *Dimensionar cada servidor*, acima).
