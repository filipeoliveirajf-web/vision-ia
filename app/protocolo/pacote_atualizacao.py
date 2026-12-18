"""Pacote de atualização assinado pelo fornecedor (``.vupd``): conferência comum ao servidor e à Central.

O servidor confere de novo tudo antes de aplicar (app/atualizacao.py); a Central confere ao receber o pacote, para
não distribuir aos servidores um arquivo que eles recusariam.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import zipfile
import zlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

FORMATO = "vision-ia-atualizacao/1"
PREFIXO = b"vision-ia-atualizacao/1\n"
MAX_ARQUIVOS = 5000


class ErroPacote(ValueError):
    pass


def canonico(manifesto: dict) -> bytes:
    return json.dumps(manifesto, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def versao(v) -> tuple[int, ...]:
    if not isinstance(v, str) or not re.fullmatch(r"\d+(\.\d+){1,3}", v.strip()):
        raise ErroPacote(f"Versão inválida: {v!r}")
    return tuple(int(x) for x in v.strip().split("."))


def conferir(arquivo: Path, chave_fornecedor_pem: bytes) -> dict:
    """Confere assinatura, produto e SHA-256 de cada arquivo, lendo em partes. Devolve o resumo do manifesto."""
    try:
        with zipfile.ZipFile(arquivo) as z:
            nomes = z.namelist()
            if "manifest.json" not in nomes or "assinatura.json" not in nomes:
                raise ErroPacote("Pacote incompleto: faltam manifest.json ou assinatura.json")
            if len(nomes) > MAX_ARQUIVOS + 2:
                raise ErroPacote("Arquivos demais no pacote")
            try:
                manifesto = json.loads(z.read("manifest.json"))
                assinatura = base64.b64decode(json.loads(z.read("assinatura.json"))["assinatura"], validate=True)
            except (ValueError, KeyError, TypeError):
                raise ErroPacote("Manifesto ou assinatura ilegíveis") from None
            if not isinstance(manifesto, dict) or manifesto.get("formato") != FORMATO:
                raise ErroPacote("Este arquivo não é uma atualização do Vision IA")
            try:
                load_pem_public_key(chave_fornecedor_pem).verify(assinatura, PREFIXO + canonico(manifesto))
            except InvalidSignature:
                raise ErroPacote("Assinatura inválida: o pacote foi alterado ou não vem do fornecedor") from None
            if manifesto.get("produto") != "Vision IA":
                raise ErroPacote("Pacote de outro produto")
            versao(manifesto.get("versao"))
            versao(manifesto.get("versao_minima") or "0.1")
            arquivos = manifesto.get("arquivos")
            if not isinstance(arquivos, dict) or not arquivos and not manifesto.get("remover"):
                raise ErroPacote("Manifesto sem arquivos")
            payload = {n[len("payload/"):] for n in nomes if n.startswith("payload/") and not n.endswith("/")}
            if payload != set(arquivos):
                raise ErroPacote("Conteúdo diferente do manifesto")
            total = 0
            for rel, esperado in arquivos.items():
                h = hashlib.sha256()
                with z.open(f"payload/{rel}") as f:
                    for parte in iter(lambda: f.read(1 << 20), b""):
                        h.update(parte)
                        total += len(parte)
                if not isinstance(esperado, str) or h.hexdigest() != esperado.lower():
                    raise ErroPacote(f"Arquivo corrompido ou adulterado: {rel}")
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise ErroPacote("O arquivo não é um pacote de atualização (zip inválido ou incompleto)") from None
    return {"versao": manifesto["versao"], "versao_minima": manifesto.get("versao_minima") or "",
            "notas": str(manifesto.get("notas") or "")[:4000], "criado": manifesto.get("criado"),
            "arquivos": len(arquivos), "bytes": total}
