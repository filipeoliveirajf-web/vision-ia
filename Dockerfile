# Vision IA Server em contêiner (Linux).
#
#   docker build -t vision-ia .
#   docker build -t vision-ia:gpu --build-arg ORT_PACKAGE="onnxruntime-gpu[cuda,cudnn]" .   (NVIDIA)
#
# O banco, as gravações, as chaves e a licença ficam no volume /data.
# Versões fixas (Etapa 9): imagem base pelo digest (mesmo Python do instalador do Windows) e bibliotecas por
# requirements.lock (versão exata e hash de cada pacote, as mesmas dos testes). A variante para NVIDIA troca só o
# ONNX Runtime, que então vem na versão mais nova do pacote pedido (não testada pela CI).

# ---------------------------------------------------------------- modelos de IA
FROM python:3.13.17-slim-trixie@sha256:d98cc29d3266e535dd9da1099688d9cb3ca4753813571e071763d17725460962 AS modelos
RUN apt-get update -q && apt-get install -y -q --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY scripts/ scripts/
COPY requirements-dev.lock .
RUN ./scripts/baixar_modelos.sh \
    && pip install -q --no-cache-dir --require-hashes -r requirements-dev.lock \
    && python scripts/modelo_em_lote.py

# ---------------------------------------------------------------- aplicação
FROM python:3.13.17-slim-trixie@sha256:d98cc29d3266e535dd9da1099688d9cb3ca4753813571e071763d17725460962
ARG ORT_PACKAGE=""
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VMS_DATA_DIR=/data \
    VMS_HOST=0.0.0.0 \
    VMS_PORT=8080 \
    ORT_DISABLE_TELEMETRY=1

RUN apt-get update -q && apt-get install -y -q --no-install-recommends ffmpeg tini libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock .
RUN if [ -n "$ORT_PACKAGE" ]; then \
        awk '/^onnxruntime==/{skip=1; next} skip && /^ /{next} {skip=0; print}' requirements.lock > r.lock && mv r.lock requirements.lock; \
    fi \
    && pip install -q --no-cache-dir --require-hashes -r requirements.lock \
    && if [ -n "$ORT_PACKAGE" ]; then pip install -q --no-cache-dir "$ORT_PACKAGE"; fi \
    && rm requirements.lock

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
