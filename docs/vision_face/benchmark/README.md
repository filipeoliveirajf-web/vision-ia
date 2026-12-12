# Benchmark — 32 câmeras RTSP

Script: `scripts/face_benchmark.py`. Usa o **pipeline de produção** (`FacePipeline`), o mesmo leitor
de vídeo do sistema (FFmpeg por pipe, uma conexão por câmera) e uma galeria sintética de 5.000
assinaturas para a busca 1:N ter custo realista. A licença e as gravações no banco ficam fora do
caminho medido.

## Ambiente medido (12/12/2026)

- Contêiner Linux, **4 núcleos**, 15,7 GB RAM, **sem GPU** (backend `cpu`).
- 32 fluxos RTSP locais (mediamtx), H.264 768×432 a 12 fps, cópia em laço dos vídeos de teste.
- YuNet 320 + SFace, modo *direto* (quadro inteiro), fila de 2 quadros por câmera.

## Resultados

| Métrica | Alvo 2 análises/s | Alvo 1 análise/s |
|---|---|---|
| Câmeras decodificadas | 32 de 32, 12 fps cada (383 quadros/s) | 32 de 32 (383 quadros/s) |
| Análises por segundo (total) | 31,0 (≈ 0,97 por câmera) | 22,7 (≈ 0,71 por câmera) |
| Câmeras no alvo | 0 de 32 | 0 de 32 |
| Processamento P50 / P95 / P99 | 15,4 / 212,6 / 350,0 ms | 22,4 / 248,2 / 419,1 ms |
| Ponta a ponta P50 / P95 / P99 | 176 / 844 / 1025 ms | 233 / 1036 / 1424 ms |
| Descartes da fila | 668 | 276 |
| CPU do sistema (média / máx.) | 75% / 99,8% | 75% / 99,6% |
| RAM do processo | 384 MB | 379 MB |

Relatórios completos por câmera:
[2 análises/s](benchmark_32cam_cpu_20261212_0352.md) ·
[1 análise/s](benchmark_32cam_cpu_20261212_0354.md) (e os `.json`).

## Leitura honesta

- **4 núcleos não sustentam 32 câmeras com reconhecimento no alvo.** O processador fica saturado: só
  decodificar os 32 fluxos consome cerca de metade dele (os processos FFmpeg), e a IA divide o resto.
- O pipeline se comporta como projetado sob sobrecarga: **nenhuma câmera ficou sem análise** (todas entre
  0,87 e 1,04 análise/s), sem erros, sem fila crescendo (descartes em vez de atraso acumulado) e com
  memória estável.
- Com o alvo de 1/s o total caiu (22,7/s): o limitador de FPS por câmera somado ao intervalo entre
  quadros (12 fps) e à disputa de CPU faz a câmera perder a vez. Mesmo assim o atraso ficou limitado
  (P99 1,4 s).
- **GPU não foi medida aqui** (não há placa neste ambiente). Para 32 câmeras a recomendação é GPU
  NVIDIA/Intel para a IA e decodificação por hardware; rode o script no servidor do cliente antes de
  fechar o dimensionamento.

## Como reproduzir

```bash
python scripts/face_benchmark.py --rtsp "rtsp://usuario:senha@IP:554/canal{n}" --cameras 32 --fps 2 \
  --segundos 120 --backend auto --saida docs/vision_face/benchmark
```

`{n}` é trocado pelo número da câmera (1..32). O relatório traz FPS de decodificação e de análise por
câmera, latências P50/P95/P99, descartes, CPU, RAM e, com NVIDIA, uso e VRAM da GPU (nvidia-smi).
