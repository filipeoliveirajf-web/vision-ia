# Teste de estabilidade — 2026-12-16T01:51:19

128 câmeras por 60.0 min. Máquina: x86_64 · 4 núcleos · 15.7 GB · sem placa de vídeo. Câmeras simuladas (1080p a 1000 kbit/s + 360p, H.264 15 q/s), trechos de 60 s, limite de espaço 12.0 GB, ao vivo direto em 2 estações × 16 câmeras, analíticos em 4 câmeras a 2/s. Aquecimento de 10 min fora das tendências.

**Resultado: todas as verificações passaram**

> Reavaliado com a janela de gravação corrigida: na execução, o fim da janela foi calculado depois da última leitura dos arquivos (~100 s com 128 câmeras), e o trecho que ainda estava sendo gravado no fim do teste (início aos 3542 s, igual em todas as câmeras) contou como buraco. Nenhum outro buraco em 60 trechos por câmera.

| Verificação | Resultado | Detalhe |
|---|---|---|
| Câmeras no ar e gravando o tempo todo | ok | pior amostra: 128 no ar, 128 gravando de 128 |
| Um gravador por câmera (sem duplicados) | ok | gravadores vistos: [128] |
| Gravação contínua (nenhum buraco acima de 3 s) | ok | 0 câmera(s) com buraco; 0.0 s sem gravar somando todas |
| Memória do servidor estável | ok | 629 → 652 MB depois do aquecimento; tendência +27.3 MB/h (limite 60 MB/h) |
| Memória do processo de IA estável | ok | 231 → 231 MB depois do aquecimento; tendência -0.2 MB/h (limite 60 MB/h) |
| Threads do servidor estáveis | ok | 866 → 866 (pico 867) |
| Arquivos abertos do servidor estáveis | ok | 829 → 829 (pico 831) |
| Limite de espaço respeitado | ok | máximo 12.3 GB com limite de 12.0 GB |
| Tempo de resposta da API | ok | painel (/api/system): p95 62 ms; eventos (lista): p95 47 ms; câmeras (lista): p95 112 ms; linha do tempo: p95 49 ms; imagem da gravação: p95 305 ms |
| Parada em ordem | ok | código 0 em 1.0 s; sobraram 0 |

## Uso de recursos (média do teste)

| | Processador (% de 1 núcleo) | Memória |
|---|---:|---:|
| Servidor | 45% | 635 MB |
| FFmpeg (todos) | 54% | 8236 MB |
| Processo de IA | 105% | 230 MB |
| Computador inteiro | 69% de todos os núcleos | |

## Ao longo do tempo

| min | no ar | gravando | servidor MB | threads | arquivos | IA MB | CPU % | gravações GB |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 128 | 128 | 282 | 792 | 705 | 0 | 66 | 0.0 |
| 2 | 128 | 128 | 587 | 866 | 832 | 231 | 65 | 2.1 |
| 5 | 128 | 128 | 616 | 866 | 829 | 231 | 58 | 4.1 |
| 7 | 128 | 128 | 625 | 866 | 829 | 231 | 68 | 6.1 |
| 9 | 128 | 128 | 628 | 866 | 829 | 231 | 78 | 8.2 |
| 11 | 128 | 128 | 630 | 866 | 829 | 231 | 76 | 10.2 |
| 14 | 128 | 128 | 632 | 866 | 829 | 231 | 77 | 11.6 |
| 16 | 128 | 128 | 634 | 866 | 829 | 231 | 59 | 11.8 |
| 18 | 128 | 128 | 635 | 866 | 830 | 231 | 63 | 11.9 |
| 20 | 128 | 128 | 636 | 866 | 830 | 231 | 75 | 12.2 |
| 23 | 128 | 128 | 639 | 866 | 831 | 231 | 78 | 11.4 |
| 25 | 128 | 128 | 641 | 866 | 829 | 231 | 76 | 11.7 |
| 27 | 128 | 128 | 642 | 866 | 829 | 231 | 57 | 11.9 |
| 29 | 128 | 128 | 643 | 866 | 829 | 231 | 79 | 12.1 |
| 32 | 128 | 128 | 644 | 866 | 829 | 231 | 77 | 12.3 |
| 34 | 128 | 128 | 645 | 866 | 829 | 231 | 69 | 11.5 |
| 36 | 128 | 128 | 645 | 866 | 829 | 231 | 58 | 11.7 |
| 38 | 128 | 128 | 647 | 866 | 829 | 231 | 75 | 11.9 |
| 41 | 128 | 128 | 647 | 866 | 829 | 231 | 74 | 12.1 |
| 43 | 128 | 128 | 648 | 866 | 829 | 231 | 78 | 12.2 |
| 45 | 128 | 128 | 649 | 866 | 829 | 231 | 62 | 11.6 |
| 48 | 128 | 128 | 650 | 866 | 829 | 231 | 61 | 11.8 |
| 50 | 128 | 128 | 651 | 866 | 829 | 231 | 75 | 12.0 |
| 52 | 128 | 128 | 651 | 866 | 829 | 231 | 76 | 12.2 |
| 54 | 128 | 128 | 651 | 866 | 829 | 231 | 78 | 11.5 |
| 57 | 128 | 128 | 652 | 866 | 829 | 231 | 66 | 11.7 |
| 59 | 128 | 128 | 652 | 866 | 829 | 231 | 56 | 11.9 |
| 60 | 128 | 128 | 652 | 866 | 829 | 231 | 74 | 11.9 |

## Tempo de resposta da API (com tudo rodando)

| Tela | Pedidos | p50 | p95 | p99 | máx | erros |
|---|---:|---:|---:|---:|---:|---:|
| painel (/api/system) | 1756 | 25 ms | 62 ms | 108 ms | 220 ms | 0 |
| eventos (lista) | 713 | 12 ms | 47 ms | 94 ms | 267 ms | 0 |
| câmeras (lista) | 359 | 47 ms | 112 ms | 184 ms | 237 ms | 0 |
| linha do tempo | 713 | 10 ms | 49 ms | 96 ms | 211 ms | 0 |
| imagem da gravação | 240 | 192 ms | 305 ms | 400 ms | 619 ms | 0 |

## Gravação

7680 trechos lidos (duração real de cada arquivo) em 128 câmeras; 0 câmera(s) com algum buraco; maior buraco 0 s. Ao vivo: 241.2 MB recebidos por câmera assistida; 1444 mensagens na atualização em tempo real.
