"""Serviços internos supervisionados do servidor.

O servidor roda vários laços em segundo plano (manutenção das gravações, saúde e métricas, backup, descoberta na
rede). Antes, se um deles morresse por um erro inesperado, ficava parado em silêncio até alguém reiniciar o
programa. Aqui cada um é registrado, vigiado e religado automaticamente, com o histórico visível no painel.

O que é e o que não é feito:
- laço que **morreu**: é religado, com espera crescente entre as tentativas (5 s, 10 s, 20 s… até 2 min);
  depois de várias falhas seguidas, para de tentar por 10 minutos e gera um alerta técnico;
- laço **travado** (vivo, mas sem sinal de vida): só é sinalizado. Uma thread do Python não pode ser encerrada
  à força com segurança, então religar criaria duas ao mesmo tempo. O supervisor do Windows (vision_ia.py)
  reinicia o servidor inteiro quando ele cai;
- **verificações** (banco, câmeras, motor de IA…): só informam o estado e geram o alerta na mudança.

Alertas: `servico_falhou` (alta) e `servico_recuperado` (informativo), uma vez por mudança de estado.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable

log = logging.getLogger("vms.servicos")

CHECK_EVERY = 10.0          # segundos entre as vigias
MAX_FAST_RESTARTS = 5       # religações seguidas antes de desistir por um tempo
GIVE_UP_SECONDS = 600
STABLE_AFTER = 120          # rodou este tempo sem cair: zera a contagem de falhas

_lock = threading.RLock()
_services: dict[str, "Service"] = {}
_stop: threading.Event | None = None
_watchdog: threading.Thread | None = None


class Service:
    def __init__(self, name: str, label: str, *, target=None, args=(), probe=None, critical=True,
                 stale_after: float | None = None, description: str = ""):
        self.name, self.label, self.critical, self.description = name, label, critical, description
        self.target, self.args, self.probe, self.stale_after = target, args, probe, stale_after
        self.thread: threading.Thread | None = None
        self.started_at = 0.0
        self.beat_at = 0.0
        self.restarts = 0                 # total desde que o servidor subiu
        self.fast_failures = 0            # falhas seguidas (zera quando fica estável)
        self.next_try = 0.0
        self.give_up_until = 0.0
        self.last_error = ""
        self.last_error_at = 0.0
        self.state = "parado"             # ok / atencao / falhou / reiniciando / parado
        self.detail = ""
        self.history: deque = deque(maxlen=30)
        self._reported = None             # último estado já avisado (ok / falhou)

    # ------------------------------------------------------------ laço próprio
    def _run(self):
        try:
            self.target(*self.args)
        except Exception as e:  # noqa: BLE001
            self.last_error, self.last_error_at = f"{type(e).__name__}: {e}"[:300], time.time()
            log.exception("serviço %s encerrou com erro", self.name)

    def start(self):
        if not self.target:
            return
        with _lock:
            self.started_at = self.beat_at = time.time()
            self.thread = threading.Thread(target=self._run, name=f"svc-{self.name}", daemon=True)
            self.thread.start()
            self.state, self.detail = "ok", ""

    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def beat(self):
        self.beat_at = time.time()

    # ------------------------------------------------------------ avaliação
    def evaluate(self, now: float) -> str:
        """Atualiza e devolve o estado: ok, atencao, falhou, reiniciando."""
        if self.probe is not None:
            try:
                ok, detail = self.probe()
            except Exception as e:  # noqa: BLE001
                ok, detail = False, f"verificação falhou: {e}"
            self.state, self.detail = ("ok" if ok else ("falhou" if self.critical else "atencao")), str(detail or "")[:200]
            if not ok:
                self.last_error, self.last_error_at = self.detail, now
            return self.state
        if self.alive():
            if self.stale_after and now - self.beat_at > self.stale_after:
                self.state = "atencao"
                self.detail = f"sem sinal de vida há {int(now - self.beat_at)} s"
            else:
                self.state, self.detail = "ok", ""
                if self.fast_failures and now - self.started_at > STABLE_AFTER:
                    self.fast_failures = 0
            return self.state
        # morreu
        if _stop is not None and _stop.is_set():  # servidor desligando: não religar
            self.state = "parado"
            return self.state
        if self.give_up_until:
            if now < self.give_up_until:
                self.state = "falhou"
                self.detail = "muitas falhas seguidas; nova tentativa em alguns minutos"
                return self.state
            self.give_up_until, self.fast_failures = 0.0, 0
        if now < self.next_try:
            self.state = "reiniciando"
            return self.state
        stable = self.started_at and now - self.started_at > STABLE_AFTER + CHECK_EVERY
        self.fast_failures = 1 if stable else self.fast_failures + 1
        if self.fast_failures > MAX_FAST_RESTARTS:
            self.give_up_until = now + GIVE_UP_SECONDS
            self.history.appendleft({"ts": now, "evento": "desistiu por %d min" % (GIVE_UP_SECONDS // 60), "erro": self.last_error})
            self.state, self.detail = "falhou", "muitas falhas seguidas; nova tentativa em alguns minutos"
            return self.state
        self.restarts += 1
        self.history.appendleft({"ts": now, "evento": "religado", "erro": self.last_error})
        log.warning("serviço %s parou (%s); religando (tentativa %d)", self.name, self.last_error or "sem erro", self.fast_failures)
        self.next_try = now + min(5 * 2 ** (self.fast_failures - 1), 120)
        self.start()
        self.started_at = self.beat_at = now
        self.state, self.detail = "reiniciando", "religado após falha"
        return self.state

    def info(self) -> dict:
        now = time.time()
        return {"name": self.name, "label": self.label, "description": self.description, "critical": self.critical,
                "state": self.state, "detail": self.detail, "kind": "verificação" if self.probe else "laço",
                "uptime": int(now - self.started_at) if self.alive() and self.started_at else None,
                "restarts": self.restarts, "last_error": self.last_error,
                "last_error_at": self.last_error_at or None,
                "history": list(self.history)[:10]}


# ------------------------------------------------------------------ registro
def register_loop(name: str, label: str, target: Callable, args: tuple = (), *, critical: bool = True,
                  stale_after: float | None = None, description: str = "") -> Service:
    """Registra e liga um laço em segundo plano que passa a ser vigiado."""
    with _lock:
        old = _services.get(name)
        if old and old.alive():
            return old
        svc = Service(name, label, target=target, args=args, critical=critical, stale_after=stale_after,
                      description=description)
        _services[name] = svc
    svc.start()
    return svc


def register_probe(name: str, label: str, probe: Callable[[], tuple[bool, str]], *, critical: bool = False,
                   description: str = "") -> Service:
    """Registra uma verificação de estado (sem laço próprio)."""
    with _lock:
        svc = _services[name] = Service(name, label, probe=probe, critical=critical, description=description)
    return svc


def beat(name: str):
    svc = _services.get(name)
    if svc:
        svc.beat()


def get(name: str) -> Service | None:
    return _services.get(name)


def reset():
    """Esquece os serviços registrados (a parada da vigia é do evento de desligamento do servidor)."""
    with _lock:
        _services.clear()


# ------------------------------------------------------------------ vigia
def _notify(svc: Service, state: str):
    """Um alerta por mudança de estado (com problema ↔ normal). Religação em andamento não conta."""
    from . import events

    if state == "reiniciando":
        return
    problem = state == "falhou" or (state == "atencao" and svc.critical)
    now_state = "falhou" if problem else "ok"
    if now_state == (svc._reported or "ok"):
        return
    svc._reported = now_state
    try:
        if now_state == "falhou":
            events.record(None, "servico_falhou", f"Serviço interno com problema: {svc.label}",
                          {"servico": svc.name, "detalhe": svc.detail or svc.last_error, "reinicios": svc.restarts})
        else:
            events.record(None, "servico_recuperado", f"Serviço interno recuperado: {svc.label}",
                          {"servico": svc.name, "reinicios": svc.restarts})
    except Exception:  # noqa: BLE001
        log.exception("alerta de serviço")


_check_lock = threading.Lock()


def check_all(now: float | None = None):
    now = now or time.time()
    with _lock:
        items = list(_services.values())
    with _check_lock:  # a vigia e o painel não avaliam ao mesmo tempo (religaria duas vezes)
        _check(items, now)


def _check(items, now):
    for svc in items:
        try:
            _notify(svc, svc.evaluate(now))
        except Exception:  # noqa: BLE001
            log.exception("vigia do serviço %s", svc.name)


def _loop(stop: threading.Event):
    while not stop.wait(CHECK_EVERY):
        check_all()


def start_watchdog(stop: threading.Event):
    global _stop, _watchdog
    _stop = stop
    _watchdog = threading.Thread(target=_loop, args=(stop,), name="vigia-servicos", daemon=True)
    _watchdog.start()


def status() -> list[dict]:
    with _lock:
        items = list(_services.values())
    order = {"falhou": 0, "atencao": 1, "reiniciando": 2, "ok": 3, "parado": 4}
    out = [s.info() for s in items]
    return sorted(out, key=lambda x: (order.get(x["state"], 5), x["label"]))


def summary() -> dict:
    st = status()
    bad = [s for s in st if s["state"] in ("falhou", "atencao", "reiniciando")]
    return {"total": len(st), "ok": sum(1 for s in st if s["state"] == "ok"), "com_problema": len(bad),
            "problemas": [s["label"] for s in bad]}
