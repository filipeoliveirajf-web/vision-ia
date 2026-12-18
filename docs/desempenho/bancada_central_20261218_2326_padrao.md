# Bancada de carga da Central — 2026-12-18 23:18 (padrao)

**Computador:** Intel(R) Xeon(R) Processor @ 2.30GHz · 4 núcleos físicos / 4 lógicos · 15.7 GB · Linux 6.18.44-fc-v2836 · Python 3.13.18 · postgres (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) · Central 2.0.0

**Carga por câmera:** 2.0 eventos/min em média · métricas de cada servidor a cada 15 s · 16 câmeras por servidor, 4 servidores por instalação · rajada de 5 eventos por câmera · medição de 60 s depois de 20 s de aquecimento.

Os servidores simulados rodam no mesmo computador da Central (coluna *Bancada*): numa instalação real eles ficam em outros computadores, então estes números são conservadores. Processador em % do computador inteiro.

| Câmeras | Servidores | Central (proc. / pico / MB) | PostgreSQL (proc. / MB) | Bancada (proc.) | Banco | Eventos/s | Atraso eventos (mediana / p95 / máx.) | Telas p95 | Rajada | Configuração a todos | Resultado |
|---:|---:|---|---|---:|---:|---:|---|---:|---|---:|---|
| 32 | 2/2 | 0.7% / 1.2% / 119 | 0.2% / 165 | 0.5% | 9.2 MB | 1.0 | 0.15 / 0.23 / 0.25 s | 8 ms | 160 em 0.51 s | 0.03 s | dentro do limite |
| 64 | 4/4 | 0.9% / 1.2% / 120 | 0.2% / 200 | 0.6% | 9.5 MB | 2.3 | 0.15 / 0.24 / 0.25 s | 12 ms | 320 em 0.51 s | 0.03 s | dentro do limite |
| 128 | 8/8 | 1.2% / 1.8% / 121 | 0.4% / 236 | 0.8% | 10.0 MB | 4.5 | 0.13 / 0.23 / 0.25 s | 13 ms | 640 em 0.52 s | 1.13 s | dentro do limite |
| 256 | 16/16 | 1.8% / 2.5% / 124 | 0.6% / 284 | 1.2% | 11.2 MB | 8.8 | 0.13 / 0.24 / 0.25 s | 19 ms | 1280 em 1.02 s | 0.12 s | dentro do limite |
| 512 | 32/32 | 2.7% / 5.0% / 128 | 1.1% / 379 | 1.7% | 13.2 MB | 17.4 | 0.12 / 0.24 / 0.25 s | 39 ms | 2560 em 1.02 s | 0.21 s | dentro do limite |
| 1024 | 64/64 | 5.2% / 8.7% / 124 | 1.9% / 388 | 3.0% | 17.5 MB | 33.8 | 0.12 / 0.24 / 0.28 s | 85 ms | 5120 em 3.58 s | 0.89 s | dentro do limite |

**Maior etapa dentro do limite:** 1024 câmeras.

**Reconexão em massa:** 64 servidores caíram e voltaram juntos; todos conectados em 0.91 s e filas de eventos vazias em 2.8 s.

**Totais:** 16963 eventos gerados, 16963 gravados na Central (reenvios depois de quedas não duplicam), 188 comandos respondidos.

Tempo das telas na última etapa medida (mediana / p95 / máximo, ms):

- `/api/painel`: 8 / 14 / 31
- `/api/servidores`: 13 / 20 / 25
- `/api/cameras`: 56 / 78 / 117
- `/api/mapa`: 65 / 103 / 166
- `/api/eventos`: 18 / 22 / 27
- `/api/sincronizacao`: 63 / 114 / 269
- `/api/alertas`: 5 / 8 / 11

Limites: atraso p95 ≤ 5.0 s, telas p95 ≤ 1000 ms, Central + PostgreSQL ≤ 80% do processador, todos os servidores conectados, nenhum evento perdido, rajada e configuração confirmadas no prazo.
