# Teste de carga do Vision IA — 2026-12-18 23:10

Computador: {'sistema': 'Linux 6.18.44-fc-v2836', 'processador': 'Intel(R) Xeon(R) Processor @ 2.30GHz', 'nucleos_logicos': 4, 'nucleos_fisicos': 4, 'ram_gb': 15.7, 'python': '3.13.18'}

Aceleração de vídeo usada pelo servidor: none · Analíticos: 5 análises/s por câmera · Mosaico: 8 quadros/s · Limite de processador: 80%

| Câmeras | Cenário | Processador (sistema) | Núcleos (servidor) | Memória (MB) | FFmpeg | Ao vivo | Análises/s por câmera | GPU | Resultado |
|---:|---|---:|---:|---:|---:|---|---|---|---|
| 32 | gravacao | 7.33% (pico 8.8%) | 0.22 | 646 | 32 |  |  |  | OK |
| 32 | ao_vivo_direto | 15.57% (pico 19.7%) | 0.46 | 1117 | 64 | direto 558 kbps, 0 sem vídeo |  |  | OK |
| 64 | gravacao | 13.8% (pico 20.8%) | 0.42 | 1275 | 64 |  |  |  | OK |
| 64 | ao_vivo_direto | 32.27% (pico 40.3%) | 0.97 | 2109 | 128 | direto 558 kbps, 0 sem vídeo |  |  | OK |
| 128 | gravacao | 28.67% (pico 35.3%) | 0.9 | 2409 | 128 |  |  |  | OK |
| 128 | ao_vivo_direto | 60.4% (pico 70.5%) | 1.96 | 4157 | 256 | direto 854 kbps, 0 sem vídeo |  |  | OK |
| 256 | gravacao | 69.8% (pico 84.4%) | 2.18 | 4553 | 256 |  |  |  | OK |
| 256 | ao_vivo_direto | —% (pico —%) | — | — | — |  |  |  | acima: o servidor deixou de responder à API (ReadTimeout) durante a etapa |

## Capacidade medida (maior quantidade dentro dos limites)

- **gravacao**: 256 câmeras
- **ao_vivo_direto**: 128 câmeras

Os números valem para este computador. Repita o teste no servidor de produção (mesma placa de vídeo, mesmas câmeras) para dimensionar a instalação.
