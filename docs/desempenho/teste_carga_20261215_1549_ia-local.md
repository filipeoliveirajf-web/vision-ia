# Teste de carga do Vision IA — 2026-12-15 15:49

Computador: {'sistema': 'Linux 6.18.44-fc-v1782', 'processador': 'x86_64', 'nucleos_logicos': 4, 'nucleos_fisicos': 4, 'ram_gb': 15.7, 'python': '3.13.18'}

Aceleração de vídeo usada pelo servidor: none · Analíticos: 5 análises/s por câmera · Mosaico: 8 quadros/s · Limite de processador: 80%

| Câmeras | Cenário | Processador (sistema) | Núcleos (servidor) | Memória (MB) | FFmpeg | Ao vivo | Análises/s por câmera | GPU | Resultado |
|---:|---|---:|---:|---:|---:|---|---|---|---|
| 8 | analiticos | 50.07% (pico 64.1%) | 1.93 | 748 | 24 |  | 2.62/5 (mín. 2.52) |  | acima: análises abaixo de 80% do pedido (mínimo 2.52 por câmera) |
| 8 | completo | 49.57% (pico 63.5%) | 1.9 | 756 | 24 | direto 561 kbps, 0 sem vídeo | 2.78/5 (mín. 2.75) |  | acima: análises abaixo de 80% do pedido (mínimo 2.75 por câmera) |

## Capacidade medida (maior quantidade dentro dos limites)

- **analiticos**: nenhuma etapa dentro dos limites
- **completo**: nenhuma etapa dentro dos limites

Os números valem para este computador. Repita o teste no servidor de produção (mesma placa de vídeo, mesmas câmeras) para dimensionar a instalação.
