"""Agente em espera entre tentativas (até 1 min depois de várias quedas): um registro novo acorda o laço na hora."""

import threading
import time

from app import agente


def test_registro_novo_acorda_a_espera_entre_tentativas():
    stop = threading.Event()
    agente._acordar_laco.clear()
    threading.Timer(0.3, agente._acordar_laco.set).start()
    t0 = time.time()
    assert agente._pausa(stop, 60) is True
    assert time.time() - t0 < 2 and not agente._acordar_laco.is_set()
    # sem registro novo: espera o tempo todo; com parada pedida: volta logo, sem dizer que acordou
    t0 = time.time()
    assert agente._pausa(stop, 0.6) is False and time.time() - t0 >= 0.55
    stop.set()
    assert agente._pausa(stop, 60) is False
