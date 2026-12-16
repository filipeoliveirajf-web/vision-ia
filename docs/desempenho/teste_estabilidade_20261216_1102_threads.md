# Teste de estabilidade — 2026-12-16T10:00:39

128 câmeras por 60.0 min. Máquina: x86_64 · 4 núcleos · 15.7 GB · sem placa de vídeo. Câmeras simuladas (1080p a 1000 kbit/s + 360p, H.264 15 q/s), trechos de 60 s, limite de espaço 12 GB, ao vivo direto em 2 estações × 16 câmeras, analíticos em 4 câmeras a 2/s. Aquecimento de 10 min fora das tendências.

**Resultado: HÁ FALHAS**

| Verificação | Resultado | Detalhe |
|---|---|---|
| Câmeras no ar e gravando o tempo todo | ok | pior amostra: 128 no ar, 128 gravando de 128 |
| Um gravador por câmera (sem duplicados) | ok | gravadores vistos: [128] |
| Gravação contínua (nenhum buraco acima de 3 s) | ok | 0 câmera(s) com buraco; 0.0 s sem gravar somando todas |
| Memória do servidor estável | ok | 571 → 606 MB depois do aquecimento; tendência +38.8 MB/h (limite 60 MB/h) |
| Memória do processo de IA estável | **falhou** | 403 → 552 MB depois do aquecimento; tendência +137.7 MB/h (limite 60 MB/h) |
| Threads do servidor estáveis | ok | 196 → 196 (pico 197) |
| Arquivos abertos do servidor estáveis | ok | 675 → 673 (pico 677) |
| Limite de espaço respeitado | ok | máximo 12.3 GB com limite de 12 GB |
| Tempo de resposta da API | ok | painel (/api/system): p95 63 ms; eventos (lista): p95 48 ms; câmeras (lista): p95 122 ms; linha do tempo: p95 49 ms; imagem da gravação: p95 327 ms |
| Parada em ordem | ok | código 0 em 1.2 s; sobraram 0 |

## Uso de recursos (média do teste)

| | Processador (% de 1 núcleo) | Memória |
|---|---:|---:|
| Servidor | 43% | 583 MB |
| FFmpeg (todos) | 55% | 8210 MB |
| Processo de IA | 105% | 506 MB |
| Computador inteiro | 69% de todos os núcleos | |

## Ao longo do tempo

| min | no ar | gravando | servidor MB | threads | arquivos | IA MB | CPU % | gravações GB |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 128 | 128 | 239 | 191 | 658 | 0 | 100 | 0.0 |
| 2 | 128 | 128 | 529 | 196 | 674 | 385 | 65 | 2.1 |
| 5 | 128 | 128 | 558 | 197 | 679 | 403 | 58 | 4.1 |
| 7 | 128 | 128 | 567 | 196 | 676 | 403 | 57 | 6.1 |
| 9 | 128 | 128 | 570 | 196 | 675 | 403 | 55 | 8.1 |
| 11 | 128 | 128 | 572 | 196 | 675 | 403 | 61 | 10.1 |
| 14 | 128 | 128 | 578 | 196 | 675 | 403 | 78 | 11.5 |
| 16 | 128 | 128 | 579 | 196 | 676 | 403 | 75 | 11.7 |
| 18 | 128 | 128 | 581 | 196 | 676 | 552 | 73 | 11.9 |
| 20 | 128 | 128 | 583 | 197 | 677 | 552 | 60 | 12.1 |
| 23 | 128 | 128 | 585 | 197 | 677 | 552 | 81 | 12.3 |
| 25 | 128 | 128 | 587 | 196 | 673 | 552 | 77 | 11.6 |
| 27 | 128 | 128 | 588 | 196 | 674 | 552 | 76 | 11.7 |
| 29 | 128 | 128 | 590 | 196 | 674 | 552 | 55 | 11.9 |
| 32 | 128 | 128 | 592 | 196 | 675 | 552 | 76 | 12.2 |
| 34 | 128 | 128 | 593 | 196 | 674 | 552 | 79 | 11.5 |
| 36 | 128 | 128 | 594 | 196 | 674 | 552 | 74 | 11.6 |
| 38 | 128 | 128 | 595 | 196 | 674 | 552 | 56 | 11.9 |
| 41 | 128 | 128 | 599 | 196 | 674 | 552 | 58 | 12.1 |
| 43 | 128 | 128 | 600 | 196 | 674 | 552 | 81 | 12.3 |
| 45 | 128 | 128 | 600 | 196 | 673 | 552 | 76 | 11.6 |
| 48 | 128 | 128 | 601 | 196 | 673 | 552 | 73 | 11.7 |
| 50 | 128 | 128 | 602 | 196 | 673 | 552 | 56 | 12.0 |
| 52 | 128 | 128 | 603 | 196 | 673 | 552 | 61 | 12.1 |
| 54 | 128 | 128 | 603 | 196 | 673 | 552 | 78 | 11.4 |
| 57 | 128 | 128 | 604 | 196 | 673 | 552 | 79 | 11.6 |
| 59 | 128 | 128 | 606 | 196 | 673 | 552 | 58 | 11.8 |
| 60 | 128 | 128 | 606 | 196 | 673 | 552 | 71 | 11.8 |

## Tempo de resposta da API (com tudo rodando)

| Tela | Pedidos | p50 | p95 | p99 | máx | erros |
|---|---:|---:|---:|---:|---:|---:|
| painel (/api/system) | 1756 | 25 ms | 63 ms | 125 ms | 358 ms | 0 |
| eventos (lista) | 713 | 13 ms | 48 ms | 96 ms | 160 ms | 0 |
| câmeras (lista) | 359 | 43 ms | 122 ms | 176 ms | 274 ms | 0 |
| linha do tempo | 713 | 10 ms | 49 ms | 105 ms | 123 ms | 0 |
| imagem da gravação | 240 | 210 ms | 327 ms | 441 ms | 1031 ms | 0 |

## Gravação

7680 trechos lidos (duração real de cada arquivo) em 128 câmeras; 0 câmera(s) com algum buraco; maior buraco 0 s. Ao vivo: 241.2 MB recebidos por câmera assistida; 1399 mensagens na atualização em tempo real.
