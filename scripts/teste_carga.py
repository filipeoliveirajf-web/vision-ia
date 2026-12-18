"""Teste de carga do Vision IA: mede o servidor com 32, 64, 128, 256, 512 e 1.024 câmeras (ou o que for pedido).

Serve para dimensionar o hardware com números medidos, não estimados. Roda uma instância própria e
isolada do servidor (pasta de dados temporária, outra porta, licença de teste só dentro dela), no
mesmo computador e com a mesma placa de vídeo que vão operar, e não mexe na instalação em uso.

Origem do vídeo:
  - simulada (padrão): o mediamtx publica um vídeo de teste em RTSP (fluxo principal 1080p e extra 360p,
    H.264, 15 quadros/s) e cada câmera abre a própria conexão com ele, como faria com uma câmera real;
  - câmeras reais: --cameras-arquivo lista.txt, uma câmera por linha "rtsp_principal;rtsp_extra".
    As câmeras só são lidas (nada é configurado nelas).

Cenários (cada um medido em cada quantidade de câmeras):
  gravacao        gravação contínua, ninguém assistindo
  ao_vivo_jpeg    gravação + 1 mosaico com todas as câmeras pelo caminho antigo (servidor gera JPEG)
  ao_vivo_direto  gravação + 1 mosaico com todas as câmeras pelo vídeo direto (sem recodificar)
  analiticos      gravação + detecção de pessoas e veículos em todas as câmeras
  completo        gravação + analíticos + mosaico pelo vídeo direto

Saída: JSON e Markdown com processador, memória, placa de vídeo, quadros entregues e análises por
segundo de cada etapa, e a maior quantidade de câmeras que cada cenário aguentou dentro dos limites.

Exemplos:
  python scripts/teste_carga.py --mediamtx C:\\ferramentas\\mediamtx.exe
  python scripts/teste_carga.py --etapas 8,16,32 --cenarios gravacao,ao_vivo_direto --medicao 20
  python scripts/teste_carga.py --cameras-arquivo cameras.txt --etapas 16,32,64,128
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
CENARIOS = ["gravacao", "ao_vivo_jpeg", "ao_vivo_direto", "analiticos", "completo"]
ADMIN = ("admin", "Carga" + uuid.uuid4().hex[:10] + "9")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Servidor de teste: instala uma chave pública de teste SÓ dentro deste processo (como nos testes automáticos)
BOOT = r"""
import os, sys
sys.path.insert(0, {root!r})
from app import licenca
from pathlib import Path
licenca.PUBLIC_KEY_FILE = Path({pub!r})
import uvicorn
from app import main
uvicorn.run(main.app, host="127.0.0.1", port={port}, log_level="warning")
"""


def log(msg: str):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------- fontes de vídeo simuladas
def prepare_sources(video: Path, work: Path, ffmpeg: str) -> tuple[Path, Path]:
    """Gera (uma vez) os arquivos do fluxo principal e do extra, no formato típico de câmera IP."""
    main, sub = work / "principal_1080p.mp4", work / "extra_360p.mp4"
    common = ["-an", "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "main", "-pix_fmt", "yuv420p",
              "-r", "15", "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-t", "60"]
    if not main.exists():
        log("preparando o vídeo do fluxo principal (1080p)…")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-stream_loop", "-1", "-i", str(video), *common,
                        "-vf", "scale=1920:1080", "-b:v", "3M", "-maxrate", "3M", "-bufsize", "6M", str(main)], check=True)
    if not sub.exists():
        log("preparando o vídeo do fluxo extra (360p)…")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-stream_loop", "-1", "-i", str(video), *common,
                        "-vf", "scale=640:360", "-b:v", "512k", "-maxrate", "512k", "-bufsize", "1M", str(sub)], check=True)
    return main, sub


class Simulator:
    """mediamtx + um publicador por fluxo; cada câmera do teste abre a própria conexão RTSP."""

    def __init__(self, mediamtx: str, ffmpeg: str, main: Path, sub: Path, work: Path):
        self.port = free_port()
        cfg = work / "mediamtx.yml"
        cfg.write_text(f"logLevel: warn\nrtspAddress: 127.0.0.1:{self.port}\nrtspTransports: [tcp]\nrtsp: yes\nrtmp: no\nhls: no\n"
                       "webrtc: no\nsrt: no\napi: no\nmetrics: no\npprof: no\nplayback: no\n"
                       "readTimeout: 20s\nwriteTimeout: 20s\nwriteQueueSize: 2048\npaths:\n  all_others:\n")
        self.procs = [subprocess.Popen([mediamtx, str(cfg)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=NO_WINDOW)]
        time.sleep(1.5)
        if self.procs[0].poll() is not None:
            raise SystemExit("o mediamtx não iniciou (porta em uso ou configuração recusada)")
        for name, src in (("principal", main), ("extra", sub)):
            self.procs.append(subprocess.Popen(
                [ffmpeg, "-v", "error", "-re", "-stream_loop", "-1", "-i", str(src), "-c", "copy",
                 "-f", "rtsp", "-rtsp_transport", "tcp", f"rtsp://127.0.0.1:{self.port}/{name}"],
                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW))
        time.sleep(3)
        if any(p.poll() is not None for p in self.procs):
            self.stop()
            raise SystemExit("o simulador de câmeras parou ao iniciar (mediamtx ou FFmpeg)")

    def alive(self) -> bool:
        return all(p.poll() is None for p in self.procs)

    def urls(self, n: int) -> list[tuple[str, str]]:
        return [(f"rtsp://127.0.0.1:{self.port}/principal", f"rtsp://127.0.0.1:{self.port}/extra")] * n

    def pids(self) -> list[int]:
        return [p.pid for p in self.procs]

    def stop(self):
        for p in reversed(self.procs):
            p.terminate()
        for p in self.procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


# ---------------------------------------------------------------------- servidor de teste
def make_license(key, installation: str, cameras: int) -> str:
    sys.path.insert(0, str(ROOT))
    from app.licenca import canonical  # noqa: E402 - só a função de serialização (sem iniciar o servidor)

    venc = "2099-12-31"
    data = {"id": "LIC-CARGA-" + uuid.uuid4().hex[:6].upper(), "instalacao": installation,
            "cliente": {"nome": "Teste de carga", "documento": ""}, "plano": "Teste de carga",
            "modulos": {m: {"vencimento": venc} for m in ("CORE", "FACE", "LPR", "FLOW", "HEATMAP")},
            "max_cameras": cameras, "max_usuarios": 10, "max_empresas": 1, "max_cameras_ia": cameras,
            "vencimento": venc, "emitida": datetime.now().strftime("%Y-%m-%d %H:%M"), "observacoes": "teste de carga"}
    sig = base64.b64encode(key.sign(canonical(data))).decode()
    return json.dumps({"formato": "vision-ia-licenca/1", "dados": data, "assinatura": sig})


class Server:
    def __init__(self, work: Path, cameras: int, env_extra: dict[str, str]):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self.key = Ed25519PrivateKey.generate()
        pub = work / "licenca_teste.pem"
        pub.write_bytes(self.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                           serialization.PublicFormat.SubjectPublicKeyInfo))
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.cameras = cameras
        env = {**os.environ, "VMS_DATA_DIR": str(work / "dados"), "VMS_ADMIN_USER": ADMIN[0],
               "VMS_ADMIN_PASSWORD": ADMIN[1], "VMS_DISCOVERY_PORT": "0", "VISIONIA_LIMITE_REQUISICOES": "1000000",
               "VISIONIA_LIMITE_LOGIN": "1000", "VMS_RETENTION_DAYS": "1", "ORT_DISABLE_TELEMETRY": "1", **env_extra}
        boot = BOOT.format(root=str(ROOT), pub=str(pub), port=self.port)
        self.log_file = open(work / "servidor.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-c", boot], env=env, cwd=str(ROOT),
                                     stdout=self.log_file, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.http = httpx.Client(base_url=self.base, timeout=60)

    def wait_ready(self):
        for _ in range(120):
            if self.proc.poll() is not None:
                raise SystemExit(f"o servidor de teste não iniciou (veja {self.log_file.name})")
            try:
                if self.http.get("/api/info").status_code < 500:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        r = self.http.post("/api/login", json={"username": ADMIN[0], "password": ADMIN[1], "code": ""})
        r.raise_for_status()
        inst = self.http.get("/api/license").json().get("instalacao")
        r = self.http.post("/api/license", json={"content": make_license(self.key, inst, self.cameras)})
        r.raise_for_status()

    @property
    def cookie(self) -> str:
        return self.http.cookies.get("vms_session") or next(iter(self.http.cookies.values()))

    def stop(self):
        """Para o servidor de teste e o que ele abriu (FFmpeg, IA). Pode ser chamado de novo sem efeito."""
        if self.proc.poll() is None:
            try:
                filhos = psutil.Process(self.proc.pid).children(recursive=True)
            except psutil.Error:
                filhos = []
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            for f in filhos:   # D8: um teste interrompido não pode deixar FFmpeg rodando e estragar a medição seguinte
                try:
                    f.kill()
                except psutil.Error:
                    pass
        if not self.log_file.closed:
            self.log_file.close()


# ---------------------------------------------------------------------- quem assiste (clientes simulados)
class Viewers:
    """Um mosaico com todas as câmeras: pelo caminho JPEG (/api/live/ws) ou pelo vídeo direto (/live/ts)."""

    def __init__(self, server: Server, cams: list[int], mode: str, fps: int):
        self.server, self.cams, self.mode, self.fps = server, cams, mode, fps
        self.frames: dict[int, int] = {c: 0 for c in cams}
        self.bytes: dict[int, int] = {c: 0 for c in cams}
        self.errors = 0
        self.loop = asyncio.new_event_loop()
        self.stop_ev: asyncio.Event | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def reset(self):
        for c in self.cams:
            self.frames[c] = self.bytes[c] = 0
        self.errors = 0

    def stop(self):
        if self.stop_ev:
            self.loop.call_soon_threadsafe(self.stop_ev.set)
        self.thread.join(15)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._main())

    async def _main(self):
        import websockets

        self.stop_ev = asyncio.Event()
        ws_base = self.server.base.replace("http", "ws")
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.server.http.cookies.items())}

        async def jpeg():
            async with websockets.connect(f"{ws_base}/api/live/ws", additional_headers=headers, max_size=None) as ws:
                await ws.send(json.dumps({"subs": [{"cam": c, "overlay": False, "fps": self.fps} for c in self.cams]}))
                while not self.stop_ev.is_set():
                    try:
                        msg = await asyncio.wait_for(ws.recv(), 1)
                    except asyncio.TimeoutError:
                        continue
                    if isinstance(msg, bytes) and len(msg) > 5:
                        cam = int.from_bytes(msg[:4], "big")
                        self.frames[cam] = self.frames.get(cam, 0) + 1
                        self.bytes[cam] = self.bytes.get(cam, 0) + len(msg) - 5

        async def direct(cam: int):
            while not self.stop_ev.is_set():
                try:
                    async with websockets.connect(f"{ws_base}/api/cameras/{cam}/live/ts", additional_headers=headers,
                                                  max_size=None) as ws:
                        while not self.stop_ev.is_set():
                            try:
                                msg = await asyncio.wait_for(ws.recv(), 1)
                            except asyncio.TimeoutError:
                                continue
                            self.bytes[cam] += len(msg)
                except Exception:  # noqa: BLE001 - conta e reconecta
                    self.errors += 1
                    await asyncio.sleep(1)

        if self.mode == "jpeg":
            tasks = [asyncio.create_task(jpeg())]
        else:
            tasks = [asyncio.create_task(direct(c)) for c in self.cams]
        await self.stop_ev.wait()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# ---------------------------------------------------------------------- medições
def gpu_sample() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,utilization.gpu,utilization.decoder,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                             creationflags=NO_WINDOW).stdout.strip().splitlines()
    except (subprocess.SubprocessError, OSError):
        return None
    gpus = []
    for ln in out:
        p = [x.strip() for x in ln.split(",")]
        try:
            gpus.append({"nome": p[0], "uso": float(p[1]), "decodificador": float(p[2]),
                         "vram_mb": float(p[3]), "vram_total_mb": float(p[4])})
        except (ValueError, IndexError):
            pass
    return {"gpus": gpus} if gpus else None


class Sampler:
    """Uso de processador e memória do servidor e de tudo que ele abriu (FFmpeg), amostrado a cada segundo."""

    def __init__(self, pid: int):
        self.root = psutil.Process(pid)
        self.known: dict[int, psutil.Process] = {}
        self.uss: dict[int, int] = {}

    def _tree(self) -> list[psutil.Process]:
        try:
            procs = [self.root, *self.root.children(recursive=True)]
        except psutil.NoSuchProcess:
            return []
        out = []
        for p in procs:
            if p.pid not in self.known:
                self.known[p.pid] = p
                try:
                    p.cpu_percent(None)  # primeira leitura só arma o contador
                except psutil.Error:
                    continue
            out.append(self.known[p.pid])
        return out

    def measure(self, seconds: float) -> dict:
        self._tree()
        sys_cpu, cpu, rss, nproc, ffm, gpu = [], [], [], [], [], []
        psutil.cpu_percent(None)
        t_end = time.time() + seconds
        while time.time() < t_end:
            time.sleep(1)
            total, mem, n, nf = 0.0, 0, 0, 0
            for p in self._tree():
                try:
                    total += p.cpu_percent(None)
                    # Memória exclusiva de cada processo (o RSS conta as bibliotecas do FFmpeg uma vez por processo)
                    if len(cpu) % 5 == 0 or p.pid not in self.uss:  # leitura mais cara: a cada 5 s
                        self.uss[p.pid] = p.memory_full_info().uss
                    mem += self.uss[p.pid]
                    n += 1
                    nf += "ffmpeg" in p.name().lower()
                except psutil.Error:
                    pass
            cpu.append(total)
            rss.append(mem)
            nproc.append(n)
            ffm.append(nf)
            sys_cpu.append(psutil.cpu_percent(None))
            if len(cpu) % 5 == 1:
                g = gpu_sample()
                if g:
                    gpu.append(g)
        cores = psutil.cpu_count() or 1
        med = lambda xs: sum(xs) / len(xs) if xs else 0.0  # noqa: E731
        out = {
            "cpu_servidor_pct": round(med(cpu) / cores, 1),         # % do processador inteiro
            "cpu_servidor_nucleos": round(med(cpu) / 100, 2),        # núcleos ocupados
            "cpu_sistema_pct": round(med(sys_cpu), 1),
            "cpu_sistema_pico_pct": round(max(sys_cpu, default=0), 1),
            "ram_servidor_mb": round(med(rss) / 2**20),
            "ram_sistema_usada_mb": round((psutil.virtual_memory().total - psutil.virtual_memory().available) / 2**20),
            "processos": round(med(nproc)),
            "processos_ffmpeg": round(med(ffm)),
        }
        if gpu:
            first = [g["gpus"][0] for g in gpu]
            out["gpu"] = {"nome": first[0]["nome"], "uso_pct": round(med([g["uso"] for g in first]), 1),
                          "decodificador_pct": round(med([g["decodificador"] for g in first]), 1),
                          "vram_mb": round(max(g["vram_mb"] for g in first)), "vram_total_mb": first[0]["vram_total_mb"]}
        return out


# ---------------------------------------------------------------------- execução
PRIORIDADES = ("alta", "normal", "baixa")


def prioridade_de(i: int, n: int, mix: list[float] | None) -> str:
    """Prioridade da i-ésima de n câmeras, conforme as porcentagens de --prioridades (alta, normal, baixa)."""
    if not mix:
        return "normal"
    acc = 0.0
    for nome, pct in zip(PRIORIDADES, mix):
        acc += pct / 100.0 * n
        if i < round(acc):
            return nome
    return "baixa"


def configure(server: Server, cam_ids: list[int], n: int, cenario: str, fps_ia: float, mix=None):
    """Liga as n primeiras câmeras com a configuração do cenário e desliga as outras."""
    analytics = cenario in ("analiticos", "completo")
    by = {c["id"]: c for c in server.http.get("/api/cameras").json()}
    for i, cid in enumerate(cam_ids):
        cam = by[cid]
        want = i < n
        body = {k: cam.get(k) for k in ("name", "main_url", "sub_url", "group_name", "live_stream", "analytics_stream")}
        body.update(enabled=want, record=True)
        if bool(cam.get("enabled")) != want or not cam.get("record"):
            server.http.put(f"/api/cameras/{cid}", json=body).raise_for_status()
        if want:
            cfg = {"enabled": analytics, "fps": fps_ia, "zones": [], "lines": [], "classes": ["pessoa", "carro", "moto"],
                   "prioridade": prioridade_de(i, n, mix)}
            server.http.put(f"/api/cameras/{cid}/analytics", json=cfg).raise_for_status()


def statuses(server: Server, ids: list[int]) -> list[dict]:
    cams = server.http.get("/api/cameras").json()
    by = {c["id"]: c.get("status") or {} for c in cams}
    return [by.get(i, {}) for i in ids]


def esperar_servidor(server: Server, prazo: float = 180) -> bool:
    """Depois de uma etapa em que o servidor parou de responder: desliga as câmeras e espera ele voltar."""
    fim = time.time() + prazo
    while time.time() < fim:
        try:
            server.http.get("/api/cameras", timeout=30).raise_for_status()
            return True
        except httpx.HTTPError:
            time.sleep(5)
    return False


def run_step(server: Server, cam_ids: list[int], n: int, cenario: str, args) -> dict:
    ids = cam_ids[:n]
    configure(server, cam_ids, n, cenario, args.analiticos_fps, args.mix)
    viewers = None
    if cenario == "ao_vivo_jpeg":
        viewers = Viewers(server, ids, "jpeg", args.mosaico_fps)
    elif cenario in ("ao_vivo_direto", "completo"):
        viewers = Viewers(server, ids, "direto", args.mosaico_fps)
    if viewers:
        viewers.start()
    log(f"{n} câmeras · {cenario}: aquecendo {args.aquecimento} s")
    time.sleep(args.aquecimento)
    if cenario in ("gravacao", "ao_vivo_direto"):
        # Sem analíticos nem JPEG nada deve ser decodificado: espera os decodificadores do cenário anterior
        # pararem (eles ficam ligados alguns segundos depois do último acesso)
        for _ in range(90):
            if not any(s.get("decoding") for s in statuses(server, ids)):
                break
            time.sleep(1)
    if viewers:
        viewers.reset()
    analytics = cenario in ("analiticos", "completo")
    seconds = args.medicao
    if analytics and not args.cameras_arquivo:
        seconds = max(seconds, 60)  # o vídeo simulado dá a volta em 60 s (cenas com e sem movimento)
    # Mede em trechos de 10 s: o status das câmeras só mostra as análises dos últimos 10 s
    sampler, parts, ia, det, motor = Sampler(server.proc.pid), [], [], [], []
    t0 = time.time()
    for _ in range(max(1, round(seconds / 10))):
        parts.append(sampler.measure(10))
        if analytics:
            sts = statuses(server, ids)
            ia.append([(s.get("analytics_fps") or [0, 0])[0] for s in sts])
            det.append([(s.get("analytics_fps") or [0, 0])[1] for s in sts])
            try:
                a = server.http.get("/api/system").json()["ai"]
                motor.append({"det": a["engines"].get("detector") or {}, "agenda": a.get("agenda") or {}})
            except Exception:  # noqa: BLE001
                pass
    elapsed = time.time() - t0
    m = merge(parts)
    st = statuses(server, ids)
    if viewers:
        viewers.stop()
    online = sum(1 for s in st if s.get("online"))
    rec = sum(1 for s in st if s.get("recording"))
    res = {"cameras": n, "cenario": cenario, **m, "cameras_online": online, "cameras_gravando": rec}
    if viewers and viewers.mode == "jpeg":
        fr = [viewers.frames[c] / elapsed for c in ids]
        res["ao_vivo"] = {"modo": "jpeg", "fps_pedido": args.mosaico_fps, "fps_medio": round(sum(fr) / n, 2),
                          "fps_minimo": round(min(fr), 2), "mbps_total": round(sum(viewers.bytes.values()) * 8 / elapsed / 1e6, 2)}
    elif viewers:
        kb = [viewers.bytes[c] * 8 / elapsed / 1000 for c in ids]
        res["ao_vivo"] = {"modo": "direto", "kbps_medio": round(sum(kb) / n), "kbps_minimo": round(min(kb)),
                          "cameras_sem_video": sum(1 for k in kb if k < 50), "reconexoes": viewers.errors,
                          "mbps_total": round(sum(kb) / 1000, 2)}
    if analytics:
        got = [sum(x[i] for x in ia) / len(ia) for i in range(n)]  # média de cada câmera no período
        res["analiticos"] = {"fps_pedido": args.analiticos_fps, "fps_medio": round(sum(got) / n, 2),
                             "fps_minimo": round(min(got), 2), "total_por_segundo": round(sum(got), 1),
                             "ms_medio": round(sum(s.get("analytics_ms") or 0 for s in st) / n, 1)}
        if motor:
            dets = [m["det"] for m in motor if m["det"]]
            ags = [m["agenda"] for m in motor if m["agenda"]]
            mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else 0.0  # noqa: E731
            res["analiticos"].update({
                # Espera na fila do detector: quanto a análise sai atrasada em relação ao quadro
                "espera_fila_ms": mean([d.get("wait_ms", 0.0) for d in dets]),
                "espera_fila_ms_pior": max((d.get("wait_ms", 0.0) for d in dets), default=0.0),
                "lote_ms": mean([d.get("avg_ms", 0.0) for d in dets]),
                "uso_detector": mean([d.get("utilization", 0.0) for d in dets]),
                "distribuicao": bool(ags and ags[-1].get("ativo")),
                "capacidade": ags[-1].get("capacidade") if ags else 0.0,
                "limitado": any(a.get("limitado") for a in ags),
            })
        dets = [sum(x[i] for x in det) / len(det) for i in range(n)] if det else [0.0] * n
        res["analiticos"]["detector_por_segundo"] = round(sum(dets), 1)
        if args.mix:
            por: dict = {}
            for i, cid in enumerate(ids):
                por.setdefault(prioridade_de(i, n, args.mix), []).append((got[i], dets[i]))
            res["analiticos"]["por_prioridade"] = {
                k: {"cameras": len(v), "fps_medio": round(sum(a for a, _ in v) / len(v), 2),
                    "fps_minimo": round(min(a for a, _ in v), 2),
                    "detector_medio": round(sum(d for _, d in v) / len(v), 2)} for k, v in por.items()}
    res["dentro_do_limite"], res["motivo"] = judge(res, args)
    log(f"   processador {res['cpu_sistema_pct']}% (servidor {res['cpu_servidor_nucleos']} núcleos), "
        f"memória {res['ram_servidor_mb']} MB, online {online}/{n}"
        + (f", ao vivo {res['ao_vivo']}" if "ao_vivo" in res else "")
        + (f", análises {res['analiticos']['fps_medio']}/{args.analiticos_fps} por câmera" if "analiticos" in res else "")
        + ("" if res["dentro_do_limite"] else f"  → ACIMA DO LIMITE: {res['motivo']}"))
    return res


def merge(parts: list[dict]) -> dict:
    """Junta as medições dos trechos: médias, e o maior valor para picos e memória da placa de vídeo."""
    out = {}
    for k, v in parts[0].items():
        if k == "gpu":
            gs = [p["gpu"] for p in parts if p.get("gpu")]
            out["gpu"] = {**gs[0], "uso_pct": round(sum(g["uso_pct"] for g in gs) / len(gs), 1),
                          "decodificador_pct": round(sum(g["decodificador_pct"] for g in gs) / len(gs), 1),
                          "vram_mb": max(g["vram_mb"] for g in gs)}
        elif "pico" in k:
            out[k] = max(p[k] for p in parts)
        else:
            out[k] = round(sum(p[k] for p in parts) / len(parts), 2 if isinstance(v, float) else None)
    return out


def judge(r: dict, args) -> tuple[bool, str]:
    """Regras do dimensionamento: folga de processador, todas as câmeras no ar e metas de quadros atingidas."""
    if r["cpu_sistema_pct"] > args.limite_cpu:
        return False, f"processador acima de {args.limite_cpu}%"
    if r["cameras_online"] < r["cameras"]:
        return False, f"{r['cameras'] - r['cameras_online']} câmera(s) sem imagem"
    if r["cameras_gravando"] < r["cameras"]:
        return False, f"{r['cameras'] - r['cameras_gravando']} câmera(s) sem gravar"
    av = r.get("ao_vivo")
    if av and av["modo"] == "jpeg" and av["fps_minimo"] < 0.8 * av["fps_pedido"]:
        return False, f"ao vivo abaixo de 80% dos quadros pedidos (mínimo {av['fps_minimo']})"
    if av and av["modo"] == "direto" and av["cameras_sem_video"]:
        return False, f"{av['cameras_sem_video']} câmera(s) sem vídeo direto"
    ia = r.get("analiticos")
    if ia and ia["fps_minimo"] < 0.8 * ia["fps_pedido"]:
        return False, f"análises abaixo de 80% do pedido (mínimo {ia['fps_minimo']} por câmera)"
    gpu = r.get("gpu")
    if gpu and gpu["vram_mb"] > 0.9 * gpu["vram_total_mb"]:
        return False, "memória da placa de vídeo acima de 90%"
    return True, ""


def machine() -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from maquina import maquina   # modelo do processador (D8: relatório de capacidade por hardware)

    info = maquina()
    g = gpu_sample()
    if g:
        info["gpu"] = [x["nome"] for x in g["gpus"]]
    return info


def report_md(data: dict) -> str:
    lines = [f"# Teste de carga do Vision IA — {data['data']}", "",
             f"Computador: {data['maquina']}", "",
             f"Aceleração de vídeo usada pelo servidor: {data.get('aceleracao') or 'processador'} · "
             f"Analíticos: {data['parametros']['analiticos_fps']} análises/s por câmera · "
             f"Mosaico: {data['parametros']['mosaico_fps']} quadros/s · Limite de processador: {data['parametros']['limite_cpu']}%", "",
             "| Câmeras | Cenário | Processador (sistema) | Núcleos (servidor) | Memória (MB) | FFmpeg | Ao vivo | Análises/s por câmera | GPU | Resultado |",
             "|---:|---|---:|---:|---:|---:|---|---|---|---|"]
    for r in data["resultados"]:
        av = r.get("ao_vivo")
        avs = "" if not av else (f"JPEG {av['fps_medio']}/{av['fps_pedido']} q/s (mín. {av['fps_minimo']})" if av["modo"] == "jpeg"
                                 else f"direto {av['kbps_medio']} kbps, {av['cameras_sem_video']} sem vídeo")
        ia = r.get("analiticos")
        ias = f"{ia['fps_medio']}/{ia['fps_pedido']} (mín. {ia['fps_minimo']})" if ia else ""
        if ia and "espera_fila_ms" in ia:
            ias += f" · fila {ia['espera_fila_ms']} ms"
        if ia and ia.get("por_prioridade"):
            ias += " · detector/s por câmera: " + ", ".join(f"{k} {v.get('detector_medio', '?')}"
                                                         for k, v in ia["por_prioridade"].items())
        g = r.get("gpu")
        gs = f"{g['uso_pct']}% · dec {g['decodificador_pct']}% · {g['vram_mb']} MB" if g else ""
        lines.append(f"| {r['cameras']} | {r['cenario']} | {r['cpu_sistema_pct']}% (pico {r['cpu_sistema_pico_pct']}%) | "
                     f"{r['cpu_servidor_nucleos']} | {r['ram_servidor_mb']} | {r['processos_ffmpeg']} | {avs} | {ias} | {gs} | "
                     f"{'OK' if r['dentro_do_limite'] else 'acima: ' + r['motivo']} |")
    lines += ["", "## Capacidade medida (maior quantidade dentro dos limites)", ""]
    for c, n in data["capacidade"].items():
        lines.append(f"- **{c}**: {n if n else 'nenhuma etapa dentro dos limites'}"
                     + (" câmeras" if n else "") + (" (todas as etapas testadas passaram)" if n and n == max(data['parametros']['etapas']) else ""))
    lines += ["", "Os números valem para este computador. Repita o teste no servidor de produção (mesma placa de vídeo, "
              "mesmas câmeras) para dimensionar a instalação."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--etapas", default="32,64,128,256,512,1024",
                    help="quantidades de câmeras (para na primeira acima do limite, a não ser com --testar-tudo)")
    ap.add_argument("--cenarios", default=",".join(CENARIOS), help="cenários (" + ", ".join(CENARIOS) + ")")
    ap.add_argument("--video", default=str(ROOT / "testdata" / "face-demographics-walking.mp4"),
                    help="vídeo de teste usado nas câmeras simuladas")
    ap.add_argument("--mediamtx", default=shutil.which("mediamtx") or "", help="caminho do mediamtx (câmeras simuladas)")
    ap.add_argument("--cameras-arquivo", help='câmeras reais: arquivo com "rtsp_principal;rtsp_extra" por linha')
    ap.add_argument("--aquecimento", type=int, default=20, help="segundos antes de medir cada etapa")
    ap.add_argument("--medicao", type=int, default=30, help="segundos medidos em cada etapa")
    ap.add_argument("--analiticos-fps", type=float, default=5, help="análises por segundo pedidas por câmera")
    ap.add_argument("--mosaico-fps", type=int, default=8, help="quadros por segundo pedidos no mosaico JPEG")
    ap.add_argument("--limite-cpu", type=float, default=80, help="uso de processador máximo aceito (%%)")
    ap.add_argument("--parar-no-limite", action="store_true", default=True,
                    help="não testa quantidades maiores de um cenário que já passou do limite (padrão)")
    ap.add_argument("--testar-tudo", dest="parar_no_limite", action="store_false", help="testa todas as etapas mesmo acima do limite")
    ap.add_argument("--saida", default=str(ROOT / "docs" / "desempenho"), help="pasta do relatório")
    ap.add_argument("--prioridades", default="", help="porcentagem de câmeras alta,normal,baixa (ex.: 25,50,25)")
    ap.add_argument("--sem-distribuicao", action="store_true",
                    help="desliga a distribuição da IA por prioridade (comportamento anterior, para comparar)")
    ap.add_argument("--rotulo", default="", help="sufixo no nome do relatório (ex.: com-distribuicao)")
    ap.add_argument("--hwaccel", default=None, help="força a aceleração de vídeo do servidor de teste (ex.: cuda, none)")
    ap.add_argument("--sem-teste-hardware", action="store_true", help="não testa a aceleração por placa de vídeo antes")
    args = ap.parse_args()

    etapas = sorted({int(x) for x in args.etapas.split(",") if x.strip()})
    cenarios = [c.strip() for c in args.cenarios.split(",") if c.strip()]
    for c in cenarios:
        if c not in CENARIOS:
            raise SystemExit(f"cenário desconhecido: {c}")
    args.etapas = etapas
    sys.path.insert(0, str(ROOT))
    ffmpeg = shutil.which("ffmpeg") or str(ROOT / "ffmpeg" / "ffmpeg.exe")
    work = Path(tempfile.mkdtemp(prefix="visionia-carga-"))
    cache = ROOT / "data" / "teste_carga"
    cache.mkdir(parents=True, exist_ok=True)
    sim = None
    env_extra = {}
    env_extra["VMS_HWACCEL"] = args.hwaccel or "auto"
    args.mix = [float(x) for x in args.prioridades.split(",")] if args.prioridades else None
    if args.mix and (len(args.mix) != 3 or abs(sum(args.mix) - 100) > 0.5):
        raise SystemExit("--prioridades precisa de 3 porcentagens (alta, normal, baixa) somando 100")
    if args.sem_distribuicao:
        env_extra["VMS_IA_DISTRIBUIR"] = "0"
    server = None
    try:
        if args.cameras_arquivo:
            pares = []
            for ln in Path(args.cameras_arquivo).read_text(encoding="utf-8").splitlines():
                if ln.strip() and not ln.startswith("#"):
                    a, _, b = ln.partition(";")
                    pares.append((a.strip(), b.strip()))
            if len(pares) < max(etapas):
                raise SystemExit(f"o arquivo tem {len(pares)} câmeras; a maior etapa pede {max(etapas)}")
            urls = pares[:max(etapas)]
        else:
            if not args.mediamtx or not Path(args.mediamtx).exists():
                raise SystemExit("informe o mediamtx (--mediamtx) para simular as câmeras, ou use --cameras-arquivo")
            main_f, sub_f = prepare_sources(Path(args.video), cache, ffmpeg)
            sim = Simulator(args.mediamtx, ffmpeg, main_f, sub_f, work)
            urls = sim.urls(max(etapas))
        log(f"iniciando o servidor de teste (dados em {work})")
        server = Server(work, max(etapas), env_extra)
        server.wait_ready()
        cam_ids = []
        for i, (mu, su) in enumerate(urls):
            r = server.http.post("/api/cameras", json={"name": f"Carga {i + 1:03d}", "main_url": mu, "sub_url": su or None,
                                                       "record": True, "enabled": False})
            r.raise_for_status()
            cam_ids.append(r.json()["id"])
        if not args.sem_teste_hardware:
            # Instância nova: testa a aceleração por placa de vídeo como na instalação (senão usaria só o processador)
            log("testando a aceleração de vídeo deste computador…")
            server.http.post("/api/hardware/test")
            for _ in range(180):
                if not server.http.get("/api/hardware").json().get("testando"):
                    break
                time.sleep(1)
        hw = server.http.get("/api/hardware").json()
        resultados, capacidade = [], {c: 0 for c in cenarios}
        parado: set[str] = set()
        encerrar = False
        for n in etapas:
            if encerrar:
                break
            for c in cenarios:
                if c in parado:
                    continue
                if sim and not sim.alive():
                    raise SystemExit("o simulador de câmeras parou durante o teste; resultados descartados")
                try:
                    r = run_step(server, cam_ids, n, c, args)
                except httpx.HTTPError as e:
                    # D8: servidor sobrecarregado a ponto de não responder é resultado (acima do limite), não erro
                    log(f"   o servidor não respondeu à API ({e.__class__.__name__}): acima do limite")
                    r = {"cameras": n, "cenario": c, "cpu_sistema_pct": "—", "cpu_sistema_pico_pct": "—",
                         "cpu_servidor_nucleos": "—", "ram_servidor_mb": "—", "processos_ffmpeg": "—",
                         "dentro_do_limite": False,
                         "motivo": f"o servidor deixou de responder à API ({e.__class__.__name__}) durante a etapa"}
                    if not esperar_servidor(server):
                        resultados.append(r)
                        log("   o servidor não voltou a responder em 3 min: fim das medições")
                        encerrar = True
                        break
                resultados.append(r)
                if r["dentro_do_limite"]:
                    capacidade[c] = n
                elif args.parar_no_limite:
                    parado.add(c)
        try:
            configure(server, cam_ids, 0, "gravacao", args.analiticos_fps)
        except httpx.HTTPError:
            log("o servidor não respondeu ao desligar as câmeras no fim (o relatório sai assim mesmo)")
        data = {"data": datetime.now().strftime("%Y-%m-%d %H:%M"), "maquina": machine(),
                "aceleracao": hw.get("hwaccel_em_uso"),
                "origem": "câmeras reais" if args.cameras_arquivo else "simulada (mediamtx, 1080p + 360p H.264 15 q/s)",
                "parametros": {"etapas": etapas, "cenarios": cenarios, "analiticos_fps": args.analiticos_fps,
                               "mosaico_fps": args.mosaico_fps, "limite_cpu": args.limite_cpu,
                               "aquecimento": args.aquecimento, "medicao": args.medicao,
                               "prioridades": args.mix, "distribuicao": not args.sem_distribuicao},
                "resultados": resultados, "capacidade": capacidade}
        out = Path(args.saida)
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M") + (f"_{args.rotulo}" if args.rotulo else "")
        (out / f"teste_carga_{stamp}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / f"teste_carga_{stamp}.md").write_text(report_md(data), encoding="utf-8")
        server.stop()
        lines = (work / "servidor.log").read_text(encoding="utf-8", errors="replace").splitlines()
        (out / f"teste_carga_{stamp}_servidor.log").write_text("\n".join(lines[-3000:]) + "\n", encoding="utf-8")
        log(f"relatório: {out / f'teste_carga_{stamp}.md'}")
    finally:
        if server:
            server.stop()
        if sim:
            sim.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
