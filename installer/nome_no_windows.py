"""Dá nome ao FFmpeg no Gerenciador de Tarefas do Windows.

O FFmpeg vem sem as "informações de versão" do Windows, e a lista de processos mostra só "ffmpeg.exe", um por câmera.
Aqui entra a descrição (ex.: "Vision IA - Vídeo"), num recurso novo no fim do arquivo. O código do programa, o nome do
arquivo e os créditos do FFmpeg (produto, autores e licença) continuam os mesmos.

    nome_no_windows.py ARQUIVO.exe "Descrição" VERSÃO_DO_FFMPEG
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

RT_VERSION = 16
SECAO = b".vision\0"


def _bloco(chave: str, valor: bytes, tam: int, texto: int, filhos: tuple[bytes, ...] = ()) -> bytes:
    """Um bloco da VS_VERSIONINFO: cabeçalho, nome, valor e filhos, sempre alinhados em 4 bytes."""
    b = struct.pack("<HHH", 0, tam, texto) + chave.encode("utf-16-le") + b"\0\0"
    b += b"\0" * (-len(b) % 4) + valor
    for f in filhos:
        b += b"\0" * (-len(b) % 4) + f
    return struct.pack("<H", len(b)) + b[2:]


def informacoes(textos: dict[str, str], versao: str) -> bytes:
    n = [int(x) for x in re.findall(r"\d+", versao)[:3]]
    n += [0] * (4 - len(n))
    alto, baixo = n[0] << 16 | n[1], n[2] << 16 | n[3]
    fixo = struct.pack("<13I", 0xFEEF04BD, 0x10000, alto, baixo, alto, baixo, 0x3F, 0, 0x40004, 1, 0, 0, 0)
    itens = tuple(_bloco(k, v.encode("utf-16-le") + b"\0\0", len(v) + 1, 1) for k, v in textos.items())
    tabela = _bloco("041604B0", b"", 0, 1, itens)                         # português do Brasil, Unicode
    traducao = _bloco("Translation", struct.pack("<HH", 0x0416, 0x04B0), 4, 0)
    return _bloco("VS_VERSION_INFO", fixo, len(fixo), 0,
                  (_bloco("StringFileInfo", b"", 0, 1, (tabela,)), _bloco("VarFileInfo", b"", 0, 1, (traducao,))))


def _ler(b: bytes, base: int, pos, o: int = 0):
    """Árvore de recursos que o programa já tem (manifesto, ícone): {id ou nome: subárvore ou (dados, página)}."""
    nomes, ids = struct.unpack_from("<HH", b, base + o + 12)
    arv = {}
    for i in range(nomes + ids):
        chave, alvo = struct.unpack_from("<II", b, base + o + 16 + 8 * i)
        if chave >> 31:
            p = base + (chave & 0x7FFFFFFF)
            chave = b[p + 2:p + 2 + 2 * struct.unpack_from("<H", b, p)[0]].decode("utf-16-le")
        if alvo >> 31:
            arv[chave] = _ler(b, base, pos, alvo & 0x7FFFFFFF)
        else:
            rva, tam, pagina, _ = struct.unpack_from("<IIII", b, base + alvo)
            arv[chave] = (b[pos(rva):pos(rva) + tam], pagina)
    return arv


def _montar(arv: dict, va: int) -> bytes:
    """Seção de recursos a partir da árvore: tabelas, nomes, descritores e dados."""
    tabelas, nomes, folhas = [], [], []

    def visitar(a):
        i = len(tabelas)
        ordem = sorted((k for k in a if isinstance(k, str))) + sorted(k for k in a if not isinstance(k, str))
        t = {"itens": [], "nomes": sum(isinstance(k, str) for k in a)}
        tabelas.append(t)
        for k in ordem:
            v = a[k]
            if isinstance(v, dict):
                alvo = ("t", visitar(v))
            else:
                folhas.append(v)
                alvo = ("f", len(folhas) - 1)
            if isinstance(k, str):
                nomes.append(struct.pack("<H", len(k)) + k.encode("utf-16-le"))
                k = ("n", len(nomes) - 1)
            t["itens"].append((k, alvo))
        return i

    visitar(arv)
    o, pt = 0, []
    for t in tabelas:
        pt.append(o)
        o += 16 + 8 * len(t["itens"])
    pf = [o + 16 * i for i in range(len(folhas))]
    o += 16 * len(folhas)
    pn = []
    for n in nomes:
        pn.append(o)
        o += len(n)
    pd = []
    for dados, _ in folhas:
        o += -o % 8
        pd.append(o)
        o += len(dados)
    s = bytearray(o)
    for t, p in zip(tabelas, pt):
        struct.pack_into("<IIHHHH", s, p, 0, 0, 0, 0, t["nomes"], len(t["itens"]) - t["nomes"])
        for i, (k, (tipo, j)) in enumerate(t["itens"]):
            struct.pack_into("<II", s, p + 16 + 8 * i, 1 << 31 | pn[k[1]] if isinstance(k, tuple) else k,
                             1 << 31 | pt[j] if tipo == "t" else pf[j])
    for (dados, pagina), p, d in zip(folhas, pf, pd):
        struct.pack_into("<IIII", s, p, va + d, len(dados), pagina, 0)
        s[d:d + len(dados)] = dados
    for n, p in zip(nomes, pn):
        s[p:p + len(n)] = n
    return bytes(s)


def nomear(b: bytes, textos: dict[str, str], versao: str) -> bytes:
    pe = struct.unpack_from("<I", b, 0x3C)[0]
    opt = pe + 24
    if b[:2] != b"MZ" or b[pe:pe + 4] != b"PE\0\0" or struct.unpack_from("<H", b, opt)[0] != 0x20B:
        raise ValueError("não é um programa de 64 bits")
    n_sec, tam_opt = struct.unpack_from("<H", b, pe + 6)[0], struct.unpack_from("<H", b, pe + 20)[0]
    al_mem, al_arq = struct.unpack_from("<II", b, opt + 32)
    tab = opt + tam_opt
    secoes = [struct.unpack_from("<IIII", b, tab + 40 * i + 8) for i in range(n_sec)]
    if any(b[tab + 40 * i:tab + 40 * i + 8] == SECAO for i in range(n_sec)):
        raise ValueError("o programa já tem nome")
    if struct.unpack_from("<II", b, opt + 112 + 8 * 4)[1]:
        raise ValueError("programa assinado: a mudança invalidaria a assinatura")
    novo_cab = tab + 40 * n_sec
    if novo_cab + 40 > struct.unpack_from("<I", b, opt + 60)[0] or any(b[novo_cab:novo_cab + 40]):
        raise ValueError("sem espaço para mais uma seção")

    def pos(rva: int) -> int:
        for tam_v, va, tam_r, raw in secoes:
            if va <= rva < va + max(tam_v, tam_r):
                return raw + rva - va
        raise ValueError(f"RVA {rva:#x} fora das seções")

    rva = struct.unpack_from("<I", b, opt + 112 + 8 * 2)[0]
    arv = _ler(b, pos(rva), pos) if rva else {}
    arv[RT_VERSION] = {1: {0x0416: (informacoes(textos, versao), 1200)}}
    cima = lambda x, a: (x + a - 1) // a * a  # noqa: E731
    va = cima(max(v + max(t, r) for t, v, r, _ in secoes), al_mem)
    dados = _montar(arv, va)
    s = bytearray(b)
    s += b"\0" * (-len(s) % al_arq)
    raw = len(s)
    s += dados + b"\0" * (-len(dados) % al_arq)
    s[novo_cab:novo_cab + 40] = struct.pack("<8sIIIIIIHHI", SECAO, len(dados), va, len(s) - raw, raw, 0, 0, 0, 0, 0x40000040)
    struct.pack_into("<H", s, pe + 6, n_sec + 1)
    struct.pack_into("<I", s, opt + 56, cima(va + len(dados), al_mem))      # tamanho em memória
    struct.pack_into("<I", s, opt + 64, 0)                                  # soma de conferência: só drivers precisam
    struct.pack_into("<II", s, opt + 112 + 8 * 2, va, len(dados))
    return bytes(s)


def main(args: list[str]) -> int:
    if len(args) != 3:
        print(__doc__)
        return 2
    p, descricao, versao = Path(args[0]), args[1], args[2]
    p.write_bytes(nomear(p.read_bytes(), {
        "CompanyName": "FFmpeg Project", "FileDescription": descricao, "FileVersion": versao, "InternalName": p.stem,
        "LegalCopyright": "Copyright (c) 2000-2026 the FFmpeg developers. GNU LGPL",
        "OriginalFilename": p.name, "ProductName": "FFmpeg", "ProductVersion": versao,
        "Comments": "Descrição e informações de versão acrescentadas pelo Vision IA"}, versao))
    print(f"{p.name}: aparece como \"{descricao}\"")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
