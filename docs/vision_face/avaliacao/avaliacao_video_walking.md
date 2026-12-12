# Avaliação Vision Face — video

Gerado em 12/12/2026 03:55.
Detector: `face_detection_yunet.onnx` · Reconhecimento: `face_recognition_sface_2021dec.onnx`

> **Avaliação preliminar sem rótulos**: rastros de vídeo como identidades; pares de pessoas diferentes
> só entre rostos vistos juntos no mesmo quadro. Amostra pequena e de um único local:
> não serve para aprovar o módulo. Use o modo pasta com um conjunto autorizado e representativo.

| Grupo | Pares genuínos | Pares impostores | EER | Limiar no EER | AUC | Limiar p/ FAR 1% (FRR) | Limiar p/ FAR 0,1% (FRR) |
|---|---|---|---|---|---|---|---|
| todos | 131 | 110 | 2.05% | 0.33 | 0.9990 | 0.35 (2.3%) | 0.37 (8.4%) |

## Curva (todos)

| Limiar | FAR | FRR |
|---|---|---|
| 0.10 | 97.273% | 0.00% |
| 0.15 | 89.091% | 0.00% |
| 0.20 | 59.091% | 0.00% |
| 0.25 | 20.909% | 0.00% |
| 0.30 | 3.636% | 0.00% |
| 0.35 | 0.909% | 2.29% |
| 0.40 | 0.000% | 10.69% |
| 0.45 | 0.000% | 12.98% |
| 0.50 | 0.000% | 14.50% |
| 0.55 | 0.000% | 19.85% |
| 0.60 | 0.000% | 31.30% |
| 0.65 | 0.000% | 41.22% |
| 0.70 | 0.000% | 58.78% |
| 0.75 | 0.000% | 70.23% |
| 0.80 | 0.000% | 81.68% |
| 0.85 | 0.000% | 96.95% |
| 0.90 | 0.000% | 100.00% |
| 0.95 | 0.000% | 100.00% |

Dados de entrada: {"quadros": 366, "rastros": 5, "pares_de_rastros_simultaneos": 1}
