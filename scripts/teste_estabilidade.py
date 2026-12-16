"""Teste de estabilidade do Vision IA: muitas câmeras por muito tempo, como num dia de operação.

Sobe o servidor de verdade (`vision_ia.run_worker`: HTTP + HTTPS, parada em ordem) numa pasta temporária, com uma
licença de teste válida só dentro dele, e câmeras simuladas (mediamtx). Durante o tempo pedido roda ao mesmo tempo:

- todas as câmeras gravando (trechos de 60 s) com **limite de espaço**: a limpeza automática apaga as gravações
  mais antigas sob carga, como num servidor com o disco cheio;
- duas estações de operador com mosaico de 16 câmeras cada (ao vivo direto);
- analíticos (cerca virtual) em algumas câmeras;
- o que as telas pedem: painel (/api/system), central de eventos (lista e tempo real), linha do tempo,
  imagem da gravação.

E mede: memória, threads e arquivos abertos do servidor e do processo de IA ao longo do tempo (crescimento por
hora depois do aquecimento), processador, câmeras no ar e gravando, um gravador por câmera, buracos na gravação
de cada câmera (pela duração real dos arquivos, antes de a limpeza apagá-los), tempo de resposta da API
(p50/p95/p99) e o espaço usado contra o limite. Relatório em docs/desempenho/.

  python scripts/teste_estabilidade.py --mediamtx ./mediamtx --cameras 128 --minutos 60
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import teste_carga as tc  # noqa: E402
import teste_integracao as ti  # noqa: E402

ROOT = tc.ROOT
ADMIN = ti.ADMIN
log = tc.log

BOOT = r"""
import sys
sys.path.insert(0, {root!r})
from pathlib import Path
from app import licenca
licenca.PUBLIC_KEY_FILE = Path({pub!r})
import vision_ia
vision_ia.run_worker()
"""


def prepare_light_main(video: Path, work: Path, ffmpeg: str, kbps: int) -> Path:
    """Fluxo principal 1080p com taxa baixa: o custo da gravação (cópia) é o mesmo e o disco aguenta horas."""
    out = work / f"principal_1080p_{kbps}k.mp4"
    if not out.exists():
        log(f"preparando o fluxo principal 1080p a {kbps} kbit/s…")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-stream_loop", "-1", "-i", str(video), "-an", "-c:v", "libx264",
                        "-preset", "veryfast", "-profile:v", "main", "-pix_fmt", "yuv420p", "-r", "15", "-g", "30",
                        "-keyint_min", "30", "-sc_threshold", "0", "-t", "60", "-vf", "scale=1920:1080",
                        "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k", str(out)], check=True)
    return out


class Worker:
    """Servidor de verdade (run_worker) com a chave de licença de teste."""

    def __init__(self, work: Path, cameras: int, env_extra: dict):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self.key = Ed25519PrivateKey.generate()
        pub = work / "licenca_teste.pem"
        pub.write_bytes(self.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                           serialization.PublicFormat.SubjectPublicKeyInfo))
        self.port, self.https_port = tc.free_port(), tc.free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.data = work / "dados"
        self.stop_file = work / "parar.solicitado"
        self.cameras = cameras
        env = {**os.environ, "VMS_DATA_DIR": str(self.data), "VMS_PORT": str(self.port),
               "VMS_HTTPS_PORT": str(self.https_port), "VMS_HOST": "127.0.0.1", "VMS_DISCOVERY_PORT": "0",
               "VMS_ADMIN_USER": ADMIN[0], "VMS_ADMIN_PASSWORD": ADMIN[1], "VISIONIA_ARQUIVO_PARAR": str(self.stop_file),
               "VISIONIA_LIMITE_REQUISICOES": "1000000", "ORT_DISABLE_TELEMETRY": "1", **env_extra}
        for k in ("VMS_CONFIG", "VMS_HTTPS", "VMS_TLS_CERT", "VMS_TLS_KEY", "VMS_IA_DIAGNOSTICO"):
            env.pop(k, None)
        self.out = open(work / "servidor.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-c", BOOT.format(root=str(ROOT), pub=str(pub))], cwd=str(ROOT),
                                     env=env, stdout=self.out, stderr=subprocess.STDOUT, creationflags=tc.NO_WINDOW)
        self.http = httpx.Client(base_url=self.base, timeout=60)

    def start(self):
        for _ in range(240):
            if self.proc.poll() is not None:
                raise SystemExit(f"o servidor não iniciou (veja {self.out.name})")
            try:
                if self.http.get("/api/info", timeout=3).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        self.http.post("/api/login", json={"username": ADMIN[0], "password": ADMIN[1], "code": ""}).raise_for_status()
        inst = self.http.get("/api/license").json().get("instalacao")
        self.http.post("/api/license", json={"content": tc.make_license(self.key, inst, self.cameras)}).raise_for_status()

    def system(self) -> dict:
        return self.http.get("/api/system").json()

    def cam(self, cid: int) -> dict:
        return self.system()["cameras"].get(str(cid)) or {}

    def processes(self) -> tuple[psutil.Process | None, list[psutil.Process]]:
        try:
            p = psutil.Process(self.proc.pid)
            return p, p.children()
        except psutil.NoSuchProcess:
            return None, []

    def stop(self, timeout=120):
        self.stop_file.write_text("fim do teste")
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return None
        finally:
            self.out.close()


# ---------------------------------------------------------------------- o que as telas pedem
class Screens(threading.Thread):
    """Painel, central de eventos, linha do tempo e imagem da gravação, no ritmo das telas abertas."""

    PLAN = [("painel (/api/system)", 2), ("eventos (lista)", 5), ("câmeras (lista)", 10),
            ("linha do tempo", 5), ("imagem da gravação", 15)]

    def __init__(self, w: Worker, ids: list[int]):
        super().__init__(daemon=True)
        self.w, self.ids, self.stopped = w, ids, False
        self.lat: dict[str, list[float]] = {k: [] for k, _ in self.PLAN}
        self.errors: dict[str, int] = {k: 0 for k, _ in self.PLAN}
        self.http = httpx.Client(base_url=w.base, cookies=w.http.cookies, timeout=30)

    def _one(self, name: str):
        now = time.time()
        c = random.choice(self.ids)
        if name.startswith("painel"):
            return self.http.get("/api/system")
        if name.startswith("eventos"):
            return self.http.get("/api/events", params={"limit": 50})
        if name.startswith("câmeras"):
            return self.http.get("/api/cameras")
        if name.startswith("linha"):
            return self.http.get(f"/api/cameras/{c}/timeline", params={"start": now - 3600, "end": now + 60})
        r = self.http.get(f"/api/cameras/{c}/timeline", params={"start": now - 900, "end": now - 120})
        segs = r.json().get("local") or []
        if not segs:
            return r
        s = random.choice(segs)
        return self.http.get("/api/playback/frame", params={"camera_id": c, "ts": (s["start"] + s["end"]) / 2,
                                                            "w": 320})

    def run(self):
        due = {k: time.time() for k, _ in self.PLAN}
        while not self.stopped:
            for name, every in self.PLAN:
                if time.time() >= due[name]:
                    due[name] = time.time() + every
                    t0 = time.perf_counter()
                    try:
                        r = self._one(name)
                        ok = r.status_code < 400 or (name.startswith("imagem") and r.status_code == 404)
                    except httpx.HTTPError:
                        ok = False
                    self.lat[name].append((time.perf_counter() - t0) * 1000)
                    if not ok:
                        self.errors[name] += 1
            time.sleep(0.1)

    def summary(self) -> dict:
        out = {}
        for k, v in self.lat.items():
            if v:
                s = sorted(v)
                out[k] = {"pedidos": len(s), "erros": self.errors[k], "p50_ms": round(s[len(s) // 2]),
                          "p95_ms": round(s[int(len(s) * 0.95) - 1]), "p99_ms": round(s[max(0, int(len(s) * 0.99) - 1)]),
                          "max_ms": round(s[-1])}
        return out


# ---------------------------------------------------------------------- gravação de cada câmera
class Recordings(threading.Thread):
    """Lê a duração real de cada trecho fechado antes que a limpeza por espaço o apague."""

    def __init__(self, w: Worker, ids: list[int], segment: int):
        super().__init__(daemon=True)
        self.w, self.ids, self.segment, self.stopped = w, ids, segment, False
        self.spans: dict[int, dict[str, tuple[float, float]]] = {c: {} for c in ids}

    def scan(self):
        now = time.time()
        for c in self.ids:
            for f in (self.w.data / "recordings" / str(c)).glob("*/*.mp4"):
                if f.name in self.spans[c]:
                    continue
                try:
                    start = datetime.strptime(f.parent.name + f.stem, "%Y%m%d%H%M%S").timestamp()
                    if now - f.stat().st_mtime < 5:        # ainda sendo gravado
                        continue
                except (ValueError, FileNotFoundError):
                    continue
                dur = ti._probe_duration(f)
                if dur:
                    self.spans[c][f.parent.name + f.name] = (start, start + dur)

    def run(self):
        while not self.stopped:
            try:
                self.scan()
            except Exception as e:  # noqa: BLE001
                log(f"leitura das gravações: {e}")
            for _ in range(60):
                if self.stopped:
                    return
                time.sleep(1)

    def gaps(self, a: float, b: float) -> dict:
        out = {}
        for c, d in self.spans.items():
            spans = sorted(d.values())
            holes, cur = [], a
            for st, en in spans:
                if en <= cur:
                    continue
                if st > cur + 1.5:
                    holes.append((cur, min(st, b)))
                cur = max(cur, en)
                if cur >= b:
                    break
            if cur < b - 1.5:
                holes.append((cur, b))
            holes = [h for h in holes if h[1] - h[0] > 1.5]
            out[c] = {"trechos": len(spans), "buracos": len(holes), "segundos_sem_gravar": round(sum(h[1] - h[0] for h in holes), 1),
                      "maior_s": round(max((h[1] - h[0] for h in holes), default=0), 1),
                      "buracos_inicio_s": [round(h[0] - a) for h in holes][:10]}
        return out


# ---------------------------------------------------------------------- amostras de recursos
class Sampler(threading.Thread):
    def __init__(self, w: Worker, ids: list[int], every: int):
        super().__init__(daemon=True)
        self.w, self.ids, self.every, self.stopped = w, ids, every, False
        self.samples: list[dict] = []
        self._procs: dict[int, psutil.Process] = {}

    def _cpu(self, p: psutil.Process) -> float:
        q = self._procs.setdefault(p.pid, p)
        try:
            return q.cpu_percent(None)
        except psutil.Error:
            return 0.0

    def run(self):
        psutil.cpu_percent(None)
        while not self.stopped:
            t = time.time()
            try:
                srv, kids = self.w.processes()
                ff = [k for k in kids if "ffmpeg" in k.name().lower()]
                ai = next((k for k in kids if "app.ai.trabalhador" in " ".join(k.cmdline())), None)
                rec = [k for k in ff if "segment" in k.cmdline()]
                st = self.w.system()["cameras"]
                with srv.oneshot():
                    s = {"t": t, "srv_rss_mb": srv.memory_info().rss / 2**20, "srv_threads": srv.num_threads(),
                         "srv_arquivos": srv.num_handles() if os.name == "nt" else srv.num_fds(),
                         "srv_cpu": self._cpu(srv)}
                s.update({"ai_rss_mb": ai.memory_info().rss / 2**20 if ai else 0,
                          "ffmpeg": len(ff), "gravadores": len(rec),
                          "ffmpeg_rss_mb": sum(k.memory_info().rss for k in ff) / 2**20,
                          "ffmpeg_cpu": sum(self._cpu(k) for k in ff), "ai_cpu": self._cpu(ai) if ai else 0,
                          "sistema_cpu": psutil.cpu_percent(None),
                          "online": sum(1 for c in self.ids if (st.get(str(c)) or {}).get("online")),
                          "gravando": sum(1 for c in self.ids if (st.get(str(c)) or {}).get("recording")),
                          "gravacoes_gb": _du(self.w.data / "recordings") / 2**30})
                self.samples.append(s)
            except (psutil.Error, httpx.HTTPError, ValueError, AttributeError) as e:
                log(f"amostra: {e}")
            while time.time() - t < self.every and not self.stopped:
                time.sleep(0.5)


def _du(p: Path) -> int:
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.stat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _slope_per_hour(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3:
        return 0.0
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return 0.0 if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den * 3600


# ---------------------------------------------------------------------- execução
def run(args) -> dict:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    work = Path(tempfile.mkdtemp(prefix="visionia-estabilidade-"))
    cache = ROOT / "data" / "teste_carga"
    cache.mkdir(parents=True, exist_ok=True)
    _, sub_f = tc.prepare_sources(Path(args.video), cache, ffmpeg)
    main_f = prepare_light_main(Path(args.video), cache, ffmpeg, args.kbps)
    log(f"pasta de trabalho: {work}")
    sim = tc.Simulator(args.mediamtx, ffmpeg, main_f, sub_f, work)
    w = Worker(work, args.cameras, {"VMS_SEGMENT_SECONDS": str(args.segmento),
                                    "VMS_MAX_STORAGE_GB": str(args.limite_gb)})
    ids: list[int] = []
    watchers: list[ti.Watcher] = []
    res: dict = {"inicio": datetime.now().isoformat(timespec="seconds")}
    try:
        w.start()
        log(f"cadastrando {args.cameras} câmeras…")
        for i, (main_url, sub_url) in enumerate(sim.urls(args.cameras)):
            r = w.http.post("/api/cameras", json={"name": f"Estabilidade {i + 1:03d}", "main_url": main_url,
                                                   "sub_url": sub_url, "record": True})
            r.raise_for_status()
            ids.append(r.json()["id"])
        ok, t = ti.wait_for(lambda: all((w.system()["cameras"].get(str(c)) or {}).get("recording") for c in ids), 300, 2)
        res["cameras_gravando_em_s"] = round(t, 1) if ok else None
        log(f"todas gravando: {res['cameras_gravando_em_s']} s")
        zone = {"name": "Área", "points": [[0.01, 0.01], [0.99, 0.01], [0.99, 0.99], [0.01, 0.99]],
                "classes": ["pessoa"], "mode": "intrusao"}
        for c in ids[:args.analiticos]:
            w.http.put(f"/api/cameras/{c}/analytics", json={"enabled": True, "fps": args.analiticos_fps,
                                                             "zones": [zone]}).raise_for_status()
        view = ids[:2 * args.mosaico]
        vis_like = type("V", (), {"base": w.base, "http": w.http})()
        for c in view:
            wt = ti.Watcher(vis_like, c)
            wt.start()
            watchers.append(wt)
        sse = ti.EventStream(vis_like)
        sse.start()
        screens = Screens(w, ids)
        screens.start()
        recs = Recordings(w, ids, args.segmento)
        recs.start()
        sampler = Sampler(w, ids, args.amostra)
        sampler.start()
        t_start = time.time()
        t_end = t_start + args.minutos * 60
        log(f"rodando por {args.minutos} min…")
        next_log = t_start
        while time.time() < t_end:
            if w.proc.poll() is not None:
                raise RuntimeError(f"o servidor saiu com código {w.proc.returncode}")
            if time.time() >= next_log and sampler.samples:
                s = sampler.samples[-1]
                log(f"{(time.time() - t_start) / 60:5.1f} min · no ar {s['online']}/{len(ids)} · gravando {s['gravando']} · "
                    f"gravadores {s['gravadores']} · servidor {s['srv_rss_mb']:.0f} MB {s['srv_threads']} threads "
                    f"{s['srv_arquivos']} arquivos · IA {s['ai_rss_mb']:.0f} MB · CPU {s['sistema_cpu']:.0f}% · "
                    f"gravações {s['gravacoes_gb']:.1f} GB")
                next_log = time.time() + 300
            time.sleep(2)
        for x in (screens, recs, sampler, sse, *watchers):
            x.stopped = True
        # Fim da janela medido ANTES da última leitura: com muitas câmeras ela leva minutos, e o trecho que
        # ainda estava sendo gravado no fim do teste não pode contar como buraco.
        b = time.time() - args.segmento - 10
        recs.scan()
        res["gravacao"] = recs.gaps(t_start + 30, b)
        res["api"] = screens.summary()
        res["ao_vivo_mb_por_camera"] = round(statistics.fmean(x.bytes for x in watchers) / 2**20, 1) if watchers else 0
        res["eventos_tempo_real"] = len(sse.events)
        res["amostras"] = sampler.samples
        t0 = time.time()
        code = w.stop()
        res["parada"] = {"codigo": code, "segundos": round(time.time() - t0, 1)}
        left = [p.pid for p in psutil.process_iter(["cmdline"])
                if any(f"127.0.0.1:{sim.port}/" in x for x in (p.info["cmdline"] or [])) and "-i" in (p.info["cmdline"] or [])
                and "-re" not in (p.info["cmdline"] or [])]
        res["parada"]["processos_que_sobraram"] = left
    finally:
        if w.proc.poll() is None:
            w.proc.kill()
        sim.stop()
    res.update({"maquina": tc.machine(), "cameras": args.cameras, "minutos": args.minutos, "segmento_s": args.segmento,
                "limite_gb": args.limite_gb, "kbps_principal": args.kbps, "mosaico": f"2 estações × {args.mosaico}",
                "analiticos": f"{args.analiticos} câmeras a {args.analiticos_fps}/s", "aquecimento_min": args.aquecimento})
    judge(res, args)
    out = Path(args.saida)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"teste_estabilidade_{datetime.now():%Y%m%d_%H%M}{'_' + args.rotulo if args.rotulo else ''}"
    (out / f"{stem}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{stem}.md").write_text(report_md(res), encoding="utf-8")
    log(f"relatório: {out / (stem + '.md')}")
    if res["ok"] and not args.manter:
        shutil.rmtree(work, ignore_errors=True)
    return res


def judge(res: dict, args):
    s = res.get("amostras") or []
    warm = [x for x in s if x["t"] - s[0]["t"] >= args.aquecimento * 60] if s else []
    checks = []

    def check(name, ok, detail):
        checks.append({"nome": name, "ok": bool(ok), "detalhe": detail})

    n = res["cameras"]
    if s:
        worst_on = min(x["online"] for x in s)
        worst_rec = min(x["gravando"] for x in s)
        check("Câmeras no ar e gravando o tempo todo", worst_on == n and worst_rec == n,
              f"pior amostra: {worst_on} no ar, {worst_rec} gravando de {n}")
        gr = {x["gravadores"] for x in s}
        check("Um gravador por câmera (sem duplicados)", gr == {n}, f"gravadores vistos: {sorted(gr)}")
    gaps = res.get("gravacao") or {}
    bad = {c: g for c, g in gaps.items() if g["maior_s"] > 3}
    total = sum(g["segundos_sem_gravar"] for g in gaps.values())
    check("Gravação contínua (nenhum buraco acima de 3 s)", not bad,
          f"{len(bad)} câmera(s) com buraco; {total:.1f} s sem gravar somando todas"
          + (f"; piores: { {c: g['maior_s'] for c, g in sorted(bad.items(), key=lambda kv: -kv[1]['maior_s'])[:5]} }" if bad else ""))
    if warm:
        xs = [x["t"] for x in warm]
        for key, label, lim in (("srv_rss_mb", "Memória do servidor", args.limite_crescimento_mb),
                                ("ai_rss_mb", "Memória do processo de IA", args.limite_crescimento_mb)):
            slope = _slope_per_hour(xs, [x[key] for x in warm])
            res.setdefault("crescimento_por_hora", {})[key] = round(slope, 1)
            detail = (f"{warm[0][key]:.0f} → {warm[-1][key]:.0f} MB depois do aquecimento; "
                      f"tendência {slope:+.1f} MB/h (limite {lim} MB/h)")
            ok = slope <= lim
            # Um degrau (um cache chegando ao tamanho máximo, ex.: o primeiro lote cheio da IA) puxa a reta para cima
            # sem ser crescimento contínuo. Vazamento continua crescendo na segunda metade; degrau, não. Só vale
            # com pelo menos 10 min na segunda metade (testes curtos ficam com a regra da reta inteira).
            mid = xs[0] + (xs[-1] - xs[0]) / 2
            late = [x for x in warm if x["t"] >= mid]
            if not ok and late and late[-1]["t"] - late[0]["t"] >= 600:
                late_slope = _slope_per_hour([x["t"] for x in late], [x[key] for x in late])
                res.setdefault("crescimento_segunda_metade_por_hora", {})[key] = round(late_slope, 1)
                ok = late_slope <= lim / 2
                detail += (f"; na segunda metade {late_slope:+.1f} MB/h "
                           + ("(degrau, depois estável)" if ok else "(continua crescendo)"))
            check(f"{label} estável", ok, detail)
        for key, label in (("srv_threads", "Threads do servidor"), ("srv_arquivos", "Arquivos abertos do servidor")):
            first, last, peak = warm[0][key], warm[-1][key], max(x[key] for x in warm)
            check(f"{label} estáveis", last <= first * 1.1 + 5, f"{first} → {last} (pico {peak})")
        used = max(x["gravacoes_gb"] for x in s)
        check("Limite de espaço respeitado", used <= args.limite_gb * 1.1, f"máximo {used:.1f} GB com limite de {args.limite_gb} GB")
    api = res.get("api") or {}
    slow = {k: v["p95_ms"] for k, v in api.items() if v["p95_ms"] > args.limite_p95_ms}
    errs = {k: v["erros"] for k, v in api.items() if v["erros"]}
    check("Tempo de resposta da API", not slow and not errs,
          "; ".join(f"{k}: p95 {v['p95_ms']} ms" for k, v in api.items()) + (f"; erros {errs}" if errs else ""))
    p = res.get("parada") or {}
    check("Parada em ordem", p.get("codigo") == 0 and not p.get("processos_que_sobraram"),
          f"código {p.get('codigo')} em {p.get('segundos')} s; sobraram {len(p.get('processos_que_sobraram') or [])}")
    res["verificacoes"] = checks
    res["ok"] = all(c["ok"] for c in checks)


def report_md(r: dict) -> str:
    m = r["maquina"]
    s = r.get("amostras") or []
    lines = [f"# Teste de estabilidade — {r['inicio']}", "",
             f"{r['cameras']} câmeras por {r['minutos']} min. Máquina: {m.get('processador')} · {m.get('nucleos_logicos')} núcleos · "
             f"{m.get('ram_gb')} GB{' · ' + ', '.join(m['gpu']) if m.get('gpu') else ' · sem placa de vídeo'}. Câmeras simuladas "
             f"(1080p a {r['kbps_principal']} kbit/s + 360p, H.264 15 q/s), trechos de {r['segmento_s']} s, limite de espaço "
             f"{r['limite_gb']} GB, ao vivo direto em {r['mosaico']} câmeras, analíticos em {r['analiticos']}. "
             f"Aquecimento de {r['aquecimento_min']} min fora das tendências.", "",
             f"**Resultado: {'todas as verificações passaram' if r['ok'] else 'HÁ FALHAS'}**", "",
             "| Verificação | Resultado | Detalhe |", "|---|---|---|"]
    for c in r["verificacoes"]:
        lines.append(f"| {c['nome']} | {'ok' if c['ok'] else '**falhou**'} | {c['detalhe']} |")
    if s:
        def avg(k):
            return statistics.fmean(x[k] for x in s)
        lines += ["", "## Uso de recursos (média do teste)", "",
                  "| | Processador (% de 1 núcleo) | Memória |", "|---|---:|---:|",
                  f"| Servidor | {avg('srv_cpu'):.0f}% | {avg('srv_rss_mb'):.0f} MB |",
                  f"| FFmpeg (todos) | {avg('ffmpeg_cpu'):.0f}% | {avg('ffmpeg_rss_mb'):.0f} MB |",
                  f"| Processo de IA | {avg('ai_cpu'):.0f}% | {avg('ai_rss_mb'):.0f} MB |",
                  f"| Computador inteiro | {avg('sistema_cpu'):.0f}% de todos os núcleos | |", ""]
        lines += ["## Ao longo do tempo", "", "| min | no ar | gravando | servidor MB | threads | arquivos | IA MB | CPU % | gravações GB |",
                  "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        step = max(1, len(s) // 24)
        for x in s[::step] + ([s[-1]] if (len(s) - 1) % step else []):
            lines.append(f"| {(x['t'] - s[0]['t']) / 60:.0f} | {x['online']} | {x['gravando']} | {x['srv_rss_mb']:.0f} | "
                         f"{x['srv_threads']} | {x['srv_arquivos']} | {x['ai_rss_mb']:.0f} | {x['sistema_cpu']:.0f} | "
                         f"{x['gravacoes_gb']:.1f} |")
    api = r.get("api") or {}
    if api:
        lines += ["", "## Tempo de resposta da API (com tudo rodando)", "", "| Tela | Pedidos | p50 | p95 | p99 | máx | erros |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for k, v in api.items():
            lines.append(f"| {k} | {v['pedidos']} | {v['p50_ms']} ms | {v['p95_ms']} ms | {v['p99_ms']} ms | {v['max_ms']} ms | {v['erros']} |")
    g = r.get("gravacao") or {}
    if g:
        tre = sum(x["trechos"] for x in g.values())
        lines += ["", "## Gravação", "", f"{tre} trechos lidos (duração real de cada arquivo) em {len(g)} câmeras; "
                  f"{sum(1 for x in g.values() if x['buracos'])} câmera(s) com algum buraco; "
                  f"maior buraco {max(x['maior_s'] for x in g.values())} s. Ao vivo: {r.get('ao_vivo_mb_por_camera')} MB "
                  f"recebidos por câmera assistida; {r.get('eventos_tempo_real')} mensagens na atualização em tempo real."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mediamtx", default=shutil.which("mediamtx") or "")
    ap.add_argument("--video", default=str(ROOT / "testdata" / "face-demographics-walking.mp4"))
    ap.add_argument("--cameras", type=int, default=128)
    ap.add_argument("--minutos", type=float, default=60)
    ap.add_argument("--aquecimento", type=float, default=10, help="minutos iniciais fora das tendências")
    ap.add_argument("--segmento", type=int, default=60, help="segundos por trecho de gravação")
    ap.add_argument("--limite-gb", type=float, default=12, help="limite de espaço das gravações (limpeza sob carga)")
    ap.add_argument("--kbps", type=int, default=1000, help="taxa do fluxo principal simulado")
    ap.add_argument("--mosaico", type=int, default=16, help="câmeras por estação (duas estações)")
    ap.add_argument("--analiticos", type=int, default=8, help="câmeras com analíticos")
    ap.add_argument("--analiticos-fps", type=float, default=2)
    ap.add_argument("--amostra", type=int, default=15, help="segundos entre amostras")
    ap.add_argument("--limite-crescimento-mb", type=float, default=60, help="crescimento de memória aceito (MB/h)")
    ap.add_argument("--limite-p95-ms", type=float, default=1000)
    ap.add_argument("--saida", default=str(ROOT / "docs" / "desempenho"))
    ap.add_argument("--rotulo", default="")
    ap.add_argument("--manter", action="store_true")
    args = ap.parse_args()
    if not args.mediamtx or not Path(args.mediamtx).exists():
        raise SystemExit("informe o mediamtx (--mediamtx)")
    res = run(args)
    print(json.dumps({"ok": res["ok"], "falhas": [c["nome"] for c in res["verificacoes"] if not c["ok"]]},
                     ensure_ascii=False))
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
