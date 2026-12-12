#!/usr/bin/env bash
# Baixa os modelos de IA usados pelo sistema para a pasta models/.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models
get() { [ -s "models/$1" ] && { echo "ok  $1"; return; }; echo "baixando $1"; curl -sSfL -o "models/$1" "$2"; }

# Pessoas e veículos: YOLOX (Apache-2.0)
get yolox_s.onnx    https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx
get yolox_tiny.onnx https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx
# Rostos (somente modelos com licença de uso comercial; o SHA-256 é conferido abaixo e pelo sistema)
# Detecção: YuNet 320 (libfacedetection.train, BSD-3-Clause) e YuNet 2023mar (opencv_zoo, MIT)
get face_detection_yunet.onnx https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/master/onnx/yunet_n_320_320.onnx
get face_detection_yunet_2023mar.onnx https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
# Reconhecimento: SFace 2021dec (opencv_zoo, Apache-2.0)
get face_recognition_sface_2021dec.onnx https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx
# Placas: detector e OCR (projetos open-image-models e fast-plate-ocr)
get yolo-v9-t-384-license-plates-end2end.onnx https://github.com/ankandrew/open-image-models/releases/download/assets/yolo-v9-t-384-license-plates-end2end.onnx
get yolo-v9-t-640-license-plates-end2end.onnx https://github.com/ankandrew/open-image-models/releases/download/assets/yolo-v9-t-640-license-plates-end2end.onnx
get cct_xs_v2_global.onnx https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_xs_v2_global.onnx
get cct_xs_v2_global_plate_config.yaml https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_xs_v2_global_plate_config.yaml
# Confere a integridade dos modelos faciais (o servidor recusa arquivo com hash diferente)
check() { echo "$2  models/$1" | sha256sum -c --quiet - || { echo "HASH INCORRETO: $1"; exit 1; }; }
check face_detection_yunet.onnx 81dbde155e982455488235acb8ec2dec5d647edf7cf7080d33e4abb69b93a0d2
check face_detection_yunet_2023mar.onnx 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4
check face_recognition_sface_2021dec.onnx 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79
echo "Modelos prontos."
