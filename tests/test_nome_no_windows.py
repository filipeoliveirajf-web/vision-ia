"""Nome do FFmpeg no Gerenciador de Tarefas: a montagem acrescenta as informações de versão sem mexer no resto."""
import importlib.util
import struct
from pathlib import Path

import pytest

from test_windows_antigo import _dll, wa

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("nome_no_windows", ROOT / "installer" / "nome_no_windows.py")
nw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nw)


def _programa(manifesto: bytes = b"") -> bytes:
    b = bytearray(_dll(["CreateFileW", "ReadFile"]))
    opt = 0x98
    struct.pack_into("<II", b, opt + 32, 0x1000, 0x200)
    struct.pack_into("<I", b, opt + 60, 0x400)
    if manifesto:      # recurso que o programa já tem (24 = manifesto), no espaço livre da seção
        r = nw._montar({24: {1: {1033: (manifesto, 0)}}}, 0x1400)
        b[0x800:0x800 + len(r)] = r
        struct.pack_into("<II", b, opt + 112 + 16, 0x1400, len(r))
    return bytes(b)


def _recursos(b: bytes) -> dict:
    n = struct.unpack_from("<H", b, 0x86)[0]
    s = [struct.unpack_from("<IIII", b, 0x98 + 240 + 40 * i + 8) for i in range(n)]
    pos = lambda rva: next(r + rva - v for t, v, tr, r in s if v <= rva < v + max(t, tr))  # noqa: E731
    return nw._ler(b, pos(struct.unpack_from("<I", b, 0x98 + 128)[0]), pos)


def test_nome_entra_e_o_resto_fica_igual():
    antes = _programa(b"<assembly/>")
    depois = nw.nomear(antes, {"FileDescription": "Vision IA – Vídeo"}, "8.1.4-24-gabc")
    rec = _recursos(depois)
    assert rec[24][1][1033][0] == b"<assembly/>"                       # o manifesto continua
    info = rec[16][1][0x0416][0]
    assert struct.unpack_from("<H", info)[0] == len(info)
    assert "FileDescription\0".encode("utf-16-le") in info and "Vision IA – Vídeo\0".encode("utf-16-le") in info
    i = info.index(struct.pack("<I", 0xFEEF04BD))
    assert struct.unpack_from("<II", info, i + 8) == (8 << 16 | 1, 4 << 16)
    assert depois[0x400:len(antes)] == antes[0x400:]                   # código e importações intocados
    assert [x[:2] for x in wa.importacoes(depois)] == [x[:2] for x in wa.importacoes(antes)]


def test_sem_recursos_e_segunda_vez():
    um = nw.nomear(_programa(), {"FileDescription": "x"}, "1")
    assert list(_recursos(um)) == [16]
    with pytest.raises(ValueError, match="já tem nome"):
        nw.nomear(um, {"FileDescription": "x"}, "1")
    with pytest.raises(ValueError, match="64 bits"):
        nw.nomear(b"MZ" + b"\0" * 200, {}, "1")


def test_montagem_da_o_nome():
    sh = (ROOT / "installer" / "build_windows.sh").read_text(encoding="utf-8")
    assert sh.count("nome_no_windows.py") == 2 and sh.index("nome_no_windows.py") < sh.index("windows_antigo.py conferir")
