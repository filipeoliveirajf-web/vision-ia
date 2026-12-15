# Teste de carga do Vision IA — 2026-12-15 16:56

Computador: {'sistema': 'Linux 6.18.44-fc-v1782', 'processador': 'x86_64', 'nucleos_logicos': 4, 'nucleos_fisicos': 4, 'ram_gb': 15.7, 'python': '3.13.18'}

Aceleração de vídeo usada pelo servidor: none · Analíticos: 5 análises/s por câmera · Mosaico: 8 quadros/s · Limite de processador: 80%

| Câmeras | Cenário | Processador (sistema) | Núcleos (servidor) | Memória (MB) | FFmpeg | Ao vivo | Análises/s por câmera | GPU | Resultado |
|---:|---|---:|---:|---:|---:|---|---|---|---|
| 8 | analiticos | 47.77% (pico 61.1%) | 1.87 | 759 | 24 |  | 2.79/5 (mín. 2.73) · fila 540.02 ms · detector/s por câmera: alta 0.92, normal 0.92, baixa 0.9 |  | acima: análises abaixo de 80% do pedido (mínimo 2.73 por câmera) |

## Capacidade medida (maior quantidade dentro dos limites)

- **analiticos**: nenhuma etapa dentro dos limites

Os números valem para este computador. Repita o teste no servidor de produção (mesma placa de vídeo, mesmas câmeras) para dimensionar a instalação.
