"""Configuração da Central de Infraestrutura.

Valores vêm de variáveis de ambiente ou do arquivo ``central.env`` (CHAVE=valor) na pasta de dados da Central.
No Windows a pasta é ``C:\\ProgramData\\Vision IA Central``. Variáveis de ambiente têm prioridade.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

VERSAO = "2.0.10"
ROOT = Path(__file__).resolve().parent.parent


def _pasta_padrao() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Vision IA Central"
    return ROOT / "data-central"


DIR = Path(os.environ.get("VISIONIA_CENTRAL_DIR") or _pasta_padrao())
ARQUIVO = Path(os.environ.get("VISIONIA_CENTRAL_CONFIG") or DIR / "central.env")


def _ler_arquivo() -> dict:
    valores = {}
    try:
        data = ARQUIVO.read_bytes()
    except OSError:
        return valores
    try:
        texto = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = data.decode("cp1252", errors="replace")
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        k, v = linha.split("=", 1)
        valores[k.strip()] = v.strip()
    return valores


_arquivo = _ler_arquivo()


def valor(nome: str, padrao: str = "") -> str:
    v = os.environ.get(nome)
    if v is None:
        v = _arquivo.get(nome, padrao)
    return v


def _int(nome: str, padrao: int) -> int:
    try:
        return int(valor(nome, str(padrao)))
    except ValueError:
        return padrao


# Banco PostgreSQL da Central. Ex.: postgresql://visionia:senha@127.0.0.1:5432/visionia_central
# Vazio: a Central usa o próprio PostgreSQL (pasta pgsql da instalação ou VISIONIA_CENTRAL_PG_BIN), ver postgres_local.py
BANCO = valor("VISIONIA_CENTRAL_BANCO")
PG_BIN = valor("VISIONIA_CENTRAL_PG_BIN")
PG_DADOS = Path(valor("VISIONIA_CENTRAL_PG_DADOS") or DIR / "banco")
PG_PORTA = _int("VISIONIA_CENTRAL_PG_PORTA", 37502)   # PostgreSQL próprio: só 127.0.0.1
# Arquivo que o Serviço do Windows cria para pedir a parada controlada
ARQUIVO_PARAR = os.environ.get("VISIONIA_ARQUIVO_PARAR", "")
PORTA_WEB = _int("VISIONIA_CENTRAL_PORTA", 37500)        # interface e API (HTTPS)
PORTA_GRPC = _int("VISIONIA_CENTRAL_PORTA_GRPC", 37501)  # canal dos servidores (gRPC com mTLS)
# Servidores conectados ao mesmo tempo (cada um ocupa uma thread do canal enquanto está conectado). Até a 2.0.0 eram
# 60 fixos; a bancada da D8 (scripts/bancada_central.py) mostrou o 61º servidor de fora. Medido até o valor padrão:
# veja docs/desempenho/bancada_central_*.md antes de aumentar.
MAX_SERVIDORES = max(8, _int("VISIONIA_CENTRAL_MAX_SERVIDORES", 256))
OUVIR = valor("VISIONIA_CENTRAL_OUVIR", "0.0.0.0")
# Endereço pelo qual os servidores chegam à Central (vai no código de registro); pode ser trocado na interface
def enderecos_locais() -> list[str]:
    """IPs (v4) deste computador, o da rede principal primeiro. Vão no código de registro: o servidor os usa quando
    o nome da Central não é encontrado na rede dele. Sem os de uso interno (127.x, 169.254.x)."""
    ips: list[str] = []
    try:   # não envia nada: só pergunta ao sistema por qual placa sairia
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        ips += [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith(("127.", "169.254.", "0."))][:4]


ENDERECO_PADRAO = valor("VISIONIA_CENTRAL_ENDERECO") or socket.gethostname()
SENHA_ADMIN = valor("VISIONIA_CENTRAL_SENHA_ADMIN")
RETENCAO_METRICAS_DIAS = _int("VISIONIA_CENTRAL_RETENCAO_METRICAS", 90)
RETENCAO_EVENTOS_DIAS = _int("VISIONIA_CENTRAL_RETENCAO_EVENTOS", 365)
RETENCAO_AUDITORIA_DIAS = _int("VISIONIA_CENTRAL_RETENCAO_AUDITORIA", 730)
# Fila de saída de um servidor com item mais antigo que isto (servidor conectado): alerta de atraso
LIMITE_ATRASO_SYNC_S = _int("VISIONIA_CENTRAL_ATRASO_SYNC", 600)
# Sem notícia do servidor por este tempo: considerado fora do ar (alerta)
LIMITE_SILENCIO_S = _int("VISIONIA_CENTRAL_SILENCIO", 90)
# D5: chave pública do fornecedor (confere a licença de central) — a mesma que os servidores usam
CHAVE_FORNECEDOR = Path(valor("VISIONIA_CENTRAL_CHAVE_FORNECEDOR") or ROOT / "app" / "licenca_publica.pem")
# Cotas dos servidores renovadas a cada tantas horas (o prazo offline é o da licença de central, em dias)
RENOVAR_COTAS_H = _int("VISIONIA_CENTRAL_RENOVAR_COTAS_H", 20)


def garantir_pastas() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "certificados").mkdir(exist_ok=True)
    (DIR / "logs").mkdir(exist_ok=True)
