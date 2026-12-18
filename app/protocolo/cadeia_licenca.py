"""D5 — cadeia de licenças distribuídas: fornecedor → Central → cota de cada servidor.

Usado pelos dois lados (servidor Vision IA e Central), por isso fica junto do protocolo e não importa nada do
servidor nem da Central.

* **Código da Central** (``VIC1-…``): a chave pública Ed25519 de licenciamento da Central, em base64url. O cliente
  envia o código ao fornecedor; o identificador curto (``VIC-XXXX-XXXX-XXXX``) é o SHA-256 dessa chave.
* **Licença de central** (``vision-ia-licenca-central/1``): emitida e assinada pelo fornecedor (chave privada só no
  Gerador de Licenças), com o total contratado para todos os servidores ligados à Central e a chave pública da
  Central dentro — é ela que autoriza a Central a assinar cotas.
* **Cota** (``vision-ia-cota/1``): assinada pela Central para um servidor (identificador e código da instalação),
  com os limites dele e um prazo (``valida_ate``) para funcionar sem falar com a Central. A Central renova todo dia.

O servidor confere a cadeia inteira localmente, sem internet: assinatura do fornecedor na licença de central,
assinatura da Central na cota com a chave que está na licença, e que a cota não passa da licença.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

FORMATO_CENTRAL = "vision-ia-licenca-central/1"
FORMATO_COTA = "vision-ia-cota/1"
MODULOS = ("CORE", "FACE", "LPR", "FLOW", "HEATMAP")
# Limites somados entre os servidores (a soma das cotas não passa da licença de central)
SOMADOS = ("max_cameras", "max_cameras_ia")
SOMADOS_MODULO = ("max_cameras", "max_cadastros")
# Limites que valem para cada servidor (não somam: usuários e empresas são de cada servidor)
POR_SERVIDOR = ("max_usuarios", "max_empresas")
TOLERANCIA_PADRAO = 30


class ErroCadeia(Exception):
    pass


def canonico(dados: dict) -> bytes:
    return json.dumps(dados, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _de_b64url(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ------------------------------------------------------------------ código da Central
def chave_publica_crua(chave: Ed25519PrivateKey | Ed25519PublicKey) -> bytes:
    from cryptography.hazmat.primitives import serialization

    pub = chave.public_key() if isinstance(chave, Ed25519PrivateKey) else chave
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def codigo_central(pub: bytes) -> str:
    return "VIC1-" + _b64url(pub)


def id_central(pub: bytes) -> str:
    h = hashlib.sha256(pub).hexdigest().upper()
    return f"VIC-{h[0:4]}-{h[4:8]}-{h[8:12]}"


def ler_codigo(codigo: str) -> bytes:
    """Código da Central -> chave pública (32 bytes). Recusa código digitado errado."""
    c = (codigo or "").strip()
    if not c.startswith("VIC1-"):
        raise ErroCadeia("Código da Central inválido (começa com VIC1-)")
    try:
        pub = _de_b64url(c[5:])
    except (ValueError, TypeError):
        raise ErroCadeia("Código da Central inválido (caracteres fora do formato)") from None
    if len(pub) != 32:
        raise ErroCadeia("Código da Central inválido (tamanho errado: confira se foi copiado inteiro)")
    try:
        Ed25519PublicKey.from_public_bytes(pub)
    except ValueError:
        raise ErroCadeia("Código da Central inválido") from None
    return pub


# ------------------------------------------------------------------ assinatura
def assinar(dados: dict, chave: Ed25519PrivateKey, formato: str) -> dict:
    return {"formato": formato, "dados": dados, "assinatura": base64.b64encode(chave.sign(canonico(dados))).decode()}


def _conferir(doc: dict, pub: Ed25519PublicKey, o_que: str) -> dict:
    if not isinstance(doc, dict) or not isinstance(doc.get("dados"), dict) or not doc.get("assinatura"):
        raise ErroCadeia(f"{o_que}: arquivo inválido")
    try:
        pub.verify(base64.b64decode(doc["assinatura"]), canonico(doc["dados"]))
    except (InvalidSignature, ValueError, TypeError):
        raise ErroCadeia(f"{o_que}: assinatura inválida (arquivo alterado ou de outro emissor)") from None
    return doc["dados"]


def _data(s) -> date | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date() if s else None
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------ licença de central (fornecedor)
def verificar_licenca_central(doc: dict, chave_fornecedor_pem: bytes) -> dict:
    """Confere a licença de central com a chave pública do fornecedor. Devolve os dados."""
    if not isinstance(doc, dict) or doc.get("formato") != FORMATO_CENTRAL:
        raise ErroCadeia("Isto não é uma licença de central (é a licença de um servidor? Ela se instala no próprio "
                         "servidor, em Licenciamento)")
    try:
        forn = load_pem_public_key(chave_fornecedor_pem)
    except ValueError:
        raise ErroCadeia("Chave pública do fornecedor inválida nesta instalação") from None
    dados = _conferir(doc, forn, "Licença de central")
    if dados.get("tipo") != "central":
        raise ErroCadeia("Licença de central: tipo inválido")
    try:
        pub = ler_codigo("VIC1-" + str(dados.get("chave_central") or ""))
    except ErroCadeia:
        raise ErroCadeia("Licença de central sem a chave da Central") from None
    if dados.get("central") != id_central(pub):
        raise ErroCadeia("Licença de central: identificador não corresponde à chave da Central")
    if not _data(dados.get("vencimento")):
        raise ErroCadeia("Licença de central sem vencimento")
    mods = dados.get("modulos")
    if not isinstance(mods, dict) or "CORE" not in mods or any(m not in MODULOS for m in mods):
        raise ErroCadeia("Licença de central: módulos inválidos")
    for k in SOMADOS + POR_SERVIDOR + ("max_servidores", "tolerancia_dias"):
        if not isinstance(dados.get(k, 0), int) or dados.get(k, 0) < 0:
            raise ErroCadeia(f"Licença de central: {k} inválido")
    return dados


def chave_da_central(lic: dict) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(ler_codigo("VIC1-" + lic["chave_central"]))


# ------------------------------------------------------------------ cota (Central)
def verificar_cota(doc: dict, lic: dict) -> dict:
    """Confere a cota com a chave da Central que está na licença de central (já verificada). Devolve os dados."""
    if not isinstance(doc, dict) or doc.get("formato") != FORMATO_COTA:
        raise ErroCadeia("Cota: formato inválido")
    dados = _conferir(doc, chave_da_central(lic), "Cota da Central")
    if dados.get("tipo") != "cota" or dados.get("licenca") != lic.get("id") or dados.get("central") != lic.get("central"):
        raise ErroCadeia("Cota de outra licença de central")
    if not isinstance(dados.get("seq"), int) or not isinstance(dados.get("valida_ate"), (int, float)):
        raise ErroCadeia("Cota incompleta")
    # Nunca mais do que a licença de central permite
    for k in SOMADOS + POR_SERVIDOR:
        total, v = int(lic.get(k) or 0), int(dados.get(k) or 0)
        if total and (v == 0 or v > total):
            raise ErroCadeia(f"Cota acima da licença de central ({k})")
    lmods = lic.get("modulos") or {}
    for m, info in (dados.get("modulos") or {}).items():
        if m not in lmods:
            raise ErroCadeia(f"Cota com módulo fora da licença de central ({m})")
        venc_l, venc_c = _data((lmods[m] or {}).get("vencimento") or lic.get("vencimento")), _data((info or {}).get("vencimento"))
        if not venc_c or (venc_l and venc_c > venc_l):
            raise ErroCadeia(f"Cota com vencimento além da licença de central ({m})")
        for k in SOMADOS_MODULO:
            total, v = int((lmods[m] or {}).get(k) or 0), int((info or {}).get(k) or 0)
            if total and (v == 0 or v > total):
                raise ErroCadeia(f"Cota acima da licença de central ({m} {k})")
    if "CORE" not in (dados.get("modulos") or {}):
        raise ErroCadeia("Cota sem o módulo CORE")
    return dados


def verificar_pacote(pacote: dict, chave_fornecedor_pem: bytes, servidor_uid: str, instalacao: str) -> tuple[dict, dict]:
    """Pacote que a Central manda ao servidor: {licenca_central, cota}. Confere tudo e que a cota é deste servidor."""
    if not isinstance(pacote, dict):
        raise ErroCadeia("Pacote de licença inválido")
    lic = verificar_licenca_central(pacote.get("licenca_central"), chave_fornecedor_pem)
    cota = verificar_cota(pacote.get("cota"), lic)
    if cota.get("servidor") != servidor_uid or cota.get("instalacao") != instalacao:
        raise ErroCadeia(f"Esta cota é de outro servidor ({cota.get('instalacao')}); este é {instalacao}")
    return lic, cota
