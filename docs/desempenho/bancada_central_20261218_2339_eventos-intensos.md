# Bancada de carga da Central — 2026-12-18 23:36 (eventos-intensos)

**Computador:** Intel(R) Xeon(R) Processor @ 2.30GHz · 4 núcleos físicos / 4 lógicos · 15.7 GB · Linux 6.18.44-fc-v2836 · Python 3.13.18 · postgres (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) · Central 2.0.0

**Carga por câmera:** 20.0 eventos/min em média · métricas de cada servidor a cada 15 s · 16 câmeras por servidor, 4 servidores por instalação · rajada de 5 eventos por câmera · medição de 60 s depois de 20 s de aquecimento.

Os servidores simulados rodam no mesmo computador da Central (coluna *Bancada*): numa instalação real eles ficam em outros computadores, então estes números são conservadores. Processador em % do computador inteiro.

| Câmeras | Servidores | Central (proc. / pico / MB) | PostgreSQL (proc. / MB) | Bancada (proc.) | Banco | Eventos/s | Atraso eventos (mediana / p95 / máx.) | Telas p95 | Rajada | Configuração a todos | Resultado |
|---:|---:|---|---|---:|---:|---:|---|---:|---|---:|---|
| 256 | 16/16 | 2.0% / 2.8% / 123 | 0.8% / 338 | 1.1% | 13.6 MB | 85.2 | 0.13 / 0.24 / 0.25 s | 16 ms | 1280 em 0.51 s | 0.11 s | dentro do limite |
| 1024 | 64/64 | 8.8% / 12.5% / 126 | 1.6% / 856 | 3.2% | 31.5 MB | 342.9 | 0.12 / 0.24 / 0.28 s | 101 ms | 5120 em 1.54 s | 1.41 s | dentro do limite |

**Maior etapa dentro do limite:** 1024 câmeras.

**Reconexão em massa:** 64 servidores caíram e voltaram juntos; todos conectados em 0.74 s e filas de eventos vazias em 2.0 s.

**Totais:** 43822 eventos gerados, 43822 gravados na Central (reenvios depois de quedas não duplicam), 128 comandos respondidos.

Tempo das telas na última etapa medida (mediana / p95 / máximo, ms):

- `/api/painel`: 8 / 43 / 130
- `/api/servidores`: 11 / 35 / 69
- `/api/cameras`: 45 / 88 / 110
- `/api/mapa`: 61 / 319 / 380
- `/api/eventos`: 14 / 24 / 69
- `/api/sincronizacao`: 66 / 155 / 290
- `/api/alertas`: 4 / 13 / 94

Limites: atraso p95 ≤ 5.0 s, telas p95 ≤ 1000 ms, Central + PostgreSQL ≤ 80% do processador, todos os servidores conectados, nenhum evento perdido, rajada e configuração confirmadas no prazo.
