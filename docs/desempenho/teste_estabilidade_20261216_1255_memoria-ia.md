# Teste de estabilidade — 2026-12-16T11:53:57

128 câmeras por 60.0 min. Máquina: x86_64 · 4 núcleos · 15.7 GB · sem placa de vídeo. Câmeras simuladas (1080p a 1000 kbit/s + 360p, H.264 15 q/s), trechos de 60 s, limite de espaço 12 GB, ao vivo direto em 2 estações × 16 câmeras, analíticos em 4 câmeras a 2/s. Aquecimento de 10 min fora das tendências.

**Resultado: todas as verificações passaram**

| Verificação | Resultado | Detalhe |
|---|---|---|
| Câmeras no ar e gravando o tempo todo | ok | pior amostra: 128 no ar, 128 gravando de 128 |
| Um gravador por câmera (sem duplicados) | ok | gravadores vistos: [128] |
| Gravação contínua (nenhum buraco acima de 3 s) | ok | 0 câmera(s) com buraco; 0.0 s sem gravar somando todas |
| Memória do servidor estável | ok | 567 → 588 MB depois do aquecimento; tendência +20.9 MB/h (limite 60 MB/h) |
| Memória do processo de IA estável | ok | 327 → 351 MB depois do aquecimento; tendência +6.2 MB/h (limite 60 MB/h) |
| Threads do servidor estáveis | ok | 196 → 196 (pico 197) |
| Arquivos abertos do servidor estáveis | ok | 632 → 634 (pico 634) |
| Limite de espaço respeitado | ok | máximo 12.3 GB com limite de 12 GB |
| Tempo de resposta da API | ok | painel (/api/system): p95 66 ms; eventos (lista): p95 47 ms; câmeras (lista): p95 112 ms; linha do tempo: p95 51 ms; imagem da gravação: p95 298 ms |
| Parada em ordem | ok | código 0 em 1.3 s; sobraram 0 |

## Uso de recursos (média do teste)

| | Processador (% de 1 núcleo) | Memória |
|---|---:|---:|
| Servidor | 44% | 575 MB |
| FFmpeg (todos) | 55% | 8250 MB |
| Processo de IA | 105% | 346 MB |
| Computador inteiro | 70% de todos os núcleos | |

## Ao longo do tempo

| min | no ar | gravando | servidor MB | threads | arquivos | IA MB | CPU % | gravações GB |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 128 | 128 | 237 | 192 | 618 | 0 | 100 | 0.0 |
| 2 | 128 | 128 | 522 | 197 | 637 | 322 | 70 | 2.1 |
| 5 | 128 | 128 | 555 | 196 | 633 | 322 | 78 | 4.5 |
| 7 | 128 | 128 | 563 | 196 | 632 | 325 | 79 | 6.5 |
| 10 | 128 | 128 | 567 | 196 | 632 | 327 | 79 | 8.6 |
| 12 | 128 | 128 | 570 | 196 | 632 | 327 | 77 | 10.6 |
| 14 | 128 | 128 | 573 | 196 | 632 | 352 | 73 | 12.0 |
| 16 | 128 | 128 | 575 | 196 | 632 | 352 | 60 | 12.2 |
| 19 | 128 | 128 | 578 | 196 | 632 | 352 | 67 | 11.4 |
| 21 | 128 | 128 | 580 | 196 | 632 | 352 | 75 | 11.6 |
| 23 | 128 | 128 | 581 | 196 | 632 | 354 | 72 | 11.9 |
| 25 | 128 | 128 | 582 | 196 | 632 | 354 | 64 | 12.1 |
| 28 | 128 | 128 | 582 | 196 | 632 | 355 | 60 | 12.2 |
| 30 | 128 | 128 | 583 | 196 | 632 | 355 | 79 | 11.5 |
| 32 | 128 | 128 | 584 | 196 | 632 | 355 | 73 | 11.7 |
| 34 | 128 | 128 | 585 | 196 | 633 | 355 | 71 | 11.9 |
| 37 | 128 | 128 | 586 | 196 | 633 | 355 | 57 | 12.1 |
| 39 | 128 | 128 | 586 | 196 | 633 | 355 | 78 | 11.8 |
| 41 | 128 | 128 | 586 | 196 | 633 | 354 | 75 | 11.6 |
| 44 | 128 | 128 | 587 | 196 | 633 | 354 | 78 | 11.8 |
| 46 | 128 | 128 | 588 | 196 | 632 | 354 | 56 | 12.0 |
| 48 | 128 | 128 | 588 | 196 | 632 | 353 | 76 | 12.2 |
| 50 | 128 | 128 | 587 | 196 | 633 | 352 | 81 | 11.5 |
| 53 | 128 | 128 | 587 | 196 | 634 | 351 | 72 | 11.7 |
| 55 | 128 | 128 | 588 | 196 | 634 | 351 | 55 | 11.8 |
| 57 | 128 | 128 | 588 | 196 | 634 | 351 | 75 | 12.0 |
| 59 | 128 | 128 | 588 | 196 | 634 | 351 | 78 | 12.3 |
| 60 | 128 | 128 | 588 | 196 | 634 | 351 | 74 | 11.8 |

## Tempo de resposta da API (com tudo rodando)

| Tela | Pedidos | p50 | p95 | p99 | máx | erros |
|---|---:|---:|---:|---:|---:|---:|
| painel (/api/system) | 1757 | 26 ms | 66 ms | 115 ms | 238 ms | 0 |
| eventos (lista) | 713 | 12 ms | 47 ms | 96 ms | 217 ms | 0 |
| câmeras (lista) | 359 | 44 ms | 112 ms | 162 ms | 225 ms | 0 |
| linha do tempo | 713 | 9 ms | 51 ms | 112 ms | 213 ms | 0 |
| imagem da gravação | 240 | 209 ms | 298 ms | 342 ms | 440 ms | 0 |

## Gravação

7680 trechos lidos (duração real de cada arquivo) em 128 câmeras; 0 câmera(s) com algum buraco; maior buraco 0 s. Ao vivo: 241.2 MB recebidos por câmera assistida; 1386 mensagens na atualização em tempo real.
