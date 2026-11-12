"""Configurações gerais. Todas podem ser alteradas por variáveis de ambiente."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

APP_NAME = os.environ.get("VMS_APP_NAME", "Meu VMS")
DATA_DIR = Path(os.environ.get("VMS_DATA_DIR", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("VMS_MODELS_DIR", ROOT / "models"))
WEB_DIR = ROOT / "web"

DB_PATH = DATA_DIR / "vms.db"
RECORDINGS_DIR = DATA_DIR / "recordings"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
FACES_DIR = DATA_DIR / "faces"

# Gravação
SEGMENT_SECONDS = int(os.environ.get("VMS_SEGMENT_SECONDS", "300"))
RETENTION_DAYS = int(os.environ.get("VMS_RETENTION_DAYS", "15"))
MAX_STORAGE_GB = float(os.environ.get("VMS_MAX_STORAGE_GB", "0"))  # 0 = sem limite

# IA
DETECTOR_MODEL = os.environ.get("VMS_DETECTOR_MODEL", "yolox_s.onnx")
FACE_REC_MODEL = os.environ.get("VMS_FACE_REC_MODEL", "edgeface_xs_gamma_06.onnx")
AI_THREADS = int(os.environ.get("VMS_AI_THREADS", "0"))  # 0 = automático

# Usuário administrador criado na primeira execução
ADMIN_USER = os.environ.get("VMS_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("VMS_ADMIN_PASSWORD", "")

for d in (DATA_DIR, RECORDINGS_DIR, SNAPSHOTS_DIR, FACES_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Leitura de placas: "BR" aplica as correções de placas brasileiras (antiga e Mercosul)
PLATE_COUNTRY = os.environ.get("VMS_PLATE_COUNTRY", "BR")
