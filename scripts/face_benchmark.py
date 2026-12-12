"""Benchmark do Vision Face com N câmeras RTSP reais (padrão 32).

Cada câmera é lida e decodificada (FFmpeg/OpenCV) numa thread própria, como no servidor, e entregue ao
pipeline facial de produção (fila por câmera, descarte de atrasados, detecção, qualidade, alinhamento,
assinatura e busca 1:N numa galeria). Mede, por câmera e no total: FPS de análise, latência de
processamento e latência ponta a ponta (quadro decodificado → análise concluída) em P50/P95/P99,
quadros descartados, CPU, RAM e (com nvidia-smi) uso e memória da GPU.

Uso:
  python scripts/face_benchmark.py --rtsp rtsp://usuario:senha@127.0.0.1:8554/cam{n} --cameras 32 \
      --fps 2 --segundos 120 --saida docs/vision_face/benchmark
  ({n} vira 1..N; um único endereço sem {n} é repetido em todas as câmeras)

Não grava eventos no banco de produção: usa uma pasta de dados temporária (VMS_DATA_DIR) e uma galeria
sintética de --galeria assinaturas aleatórias normalizadas (custo de busca realista, sem dados pessoais).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("VMS_DATA_DIR", tempfile.mkdtemp(prefix="vision-face-bench-"))

import numpy as np  # noqa: E402
import psutil  # noqa: E402


def pct(v, p):
    return round(float(np.percentile(v, p)), 1) if len(v) else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rtsp", required=True)
    ap.add_argument("--cameras", type=int, default=32)
    ap.add_argument("--fps", type=float, default=2.0, help="análises por segundo por câmera")
    ap.add_argument("--segundos", type=int, default=120)
    ap.add_argument("--aquecimento", type=int, default=15)
    ap.add_argument("--galeria", type=int, default=5000, help="assinaturas sintéticas na galeria")
    ap.add_argument("--backend", default="auto", choices=["auto", "nvidia", "intel", "cpu"])
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--saida", default=str(ROOT / "docs" / "vision_face" / "benchmark"))
    a = ap.parse_args()

    from app import db, events
    from app.face import ajustes, cripto
    from app.face import licenca as face_lic
    from app.face import pipeline as pl
    from app.face.servico import service

    db.init()
    ajustes.save({"backend": a.backend, "workers": a.workers, "analysis_fps": a.fps, "store_match_templates": False})
    # Licença e banco fora do caminho medido: libera os recursos e não grava eventos
    face_lic.feature_ok = lambda f, c=None: True
    face_lic.camera_allowed = lambda cid: True
    events.camera_company = lambda cid: None
    writes = defaultdict(int)
    pl.FacePipeline._write = lambda self, st, fn: writes.__setitem__(st.camera_id, writes[st.camera_id] + 1)

    service.ensure()
    # Galeria sintética (custo de busca 1:N realista)
    g = service.gallery()
    rng = np.random.default_rng(7)
    m = rng.normal(size=(a.galeria, g.dim)).astype(np.float32)
    m /= np.linalg.norm(m, axis=1, keepdims=True)
    with g.lock:
        g.matrix, g.person_ids = m, np.arange(1, a.galeria + 1)
        g.template_ids, g.company_ids = np.arange(1, a.galeria + 1), np.zeros(a.galeria, np.int64)
    _ = cripto  # (a galeria real é cifrada; aqui só a matriz em memória importa)

    p = pl.FacePipeline()
    cfg = {"enabled": True, "mode": "direto", "fps": a.fps, "alert_unknown": False}
    stop = threading.Event()
    measuring = threading.Event()
    decoded = defaultdict(int)
    e2e = defaultdict(list)
    errors = defaultdict(int)
    resolution = {}

    # latência ponta a ponta: envolve o _process para medir decodificação → fim da análise
    orig = p._process

    def timed(st, ts, frame, people):
        orig(st, ts, frame, people)
        if measuring.is_set():
            e2e[st.camera_id].append((time.time() - ts) * 1000)

    p._process = timed

    from app.video import FFmpegReader

    def reader(cid: int, url: str):
        # mesmo leitor do sistema em produção (FFmpeg por pipe, uma conexão por câmera)
        while not stop.is_set():
            rd = FFmpegReader(url)
            if not rd.open():
                errors[cid] += 1
                time.sleep(1)
                continue
            while not stop.is_set():
                frame = rd.read()
                if frame is None:
                    errors[cid] += 1
                    break
                resolution[cid] = frame.shape[1::-1]
                if measuring.is_set():
                    decoded[cid] += 1
                p.submit(cid, f"Câmera {cid}", frame, [], cfg)
            rd.close()
            if not stop.is_set():
                time.sleep(1)

    urls = [a.rtsp.replace("{n}", str(i)) for i in range(1, a.cameras + 1)]
    threads = [threading.Thread(target=reader, args=(i + 1, u), daemon=True) for i, u in enumerate(urls)]
    for t in threads:
        t.start()
    proc = psutil.Process()
    print(f"aquecendo {a.aquecimento}s com {a.cameras} câmeras…", flush=True)
    time.sleep(a.aquecimento)
    for st in p.states.values():
        st.lat.clear()
        st.done_ts.clear()
        st.stats.clear()
    proc.cpu_percent(None)
    psutil.cpu_percent(None)
    measuring.set()
    t0 = time.time()
    cpu_samples, ram_samples, sys_cpu, gpu_samples = [], [], [], []
    from app.face import hardware

    while time.time() - t0 < a.segundos:
        time.sleep(2)
        cpu_samples.append(proc.cpu_percent(None) / (os.cpu_count() or 1))
        sys_cpu.append(psutil.cpu_percent(None))
        ram_samples.append(proc.memory_info().rss / 1048576)
        gu = hardware.gpu_usage()
        if gu:
            gpu_samples.append(gu)
    dur = time.time() - t0
    measuring.clear()
    stop.set()
    lat_all = [x for st in p.states.values() for x in st.lat]
    e2e_all = [x for v in e2e.values() for x in v]
    per_cam = []
    for cid in range(1, a.cameras + 1):
        st = p.states.get(cid)
        an = st.stats["analyzed"] if st else 0
        per_cam.append({"camera": cid, "resolucao": list(resolution.get(cid, (0, 0))),
                        "fps_decodificado": round(decoded[cid] / dur, 2), "fps_analise": round(an / dur, 2),
                        "descartados": st.stats["dropped"] if st else 0, "atrasados": st.stats["late"] if st else 0,
                        "rostos": st.stats["faces"] if st else 0, "lat_p50": pct(list(st.lat) if st else [], 50),
                        "lat_p95": pct(list(st.lat) if st else [], 95), "e2e_p95": pct(e2e[cid], 95),
                        "erros_leitura": errors[cid]})
    gpu = None
    if gpu_samples:
        n = len(gpu_samples[0])
        gpu = [{"nome": gpu_samples[0][i]["name"],
                "uso_medio": round(float(np.mean([(x[i]["util"] or 0) for x in gpu_samples if len(x) > i])), 1),
                "vram_max_mb": max((x[i]["mem_used_mb"] or 0) for x in gpu_samples if len(x) > i)} for i in range(n)]
    ch = service.choice
    res = {
        "data": time.strftime("%Y-%m-%d %H:%M"), "duracao_s": round(dur, 1), "cameras": a.cameras,
        "fps_alvo_por_camera": a.fps, "galeria": a.galeria,
        "hardware": {"cpu": platform.processor() or hardware.inventory()["cpu"], "nucleos": os.cpu_count(),
                     "ram_gb": round(psutil.virtual_memory().total / 2 ** 30, 1), "so": platform.platform(),
                     "backend": ch.backend, "provedor": ch.provider},
        "modelos": {"detector": ajustes.get()["detector"], "reconhecimento": ajustes.get()["recognizer"]},
        "total": {"fps_analise": round(sum(c["fps_analise"] for c in per_cam), 1),
                  "fps_decodificado": round(sum(c["fps_decodificado"] for c in per_cam), 1),
                  "cameras_no_alvo": sum(1 for c in per_cam if c["fps_analise"] >= a.fps * 0.9),
                  "lat_p50": pct(lat_all, 50), "lat_p95": pct(lat_all, 95), "lat_p99": pct(lat_all, 99),
                  "e2e_p50": pct(e2e_all, 50), "e2e_p95": pct(e2e_all, 95), "e2e_p99": pct(e2e_all, 99),
                  "descartados": sum(c["descartados"] for c in per_cam),
                  "cpu_processo_medio": round(float(np.mean(cpu_samples)), 1),
                  "cpu_sistema_medio": round(float(np.mean(sys_cpu)), 1), "cpu_sistema_max": round(max(sys_cpu), 1),
                  "ram_mb_max": round(max(ram_samples)), "gpu": gpu, "eventos_simulados": sum(writes.values())},
        "por_camera": per_cam,
    }
    out = Path(a.saida)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M")
    (out / f"benchmark_{a.cameras}cam_{ch.backend}_{stamp}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    md = report(res)
    (out / f"benchmark_{a.cameras}cam_{ch.backend}_{stamp}.md").write_text(md)
    print(md)
    p.stop()


def report(r: dict) -> str:
    t, h = r["total"], r["hardware"]
    lines = [f"# Benchmark Vision Face — {r['cameras']} câmeras ({h['backend']})", "",
             f"- Data: {r['data']} · duração medida: {r['duracao_s']} s (após aquecimento)",
             f"- Hardware: {h['cpu']} · {h['nucleos']} núcleos · {h['ram_gb']} GB RAM · {h['so']}",
             f"- Backend: **{h['backend']}** ({h['provedor']})",
             f"- Modelos: {r['modelos']['detector']} + {r['modelos']['reconhecimento']} · galeria de {r['galeria']} assinaturas",
             f"- Alvo: {r['fps_alvo_por_camera']} análises/s por câmera", "",
             "| Métrica | Valor |", "|---|---|",
             f"| Câmeras no alvo (≥ 90% do FPS pedido) | {t['cameras_no_alvo']} de {r['cameras']} |",
             f"| Análises por segundo (total) | {t['fps_analise']} |",
             f"| Quadros decodificados por segundo (total) | {t['fps_decodificado']} |",
             f"| Latência de processamento P50 / P95 / P99 | {t['lat_p50']} / {t['lat_p95']} / {t['lat_p99']} ms |",
             f"| Latência ponta a ponta P50 / P95 / P99 | {t['e2e_p50']} / {t['e2e_p95']} / {t['e2e_p99']} ms |",
             f"| Quadros descartados pela fila (backpressure) | {t['descartados']} |",
             f"| CPU do sistema (média / máx.) | {t['cpu_sistema_medio']}% / {t['cpu_sistema_max']}% |",
             f"| RAM do processo (máx.) | {t['ram_mb_max']} MB |",
             f"| GPU | {', '.join(f'{g['nome']}: {g['uso_medio']}% · {g['vram_max_mb']} MB' for g in t['gpu']) if t['gpu'] else 'não usada'} |",
             "", "## Por câmera", "", "| Câm. | Resolução | FPS decod. | FPS análise | Lat. P50 | Lat. P95 | Ponta a ponta P95 | Descart. | Erros |",
             "|---|---|---|---|---|---|---|---|---|"]
    for c in r["por_camera"]:
        lines.append(f"| {c['camera']} | {c['resolucao'][0]}×{c['resolucao'][1]} | {c['fps_decodificado']} | {c['fps_analise']} | "
                     f"{c['lat_p50']} | {c['lat_p95']} | {c['e2e_p95']} | {c['descartados']} | {c['erros_leitura']} |")
    lines += ["", "Latência de processamento: detecção + qualidade + alinhamento + assinatura + busca de um quadro.",
              "Ponta a ponta: do quadro decodificado até a análise concluída (inclui a espera na fila).",
              "Descartes são esperados: cada câmera envia ~25 quadros/s e só o mais recente é analisado no FPS pedido."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
