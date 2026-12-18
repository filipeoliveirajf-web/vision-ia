"""Arquivo cifrado em blocos (AES-256-GCM), usado nos backups da Central e no banco dentro do backup do servidor.

Formato: ``MAGICO`` + sal (16 bytes) + base do nonce (8 bytes) + blocos ``[tamanho (4 bytes)][cifrado]``. Cada bloco
leva o seu número e a marca de "último" nos dados autenticados: trocar a ordem, repetir, cortar o fim ou juntar
dados depois do último bloco é percebido. A chave vem de ``chave_de(sal)`` (senha com scrypt, ou uma chave mestra
com HKDF), então o mesmo formato serve para os dois casos.
"""
from __future__ import annotations

import os
import struct
from collections.abc import Callable
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BLOCO = 4 * 1024 * 1024


class ErroArquivoCifrado(Exception):
    pass


def cifrar(origem: BinaryIO, destino: BinaryIO, chave_de: Callable[[bytes], bytes], magico: bytes) -> None:
    sal, base = os.urandom(16), os.urandom(8)
    aes = AESGCM(chave_de(sal))
    destino.write(magico + sal + base)
    n = 0
    bloco = origem.read(BLOCO)
    while True:
        prox = origem.read(BLOCO) if bloco else b""
        final = not prox
        ct = aes.encrypt(base + struct.pack(">I", n), bloco, magico + struct.pack(">I?", n, final))
        destino.write(struct.pack(">I", len(ct)) + ct)
        if final:
            return
        bloco, n = prox, n + 1


def decifrar(origem: BinaryIO, destino: BinaryIO, chave_de: Callable[[bytes], bytes], magico: bytes,
             erro_chave: str = "Senha incorreta ou arquivo alterado") -> None:
    cab = origem.read(len(magico) + 24)
    if cab[:len(magico)] != magico:
        raise ErroArquivoCifrado("Formato desconhecido (não é um arquivo cifrado do Vision IA)")
    sal, base = cab[len(magico):len(magico) + 16], cab[len(magico) + 16:]
    aes = AESGCM(chave_de(sal))
    n = 0
    while True:
        tam = origem.read(4)
        if len(tam) < 4:
            raise ErroArquivoCifrado("Arquivo incompleto (cortado)")
        ct = origem.read(struct.unpack(">I", tam)[0])
        final = None
        pt = b""
        for marca in (False, True):
            try:
                pt = aes.decrypt(base + struct.pack(">I", n), ct, magico + struct.pack(">I?", n, marca))
                final = marca
                break
            except InvalidTag:
                continue
        if final is None:
            raise ErroArquivoCifrado(erro_chave if n == 0 else "Arquivo alterado ou corrompido")
        destino.write(pt)
        if final:
            if origem.read(1):
                raise ErroArquivoCifrado("Arquivo alterado (dados depois do fim)")
            return
        n += 1
