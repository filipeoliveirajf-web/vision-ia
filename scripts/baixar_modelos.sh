#!/usr/bin/env bash
# Baixa os modelos de IA usados pelo sistema para a pasta models/.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models
get() { [ -s "models/$1" ] && { echo "ok  $1"; return; }; echo "baixando $1"; curl -sSfL -o "models/$1" "$2"; }

# Pessoas e veículos: YOLOX (Apache-2.0)
get yolox_s.onnx    https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx
get yolox_tiny.onnx https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx
# Detecção de rostos: YuNet
get face_detection_yunet.onnx https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/master/onnx/yunet_n_320_320.onnx
# Reconhecimento facial: EdgeFace (conversão ONNX do projeto uniface)
get edgeface_xs_gamma_06.onnx https://github.com/yakhyo/edgeface-onnx/releases/download/weights/edgeface_xs_gamma_06.onnx
# Placas: detector e OCR (projetos open-image-models e fast-plate-ocr)
get yolo-v9-t-384-license-plates-end2end.onnx https://github.com/ankandrew/open-image-models/releases/download/assets/yolo-v9-t-384-license-plates-end2end.onnx
get yolo-v9-t-640-license-plates-end2end.onnx https://github.com/ankandrew/open-image-models/releases/download/assets/yolo-v9-t-640-license-plates-end2end.onnx
get cct_xs_v2_global.onnx https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_xs_v2_global.onnx
get cct_xs_v2_global_plate_config.yaml https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_xs_v2_global_plate_config.yaml
echo "Modelos prontos."
