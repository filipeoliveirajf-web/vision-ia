"""Processo de IA separado: a inferência roda fora do servidor e é vigiada por ele.

Por quê: o ONNX Runtime e os drivers das placas de vídeo rodam código nativo. Uma falha ali (driver que cai,
memória da placa esgotada, travamento numa chamada) derrubava ou travava o servidor inteiro: ao vivo, gravação
e painel. Agora as sessões de IA moram num processo próprio (app/ai/trabalhador.py) e o servidor só envia as
imagens e recebe os resultados. Se o processo de IA cair ou travar:
- o ao vivo, a gravação, os eventos e o painel continuam normalmente;
- as análises daquele momento são puladas (IAIndisponivel) e voltam sozinhas;
- o processo é reiniciado com espera crescente (1 s, 2 s, 5 s… até 1 min) e os modelos são recarregados;
- se a placa de vídeo derrubar o processo 3 vezes em 10 minutos, a IA passa para o processador (aviso no painel)
  até o servidor ser reiniciado.

Com duas ou mais placas de vídeo, cada placa tem o seu processo de IA (VMS_IA_PROCESSO_POR_PLACA, padrão ligado).
Os motores são divididos entre elas e cada pedido vai para um processo em ordem; se o driver de uma placa derrubar
ou travar o processo dela, os pedidos passam na hora para as outras placas (nenhuma análise perdida por isso) e
só aquele processo reinicia, recarrega os modelos e volta a receber trabalho. A troca para o processador depois
de 3 quedas também vale só para a placa que caiu.

Comunicação: canal local (pipe nomeado no Windows, soquete Unix no Linux; nunca a rede) com autenticação por
chave aleatória de 256 bits criada a cada início, e memória compartilhada com nomes aleatórios para as imagens
(evita copiar megabytes pelo canal).
Só funções e fábricas de uma lista fixa podem ser pedidas ao processo de IA.

O que fica no servidor: preparação das imagens, rastreamento, regras, eventos e banco. O que vai para o
processo de IA: as sessões do detector, do Vision Face, da leitura de placas e dos modelos de veículos.
"""
from __future__ import annotations

import itertools
import logging
import os
import secrets
import threading
import time
from collections import deque
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

from .. import config
from .engine import IAIndisponivel, SessionInfo, SessionSpec

log = logging.getLogger("vms.ai")

HEARTBEAT_LOST = 20.0          # segundos sem sinal do processo de IA = travado
LOAD_TIMEOUT = 900.0           # carregar um modelo (TensorRT pode levar minutos na primeira vez)
BACKOFF = (1, 2, 5, 10, 30, 60)
CPU_AFTER_CRASHES = 3          # quedas em CRASH_WINDOW com placa de vídeo: passa para o processador
CRASH_WINDOW = 600.0
SHM_MIN_ARRAY = 32 * 1024      # vetores menores vão junto da mensagem
SHM_BUDGET = 1024 * 1024 * 1024


# ------------------------------------------------------------------ memória compartilhada
class _Ref:
    """Vetor guardado na memória compartilhada (posição, formato, tipo)."""
    __slots__ = ("off", "shape", "dtype")

    def __init__(self, off, shape, dtype):
        self.off, self.shape, self.dtype = off, shape, dtype

    def __getstate__(self):
        return (self.off, self.shape, self.dtype)

    def __setstate__(self, st):
        self.off, self.shape, self.dtype = st


def encode(obj, buf, pos: list[int]):
    """Troca os vetores grandes por _Ref (copiando para buf) enquanto couberem; o resto vai na mensagem."""
    if isinstance(obj, np.ndarray):
        n = obj.nbytes
        if buf is None or n < SHM_MIN_ARRAY or pos[0] + n > len(buf):
            if buf is not None and n >= SHM_MIN_ARRAY:
                pos[1] = max(pos[1], pos[0] + n)   # não coube: avisa o tamanho necessário para a próxima vez
            return obj
        off = pos[0]
        dst = np.ndarray(obj.shape, obj.dtype, buffer=buf, offset=off)
        dst[...] = obj
        pos[0] = off + ((n + 63) & ~63)
        pos[1] = max(pos[1], pos[0])
        return _Ref(off, obj.shape, obj.dtype.str)
    if isinstance(obj, (list, tuple)):
        out = [encode(x, buf, pos) for x in obj]
        return out if isinstance(obj, list) else tuple(out)
    if isinstance(obj, dict):
        return {k: encode(v, buf, pos) for k, v in obj.items()}
    return obj


def decode(obj, buf, copy: bool = True):
    if isinstance(obj, _Ref):
        arr = np.ndarray(obj.shape, np.dtype(obj.dtype), buffer=buf, offset=obj.off)
        return arr.copy() if copy else arr
    if isinstance(obj, list):
        return [decode(x, buf, copy) for x in obj]
    if isinstance(obj, tuple):
        return tuple(decode(x, buf, copy) for x in obj)
    if isinstance(obj, dict):
        return {k: decode(v, buf, copy) for k, v in obj.items()}
    return obj


def nbytes(obj) -> int:
    if isinstance(obj, np.ndarray):
        return obj.nbytes if obj.nbytes >= SHM_MIN_ARRAY else 0
    if isinstance(obj, (list, tuple)):
        return sum(nbytes(x) + 64 for x in obj)
    if isinstance(obj, dict):
        return sum(nbytes(v) + 64 for v in obj.values())
    return 0


class _Slot:
    __slots__ = ("shm", "size", "name")

    def __init__(self, size: int):
        self.size = size
        self.name = "vis" + secrets.token_hex(12)
        self.shm = shared_memory.SharedMemory(name=self.name, create=True, size=size)

    @property
    def buf(self):
        return self.shm.buf

    def destroy(self):
        try:
            self.shm.close()
            self.shm.unlink()
        except (FileNotFoundError, BufferError, OSError):
            pass


class _Slots:
    """Áreas de memória compartilhada reaproveitadas (uma por pedido em andamento)."""

    def __init__(self):
        self.free: list[_Slot] = []
        self.total = 0
        self.lock = threading.Lock()
        self.budget = SHM_BUDGET
        if os.name != "nt":
            try:
                st = os.statvfs("/dev/shm")
                self.budget = min(SHM_BUDGET, int(st.f_bavail * st.f_frsize * 0.5))
            except OSError:
                pass

    def get(self, need: int) -> tuple[_Slot | None, list[str]]:
        """Área com pelo menos need bytes (ou None: vai tudo pela mensagem). Devolve também as áreas descartadas."""
        dropped: list[str] = []
        if need <= 0:
            return None, dropped
        need = max(need, 1 << 20)
        with self.lock:
            best = None
            for s in self.free:
                if s.size >= need and (best is None or s.size < best.size):
                    best = s
            if best is not None:
                self.free.remove(best)
                return best, dropped
            if self.free:  # nenhuma grande o bastante: troca a maior por uma maior
                old = max(self.free, key=lambda s: s.size)
                self.free.remove(old)
                self.total -= old.size
                dropped.append(old.name)
                old.destroy()
            size = 1 << (need - 1).bit_length()
            if self.total + size > self.budget:
                return None, dropped
            try:
                slot = _Slot(size)
            except OSError:
                return None, dropped
            self.total += size
            return slot, dropped

    def put(self, slot: _Slot | None):
        if slot is not None:
            with self.lock:
                self.free.append(slot)

    def clear(self):
        with self.lock:
            for s in self.free:
                s.destroy()
            self.free.clear()
            self.total = 0


# ------------------------------------------------------------------ cliente (no servidor)
class _Pending:
    __slots__ = ("done", "ok", "value", "slot", "abandoned")

    def __init__(self, slot):
        self.done = threading.Event()
        self.ok = False
        self.value = None
        self.slot = slot
        self.abandoned = False


class _Target:
    """Algo carregado no processo de IA (um motor); é recarregado depois de cada reinício."""

    def __init__(self, tid: int, kind: str, payload: dict):
        self.tid, self.kind, self.payload = tid, kind, payload
        self.info: SessionInfo | None = None
        self.max_batch = 1
        self.metrics: dict = {}
        self.error = ""


class AIProcess:
    def __init__(self, device: int | None = None):
        self.device = device           # placa de vídeo deste processo (None = um processo para todas)
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.proc = None
        self.conn = None
        self.state = "parado"          # parado / iniciando / carregando / ok / reiniciando / falhou
        self.detail = ""
        self.pid = None
        self.started_at = 0.0
        self.last_hb = 0.0
        self.hb: dict = {}
        self.targets: dict[int, _Target] = {}
        self.pending: dict[int, _Pending] = {}
        self.ids = itertools.count(1)
        self.slots = _Slots()
        self.crashes: deque[float] = deque(maxlen=20)
        self.restarts = 0
        self.history: deque = deque(maxlen=30)
        self.force_cpu = False
        self.used_gpu = False          # algum modelo já rodou em placa de vídeo (decide a troca para o processador)
        self.next_try = 0.0
        self._watch: threading.Thread | None = None
        self._stopping = False
        self._kill_reason = ""
        self._gen = 0                  # geração do processo (respostas de um processo antigo são ignoradas)

    # -------------------------------------------------------------- ciclo de vida
    def ensure(self):
        with self.lock:
            if self.state in ("ok", "iniciando", "carregando", "reiniciando"):
                return
            self._stopping = False
            if self._watch is None or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="ia-vigia", daemon=True)
                self._watch.start()
            try:
                self._spawn()
                self._reload_all()   # depois de um desligamento: os motores já criados voltam a funcionar
                self.state = "ok"
            except Exception as e:
                # Não conseguiu subir: a vigia tenta de novo com espera crescente; quem pediu recebe o erro
                if self.proc is not None and self.proc.poll() is None:
                    self.proc.kill()
                self._died(f"falha ao iniciar o processo de IA: {e}")
                self.state = "falhou"
                raise IAIndisponivel(str(e)) from None

    def _reload_all(self):
        for t in list(self.targets.values()):
            try:
                self._load_target(t)
            except IAIndisponivel:
                raise
            except Exception as e:  # noqa: BLE001 - modelo que não carrega mais (arquivo removido…)
                t.error = str(e)[:300]
                log.error("processo de IA: não foi possível recarregar um modelo: %s", e)

    def _spawn(self):
        """Inicia `python -m app.ai.trabalhador` e conecta por um canal local autenticado (chave aleatória).

        O endereço e a chave vão pela entrada padrão do filho (nunca pela linha de comando, que outros
        programas do computador conseguem ler).
        """
        import subprocess
        import sys
        from multiprocessing.connection import Client, Listener

        key = secrets.token_bytes(32)
        listener = Listener(authkey=key)
        root = Path(__file__).resolve().parents[2]
        suffix = "" if self.device is None else f"-placa{self.device}"
        log_file = open(config.LOGS_DIR / f"vision-ia-ia{suffix}-console.log", "ab")  # mensagens nativas (CUDA, DirectML)
        env = dict(os.environ, VMS_IA_FORCAR_CPU="1" if self.force_cpu else "0", PYTHONUNBUFFERED="1")
        env.pop("VMS_IA_PLACA", None)
        if self.device is not None:   # processo de uma placa: o plano e as sessões lá dentro usam só ela
            env.update(VMS_IA_PLACA=str(self.device), VMS_AI_GPUS=str(self.device))
        self.state, self.detail = "iniciando", ""
        try:
            proc = subprocess.Popen([sys.executable, "-m", "app.ai.trabalhador"], cwd=str(root), env=env,
                                    stdin=subprocess.PIPE, stdout=log_file, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            log_file.close()
        addr = listener.address if isinstance(listener.address, str) else repr(listener.address)
        proc.stdin.write(f"{addr}\n{key.hex()}\n".encode())
        proc.stdin.close()
        box: list = []
        t = threading.Thread(target=lambda: box.append(listener.accept()), daemon=True)
        t.start()
        deadline = time.time() + 90
        while t.is_alive() and time.time() < deadline and proc.poll() is None:
            t.join(0.1)
        if t.is_alive():   # o filho não conectou: destrava o accept e desiste
            try:
                Client(listener.address, authkey=key).close()
            except Exception:  # noqa: BLE001
                pass
            t.join(5)
            for c in box:
                c.close()
            box.clear()
        listener.close()
        if not box or proc.poll() is not None:
            for c in box:
                c.close()
            if proc.poll() is None:
                proc.kill()
            raise RuntimeError(f"o processo de IA não iniciou (código {proc.poll()}); veja vision-ia-ia-console.log")
        conn = box[0]
        self._gen += 1
        self.hb = {}
        self.proc, self.conn, self.pid = proc, conn, proc.pid
        self.started_at = self.last_hb = time.time()
        threading.Thread(target=self._reader, args=(conn, self._gen), name="ia-respostas", daemon=True).start()
        deadline = time.time() + 60
        while time.time() < deadline and not self.hb and proc.poll() is None:
            time.sleep(0.05)
        if proc.poll() is not None or not self.hb:
            proc.kill()
            raise RuntimeError("o processo de IA não respondeu")
        self.state = "carregando"   # vira "ok" depois de recarregar os modelos
        log.info("processo de IA%s iniciado (pid %s%s)", self.label, proc.pid, ", só processador" if self.force_cpu else "")

    def shutdown(self):
        with self.lock:
            self._stopping = True
            proc, conn = self.proc, self.conn
            self.proc = self.conn = None
            self.state = "parado"
        if conn is not None:
            try:
                with self.send_lock:
                    conn.send(("stop",))
            except (OSError, EOFError, ValueError):
                pass
        if proc is not None:
            try:
                proc.wait(5)
            except Exception:  # noqa: BLE001 - não encerrou sozinho
                proc.kill()
                proc.wait(5)
        if conn is not None:
            conn.close()
        self._fail_pending("processo de IA encerrado")
        self.slots.clear()
        self.hb = {}

    def kill(self, reason: str):
        """Encerra o processo de IA à força (travado); a vigia reinicia."""
        proc = self.proc
        if proc is not None and proc.poll() is None:
            log.error("processo de IA travado (%s); reiniciando", reason)
            self._kill_reason = reason
            proc.kill()

    # -------------------------------------------------------------- envio e recebimento
    def _send(self, msg):
        conn = self.conn
        if conn is None:
            raise IAIndisponivel("processo de IA reiniciando")
        err = ""
        try:
            with self.send_lock:
                conn.send(msg)
        except (OSError, EOFError, ValueError) as e:
            err = str(e) or type(e).__name__
        if err:
            # Fora do "except": o erro do canal (e o buffer da mensagem preso no rastro dele) é solto na hora, sem
            # ficar num ciclo para o coletor de lixo (o que gerava avisos de BufferError com o processo caindo)
            raise IAIndisponivel(f"processo de IA indisponível ({err})")

    def _reader(self, conn, gen: int):
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError, ValueError):
                break
            except Exception:  # noqa: BLE001 - mensagem que não pôde ser lida
                log.exception("processo de IA: resposta ilegível")
                continue
            if gen != self._gen:
                break
            kind = msg[0]
            if kind == "hb":
                self.last_hb = time.time()
                self.hb = msg[1]
                for tid, m in msg[1].get("engines", {}).items():
                    t = self.targets.get(tid)
                    if t is not None:
                        t.metrics = m
                continue
            p = self.pending.pop(msg[1], None)
            if p is None:
                continue
            if kind == "ok":
                buf = p.slot.buf if p.slot is not None else None
                try:
                    p.value, p.ok = decode(msg[2], buf), True
                except Exception as e:  # noqa: BLE001
                    p.value = RuntimeError(f"resultado da IA ilegível: {e}")
                need = msg[3] if len(msg) > 3 else 0
                self._release(p, need)
            else:
                p.value = RuntimeError(msg[2]) if kind == "err" else IAIndisponivel(msg[2])
                self._release(p, 0)
            p.done.set()

    def _release(self, p: _Pending, need: int):
        slot, p.slot = p.slot, None
        if slot is None:
            return
        if need > slot.size:  # a resposta não coube: a próxima vez pede uma área maior
            self._forget([slot.name])
            slot.destroy()
            with self.slots.lock:
                self.slots.total -= slot.size
            return
        self.slots.put(slot)

    def _forget(self, names: list[str]):
        if names and self.conn is not None:
            try:
                self._send(("forget", names))
            except IAIndisponivel:
                pass

    def request(self, op: str, target: int | str, args, timeout: float = 120.0, size_hint: int = 0):
        """Pedido ao processo de IA. Bloqueia até a resposta; IAIndisponivel se ele estiver reiniciando."""
        if self.state != "ok" and not (op == "load" and self.state == "carregando"):
            if self.state == "parado":
                self.ensure()
            if self.state != "ok":
                raise IAIndisponivel(f"processo de IA {self.state}")
        slot, dropped = self.slots.get(max(nbytes(args), size_hint))
        self._forget(dropped)
        pos = [0, 0]
        enc = encode(args, slot.buf if slot else None, pos)
        rid = next(self.ids)
        p = _Pending(slot)
        self.pending[rid] = p
        try:
            self._send((op, rid, target, enc, slot.name if slot else None, slot.size if slot else 0))
        except IAIndisponivel:
            self.pending.pop(rid, None)
            self.slots.put(slot)
            raise
        if not p.done.wait(timeout):
            # A área só volta para uso quando a resposta chegar (ou o processo for reiniciado)
            p.abandoned = True
            raise TimeoutError(f"IA não respondeu em {timeout:.0f}s")
        if not p.ok:
            raise p.value
        return p.value

    def _fail_pending(self, reason: str):
        pend, self.pending = self.pending, {}
        for p in pend.values():
            p.value = IAIndisponivel(reason)
            slot, p.slot = p.slot, None
            self.slots.put(slot)   # o processo que escrevia nela não existe mais
            p.done.set()

    # -------------------------------------------------------------- modelos carregados
    @property
    def label(self) -> str:
        return "" if self.device is None else f" da placa {self.device}"

    def load(self, kind: str, payload: dict, keep: bool = False) -> _Target:
        """Carrega um modelo. keep=True (um processo por placa): se o processo estiver fora, o modelo fica registrado
        e é carregado quando ele voltar, enquanto as outras placas atendem."""
        t = _Target(next(self.ids), kind, payload)
        if keep:
            with self.lock:
                self.targets[t.tid] = t
        try:
            self.ensure()
            self._load_target(t)
        except IAIndisponivel as e:
            if not keep:
                raise
            t.error = str(e)[:300]
            return t
        except Exception:
            with self.lock:
                self.targets.pop(t.tid, None)
            raise
        with self.lock:
            self.targets[t.tid] = t
        return t

    def _load_target(self, t: _Target):
        info = self.request("load", t.tid, (t.kind, t.payload), timeout=LOAD_TIMEOUT)
        t.info, t.max_batch, t.error = info["info"], info["max_batch"], ""
        if t.info.get_providers()[0] != "CPUExecutionProvider":
            self.used_gpu = True

    def unload(self, tid: int):
        with self.lock:
            self.targets.pop(tid, None)
        if self.state == "ok":
            try:
                self._send(("unload", 0, tid, None, None, 0))
            except IAIndisponivel:
                pass

    # -------------------------------------------------------------- vigia
    def _watchdog(self):
        while not self._stopping:
            time.sleep(1.0)
            try:
                self._check()
            except Exception:  # noqa: BLE001
                log.exception("vigia do processo de IA")

    def _check(self):
        now = time.time()
        proc = self.proc
        if self.state in ("ok", "carregando") and proc is not None:
            if proc.poll() is not None:
                why, self._kill_reason = self._kill_reason, ""
                self._died(f"processo de IA travado e encerrado ({why})" if why
                           else f"processo de IA terminou (código {proc.returncode})")
                return
            if now - self.last_hb > HEARTBEAT_LOST:
                self.kill(f"sem sinal de vida há {int(now - self.last_hb)} s")
                return
            busy = float(self.hb.get("busy_max", 0.0))
            if busy > config.AI_HANG_SECONDS:
                self.kill(f"análise parada há {int(busy)} s")
                return
            rss = int(self.hb.get("rss_mb", 0))
            if config.AI_MAX_MEMORY_MB and rss > config.AI_MAX_MEMORY_MB:
                log.warning("processo de IA usando %d MB (limite %d MB): reinício controlado", rss, config.AI_MAX_MEMORY_MB)
                self._kill_reason = f"reinício controlado: memória {rss} MB"
                proc.kill()
                return
        if self.state in ("reiniciando", "falhou") and now >= self.next_try and not self._stopping:
            self._restart()

    def _died(self, reason: str):
        now = time.time()
        with self.lock:
            self.state, self.detail = "reiniciando", reason
            self.conn = None
            self._gen += 1
            planned = "reinício controlado" in reason   # limite de memória: não é queda
            if not planned:
                self.crashes.append(now)
            recent = [t for t in self.crashes if now - t < CRASH_WINDOW]
            delay = 0.5 if planned else BACKOFF[min(max(len(recent), 1) - 1, len(BACKOFF) - 1)]
            self.next_try = now + delay
            if self.used_gpu and len(recent) >= CPU_AFTER_CRASHES and not self.force_cpu:
                self.force_cpu = True
                reason += "; a placa de vídeo derrubou a IA várias vezes: usando o processador até reiniciar o servidor"
                log.error("processo de IA: %d quedas em %d min com placa de vídeo; passando para o processador",
                          len(recent), int(CRASH_WINDOW // 60))
            self.history.appendleft({"ts": now, "evento": "reinício controlado" if planned else "caiu", "erro": reason})
        log.error("%s%s; nova tentativa em %d s", reason, f" (placa {self.device})" if self.device is not None else "",
                  delay)
        self._fail_pending("processo de IA reiniciando")

    def _restart(self):
        with self.lock:
            if self._stopping:
                return
            try:
                self._spawn()
                self._reload_all()
                self.restarts += 1
                self.state = "ok"
                self.history.appendleft({"ts": time.time(), "evento": "reiniciado", "erro": self.detail})
                log.info("processo de IA%s reiniciado e modelos recarregados (%d)", self.label, len(self.targets))
            except Exception as e:  # noqa: BLE001
                if self.proc is not None and self.proc.poll() is None:
                    self.proc.kill()
                self._died(f"falha ao reiniciar o processo de IA: {e}")
                self.state = "falhou"

    # -------------------------------------------------------------- painel
    def status(self) -> dict:
        now = time.time()
        return {"mode": "processo separado", "device": self.device, "state": self.state, "detail": self.detail, "pid": self.pid,
                "uptime": int(now - self.started_at) if self.state == "ok" else None,
                "restarts": self.restarts, "force_cpu": self.force_cpu,
                "rss_mb": self.hb.get("rss_mb"), "cpu": self.hb.get("cpu"),
                "models": len(self.targets), "pending": len(self.pending),
                "shm_mb": round(self.slots.total / 2**20, 1),
                "last_crash": self.crashes[-1] if self.crashes else None,
                "history": list(self.history)[:10]}


_process: AIProcess | None = None          # o processo único (sem divisão por placa)
_fora = None                               # IA remota (rede.IARemota) ou servidor sem IA (rede.SemIA)
_processes: dict[int, AIProcess] = {}      # um por placa de vídeo
_plock = threading.Lock()
_group_cache: tuple[float, list] = (0.0, [None])
GROUP_CACHE_S = 30.0


def origem() -> str:
    """De onde vem a IA das câmeras deste servidor: 'local', 'remota' (outro servidor) ou 'nenhuma' (D3)."""
    from .. import funcoes

    return funcoes.ia_das_cameras()


def externo() -> bool:
    """A IA roda fora deste processo do servidor (processo de IA local ou servidor de IA pela rede)?"""
    return config.AI_PROCESS or origem() != "local"


def _de_fora():
    """O "processo de IA" quando a IA não é deste computador: a IA remota ou o aviso de servidor sem IA."""
    global _fora
    from .. import funcoes
    from . import rede

    alvo = funcoes.ia_remota()
    with _plock:
        if alvo is None:
            if not isinstance(_fora, rede.SemIA):
                _fora = rede.SemIA()
        elif not (isinstance(_fora, rede.IARemota) and (_fora.host, _fora.porta) == alvo):
            if _fora is not None:
                _fora.shutdown()
            _fora = rede.IARemota(*alvo)
        return _fora


def process(device: int | None = None) -> AIProcess:
    global _process
    if origem() != "local":
        return _de_fora()
    with _plock:
        if device is None:
            if _process is None:
                _process = AIProcess()
            return _process
        p = _processes.get(device)
        if p is None:
            p = _processes[device] = AIProcess(device)
        return p


def all_processes() -> list[AIProcess]:
    with _plock:
        return (([_fora] if _fora is not None else []) + ([_process] if _process is not None else [])
                + [_processes[d] for d in sorted(_processes)])


def group_devices(refresh: bool = False) -> list:
    """Placas que têm processo próprio: [None] (um processo só) ou a lista de placas do plano (duas ou mais).
    refresh=True relê o plano agora (ao criar um motor: o administrador pode ter acabado de trocar as placas)."""
    global _group_cache
    if not config.AI_PROCESS_PER_GPU or origem() != "local":
        return [None]
    now = time.monotonic()
    ts, devs = _group_cache
    if not refresh and now - ts < GROUP_CACHE_S:
        return devs
    try:
        from .runtime import plan

        d = list(dict.fromkeys(plan().devices))
    except Exception:  # noqa: BLE001 - sem ONNX Runtime/placa legível: um processo só
        d = []
    devs = d if len(d) >= 2 else [None]
    _group_cache = (now, devs)
    return devs


def group() -> list[AIProcess]:
    return [process(d) for d in group_devices()]


def prune():
    """Encerra os processos de IA que ficaram sem função: placa que saiu da IA (ou o processo único, quando a IA
    passou a ter um por placa) e sem nenhum modelo carregado. Chamado quando um motor é criado ou fechado."""
    keep = set(group_devices())
    for p in all_processes():
        if p.device not in keep and not p.targets and p.state != "parado":
            log.info("processo de IA%s sem uso depois da troca de placas: encerrando", p.label)
            try:
                p.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("processo de IA%s: falha ao encerrar", p.label)


def _first_ok(procs: list, fn, start: int = 0):
    """Tenta fn(processo) em cada processo, a partir de `start`, os que estão em ordem primeiro. Se um estiver
    reiniciando (IAIndisponivel, resposta imediata), passa para o próximo; só falha se nenhum atender."""
    n = len(procs)
    order = [procs[(start + i) % n] for i in range(n)]
    order.sort(key=lambda p: p.state != "ok")   # estável: mantém o rodízio entre os que estão em ordem
    last: Exception | None = None
    for p in order:
        try:
            return fn(p)
        except IAIndisponivel as e:
            last = e
    raise last or IAIndisponivel("processo de IA indisponível")


def active() -> bool:
    return any(p.state != "parado" for p in all_processes())


def shutdown():
    for p in all_processes():
        p.shutdown()


def status() -> dict | None:
    """Situação para o painel: a do processo principal e, com um por placa, a de cada placa em "processos"."""
    procs = [p for p in all_processes() if p.state != "parado" or p.targets] or all_processes()
    if not procs:
        return None
    sts = [p.status() for p in procs]
    if len(sts) == 1:
        return sts[0]
    bad = [s for s in sts if s["state"] != "ok"]
    head = dict(bad[0] if bad else sts[0])
    head.update(restarts=sum(s["restarts"] for s in sts), models=sum(s["models"] for s in sts),
                rss_mb=sum(s.get("rss_mb") or 0 for s in sts) or None,
                force_cpu=any(s["force_cpu"] for s in sts), processos=sts,
                last_crash=max((s["last_crash"] for s in sts if s["last_crash"]), default=None))
    return head


def call(name: str, *args, timeout: float = 120.0):
    """Chama uma função da lista do processo de IA (leitura de placas, modelos de veículos). Com um processo por
    placa, vai para o primeiro que estiver em ordem."""
    return _first_ok(group(), lambda p: p.request("call", name, args, timeout=timeout))


def call_all(name: str, *args, timeout: float = 30.0):
    """Chama a função em todos os processos em ordem (ex.: soltar um modelo que pode estar carregado em qualquer um)."""
    for p in group():
        if p.state == "ok":
            try:
                p.request("call", name, args, timeout=timeout)
            except Exception:  # noqa: BLE001 - processo reiniciando: ao voltar ele não tem o modelo carregado
                log.warning("processo de IA%s não atendeu %s", p.label, name)


# ------------------------------------------------------------------ motor remoto
class _Part:
    """Parte de um motor remoto: o modelo carregado num processo de IA (um por placa, ou o processo único)."""

    def __init__(self, proc: AIProcess, target: _Target):
        self.p, self.t = proc, target
        self.inflight = 0

    @property
    def state(self) -> str:
        return self.p.state


class RemoteEngine:
    """Mesma interface do BatchEngine; as sessões ficam no processo de IA. Com um processo por placa de vídeo, o
    motor tem uma parte em cada placa e os pedidos vão para a menos ocupada que estiver em ordem."""

    def __init__(self, name: str, spec: SessionSpec, outputs: str, float32: bool, workers: int,
                 max_batch: int, batched):
        self.name = name
        self.workers = max(1, workers)
        self._out_hint = 0
        self._lock = threading.Lock()
        self._rr = 0
        base = {"name": name, "outputs": outputs, "float32": float32, "max_batch": max_batch, "batched": batched}
        groups = group_devices(refresh=True)
        devs = list(dict.fromkeys(d for d in spec.devices if d is not None))
        if groups != [None] and len(devs) >= 2 and set(devs) <= set(groups):
            # Uma parte por placa, cada uma com a sua fatia das sessões e o seu processo
            per = max(1, -(-self.workers // len(devs)))
            self._parts: list[_Part] = []
            try:
                for d in devs:
                    p = process(d)
                    sub = SessionSpec(spec.factory, spec.kwargs, [d])
                    self._parts.append(_Part(p, p.load("engine", base | {"spec": sub, "workers": per}, keep=True)))
            except Exception:
                self.close()
                raise
            if not any(x.t.info is not None for x in self._parts):
                err = next((x.t.error for x in self._parts if x.t.error), "processo de IA indisponível")
                self.close()
                raise IAIndisponivel(err)
        else:
            d = devs[0] if len(devs) == 1 else None
            p = process(d if groups != [None] and d in groups else (groups[0] if groups != [None] else None))
            self._parts = [_Part(p, p.load("engine", base | {"spec": spec, "workers": self.workers}))]
        self._closed = False
        prune()

    @property
    def _p(self) -> AIProcess:
        return self._parts[0].p

    @property
    def _t(self) -> _Target:
        return self._parts[0].t

    def _loaded(self) -> list[_Part]:
        return [x for x in self._parts if x.t.info is not None]

    @property
    def sessions(self):
        return [self._loaded()[0].t.info]

    @property
    def max_batch(self) -> int:
        return min((x.t.max_batch for x in self._loaded()), default=1)

    def infer(self, blob: np.ndarray, timeout: float = 120.0):
        if self._closed:
            raise RuntimeError(f"IA ({self.name}) encerrada")
        parts = self._parts
        if len(parts) > 1:
            with self._lock:
                self._rr += 1
                order = sorted(range(len(parts)), key=lambda i: (parts[i].inflight, (i - self._rr) % len(parts)))
            parts = [parts[i] for i in order]
        hint = max(blob.nbytes, self._out_hint)

        def run(part: _Part):
            part.inflight += 1
            try:
                return part.p.request("infer", part.t.tid, blob, timeout=timeout, size_hint=hint)
            finally:
                part.inflight -= 1

        res = _first_ok(parts, run) if len(parts) > 1 else run(parts[0])
        if isinstance(res, np.ndarray):
            self._out_hint = max(self._out_hint, res.nbytes)
        return res

    def metrics(self, window: float = 10.0) -> dict:
        base = {"name": self.name, "workers": self.workers, "max_batch": self.max_batch, "per_second": 0.0,
                "avg_batch": 0.0, "avg_ms": 0.0, "wait_ms": 0.0, "queue": 0, "utilization": 0.0}
        if len(self._parts) == 1:
            return base | dict(self._t.metrics or {}) | {"processo": self._p.state}
        ms = [dict(x.t.metrics or {}) for x in self._parts]
        rate = sum(m.get("per_second", 0.0) for m in ms)

        def avg(k):  # média pesada pelo trabalho de cada placa
            if rate <= 0:
                return 0.0
            return round(sum(m.get(k, 0.0) * m.get("per_second", 0.0) for m in ms) / rate, 1)

        ok = sum(1 for x in self._parts if x.p.state == "ok")
        return base | {"per_second": round(rate, 1), "avg_batch": avg("avg_batch"), "avg_ms": avg("avg_ms"),
                       "wait_ms": avg("wait_ms"), "queue": sum(m.get("queue", 0) for m in ms),
                       "utilization": round(sum(m.get("utilization", 0.0) for m in ms) / len(ms), 2),
                       "processo": "ok" if ok == len(self._parts) else f"{ok} de {len(self._parts)} placas em ordem",
                       "placas": [{"placa": x.p.device, "processo": x.p.state} | m for x, m in zip(self._parts, ms)]}

    def close(self):
        if not getattr(self, "_closed", False):
            self._closed = True
            for x in getattr(self, "_parts", []):
                x.p.unload(x.t.tid)
            prune()


class RemotePlateService:
    """Leitura de placas no processo de IA (mesma interface do PlateService). Com um processo por placa de vídeo,
    cada placa tem os seus leitores e as leituras se revezam entre as que estiverem em ordem."""

    def __init__(self):
        self._rr = itertools.count()
        self._provider = ""
        started = 0
        for p in self._procs:
            try:
                self._provider = self._provider or p.request("call", "placas.iniciar", (), timeout=LOAD_TIMEOUT)
                started += 1
            except IAIndisponivel:
                if len(self._procs) == 1:
                    raise
        if not started:
            raise IAIndisponivel("nenhum processo de IA disponível para a leitura de placas")

    @property
    def _procs(self) -> list[AIProcess]:
        # Lido a cada uso: se o administrador trocar as placas, as leituras passam para os processos novos (cada
        # processo carrega os leitores no primeiro pedido)
        return group()

    @property
    def provider(self) -> str:
        return self._provider

    def read(self, image: np.ndarray, scan: bool = False):
        args = (np.ascontiguousarray(image), scan)
        return _first_ok(self._procs, lambda p: p.request("call", "placas.ler", args), next(self._rr))

    def metrics(self) -> dict:
        empty = {"name": "placas", "workers": 0, "per_second": 0.0, "avg_ms": 0.0, "utilization": 0.0,
                 "provider": self._provider}
        ms = []
        for p in self._procs:
            try:
                if p.state == "ok":
                    ms.append(p.request("call", "placas.metricas", (), timeout=3) or {})
            except Exception:  # noqa: BLE001 - IA reiniciando: o painel mostra zerado
                pass
        ms = [m for m in ms if m]
        if not ms:
            return empty
        if len(ms) == 1:
            return ms[0]
        rate = sum(m.get("per_second", 0.0) for m in ms)
        return ms[0] | {"workers": sum(m.get("workers", 0) for m in ms), "per_second": round(rate, 1),
                        "avg_ms": round(sum(m.get("avg_ms", 0.0) * m.get("per_second", 0.0) for m in ms) / rate, 1)
                        if rate > 0 else 0.0,
                        "utilization": round(sum(m.get("utilization", 0.0) for m in ms) / len(ms), 2)}
