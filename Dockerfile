# Vision IA Server em contêiner (Linux).
#
#   docker build -t vision-ia .
#   docker build -t vision-ia:gpu --build-arg ORT_PACKAGE="onnxruntime-gpu[cuda,cudnn]" .   (NVIDIA)
#
# O banco, as gravações, as chaves e a licença ficam no volume /data.

# ---------------------------------------------------------------- modelos de IA
FROM python:3.13-slim AS modelos
RUN apt-get update -q && apt-get install -y -q --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY scripts/ scripts/
RUN ./scripts/baixar_modelos.sh \
    && pip install -q --no-cache-dir onnx onnxruntime numpy \
    && python scripts/modelo_em_lote.py

# ---------------------------------------------------------------- aplicação
FROM python:3.13-slim
ARG ORT_PACKAGE=onnxruntime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VMS_DATA_DIR=/data \
    VMS_HOST=0.0.0.0 \
    VMS_PORT=8080 \
    ORT_DISABLE_TELEMETRY=1

RUN apt-get update -q && apt-get install -y -q --no-install-recommends ffmpeg tini libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN sed -i "s/^onnxruntime.*/${ORT_PACKAGE}/" requirements.txt \
    && pip install -q --no-cache-dir -r requirements.txt

COPY app/ app/
COPY web/ web/
COPY scripts/ scripts/
COPY vision_ia.py .
COPY --from=modelos /src/models/ models/

# Usuário sem privilégios; /data é o volume com tudo o que precisa ser guardado
RUN useradd --system --uid 10001 --home-dir /data visionia \
    && mkdir -p /data && chown visionia /data
USER visionia
VOLUME ["/data"]
EXPOSE 8080 8443
# 37020/udp: descoberta do servidor pelo Vision IA Cliente (só funciona com network_mode: host)

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os,ssl,urllib.request as u; s='https' if os.environ.get('VMS_HTTPS','').lower() in ('1','true','sim','yes') else 'http'; u.urlopen(f'{s}://127.0.0.1:{os.environ.get(\"VMS_PORT\",\"8080\")}/api/info', timeout=4, context=ssl._create_unverified_context())" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "vision_ia.py", "--worker"]
