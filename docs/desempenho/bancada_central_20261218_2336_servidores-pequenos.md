# Bancada de carga da Central — 2026-12-18 23:27 (servidores-pequenos)

**Computador:** Intel(R) Xeon(R) Processor @ 2.30GHz · 4 núcleos físicos / 4 lógicos · 15.7 GB · Linux 6.18.44-fc-v2836 · Python 3.13.18 · postgres (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) · Central 2.0.0

**Carga por câmera:** 2.0 eventos/min em média · métricas de cada servidor a cada 15 s · 4 câmeras por servidor, 4 servidores por instalação · rajada de 5 eventos por câmera · medição de 60 s depois de 20 s de aquecimento.

Os servidores simulados rodam no mesmo computador da Central (coluna *Bancada*): numa instalação real eles ficam em outros computadores, então estes números são conservadores. Processador em % do computador inteiro.

| Câmeras | Servidores | Central (proc. / pico / MB) | PostgreSQL (proc. / MB) | Bancada (proc.) | Banco | Eventos/s | Atraso eventos (mediana / p95 / máx.) | Telas p95 | Rajada | Configuração a todos | Resultado |
|---:|---:|---|---|---:|---:|---:|---|---:|---|---:|---|
| 32 | 8/8 | 0.7% / 1.2% / 120 | 0.2% / 275 | 0.6% | 9.2 MB | 0.9 | 0.12 / 0.24 / 0.25 s | 9 ms | 160 em 0.51 s | 0.05 s | dentro do limite |
| 64 | 16/16 | 1.1% / 1.8% / 123 | 0.4% / 286 | 0.9% | 9.7 MB | 2.2 | 0.11 / 0.24 / 0.25 s | 15 ms | 320 em 0.51 s | 0.2 s | dentro do limite |
| 128 | 32/32 | 1.4% / 2.5% / 126 | 0.5% / 299 | 1.1% | 10.4 MB | 4.4 | 0.13 / 0.24 / 0.25 s | 20 ms | 640 em 0.51 s | 1.41 s | dentro do limite |
| 256 | 64/64 | 2.4% / 3.5% / 133 | 1.1% / 329 | 1.9% | 11.9 MB | 8.2 | 0.12 / 0.24 / 0.25 s | 45 ms | 1280 em 1.02 s | 0.59 s | dentro do limite |
| 512 | 128/128 | 3.7% / 6.7% / 132 | 1.7% / 388 | 2.9% | 14.7 MB | 17.0 | 0.13 / 0.24 / 0.25 s | 80 ms | 2560 em 1.53 s | 0.91 s | dentro do limite |
| 1024 | 256/256 | 7.2% / 12.2% / 161 | 2.9% / 402 | 5.9% | 21.1 MB | 34.2 | 0.12 / 0.23 / 0.26 s | 187 ms | 5120 em 5.59 s | 2.44 s | dentro do limite |

**Maior etapa dentro do limite:** 1024 câmeras.

**Reconexão em massa:** 256 servidores caíram e voltaram juntos; todos conectados em 4.99 s e filas de eventos vazias em 7.0 s.

**Totais:** 17309 eventos gerados, 17309 gravados na Central (reenvios depois de quedas não duplicam), 752 comandos respondidos.

Tempo das telas na última etapa medida (mediana / p95 / máximo, ms):

- `/api/painel`: 9 / 13 / 16
- `/api/servidores`: 30 / 34 / 35
- `/api/cameras`: 47 / 61 / 108
- `/api/mapa`: 109 / 165 / 187
- `/api/eventos`: 14 / 22 / 34
- `/api/sincronizacao`: 174 / 252 / 280
- `/api/alertas`: 4 / 7 / 12

Limites: atraso p95 ≤ 5.0 s, telas p95 ≤ 1000 ms, Central + PostgreSQL ≤ 80% do processador, todos os servidores conectados, nenhum evento perdido, rajada e configuração confirmadas no prazo.
