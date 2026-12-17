"""Mantém o Windows acordado enquanto o servidor está no ar.

Um servidor de gravação montado num computador comum herda o plano de energia do Windows, que suspende por
inatividade. Suspenso, ele para de gravar e de atender as estações, e ninguém percebe até precisar da gravação.
Enquanto o servidor roda, ele pede ao Windows para não suspender por inatividade (o mesmo pedido que um tocador de
vídeo faz); o pedido aparece em `powercfg /requests` e some quando o servidor para.

O que isto não impede: suspensão pedida por alguém (menu Iniciar, botão de energia, tampa do notebook) e o desligamento
do monitor. `VMS_MANTER_ACORDADO=0` desliga o pedido.
"""
from __future__ import annotations

import logging
import os
import threading

from . import config

log = logging.getLogger("vms")

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_state = {"ativo": False, "erro": ""}
_stop = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()


def _kernel32():
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
    k.SetThreadExecutionState.restype = ctypes.c_uint32
    return k


def _hold(kernel32=None):
    """O pedido vale enquanto a thread que o fez existir: esta thread fica parada até o servidor encerrar."""
    try:
        k = kernel32 or _kernel32()
        if not k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
            raise OSError("o Windows recusou o pedido (SetThreadExecutionState)")
    except Exception as e:  # noqa: BLE001 - sem o pedido o servidor funciona; o painel avisa
        _state.update(ativo=False, erro=str(e)[:200])
        log.warning("não foi possível impedir a suspensão do Windows por inatividade: %s", e)
        return
    _state.update(ativo=True, erro="")
    log.info("suspensão do Windows por inatividade bloqueada enquanto o servidor está no ar")
    _stop.wait()
    try:
        k.SetThreadExecutionState(ES_CONTINUOUS)
    finally:
        _state["ativo"] = False


def start(kernel32=None) -> bool:
    """Liga o pedido (só no Windows e se não foi desligado na configuração). Devolve se a thread foi iniciada."""
    global _thread
    if kernel32 is None and (os.name != "nt" or not config.KEEP_AWAKE):
        return False
    with _lock:
        if _thread is not None and _thread.is_alive():
            return True
        _stop.clear()
        _thread = threading.Thread(target=_hold, args=(kernel32,), name="energia", daemon=True)
        _thread.start()
    return True


def stop():
    global _thread
    with _lock:
        t, _thread = _thread, None
    _stop.set()
    if t is not None:
        t.join(5)


def probe() -> tuple[bool, str]:
    """Para o painel do servidor (Serviços internos)."""
    if not config.KEEP_AWAKE:
        return True, "não bloqueada (VMS_MANTER_ACORDADO=0): confira o plano de energia do Windows"
    if _state["ativo"]:
        return True, "bloqueada enquanto o servidor está no ar (o Windows não suspende por inatividade)"
    return False, f"não bloqueada: {_state['erro'] or 'pedido ainda não feito'}. Confira o plano de energia do Windows"
