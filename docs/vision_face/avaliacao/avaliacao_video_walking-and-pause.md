# Avaliação Vision Face — video

Gerado em 12/12/2026 03:54.
Detector: `face_detection_yunet.onnx` · Reconhecimento: `face_recognition_sface_2021dec.onnx`

> **Avaliação preliminar sem rótulos**: rastros de vídeo como identidades; pares de pessoas diferentes
> só entre rostos vistos juntos no mesmo quadro. Amostra pequena e de um único local:
> não serve para aprovar o módulo. Use o modo pasta com um conjunto autorizado e representativo.

| Grupo | Pares genuínos | Pares impostores | EER | Limiar no EER | AUC | Limiar p/ FAR 1% (FRR) | Limiar p/ FAR 0,1% (FRR) |
|---|---|---|---|---|---|---|---|
| todos | 8977 | 9456 | 0.10% | 0.39 | 1.0000 | 0.32 (0.0%) | 0.39 (0.1%) |

## Curva (todos)

| Limiar | FAR | FRR |
|---|---|---|
| 0.10 | 54.241% | 0.00% |
| 0.15 | 37.204% | 0.00% |
| 0.20 | 22.917% | 0.00% |
| 0.25 | 7.931% | 0.00% |
| 0.30 | 1.618% | 0.00% |
| 0.35 | 0.381% | 0.00% |
| 0.40 | 0.063% | 0.18% |
| 0.45 | 0.011% | 0.43% |
| 0.50 | 0.011% | 1.17% |
| 0.55 | 0.000% | 2.97% |
| 0.60 | 0.000% | 5.04% |
| 0.65 | 0.000% | 8.91% |
| 0.70 | 0.000% | 14.43% |
| 0.75 | 0.000% | 23.42% |
| 0.80 | 0.000% | 35.45% |
| 0.85 | 0.000% | 50.40% |
| 0.90 | 0.000% | 72.92% |
| 0.95 | 0.000% | 99.37% |

Dados de entrada: {"quadros": 545, "rastros": 7, "pares_de_rastros_simultaneos": 4}
