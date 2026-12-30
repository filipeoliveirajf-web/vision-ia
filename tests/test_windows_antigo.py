"""Compatibilidade com Windows 8.1, Server 2012 R2 e Server 2016: a montagem conserta e confere os programas."""
from __future__ import annotations

import importlib.util
import struct
from pathlib import Path

from app import dxgi
from app.ai import runtime

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("windows_antigo", ROOT / "installer" / "windows_antigo.py")
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)


def _dll(funcoes: list[str], de: str = "KERNEL32.dll") -> bytes:
    """DLL de 64 bits mínima: uma seção em 0x1000 (0x400 no arquivo) com uma tabela de importações."""
    sec, base = bytearray(0x600), 0x1000
    nomes = 0x200
    tab = 0x40
    sec[0x180:0x180 + len(de) + 1] = de.encode() + b"\0"
    struct.pack_into("<IIIII", sec, 0, base + tab, 0, 0, base + 0x180, base + tab)
    for i, f in enumerate(funcoes):
        struct.pack_into("<Q", sec, tab + 8 * i, base + nomes)
        sec[nomes + 2:nomes + 2 + len(f)] = f.encode()
        nomes += 2 + len(f) + 1 + (len(f) + 1) % 2
    struct.pack_into("<Q", sec, tab + 8 * len(funcoes), 0)
    h = bytearray(0x400)
    h[0:2] = b"MZ"
    struct.pack_into("<I", h, 0x3C, 0x80)
    h[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HH", h, 0x84, 0x8664, 1)
    struct.pack_into("<H", h, 0x80 + 20, 240)
    opt = 0x98
    struct.pack_into("<H", h, opt, 0x20B)
    struct.pack_into("<I", h, opt + 108, 16)
    struct.pack_into("<II", h, opt + 112 + 8, base, 40)
    struct.pack_into("<IIII", h, opt + 240 + 8, len(sec), base, len(sec), 0x400)
    return bytes(h + sec)


def test_troca_a_funcao_que_falta_e_confere(tmp_path):
    (tmp_path / "sub").mkdir()
    alvo = tmp_path / "sub" / "avcodec-62.dll"
    original = _dll(["CreateFileW", "SetThreadDescription", "ReadFile"])
    alvo.write_bytes(original)
    lidos, erros, _ = wa.conferir(tmp_path)
    assert lidos == 1 and len(erros) == 1 and "SetThreadDescription" in erros[0]
    assert wa.main(["conferir", str(tmp_path)]) == 1

    assert wa.main(["corrigir", str(tmp_path)]) == 0
    novo = alvo.read_bytes()
    assert len(novo) == len(original)                                 # troca no lugar, sem mexer no resto
    assert [f for _, f, _, _ in wa.importacoes(novo)] == [b"CreateFileW", b"GetCurrentThreadId", b"ReadFile"]
    assert wa.main(["conferir", str(tmp_path)]) == 0
    assert wa.corrigir_bytes(novo) == (novo, 0)                       # rodar de novo não muda nada


def test_pasta_vazia_nao_passa_por_conferida(tmp_path):
    assert wa.main(["conferir", str(tmp_path)]) == 1


def test_lista_so_tem_funcoes_do_windows_10_em_diante():
    novas = wa.funcoes_novas()
    assert len(novas) > 200 and b"SetThreadDescription" in novas and b"CreateFileW" not in novas
    assert all(int(v.split(".")[0]) >= 10 for v in novas.values())


def test_montagem_confere_os_tres_instaladores():
    for f in ("build_windows.sh", "build_central.sh", "build_client.sh"):
        sh = (ROOT / "installer" / f).read_text(encoding="utf-8")
        i = sh.index('windows_antigo.py conferir "$STAGE"')
        assert i < sh.index("installer/manifesto.py"), f               # antes do manifesto (hash de cada arquivo)
        assert "lib/net462" not in sh, f
    sh = (ROOT / "installer" / "build_windows.sh").read_text(encoding="utf-8")
    assert sh.index("windows_antigo.py corrigir") < sh.index("windows_antigo.py conferir")


def test_sem_directx_12_a_ia_usa_o_processador(monkeypatch):
    monkeypatch.setattr(runtime.ort, "get_available_providers", lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])
    from app.face import hardware
    monkeypatch.setattr(dxgi, "directml_disponivel", lambda: False)
    assert runtime.providers() == ["CPUExecutionProvider"] == hardware.available_providers()
    monkeypatch.setattr(dxgi, "directml_disponivel", lambda: True)
    assert runtime.providers()[0] == "DmlExecutionProvider" == hardware.available_providers()[0]
