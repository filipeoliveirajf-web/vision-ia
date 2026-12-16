"""Teste de integração do Vision IA: o sistema inteiro, de ponta a ponta, com falhas provocadas.

Sobe o Vision IA de verdade (supervisor `vision_ia.py` → servidor → processo de IA e FFmpeg), numa pasta de
dados temporária e em portas livres, com câmeras simuladas (mediamtx, licença MIT, publicando um vídeo com
pessoas andando). Não mexe na instalação em uso. Confere o caminho que o operador usa:

  servidor no ar (HTTP e HTTPS) → cadastro das câmeras → ao vivo direto → analítico gerando evento (também
  pela atualização em tempo real) → gravação, imagem e exportação da gravação → marcador

e provoca as falhas que acontecem em operação, medindo quanto tempo o sistema leva para se recuperar:

  câmera cai e volta · FFmpeg da gravação morre · processo de IA morre · servidor morre (queda)

No fim: backup com teste de restauração, buracos na gravação de cada câmera, memória/threads/arquivos
abertos do servidor, parada controlada sem deixar processos para trás. Relatório em docs/desempenho/.

  python scripts/teste_integracao.py --mediamtx C:\\ferramentas\\mediamtx.exe
  python scripts/teste_integracao.py --mediamtx ./mediamtx --cameras 4 --saida /tmp/relatorio

Sai com código 1 se alguma verificação falhar.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import teste_carga as tc  # noqa: E402 - mesmas fontes de vídeo e utilitários do teste de carga

ROOT = tc.ROOT
ADMIN = ("admin", "Integ" + uuid.uuid4().hex[:10] + "7")
NO_WINDOW = tc.NO_WINDOW
log = tc.log


# ---------------------------------------------------------------------- câmeras simuladas (uma por caminho)
class Cameras:
    """mediamtx com um caminho por câmera (principal e extra): dá para derrubar uma câmera sozinha."""

    def __init__(self, mediamtx: str, ffmpeg: str, main: Path, sub: Path, work: Path, n: int):
        self.ffmpeg, self.main, self.sub, self.n = ffmpeg, main, sub, n
        self.port = tc.free_port()
        cfg = work / "mediamtx.yml"
        cfg.write_text(f"logLevel: warn\nrtspAddress: 127.0.0.1:{self.port}\nrtspTransports: [tcp]\nrtsp: yes\n"
                       "rtmp: no\nhls: no\nwebrtc: no\nsrt: no\napi: no\nmetrics: no\npprof: no\nplayback: no\n"
                       "readTimeout: 20s\nwriteTimeout: 20s\npaths:\n  all_others:\n")
        self.server = subprocess.Popen([mediamtx, str(cfg)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=NO_WINDOW)
        time.sleep(1.5)
        if self.server.poll() is not None:
            raise SystemExit("o mediamtx não iniciou (porta em uso ou configuração recusada)")
        self.pubs: dict[int, list[subprocess.Popen]] = {}
        for i in range(1, n + 1):
            self.up(i)
        time.sleep(3)
        dead = [i for i, ps in self.pubs.items() if any(p.poll() is not None for p in ps)]
        if dead:
            self.stop()
            raise SystemExit(f"o simulador parou ao publicar as câmeras {dead}")

    def url(self, i: int, extra: bool = False) -> str:
        return f"rtsp://127.0.0.1:{self.port}/cam{i}{'x' if extra else ''}"

    def up(self, i: int):
        self.pubs[i] = [subprocess.Popen(
            [self.ffmpeg, "-v", "error", "-re", "-stream_loop", "-1", "-i", str(src), "-c", "copy",
             "-f", "rtsp", "-rtsp_transport", "tcp", self.url(i, extra)],
            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW) for src, extra in ((self.main, False), (self.sub, True))]

    def down(self, i: int):
        for p in self.pubs.pop(i, []):
            p.kill()
            p.wait(10)

    def stop(self):
        for i in list(self.pubs):
            self.down(i)
        self.server.terminate()
        try:
            self.server.wait(5)
        except subprocess.TimeoutExpired:
            self.server.kill()


# ---------------------------------------------------------------------- o Vision IA de verdade (supervisor)
class VisionIA:
    def __init__(self, work: Path, segment: int):
        self.port, self.https_port = tc.free_port(), tc.free_port()
        self.data = work / "dados"
        self.stop_file = work / "parar.solicitado"
        self.base = f"http://127.0.0.1:{self.port}"
        env = {**os.environ, "VMS_DATA_DIR": str(self.data), "VMS_PORT": str(self.port),
               "VMS_HTTPS_PORT": str(self.https_port), "VMS_HOST": "127.0.0.1", "VMS_DISCOVERY_PORT": "0",
               "VMS_ADMIN_USER": ADMIN[0], "VMS_ADMIN_PASSWORD": ADMIN[1], "VMS_SEGMENT_SECONDS": str(segment),
               "VISIONIA_ARQUIVO_PARAR": str(self.stop_file), "VISIONIA_LIMITE_REQUISICOES": "1000000",
               "ORT_DISABLE_TELEMETRY": "1"}
        for k in ("VMS_CONFIG", "VMS_HTTPS", "VMS_TLS_CERT", "VMS_TLS_KEY", "VMS_IA_DIAGNOSTICO"):
            env.pop(k, None)
        self.out = open(work / "supervisor.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "vision_ia.py")], cwd=str(ROOT), env=env,
                                     stdout=self.out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.http = httpx.Client(base_url=self.base, timeout=60)

    # processos
    def _children(self, recursive=False) -> list[psutil.Process]:
        try:
            return psutil.Process(self.proc.pid).children(recursive=recursive)
        except psutil.NoSuchProcess:
            return []

    def worker(self) -> psutil.Process | None:
        return next((p for p in self._children() if _cmd(p).endswith("--worker")), None)

    def worker_children(self) -> list[psutil.Process]:
        w = self.worker()
        try:
            return w.children() if w else []
        except psutil.NoSuchProcess:
            return []

    def ai(self) -> psutil.Process | None:
        return next((p for p in self.worker_children() if "app.ai.trabalhador" in _cmd(p)), None)

    def recorders(self, url: str) -> list[psutil.Process]:
        """FFmpeg que gravam a câmera (em qualquer lugar do computador: pega gravador órfão)."""
        out = []
        for p in psutil.process_iter(["cmdline"]):
            c = p.info["cmdline"] or []
            if c and "ffmpeg" in Path(c[0]).name.lower() and url in c and "segment" in c:
                out.append(p)
        return out

    def wait_http(self, timeout=120) -> float:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                raise RuntimeError(f"o supervisor saiu com código {self.proc.returncode}")
            try:
                if self.http.get("/api/info", timeout=3).status_code == 200:
                    return time.time() - t0
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        raise TimeoutError("o servidor não respondeu")

    def system(self) -> dict:
        return self.http.get("/api/system").json()

    def cam(self, cid: int) -> dict:
        return self.system()["cameras"].get(str(cid)) or {}

    def stop(self, timeout=90) -> int | None:
        self.stop_file.write_text("teste de integração")
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None
        finally:
            self.out.close()

    def kill(self):
        for p in [*self._children(recursive=True)]:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
        self.proc.kill()


def _cmd(p: psutil.Process) -> str:
    try:
        return " ".join(p.cmdline())
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return ""


def wait_for(fn, timeout: float, step: float = 0.5):
    """Espera fn() ficar verdadeiro; devolve o valor e quanto tempo levou (None se não aconteceu)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = fn()
        except (httpx.HTTPError, KeyError, ValueError):
            v = None
        if v:
            return v, time.time() - t0
        time.sleep(step)
    return None, None


# ---------------------------------------------------------------------- quem assiste e quem recebe eventos
class Watcher(threading.Thread):
    """Ao vivo direto de uma câmera (WebSocket): conta os bytes recebidos, com reconexão como o navegador."""

    def __init__(self, vision: VisionIA, cid: int):
        super().__init__(daemon=True)
        self.vision, self.cid = vision, cid
        self.bytes, self.first, self.stopped = 0, None, False
        self.timeline: list[tuple[float, int]] = []
        self.t0 = time.time()

    def run(self):
        asyncio.run(self._loop())

    async def _loop(self):
        import websockets

        while not self.stopped:
            cookie = "; ".join(f"{k}={v}" for k, v in self.vision.http.cookies.items())
            url = self.vision.base.replace("http", "ws") + f"/api/cameras/{self.cid}/live/ts"
            try:
                async with websockets.connect(url, additional_headers={"Cookie": cookie}, max_size=None,
                                              open_timeout=10) as ws:
                    while not self.stopped:
                        msg = await asyncio.wait_for(ws.recv(), 10)
                        if isinstance(msg, bytes):
                            if self.first is None:
                                self.first = time.time() - self.t0
                            self.bytes += len(msg)
                            self.timeline.append((time.time(), len(msg)))
            except Exception:  # noqa: BLE001 - servidor reiniciando: tenta de novo, como o navegador
                await asyncio.sleep(1)

    def bytes_between(self, a: float, b: float) -> int:
        return sum(n for t, n in self.timeline if a <= t <= b)


class EventStream(threading.Thread):
    """Atualização em tempo real (SSE /api/events/stream), como a central de eventos do operador."""

    def __init__(self, vision: VisionIA):
        super().__init__(daemon=True)
        self.vision, self.events, self.stopped = vision, [], False

    def run(self):
        while not self.stopped:
            try:
                with httpx.Client(base_url=self.vision.base, cookies=self.vision.http.cookies, timeout=None) as c, \
                        c.stream("GET", "/api/events/stream") as r:
                    for line in r.iter_lines():
                        if self.stopped:
                            return
                        if line.startswith("data:"):
                            try:
                                self.events.append((time.time(), json.loads(line[5:].strip())))
                            except ValueError:
                                pass
            except httpx.HTTPError:
                time.sleep(1)


# ---------------------------------------------------------------------- uso de recursos do servidor
class Resources(threading.Thread):
    def __init__(self, vision: VisionIA):
        super().__init__(daemon=True)
        self.vision, self.samples, self.stopped = vision, [], False

    def run(self):
        while not self.stopped:
            w = self.vision.worker()
            try:
                if w:
                    with w.oneshot():
                        fds = w.num_handles() if os.name == "nt" else w.num_fds()
                        self.samples.append({"t": time.time(), "pid": w.pid, "rss_mb": w.memory_info().rss / 2**20,
                                             "threads": w.num_threads(), "arquivos": fds,
                                             "filhos": len(w.children())})
            except psutil.Error:
                pass
            time.sleep(2)


# ---------------------------------------------------------------------- verificações
class Report:
    def __init__(self):
        self.checks: list[dict] = []
        self.recoveries: list[dict] = []

    def check(self, name: str, fn, *args):
        log(f"▶ {name}")
        t0 = time.time()
        try:
            detail = fn(*args) or ""
            ok = True
        except AssertionError as e:
            ok, detail = False, str(e) or "falhou"
        except Exception as e:  # noqa: BLE001 - registra e segue para as outras verificações
            ok, detail = False, f"{type(e).__name__}: {e}"
            traceback.print_exc()
        r = {"nome": name, "ok": ok, "segundos": round(time.time() - t0, 1), "detalhe": detail}
        self.checks.append(r)
        log(f"  {'ok' if ok else 'FALHOU'} ({r['segundos']} s) {detail}")
        return ok

    def recovery(self, falha: str, **kw):
        self.recoveries.append({"falha": falha, **kw})


def run(args) -> dict:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    work = Path(tempfile.mkdtemp(prefix="visionia-integracao-"))
    log(f"pasta de trabalho: {work}")
    cache = ROOT / "data" / "teste_carga"
    cache.mkdir(parents=True, exist_ok=True)
    main_f, sub_f = tc.prepare_sources(Path(args.video), cache, ffmpeg)
    rep = Report()
    cams = Cameras(args.mediamtx, ffmpeg, main_f, sub_f, work, args.cameras)
    vis = VisionIA(work, args.segmento)
    res = Resources(vis)
    ids: list[int] = []
    watchers: dict[int, Watcher] = {}
    sse = EventStream(vis)
    marks: dict[str, float] = {"inicio": time.time()}
    try:
        # 1 ------------------------------------------------------------- servidor no ar
        def servidor():
            t = vis.wait_http()
            info = vis.http.get("/api/info").json()
            assert info.get("https_port") == vis.https_port, f"HTTPS não anunciado: {info}"
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            der, _ = wait_for(lambda: _peer_cert(vis.https_port, ctx), 20)
            import hashlib
            assert der and hashlib.sha256(der).hexdigest().upper() == info["tls_sha256"], "certificado diferente do anunciado"
            r = vis.http.post("/api/login", json={"username": ADMIN[0], "password": ADMIN[1], "code": ""})
            assert r.status_code == 200, r.text
            res.start()
            return f"HTTP em {t:.1f} s; HTTPS com o certificado anunciado; login ok"
        if not rep.check("Servidor sobe (supervisor, HTTP e HTTPS)", servidor):
            return finish(rep, args, work, vis, cams, res, sse, watchers, ids, marks)

        # 2 ------------------------------------------------------------- cadastro
        def cadastro():
            for i in range(1, args.cameras + 1):
                r = vis.http.post("/api/cameras", json={"name": f"Integração {i}", "main_url": cams.url(i),
                                                         "sub_url": cams.url(i, True), "record": True})
                assert r.status_code == 200, r.text
                ids.append(r.json()["id"])
            ok, t = wait_for(lambda: all(vis.cam(c).get("online") and vis.cam(c).get("recording") for c in ids), 60)
            assert ok, f"câmeras fora do ar: {[(c, vis.cam(c).get('online'), vis.cam(c).get('record_error')) for c in ids]}"
            marks["gravando"] = time.time()
            return f"{len(ids)} câmeras no ar e gravando em {t:.1f} s"
        if not rep.check("Cadastro das câmeras (no ar e gravando)", cadastro):
            return finish(rep, args, work, vis, cams, res, sse, watchers, ids, marks)

        # 3 ------------------------------------------------------------- ao vivo direto
        def ao_vivo():
            for c in ids:
                watchers[c] = Watcher(vis, c)
                watchers[c].start()
            ok, t = wait_for(lambda: all(w.bytes > 64 * 1024 for w in watchers.values()), 30)
            assert ok, f"sem vídeo: {[(c, w.bytes) for c, w in watchers.items()]}"
            r = vis.http.get(f"/api/cameras/{ids[0]}/snapshot.jpg")
            assert r.status_code == 200 and r.content[:2] == b"\xff\xd8", f"imagem da câmera: {r.status_code}"
            first = max(w.first for w in watchers.values())
            return f"vídeo em todas as câmeras (primeiro pacote em até {first:.1f} s); imagem JPEG ok"
        rep.check("Ao vivo direto (mosaico com todas as câmeras)", ao_vivo)

        # 4 ------------------------------------------------------------- analítico → evento
        sse.start()
        time.sleep(1)

        def analitico():
            zone = {"name": "Área total", "points": [[0.01, 0.01], [0.99, 0.01], [0.99, 0.99], [0.01, 0.99]],
                    "classes": ["pessoa"], "mode": "intrusao"}
            t0 = time.time()
            r = vis.http.put(f"/api/cameras/{ids[0]}/analytics", json={"enabled": True, "fps": 3, "zones": [zone]})
            assert r.status_code == 200, r.text
            ev, t = wait_for(lambda: _events(vis, ids[0], "intrusao", t0), 120, 1)
            assert ev, "nenhum evento de intrusão em 120 s"
            snap = vis.http.get(f"/media/snapshots/{ev[0]['snapshot']}") if ev[0].get("snapshot") else None
            pushed, tp = wait_for(lambda: [e for _, e in sse.events if (e.get("event") or {}).get("id") == ev[0]["id"]], 10)
            assert pushed, "o evento não chegou pela atualização em tempo real (SSE)"
            marks["ia_ok"] = time.time()
            return (f"evento de intrusão {t:.1f} s depois de ligar o analítico; chegou em tempo real; "
                    f"imagem do evento {'ok' if snap is not None and snap.status_code == 200 else 'ausente'}")
        rep.check("Analítico gera evento (cerca virtual, pessoa)", analitico)

        # 5 ------------------------------------------------------------- gravação, imagem e exportação
        def gravacao():
            seg, t = wait_for(lambda: _closed_segments(vis, ids), args.segmento * 3 + 30, 2)
            assert seg, "nenhum trecho fechado em todas as câmeras"
            c = ids[0]
            spans = seg[c]
            mid = (spans[0]["start"] + spans[0]["end"]) / 2
            r = vis.http.get("/api/playback/frame", params={"camera_id": c, "ts": mid, "w": 320})
            assert r.status_code == 200 and r.content[:2] == b"\xff\xd8", f"imagem da gravação: {r.status_code} {r.text[:200]}"
            a = spans[0]["start"] + 2
            r = vis.http.post("/api/playback/export", json={"cameras": [c], "start": a, "end": a + 10, "format": "mp4",
                                                              "stamp": False})
            assert r.status_code == 200, f"exportação: {r.status_code} {r.text[:200]}"
            import hashlib
            assert hashlib.sha256(r.content).hexdigest() == r.headers.get("x-sha256"), "hash da exportação"
            f = work / "exportado.mp4"
            f.write_bytes(r.content)
            dur = _probe_duration(f)
            assert dur and 8 <= dur <= 13, f"duração exportada {dur}"
            return f"trechos fechados em {t:.0f} s; imagem da gravação ok; exportação de 10 s → {dur:.1f} s, hash ok"
        rep.check("Gravação, imagem da gravação e exportação", gravacao)

        def marcador():
            ts = time.time() - 5
            r = vis.http.post("/api/markers", json={"camera_id": ids[0], "ts": ts, "title": "Teste de integração"})
            assert r.status_code == 200, r.text
            lst = vis.http.get("/api/markers", params={"camera_id": ids[0], "since": ts - 60, "until": ts + 60}).json()
            rows = lst.get("rows", []) if isinstance(lst, dict) else lst
            assert any(m.get("title") == "Teste de integração" for m in rows), "marcador não aparece na lista"
            return "marcador criado e listado"
        rep.check("Marcador de ocorrência", marcador)

        # 6 ------------------------------------------------------------- falhas provocadas
        if len(ids) >= 2:
            c = ids[1]

            def camera_cai():
                t0 = time.time()
                cams.down(2)
                off, t_off = wait_for(lambda: not vis.cam(c).get("online"), 90)
                assert off, "a queda da câmera não foi percebida em 90 s"
                ev, _ = wait_for(lambda: _events(vis, c, "camera_offline", t0), 30)
                time.sleep(3)
                t1 = time.time()
                cams.up(2)
                back, t_on = wait_for(lambda: vis.cam(c).get("online") and vis.cam(c).get("recording"), 90)
                assert back, "a câmera não voltou em 90 s"
                seg, t_rec = wait_for(lambda: _segment_after(vis, c, t1), args.segmento * 2 + 30, 2)
                assert seg, "a gravação não voltou depois que a câmera voltou"
                rep.recovery("Câmera cai e volta", camera=c, percebida_s=round(t_off, 1), voltou_s=round(t_on, 1),
                             evento=bool(ev))
                marks["camera_caiu"], marks["camera_voltou"] = t0, t1
                return (f"queda percebida em {t_off:.1f} s{' com evento' if ev else ' (sem evento de câmera offline)'}; "
                        f"de volta e gravando {t_on:.1f} s depois que o sinal voltou")
            rep.check("Falha: câmera cai e volta", camera_cai)

        if len(ids) >= 3:
            c, url = ids[2], cams.url(3)

            def gravador_morre():
                old = vis.recorders(url)
                assert len(old) == 1, f"esperava 1 gravador da câmera, achei {len(old)}"
                t0 = time.time()
                old[0].kill()
                new, t = wait_for(lambda: [p for p in vis.recorders(url) if p.pid != old[0].pid], 60)
                assert new, "o FFmpeg da gravação não voltou em 60 s"
                seg, t_rec = wait_for(lambda: _segment_after(vis, c, t0 + 1), args.segmento * 2 + 30, 2)
                assert seg, "a gravação não voltou"
                assert len(vis.recorders(url)) == 1, "gravador duplicado"
                rep.recovery("FFmpeg da gravação morto", camera=c, voltou_s=round(t, 1))
                marks["gravador_morto"] = t0
                return f"novo FFmpeg da gravação em {t:.1f} s; gravação continua; sem duplicado"
            rep.check("Falha: FFmpeg da gravação morre", gravador_morre)

        def ia_morre():
            ai = vis.ai()
            assert ai, "processo de IA não está rodando"
            w = watchers.get(ids[0])
            rec_before = [p.pid for p in vis.recorders(cams.url(1))]
            t0 = time.time()
            ai.kill()
            new, t = wait_for(lambda: (vis.ai() and vis.ai().pid != ai.pid and vis.ai()), 60)
            assert new, "o processo de IA não voltou em 60 s"
            t_new = time.time()
            proc_ok, _ = wait_for(lambda: (_ai_process(vis).get("state") == "ok"
                                           and _ai_process(vis).get("pid") == new.pid), 60)
            assert proc_ok, f"o painel não mostra o processo de IA novo: {_ai_process(vis)}"
            # detector rodando de novo, medido numa janela de 10 s toda depois da volta
            ev, t_ev = wait_for(lambda: time.time() - t_new > 10 and _detector_rate(vis, ids[0]) > 0, 120, 1)
            assert ev, "o detector não voltou a rodar depois do novo processo de IA"
            t_ev += t_new - t0 - 10
            video = w.bytes_between(t0, t0 + min(t, 10)) if w else -1
            assert video > 0, "o ao vivo parou junto com a IA"
            assert [p.pid for p in vis.recorders(cams.url(1))] == rec_before, "a gravação foi interrompida pela IA"
            rep.recovery("Processo de IA morto", novo_processo_s=round(t, 1), detector_conferido_s=round(t_ev + 10, 1),
                         ao_vivo_bytes_durante=video)
            marks["ia_morta"] = t0
            return (f"novo processo de IA em {t:.1f} s; detector rodando de novo (conferido {t_ev + 10:.0f} s após a "
                    f"queda, numa janela de 10 s toda depois da volta); ao vivo e gravação "
                    f"sem interrupção ({video // 1024} KB de vídeo durante a queda)")
        rep.check("Falha: processo de IA morre (ao vivo e gravação continuam)", ia_morre)

        def servidor_morre():
            w = vis.worker()
            assert w, "servidor não encontrado"
            t0 = time.time()
            w.kill()                       # queda sem aviso (erro grave, falta de memória)
            time.sleep(0.5)
            t = vis.wait_http(180)
            r = vis.http.get("/api/me")
            session = r.status_code == 200
            if not session:
                vis.http.post("/api/login", json={"username": ADMIN[0], "password": ADMIN[1], "code": ""})
            back, t_cam = wait_for(lambda: all(vis.cam(c).get("online") and vis.cam(c).get("recording") for c in ids), 120)
            assert back, "câmeras não voltaram depois da queda do servidor"
            dup = {c: len(vis.recorders(cams.url(i + 1))) for i, c in enumerate(ids)}
            seg, t_rec = wait_for(lambda: all(_segment_after(vis, c, t0 + 2) for c in ids), args.segmento * 2 + 40, 2)
            assert seg, "a gravação não voltou em todas as câmeras"
            live, t_live = wait_for(lambda: all(wt.bytes_between(time.time() - 3, time.time()) > 0
                                                for wt in watchers.values()), 60)
            rep.recovery("Servidor morto (queda)", voltou_s=round(t + 0.5, 1), cameras_s=round(t + t_cam + 0.5, 1), sessao_mantida=session,
                         gravadores_por_camera=dup, ao_vivo_voltou=bool(live))
            marks["servidor_morto"] = t0
            assert all(v == 1 for v in dup.values()), f"gravadores duplicados ou órfãos depois da queda: {dup}"
            assert live, "o ao vivo não voltou sozinho"
            return (f"servidor de volta em {t + 0.5:.1f} s (supervisor), câmeras gravando {t + t_cam + 0.5:.1f} s após a "
                    f"queda; sessão {'mantida' if session else 'perdida (novo login)'}; um gravador por câmera; "
                    f"ao vivo voltou sozinho")
        rep.check("Falha: servidor morre (supervisor reinicia)", servidor_morre)

        # 7 ------------------------------------------------------------- backup e restauração
        def backup():
            r = vis.http.post("/api/backup/agora")
            assert r.status_code == 200, r.text
            name = r.json()["ultimo"]["name"]
            r = vis.http.post(f"/api/backups/{name}/testar-restauracao")
            assert r.status_code == 200, r.text
            j = r.json()
            bad = [c["nome"] for c in j.get("verificacoes", []) if c.get("ok") is False]
            assert j.get("ok") and not bad, f"teste de restauração: {bad or j.get('erro')}"
            return f"backup restaurado inteiro na pasta de teste ({len(j['verificacoes'])} conferências)"
        rep.check("Backup e teste de restauração", backup)

        # 8 ------------------------------------------------------------- buracos na gravação
        time.sleep(args.segmento + 5)
        rep.check("Continuidade da gravação", lambda: gaps_check(rep, vis, ids, marks, args))
    finally:
        return finish(rep, args, work, vis, cams, res, sse, watchers, ids, marks)


def _readers(port: int) -> list[psutil.Process]:
    """FFmpeg lendo as câmeras simuladas (o endereço vem depois de "-i"; o simulador publica com "-f rtsp")."""
    out = []
    for p in psutil.process_iter(["cmdline"]):
        c = p.info["cmdline"] or []
        if not c or "ffmpeg" not in Path(c[0]).name.lower():
            continue
        if any(k > 0 and c[k - 1] == "-i" and f"127.0.0.1:{port}/" in x for k, x in enumerate(c)):
            out.append(p)
    return out


def _peer_cert(port: int, ctx) -> bytes | None:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3) as raw, \
                ctx.wrap_socket(raw, server_hostname="localhost") as s:
            return s.getpeercert(binary_form=True)
    except OSError:
        return None


def _events(vis: VisionIA, cid: int, kind: str, since: float) -> list[dict]:
    j = vis.http.get("/api/events", params={"limit": 100}).json()
    rows = j if isinstance(j, list) else j.get("items") or j.get("rows") or []
    return [e for e in rows if e.get("camera_id") == cid and e.get("type") == kind and e.get("ts", 0) >= since]


def _detector_rate(vis: VisionIA, cid: int) -> float:
    """Imagens por segundo que passaram pelo detector nos últimos 10 s."""
    fps = vis.cam(cid).get("analytics_fps") or [0, 0]
    return float(fps[1]) if isinstance(fps, list) and len(fps) > 1 else 0.0


def _ai_process(vis: VisionIA) -> dict:
    return (vis.system().get("ai", {}).get("engines", {}) or {}).get("processo") or {}


def _timeline(vis: VisionIA, cid: int, start: float, end: float) -> list[dict]:
    t = vis.http.get(f"/api/cameras/{cid}/timeline", params={"start": start, "end": end}).json()
    return t.get("local") or []


def _closed_segments(vis: VisionIA, ids: list[int]) -> dict | None:
    now = time.time()
    out = {}
    for c in ids:
        spans = [s for s in _timeline(vis, c, now - 3600, now + 60) if s.get("end") and s["end"] < now - 3]
        if not spans:
            return None
        out[c] = spans
    return out


def _segment_after(vis: VisionIA, cid: int, t: float) -> bool:
    now = time.time()
    return any(s.get("start", 0) >= t - 1 or (s.get("end") or now) > t + 5 and s.get("start", 0) >= t - 60
               for s in _timeline(vis, cid, t - 120, now + 60) if (s.get("end") or now) > t + 3)


def _probe_duration(f: Path) -> float | None:
    probe = shutil.which("ffprobe") or "ffprobe"
    r = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def _recorded_spans(vis: VisionIA, cid: int) -> list[tuple[float, float]]:
    """Trechos gravados da câmera pelos próprios arquivos: início no nome, duração real (ffprobe).

    A linha do tempo usa a data de modificação do arquivo como fim; depois de um FFmpeg encerrado à força ela
    pode esconder alguns segundos. Aqui vale o que dá para assistir."""
    spans = []
    for f in sorted((vis.data / "recordings" / str(cid)).glob("*/*.mp4")):
        try:
            start = datetime.strptime(f.parent.name + f.stem, "%Y%m%d%H%M%S").timestamp()
        except ValueError:
            continue
        dur = _probe_duration(f)
        if dur:
            spans.append((start, start + dur))
    return spans


def gaps_check(rep: Report, vis: VisionIA, ids: list[int], marks: dict, args) -> str:
    """Buracos na gravação desde que todas gravavam: só podem aparecer em volta das falhas provocadas."""
    a, b = marks.get("gravando", marks["inicio"]) + 5, time.time() - args.segmento - 5
    out, bad = {}, []
    faults = [v for k, v in marks.items() if k in ("camera_caiu", "gravador_morto", "servidor_morto")]
    for c in ids:
        holes, cur = [], a
        for st, en in _recorded_spans(vis, c):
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
        total = sum(h[1] - h[0] for h in holes)
        explained = [h for h in holes if any(f - 5 <= h[1] and h[0] <= f + 120 for f in faults)]
        unexplained = [h for h in holes if h not in explained]
        out[c] = {"buracos": len(holes), "segundos_sem_gravar": round(total, 1),
                  "maior_s": round(max((h[1] - h[0] for h in holes), default=0), 1),
                  "fora_das_falhas": [(round(h[0] - a, 1), round(h[1] - h[0], 1)) for h in unexplained],
                  "periodo_s": round(b - a, 1)}
        if unexplained:
            bad.append(c)
    rep.recovery("Buracos na gravação (duração real dos arquivos)", por_camera=out)
    assert not bad, f"buracos fora das falhas provocadas: { {c: out[c]['fora_das_falhas'] for c in bad} }"
    return "; ".join(f"câmera {c}: {v['segundos_sem_gravar']} s sem gravar em {v['periodo_s']:.0f} s "
                     f"(maior {v['maior_s']} s)" for c, v in out.items())


def finish(rep, args, work, vis, cams, res, sse, watchers, ids, marks) -> dict:
    for w in watchers.values():
        w.stopped = True
    sse.stopped = True
    res.stopped = True

    def parada():
        tree = vis._children(recursive=True)          # servidor, processo de IA e FFmpeg desta instalação
        t0 = time.time()
        code = vis.stop()
        assert code == 0, f"o supervisor saiu com código {code}"
        left, _ = wait_for(lambda: not [p for p in tree if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]
                           and not _readers(cams.port), 15)
        orphans = [(p.pid, _cmd(p)[:80]) for p in tree if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]
        orphans += [(p.pid, _cmd(p)[:80]) for p in _readers(cams.port)]
        assert not orphans, f"processos que ficaram rodando: {orphans}"
        rep.recovery("Parada controlada", segundos=round(time.time() - t0, 1), processos_encerrados=len(tree))
        return "supervisor saiu com código 0; nenhum FFmpeg ou processo de IA ficou rodando"
    if vis.proc.poll() is None:
        rep.check("Parada controlada (sem processos órfãos)", parada)
    if vis.proc.poll() is None:
        vis.kill()
    cams.stop()
    samples = res.samples
    recursos = {}
    if samples:
        first, last = samples[0], samples[-1]
        recursos = {"amostras": len(samples), "minutos": round((last["t"] - first["t"]) / 60, 1),
                    "memoria_mb_inicio": round(first["rss_mb"]), "memoria_mb_fim": round(last["rss_mb"]),
                    "memoria_mb_pico": round(max(s["rss_mb"] for s in samples)),
                    "threads_inicio": first["threads"], "threads_fim": last["threads"],
                    "threads_pico": max(s["threads"] for s in samples),
                    "arquivos_inicio": first["arquivos"], "arquivos_fim": last["arquivos"],
                    "arquivos_pico": max(s["arquivos"] for s in samples),
                    "reinicios_do_servidor": len({s["pid"] for s in samples}) - 1}
    data = {"data": datetime.now().isoformat(timespec="seconds"), "maquina": tc.machine(),
            "cameras": args.cameras, "segmento_s": args.segmento, "video": Path(args.video).name,
            "verificacoes": rep.checks, "recuperacao": rep.recoveries, "recursos_servidor": recursos,
            "ok": all(c["ok"] for c in rep.checks), "pasta": str(work)}
    out = Path(args.saida)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"teste_integracao_{datetime.now():%Y%m%d_%H%M}{'_' + args.rotulo if args.rotulo else ''}"
    (out / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{stem}.md").write_text(report_md(data), encoding="utf-8")
    log(f"relatório: {out / (stem + '.md')}")
    if data["ok"] and not args.manter:
        shutil.rmtree(work, ignore_errors=True)
    return data


def report_md(d: dict) -> str:
    m = d["maquina"]
    lines = [f"# Teste de integração — {d['data']}", "",
             f"Máquina: {m.get('processador', '')} · {m.get('nucleos_logicos', '')} núcleos · {m.get('ram_gb', '')} GB · "
             f"{m.get('sistema', platform.platform())}{' · ' + ', '.join(m['gpu']) if m.get('gpu') else ' · sem placa de vídeo'}. {d['cameras']} câmeras simuladas (1080p + 360p H.264, "
             f"vídeo `{d['video']}`), trechos de gravação de {d['segmento_s']} s.", "",
             f"**Resultado: {'todas as verificações passaram' if d['ok'] else 'HÁ FALHAS'}**", "",
             "| Verificação | Resultado | Tempo | Detalhe |", "|---|---|---:|---|"]
    for c in d["verificacoes"]:
        lines.append(f"| {c['nome']} | {'ok' if c['ok'] else '**falhou**'} | {c['segundos']} s | {c['detalhe']} |")
    lines += ["", "## Recuperação das falhas provocadas", ""]
    for r in d["recuperacao"]:
        kv = {k: v for k, v in r.items() if k != "falha"}
        lines.append(f"- **{r['falha']}**: " + ", ".join(f"{k.replace('_', ' ')} = {v}" for k, v in kv.items()))
    if d["recursos_servidor"]:
        r = d["recursos_servidor"]
        lines += ["", "## Servidor durante o teste", "",
                  f"{r['minutos']} min, {r['amostras']} amostras, {r['reinicios_do_servidor']} reinício(s) provocado(s). "
                  f"Memória {r['memoria_mb_inicio']} → {r['memoria_mb_fim']} MB (pico {r['memoria_mb_pico']}); "
                  f"threads {r['threads_inicio']} → {r['threads_fim']} (pico {r['threads_pico']}); arquivos abertos "
                  f"{r['arquivos_inicio']} → {r['arquivos_fim']} (pico {r['arquivos_pico']}). Depois da queda provocada, "
                  "o servidor recomeça do zero: compare o fim com o início do processo novo, não do antigo."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mediamtx", default=shutil.which("mediamtx") or "", help="caminho do mediamtx")
    ap.add_argument("--video", default=str(ROOT / "testdata" / "face-demographics-walking.mp4"),
                    help="vídeo das câmeras simuladas (precisa ter pessoas andando)")
    ap.add_argument("--cameras", type=int, default=4, help="quantidade de câmeras (padrão 4; as falhas usam as 3 primeiras)")
    ap.add_argument("--segmento", type=int, default=30, help="segundos por trecho de gravação no teste")
    ap.add_argument("--saida", default=str(ROOT / "docs" / "desempenho"), help="pasta do relatório")
    ap.add_argument("--rotulo", default="", help="sufixo no nome do relatório")
    ap.add_argument("--manter", action="store_true", help="não apaga a pasta de trabalho no fim")
    args = ap.parse_args()
    if not args.mediamtx or not Path(args.mediamtx).exists():
        raise SystemExit("informe o mediamtx (--mediamtx)")
    if not Path(args.video).exists():
        raise SystemExit(f"vídeo não encontrado: {args.video} (scripts/baixar_videos_teste.sh)")
    data = run(args)
    print(json.dumps({"ok": data["ok"], "falhas": [c["nome"] for c in data["verificacoes"] if not c["ok"]]},
                     ensure_ascii=False))
    sys.exit(0 if data["ok"] else 1)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    main()
