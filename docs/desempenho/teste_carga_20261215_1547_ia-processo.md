# Teste de carga do Vision IA — 2026-12-15 15:47

Computador: {'sistema': 'Linux 6.18.44-fc-v1782', 'processador': 'x86_64', 'nucleos_logicos': 4, 'nucleos_fisicos': 4, 'ram_gb': 15.7, 'python': '3.13.18'}

Aceleração de vídeo usada pelo servidor: none · Analíticos: 5 análises/s por câmera · Mosaico: 8 quadros/s · Limite de processador: 80%

| Câmeras | Cenário | Processador (sistema) | Núcleos (servidor) | Memória (MB) | FFmpeg | Ao vivo | Análises/s por câmera | GPU | Resultado |
|---:|---|---:|---:|---:|---:|---|---|---|---|
| 8 | analiticos | 51.03% (pico 63.7%) | 1.95 | 761 | 24 |  | 2.55/5 (mín. 2.47) |  | acima: análises abaixo de 80% do pedido (mínimo 2.47 por câmera) |
| 8 | completo | 52.15% (pico 65.5%) | 1.96 | 768 | 24 | direto 561 kbps, 0 sem vídeo | 2.71/5 (mín. 2.63) |  | acima: análises abaixo de 80% do pedido (mínimo 2.63 por câmera) |

## Capacidade medida (maior quantidade dentro dos limites)

- **analiticos**: nenhuma etapa dentro dos limites
- **completo**: nenhuma etapa dentro dos limites

Os números valem para este computador. Repita o teste no servidor de produção (mesma placa de vídeo, mesmas câmeras) para dimensionar a instalação.
