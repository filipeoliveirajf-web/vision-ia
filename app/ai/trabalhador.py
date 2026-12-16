"""Processo de IA: recebe imagens do servidor, roda as sessões do ONNX Runtime e devolve os resultados.

Iniciado e vigiado por app/ai/processo.py (nunca diretamente). Encerra sozinho se o servidor sumir
(canal fechado). Só atende fábricas de sessão e funções das listas fixas (engine.FACTORIES e CALLS).
"""
from __future__ import annotations

import importlib
import logging
import logging.handlers
import mmap
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador

log = logging.getLogger("vms.ia")

# Funções que o servidor pode pedir (nome -> módulo, função)
CALLS = {
    "placas.iniciar": ("app.ai.plates", "remoto_iniciar"),
    "placas.ler": ("app.ai.plates", "remoto_ler"),
    "placas.metricas": ("app.ai.plates", "remoto_metricas"),
    "veiculos.rodar": ("app.ai.vehicles", "remoto_rodar"),
    "veiculos.esquecer": ("app.ai.vehicles", "remoto_esquecer"),
    "capacidade.medir": ("app.ai.capacidade", "remoto_medir"),
}
DIAGNOSTICO = os.environ.get("VMS_IA_DIAGNOSTICO") == "1"   # só nos testes: simular queda e travamento


def _open_map(name: str, size: int):
    if os.name == "nt":
        return mmap.mmap(-1, size, tagname=name)
    import _posixshmem

    fd = _posixshmem.shm_open("/" + name, os.O_RDWR, mode=0o600)
    try:
        return mmap.mmap(fd, size)
    finally:
        os.close(fd)


class Worker:
    def __init__(self, conn, settings: dict):
        from .engine import SessionInfo, build_local
        from .processo import decode, encode

        self.conn = conn
        self.settings = settings
        self.force_cpu = bool(settings.get("force_cpu"))
        self.send_lock = threading.Lock()
        self.targets: dict = {}
        self.maps: dict[str, tuple] = {}
        self.zombies: list = []
        self.maps_lock = threading.Lock()
        self.calls = ThreadPoolExecutor(16, thread_name_prefix="ia-chamada")
        self.loads = ThreadPoolExecutor(1, thread_name_prefix="ia-carga")
        self.fake_busy_since = 0.0
        self.frozen = False
        self._build_local, self._info, self._encode, self._decode = build_local, SessionInfo, encode, decode
        try:
            import psutil

            self._ps = psutil.Process()
            self._ps.cpu_percent(None)
        except Exception:  # noqa: BLE001
            self._ps = None

    # -------------------------------------------------------------- envio
    def send(self, msg):
        try:
            with self.send_lock:
                self.conn.send(msg)
        except (OSError, EOFError, ValueError):
            os._exit(0)  # servidor sumiu

    def reply(self, rid: int, value, slot):
        buf = self.buf(*slot)
        pos = [0, 0]
        try:
            enc = self._encode(value, buf, pos)
        except Exception as e:  # noqa: BLE001
            self.send(("err", rid, f"resultado não pôde ser enviado: {e}"))
            return
        self.send(("ok", rid, enc, pos[1]))

    def error(self, rid: int, e: BaseException):
        self.send(("err", rid, f"{type(e).__name__}: {e}"[:1000]))

    # -------------------------------------------------------------- memória compartilhada
    def buf(self, name, size):
        if not name:
            return None
        with self.maps_lock:
            m = self.maps.get(name)
            if m is None or m[1] != size:
                m = (_open_map(name, size), size)
                self.maps[name] = m
            return m[0]

    def forget(self, names):
        with self.maps_lock:
            for n in names:
                m = self.maps.pop(n, None)
                if m is not None:
                    self.zombies.append(m[0])
            alive = []
            for mm in self.zombies:
                try:
                    mm.close()
                except BufferError:  # ainda em uso por um resultado em andamento: fecha depois
                    alive.append(mm)
            self.zombies = alive

    # -------------------------------------------------------------- pedidos
    def run(self):
        threading.Thread(target=self._heartbeat, name="ia-sinal", daemon=True).start()
        while True:
            try:
                msg = self.conn.recv()
            except (EOFError, OSError):
                os._exit(0)
            op = msg[0]
            if op == "stop":
                os._exit(0)
            if op == "forget":
                self.forget(msg[1])
                continue
            _, rid, target, args, slot_name, slot_size = msg
            slot = (slot_name, slot_size)
            try:
                if op == "infer":
                    eng = self.targets.get(target)
                    if eng is None:
                        self.send(("unavail", rid, "modelo sendo carregado"))
                        continue
                    blob = self._decode(args, self.buf(*slot), copy=False)
                    eng.submit(blob, lambda j, rid=rid, slot=slot: self._done(rid, j, slot))
                elif op == "call":
                    self.calls.submit(self._call, rid, target, args, slot)
                elif op == "load":
                    self.loads.submit(self._load, rid, target, args)
                elif op == "unload":
                    eng = self.targets.pop(target, None)
                    if eng is not None:
                        eng.close()
            except Exception as e:  # noqa: BLE001
                self.error(rid, e)

    def _done(self, rid, job, slot):
        if job.error is not None:
            self.error(rid, job.error)
        else:
            self.reply(rid, job.result, slot)

    def _call(self, rid, name, args, slot):
        try:
            if name.startswith("diag.") and DIAGNOSTICO:
                self.reply(rid, self._diag(name, *self._decode(args, self.buf(*slot))), slot)
                return
            if name not in CALLS:
                raise PermissionError(f"função não permitida: {name}")
            mod, fn = CALLS[name]
            args = self._decode(args, self.buf(*slot))
            self.reply(rid, getattr(importlib.import_module(mod), fn)(*args), slot)
        except Exception as e:  # noqa: BLE001
            self.error(rid, e)

    def _load(self, rid, tid, args):
        try:
            kind, p = args
            if kind != "engine":
                raise ValueError(f"tipo desconhecido: {kind}")
            extra = {"cpu_only": True} if self.force_cpu else {}
            eng = self._build_local(p["name"], p["spec"], p["outputs"], p["float32"], p["workers"],
                                    p["max_batch"], p["batched"], **extra)
            old = self.targets.get(tid)
            self.targets[tid] = eng
            if old is not None:
                old.close()
            log.info("motor %s carregado: %s, %d sessão(ões)", p["name"], eng.sessions[0].get_providers()[0],
                     eng.workers)
            self.reply(rid, {"info": self._info.of(eng.sessions[0]), "max_batch": eng.max_batch}, (None, 0))
        except Exception as e:  # noqa: BLE001
            log.exception("falha ao carregar o motor")
            self.error(rid, e)

    def _diag(self, name, *args):
        if name == "diag.cair":
            os._exit(3)
        if name == "diag.travar_lote":
            self.fake_busy_since = time.monotonic()
            return True
        if name == "diag.congelar":
            # Para de responder e de mandar sinal de vida, como um travamento em código nativo que segura tudo
            self.frozen = True
            while True:
                time.sleep(3600)
        if name == "diag.pid":
            return os.getpid()
        if name == "diag.placa":
            from . import runtime
            return runtime.PINNED_DEVICE
        if name == "diag.provedores":
            from . import runtime
            return runtime.providers()
        raise ValueError(name)

    # -------------------------------------------------------------- sinal de vida
    def _heartbeat(self):
        while True:
            engines, busy = {}, 0.0
            for tid, eng in list(self.targets.items()):
                try:
                    engines[tid] = eng.metrics()
                    busy = max(busy, eng.busy_for())
                except Exception:  # noqa: BLE001
                    pass
            if self.fake_busy_since:
                busy = max(busy, time.monotonic() - self.fake_busy_since)
            hb = {"engines": engines, "busy_max": round(busy, 1), "pid": os.getpid(), "force_cpu": self.force_cpu}
            if self._ps is not None:
                try:
                    hb["rss_mb"] = int(self._ps.memory_info().rss / 2**20)
                    hb["cpu"] = round(self._ps.cpu_percent(None) / 100, 2)
                except Exception:  # noqa: BLE001
                    pass
            if not self.frozen:
                self.send(("hb", hb))
            time.sleep(1.0)


def _setup_logging(folder: str):
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        placa = os.environ.get("VMS_IA_PLACA", "")   # um processo por placa: um arquivo para cada (rotação no Windows)
        name = f"vision-ia-ia-placa{placa}.log" if placa.isdigit() else "vision-ia-ia.log"
        h = logging.handlers.RotatingFileHandler(Path(folder) / name, maxBytes=10 * 1024 * 1024,
                                                 backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(h)
    except OSError:
        pass


def main(conn, settings: dict):
    _setup_logging(settings.get("logs") or ".")
    import signal

    try:  # Ctrl+C no console do servidor não derruba a IA no meio (o servidor encerra o processo)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (ValueError, OSError):
        pass
    if settings.get("force_cpu"):
        from . import runtime

        runtime.providers = lambda: ["CPUExecutionProvider"]  # a placa de vídeo derrubou a IA: só processador
    import onnxruntime  # noqa: F401 - carrega antes do primeiro sinal de vida (o servidor espera ficar pronto)

    placa = os.environ.get("VMS_IA_PLACA", "")
    log.info("processo de IA%s pronto (pid %s)%s", f" da placa {placa}" if placa else "", os.getpid(),
             " — só processador" if settings.get("force_cpu") else "")
    Worker(conn, settings).run()


if __name__ == "__main__":
    import sys
    from multiprocessing.connection import Client

    from .. import config

    address = sys.stdin.readline().strip()
    key = bytes.fromhex(sys.stdin.readline().strip())
    connection = Client(address, authkey=key)
    del key
    main(connection, {"force_cpu": os.environ.get("VMS_IA_FORCAR_CPU") == "1", "logs": str(config.LOGS_DIR)})
