"""Faz os programas que vão no instalador abrirem também no Windows 8.1, Server 2012 R2 e Server 2016.

O Windows recusa abrir um programa que peça uma função que ele não tem ("ponto de entrada não encontrado"), mesmo que
a função nunca seja usada. Aqui:

  corrigir PASTA   troca, nas DLLs do FFmpeg, o pedido de SetThreadDescription por GetCurrentThreadId. A primeira só dá
                   um nome à thread para depuração e não existe no 8.1/2012 R2 (no Server 2016 existe, mas não em
                   kernel32.dll, onde o FFmpeg a procura). A segunda não recebe nada, não muda nada e existe em todos.
                   Em 64 bits quem chama cuida dos argumentos: os que sobram são ignorados.
  conferir PASTA   para a montagem se algum arquivo ainda pedir uma função exclusiva do Windows 10 ou mais novo
                   (installer/funcoes_windows10.txt). Carregamento adiado (delay load) é só informado: a função só é
                   procurada se for usada.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

TROCAS = {b"SetThreadDescription": b"GetCurrentThreadId"}
LISTA = Path(__file__).with_name("funcoes_windows10.txt")


def _texto(b: bytes, o: int) -> bytes:
    return bytes(b[o:b.index(b"\0", o)])


def importacoes(b: bytes) -> list[tuple[str, bytes, int, bool]]:
    """(DLL, função, posição do nome no arquivo, adiada) de um programa de 64 bits; vazio se não for um."""
    if b[:2] != b"MZ":
        return []
    pe = struct.unpack_from("<I", b, 0x3C)[0]
    if b[pe:pe + 4] != b"PE\0\0":
        return []
    n_sec, tam_opt = struct.unpack_from("<H", b, pe + 6)[0], struct.unpack_from("<H", b, pe + 20)[0]
    opt = pe + 24
    if struct.unpack_from("<H", b, opt)[0] != 0x20B:       # só 64 bits
        return []
    secoes = [struct.unpack_from("<IIII", b, opt + tam_opt + 40 * i + 8) for i in range(n_sec)]

    def pos(rva: int) -> int:
        for tam_v, va, tam_r, raw in secoes:
            if va <= rva < va + max(tam_v, tam_r):
                return raw + rva - va
        raise ValueError(f"RVA {rva:#x} fora das seções")

    n_dirs = struct.unpack_from("<I", b, opt + 108)[0]
    saida = []
    # diretório 1: importações (20 bytes por DLL); 13: adiadas (32 bytes por DLL)
    for num, passo, campo_nome, campo_tab, adiada in ((1, 20, 12, 0, False), (13, 32, 4, 16, True)):
        rva = struct.unpack_from("<I", b, opt + 112 + 8 * num)[0] if num < n_dirs else 0
        if not rva:
            continue
        d = pos(rva)
        while struct.unpack_from("<I", b, d + campo_nome)[0]:
            dll = _texto(b, pos(struct.unpack_from("<I", b, d + campo_nome)[0])).decode("ascii", "replace").lower()
            tabela = struct.unpack_from("<I", b, d + campo_tab)[0] or struct.unpack_from("<I", b, d + 16)[0]
            t = pos(tabela)
            while (item := struct.unpack_from("<Q", b, t)[0]):
                if not item >> 63:                          # por nome (não por número)
                    o = pos(item & 0x7FFFFFFF) + 2
                    saida.append((dll, _texto(b, o), o, adiada))
                t += 8
            d += passo
    return saida


def corrigir_bytes(b: bytes) -> tuple[bytes, int]:
    novo, n = bytearray(b), 0
    for dll, nome, o, _ in importacoes(b):
        if dll == "kernel32.dll" and nome in TROCAS:
            novo[o:o + len(nome)] = TROCAS[nome].ljust(len(nome), b"\0")
            n += 1
    return bytes(novo), n


def funcoes_novas() -> dict[bytes, str]:
    linhas = (x.split() for x in LISTA.read_text(encoding="utf-8").splitlines() if x and not x.startswith("#"))
    return {nome.encode(): versao for nome, versao in linhas}


def _programas(pasta: Path):
    return sorted(p for p in pasta.rglob("*") if p.is_file() and p.suffix.lower() in (".exe", ".dll", ".pyd"))


def conferir(pasta: Path) -> tuple[int, list[str], list[str]]:
    """(arquivos lidos, funções que impedem de abrir, avisos de carregamento adiado)."""
    novas, erros, avisos, lidos = funcoes_novas(), [], [], 0
    dentro = {p.name.lower() for p in _programas(pasta)}
    for p in _programas(pasta):
        lidos += 1
        for dll, nome, _, adiada in importacoes(p.read_bytes()):
            if nome in novas and dll not in dentro:
                (avisos if adiada else erros).append(f"{p.relative_to(pasta)}: {nome.decode()} ({dll}, Windows {novas[nome]})")
    return lidos, erros, avisos


def main(args: list[str]) -> int:
    if len(args) != 2 or args[0] not in ("corrigir", "conferir"):
        print(__doc__)
        return 2
    pasta = Path(args[1])
    if args[0] == "corrigir":
        total = 0
        for p in _programas(pasta):
            novo, n = corrigir_bytes(p.read_bytes())
            if n:
                p.write_bytes(novo)
                total += n
                print(f"{p.name}: aberto também para o Windows 8.1, Server 2012 R2 e Server 2016")
        print(f"{total} troca(s)")
        return 0
    lidos, erros, avisos = conferir(pasta)
    for a in avisos:
        print(f"aviso (só se usada): {a}")
    for e in erros:
        print(f"!! exige Windows 10 ou mais novo: {e}")
    print(f"{lidos} programas conferidos em {pasta}")
    if not lidos:
        print("!! nenhum programa encontrado")
        return 1
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
