# Inventário de licenças — modelos e dependências do Vision Face

Revisado em 12/2026 para a versão 1.2.0. Antes de cada versão nova, confira se algo mudou na origem.

## Modelos distribuídos

| Arquivo | Função | Origem | Licença | SHA-256 |
|---|---|---|---|---|
| `face_detection_yunet.onnx` | Detecção (padrão) | ShiqiYu/libfacedetection.train (`yunet_n_320_320.onnx`) | BSD-3-Clause | `81dbde155e982455488235acb8ec2dec5d647edf7cf7080d33e4abb69b93a0d2` |
| `face_detection_yunet_2023mar.onnx` | Detecção (alternativa) | opencv/opencv_zoo | MIT | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `face_recognition_sface_2021dec.onnx` | Reconhecimento (128 dim.) | opencv/opencv_zoo | Apache-2.0 | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |

O servidor confere o SHA-256 antes de carregar (`app/face/modelos.py`) e o script
`scripts/baixar_modelos.sh` confere de novo no download.

## Modelos NÃO distribuídos (sem licença comercial)

| Modelo | Motivo |
|---|---|
| InsightFace (SCRFD `det_10g`, ArcFace `w600k_r50`, buffalo_*) | Pesos públicos liberados só para pesquisa não comercial |
| EdgeFace (Idiap) | Licença de pesquisa; removido na 1.2 |

O código sabe usar as famílias SCRFD e ArcFace **se o cliente tiver licença comercial própria** desses
pesos: registre o arquivo em Configurações → Modelos com a declaração de licença.

## Dependências de execução

| Pacote | Uso | Licença |
|---|---|---|
| ONNX Runtime (`onnxruntime`, `-directml`, `-gpu`, `-openvino`) | Inferência | MIT (telemetria desligada: `ORT_DISABLE_TELEMETRY=1`, conferido sem nenhuma conexão externa) |
| OpenCV (`opencv-python-headless`) | Imagem, alinhamento | Apache-2.0 |
| NumPy | Galeria e cálculo | BSD-3-Clause |
| cryptography | AES-256-GCM, scrypt, Ed25519 | Apache-2.0 / BSD |
| FastAPI, Pydantic, python-multipart | API | MIT / Apache-2.0 |
| Uvicorn | Servidor HTTP | BSD-3-Clause |
| psutil | Métricas | BSD-3-Clause |
| FFmpeg (build BtbN *lgpl-shared*) | Decodificação de vídeo | LGPL-2.1+ (DLLs separadas, licença incluída no instalador) |
| CUDA/cuDNN/TensorRT, OpenVINO (opcionais) | Aceleração | Licenças dos fabricantes; instalados pelo cliente, não redistribuídos |

O inventário completo do instalador é gerado em `installer/LICENCAS.txt`
(`installer/collect_licenses.py`).

## Dados de teste

| Arquivo | Origem | Licença | Uso |
|---|---|---|---|
| `face-demographics-walking*.mp4` | intel-iot-devkit/sample-videos | CC-BY-4.0 | Testes automáticos, benchmark e avaliação preliminar; não vão no instalador |
