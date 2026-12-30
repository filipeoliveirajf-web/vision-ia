"""Configurações gerais.

Podem vir de variáveis de ambiente ou de um arquivo de configuração (uma linha CHAVE=valor),
indicado em VMS_CONFIG. No Windows o instalador cria C:\\ProgramData\\Vision IA\\vision-ia.env.
Variáveis de ambiente já definidas têm prioridade sobre o arquivo.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
# Placas NVIDIA com CUDA numeradas como no nvidia-smi (ordem do barramento), e não "a mais rápida primeiro":
# assim o número da placa escolhida no Desempenho da IA é o mesmo que o painel mostra
os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")

VERSION = "2.0.11"
# Primeira versão com o runtime atual (Python 3.13 e as bibliotecas de requirements.lock). Uma atualização
# offline (.vupd) não troca o Python nem as bibliotecas: só pode ir para instalações a partir desta versão.
# Ao trocar o Python ou uma biblioteca, subir esta versão junto (as anteriores precisam do instalador completo).
RUNTIME_DESDE = "1.3.0"
ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = Path(os.environ["VMS_CONFIG"]) if os.environ.get("VMS_CONFIG") else None


def _read_text(path: Path) -> str:
    """Lê o arquivo em UTF-8 ou, se não for, na codificação ANSI do Windows (o instalador grava em ANSI)."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _load_config_file():
    if not CONFIG_FILE or not CONFIG_FILE.exists():
        return
    for line in _read_text(CONFIG_FILE).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_config_file()

APP_NAME = os.environ.get("VMS_APP_NAME", "Vision IA")
DATA_DIR = Path(os.environ.get("VMS_DATA_DIR", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("VMS_MODELS_DIR", ROOT / "models"))
WEB_DIR = ROOT / "web"

DB_PATH = DATA_DIR / "vms.db"
RECORDINGS_DIR = DATA_DIR / "recordings"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
FACES_DIR = DATA_DIR / "faces"
FACE_CAPTURES_DIR = DATA_DIR / "face_capturas"   # fotos das passagens (cifradas; fora do backup)
LOGS_DIR = DATA_DIR / "logs"

# Servidor web
HOST = os.environ.get("VMS_HOST", "0.0.0.0")
PORT = int(os.environ.get("VMS_PORT", "8080"))
# HTTPS (Etapa 7): por padrão o servidor atende HTTP na PORT (clientes antigos) e HTTPS nesta porta. Veja app/tls.py.
HTTPS_PORT = int(os.environ.get("VMS_HTTPS_PORT", "8443"))

# Câmeras: segundos sem resposta da câmera até o FFmpeg desistir da conexão (a queda aparece ~5 s depois).
# Menos = queda percebida antes, com risco de falso alarme em rede ruim; entre 3 e 60.
CAMERA_TIMEOUT_S = min(60.0, max(3.0, float(os.environ.get("VMS_CAMERA_TIMEOUT_S", "10"))))

# Gravação
SEGMENT_SECONDS = int(os.environ.get("VMS_SEGMENT_SECONDS", "300"))
RETENTION_DAYS = int(os.environ.get("VMS_RETENTION_DAYS", "15"))
MAX_STORAGE_GB = float(os.environ.get("VMS_MAX_STORAGE_GB", "0"))  # 0 = sem limite
# Espaço livre mínimo no disco das gravações: abaixo disso apaga as mais antigas (como um DVR/NVR).
# 0 = automático (3% do disco, entre 2 e 50 GB)
MIN_FREE_GB = float(os.environ.get("VMS_MIN_FREE_GB", "0"))

# Retenção dos dados operacionais (LGPD: nada fica guardado para sempre).
# Eventos e evidências: padrão do servidor; cada empresa pode ter o próprio prazo (companies.retention_days).
EVENT_RETENTION_DAYS = int(os.environ.get("VMS_EVENT_RETENTION_DAYS", "180"))
COUNT_RETENTION_DAYS = int(os.environ.get("VMS_COUNT_RETENTION_DAYS", "400"))    # contagens (estatística)
AUDIT_RETENTION_DAYS = int(os.environ.get("VMS_AUDIT_RETENTION_DAYS", "730"))    # trilha de auditoria
# LGPD: cadastro de placa (dono, unidade) com validade vencida há mais deste prazo sai da lista
PLATE_EXPIRED_RETENTION_DAYS = int(os.environ.get("VMS_PLATE_EXPIRED_RETENTION_DAYS", "90"))
# LGPD: pedido de titular encerrado (atendido/indeferido) fica como prova por este prazo (5 anos) e depois sai
SUBJECT_REQUEST_RETENTION_DAYS = int(os.environ.get("VMS_SUBJECT_REQUEST_RETENTION_DAYS", "1825"))


def _tool(name: str) -> str:
    """FFmpeg embutido (instalação Windows) ou o do sistema."""
    env = os.environ.get(f"VMS_{name.upper()}")
    if env:
        return env
    exe = name + (".exe" if os.name == "nt" else "")
    bundled = ROOT / "ffmpeg" / exe
    if bundled.exists():
        return str(bundled)
    return shutil.which(name) or name


FFMPEG = _tool("ffmpeg")
FFPROBE = _tool("ffprobe")

# IA
DETECTOR_MODEL = os.environ.get("VMS_DETECTOR_MODEL", "yolox_s.onnx")
AI_THREADS = int(os.environ.get("VMS_AI_THREADS", "0"))  # 0 = automático (metade dos núcleos)
# Sessões de IA em paralelo, imagens por chamada e leitores de placas (0 = automático)
AI_WORKERS = int(os.environ.get("VMS_AI_WORKERS", "0"))
AI_BATCH = int(os.environ.get("VMS_AI_BATCH", "0"))
LPR_WORKERS = int(os.environ.get("VMS_LPR_WORKERS", "0"))
# Placas de vídeo usadas pela IA, separadas por vírgula (ex.: "0,1"); vazio = só a primeira
AI_GPUS = [int(x) for x in os.environ.get("VMS_AI_GPUS", "").replace(";", ",").split(",") if x.strip().isdigit()]
# Leitura de placas na placa de vídeo: "auto" (testa e volta ao processador se falhar) ou "0" (só processador)
LPR_GPU = os.environ.get("VMS_LPR_GPU", "auto")
# Inferência num processo separado ("1", padrão): se a IA travar ou cair, só ela é reiniciada; o ao vivo e a
# gravação não param. "0" roda no próprio servidor (como nas versões anteriores).
AI_PROCESS = os.environ.get("VMS_IA_PROCESSO", "1") != "0"
# No Windows, o servidor pede ao sistema para não suspender por inatividade enquanto está no ar ("1", padrão):
# computador suspenso não grava. "0" deixa por conta do plano de energia do Windows.
KEEP_AWAKE = os.environ.get("VMS_MANTER_ACORDADO", "1") != "0"
# Gestão de várias empresas (clientes, contratos) na interface. Vazio: automático (só aparece se já houver mais de
# uma empresa cadastrada, para não esconder dados de quem já usa); "1" sempre; "0" nunca (servidor de um local só).
MULTI_COMPANY = os.environ.get("VMS_MULTIEMPRESA", "").strip().lower()
# Com duas ou mais placas de vídeo: um processo de IA para cada placa ("1", padrão). Se o driver de uma placa
# derrubar ou travar a IA, só o processo daquela placa reinicia; as outras continuam atendendo as câmeras.
AI_PROCESS_PER_GPU = os.environ.get("VMS_IA_PROCESSO_POR_PLACA", "1") != "0"
# Lote rodando há mais que isto (segundos) = IA travada: o processo de IA é reiniciado
AI_HANG_SECONDS = float(os.environ.get("VMS_IA_TRAVADA_S", "120"))
# Distribuição da capacidade da IA entre as câmeras por prioridade (app/ai/agenda.py). 0 = cada câmera pede o seu
# ritmo sem limite (comportamento antigo: no limite, todas ficam lentas e as análises atrasam)
AI_SCHEDULER = os.environ.get("VMS_IA_DISTRIBUIR", "1") != "0"
# Memória máxima do processo de IA (MB) antes de um reinício controlado (0 = sem limite)
AI_MAX_MEMORY_MB = int(os.environ.get("VMS_IA_MEMORIA_MAX_MB", "0"))
# Decodificação de vídeo pela placa de vídeo quando houver ("auto"); "none" desliga
HWACCEL = os.environ.get("VMS_HWACCEL", "auto" if os.name == "nt" else "none")
# Núcleos por processo de decodificação (limita CPU e memória de cada FFmpeg)
DECODE_THREADS = int(os.environ.get("VMS_DECODE_THREADS", "2"))
# Segundos que o vídeo continua sendo decodificado depois que ninguém mais assiste
LIVE_IDLE_SECONDS = int(os.environ.get("VMS_LIVE_IDLE_SECONDS", "30"))

# Leitura de placas: "BR" aplica as correções de placas brasileiras (antiga e Mercosul)
PLATE_COUNTRY = os.environ.get("VMS_PLATE_COUNTRY", "BR")

# Usuário administrador criado na primeira execução
ADMIN_USER = os.environ.get("VMS_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("VMS_ADMIN_PASSWORD", "")

for d in (DATA_DIR, RECORDINGS_DIR, SNAPSHOTS_DIR, FACES_DIR, FACE_CAPTURES_DIR, LOGS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def forget_admin_password():
    """Depois que o administrador existe, apaga a senha inicial do arquivo de configuração."""
    if not CONFIG_FILE or not CONFIG_FILE.exists():
        return
    lines = _read_text(CONFIG_FILE).splitlines()
    kept = [ln for ln in lines if not ln.strip().startswith("VMS_ADMIN_PASSWORD")]
    if len(kept) != len(lines):
        CONFIG_FILE.write_text("\n".join(kept) + "\n", encoding="utf-8-sig")
