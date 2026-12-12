#!/usr/bin/env python3
"""Avaliação de precisão do Vision Face: FAR, FRR, EER, curva ROC e limiar sugerido.

Uso com um conjunto rotulado e AUTORIZADO (uma pasta por pessoa, fotos dentro):
    python scripts/face_avaliacao.py pasta --base conjunto/ --saida relatorio.md
    (opcional: --grupos grupos.csv com "pessoa;grupo" para medir cada grupo demográfico separadamente)

Uso preliminar com vídeo (sem rótulos: cada rastro contínuo de rosto vira uma "identidade"):
    python scripts/face_avaliacao.py video testdata/face-demographics-walking.mp4 --saida relatorio.md
    Atenção: no modo vídeo a mesma pessoa pode gerar dois rastros e pares genuínos vêm do mesmo trecho
    de vídeo, então o resultado é otimista. Serve para conferir o funcionamento e uma ordem de grandeza,
    NUNCA para aprovar o módulo. A aprovação exige o modo pasta, com dados representativos do local.

Definições:
- FAR (taxa de falsa aceitação): pares de pessoas DIFERENTES com similaridade >= limiar;
- FRR (taxa de falsa rejeição): pares da MESMA pessoa com similaridade < limiar;
- EER: ponto em que FAR = FRR.
"""
from __future__ import annotations

import os

import argparse
import csv
import itertools
import json
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.face import modelos  # noqa: E402
from app.face.ajustes import DEFAULTS  # noqa: E402
from app.face.deteccao import ADAPTERS  # noqa: E402
from app.face.qualidade import align, assess  # noqa: E402
from app.face.reconhecimento import Embedder  # noqa: E402


def _session(path: str):
    return lambda i: ort.InferenceSession(path, providers=["CPUExecutionProvider"])


class Pipe:
    def __init__(self, detector: str, recognizer: str, models_dir: Path):
        dspec = modelos.CATALOG.get(detector) or {"family": "yunet"}
        rspec = modelos.CATALOG.get(recognizer) or {"pre": modelos.PRE_ARCFACE, "version": ""}
        self.det = ADAPTERS[dspec["family"]](detector, _session(str(models_dir / detector)), 1)
        self.emb = Embedder(recognizer, rspec, _session(str(models_dir / recognizer)), 1)
        self.limits = DEFAULTS["quality"]

    def faces(self, img, quality=True):
        out = []
        for f in self.det.detect(img, 0.6):
            al, err = align(img, f.landmarks)
            q = assess(f.box, f.landmarks, f.score, al, err, self.limits)
            if quality and not q.ok:
                continue
            out.append((f, self.emb.embed(al), q))
        return out


def from_folder(pipe: Pipe, base: Path) -> tuple[dict[str, list[np.ndarray]], dict]:
    ids: dict[str, list[np.ndarray]] = {}
    info = {"imagens": 0, "sem_rosto_ou_reprovadas": 0}
    for person in sorted(p for p in base.iterdir() if p.is_dir()):
        for f in sorted(person.iterdir()):
            img = cv2.imread(str(f))
            if img is None:
                continue
            info["imagens"] += 1
            found = pipe.faces(img)
            if not found:
                info["sem_rosto_ou_reprovadas"] += 1
                continue
            best = max(found, key=lambda x: (x[0].box[2] - x[0].box[0]))
            ids.setdefault(person.name, []).append(best[1])
    return ids, info


def from_video(pipe: Pipe, videos: list[str], step: int = 2):
    """Rastros de rosto como identidades. Pares de pessoas diferentes: só rastros vistos JUNTOS no mesmo
    quadro (assim é certo que são pessoas distintas, mesmo que a mesma pessoa gere dois rastros)."""
    ids: dict[str, list[np.ndarray]] = {}
    together: set[tuple[str, str]] = set()
    info = {"quadros": 0, "rastros": 0}
    tid = 0
    for v in videos:
        cap = cv2.VideoCapture(v)
        tracks: list[dict] = []
        n = 0
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            n += 1
            if n % step:
                continue
            info["quadros"] += 1
            for t in tracks:
                t["miss"] += 1
            seen_now = []
            for f, e, _q in pipe.faces(fr):
                c = (f.box[:2] + f.box[2:]) / 2
                w = f.box[2] - f.box[0]
                best = None
                for t in tracks:
                    if t["miss"] <= 3 and np.linalg.norm(c - t["c"]) < 0.6 * max(w, t["w"]):
                        best = t
                        break
                if best is None:
                    tid += 1
                    best = {"id": f"{Path(v).stem}#{tid}", "c": c, "w": w, "miss": 0}
                    tracks.append(best)
                best.update(c=c, w=w, miss=0)
                ids.setdefault(best["id"], []).append(e)
                seen_now.append(best["id"])
            for a_, b_ in itertools.combinations(sorted(set(seen_now)), 2):
                together.add((a_, b_))
            tracks = [t for t in tracks if t["miss"] <= 3]
    ids = {k: v for k, v in ids.items() if len(v) >= 3}
    info["rastros"] = len(ids)
    info["pares_de_rastros_simultaneos"] = sum(1 for a_, b_ in together if a_ in ids and b_ in ids)
    return ids, info, together


def pairs(ids: dict[str, list[np.ndarray]], max_pairs: int = 200_000, seed: int = 7, impostors=None,
          min_gap: int = 0):
    """impostors: pares de identidades permitidos como "pessoas diferentes" (None = todos).
    min_gap: distância mínima entre as amostras de um par genuíno (evita quadros quase idênticos)."""
    rng = random.Random(seed)
    gen, imp = [], []
    for k, vs in ids.items():
        for a, b in itertools.combinations(range(len(vs)), 2):
            if b - a >= min_gap:
                gen.append(float(vs[a] @ vs[b]))
    keys = list(ids)
    for a, b in itertools.combinations(range(len(keys)), 2):
        if impostors is not None and tuple(sorted((keys[a], keys[b]))) not in impostors:
            continue
        va, vb = ids[keys[a]], ids[keys[b]]
        n = len(va) * len(vb)
        if impostors is not None:
            imp += [float(x @ y) for x in va for y in vb]
            continue
        for _ in range(min(20, n)):
            imp.append(float(rng.choice(va) @ rng.choice(vb)))
    rng.shuffle(gen)
    rng.shuffle(imp)
    return np.array(gen[:max_pairs]), np.array(imp[:max_pairs])


def metrics(gen: np.ndarray, imp: np.ndarray) -> dict:
    ths = np.round(np.arange(0.10, 0.951, 0.01), 2)
    far = np.array([(imp >= t).mean() if len(imp) else 0 for t in ths])
    frr = np.array([(gen < t).mean() if len(gen) else 0 for t in ths])
    i = int(np.argmin(np.abs(far - frr)))
    # AUC pela regra do trapézio sobre a curva ROC (TAR x FAR)
    # AUC = probabilidade de um par genuíno ter similaridade maior que um par de impostores
    if len(gen) and len(imp):
        allv = np.concatenate([gen, imp])
        ranks = allv.argsort().argsort() + 1
        auc = float((ranks[:len(gen)].sum() - len(gen) * (len(gen) + 1) / 2) / (len(gen) * len(imp)))
    else:
        auc = 0.0
    at = {}
    for target in (0.01, 0.001):
        ok = np.where(far <= target)[0]
        if len(ok):
            j = int(ok[0])
            at[str(target)] = {"limiar": float(ths[j]), "FRR": float(frr[j])}
    return {"pares_genuinos": int(len(gen)), "pares_impostores": int(len(imp)), "EER": float((far[i] + frr[i]) / 2),
            "limiar_EER": float(ths[i]), "AUC": round(auc, 4), "FAR_alvo": at,
            "roc": [{"limiar": float(t), "FAR": float(a), "FRR": float(r)} for t, a, r in zip(ths, far, frr)]}


def report(res: dict, out: Path):
    lines = [f"# Avaliação Vision Face — {res['modo']}", "", f"Gerado em {time.strftime('%d/%m/%Y %H:%M')}.",
             f"Detector: `{res['detector']}` · Reconhecimento: `{res['recognizer']}`", ""]
    if res["modo"] == "video":
        lines += ["> **Avaliação preliminar sem rótulos**: rastros de vídeo como identidades; pares de pessoas diferentes",
                  "> só entre rostos vistos juntos no mesmo quadro. Amostra pequena e de um único local:",
                  "> não serve para aprovar o módulo. Use o modo pasta com um conjunto autorizado e representativo.", ""]
    lines += ["| Grupo | Pares genuínos | Pares impostores | EER | Limiar no EER | AUC | Limiar p/ FAR 1% (FRR) | Limiar p/ FAR 0,1% (FRR) |",
              "|---|---|---|---|---|---|---|---|"]
    for g, m in res["grupos"].items():
        f1 = m["FAR_alvo"].get("0.01")
        f2 = m["FAR_alvo"].get("0.001")
        lines.append(f"| {g} | {m['pares_genuinos']} | {m['pares_impostores']} | {m['EER']:.2%} | {m['limiar_EER']:.2f} | "
                     f"{m['AUC']:.4f} | {f'{f1['limiar']:.2f} ({f1['FRR']:.1%})' if f1 else '—'} | "
                     f"{f'{f2['limiar']:.2f} ({f2['FRR']:.1%})' if f2 else '—'} |")
    lines += ["", "## Curva (todos)", "", "| Limiar | FAR | FRR |", "|---|---|---|"]
    for p in res["grupos"]["todos"]["roc"][::5]:
        lines.append(f"| {p['limiar']:.2f} | {p['FAR']:.3%} | {p['FRR']:.2%} |")
    lines += ["", "Dados de entrada: " + json.dumps(res["entrada"], ensure_ascii=False)]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modo", choices=["pasta", "video"])
    ap.add_argument("videos", nargs="*")
    ap.add_argument("--base", type=Path)
    ap.add_argument("--grupos", type=Path, help="CSV pessoa;grupo (modo pasta)")
    ap.add_argument("--detector", default=modelos.DEFAULT_DETECTOR)
    ap.add_argument("--recognizer", default=modelos.DEFAULT_RECOGNIZER)
    ap.add_argument("--modelos", type=Path, default=ROOT / "models")
    ap.add_argument("--saida", type=Path, default=Path("avaliacao_face.md"))
    a = ap.parse_args()
    pipe = Pipe(a.detector, a.recognizer, a.modelos)
    if a.modo == "pasta":
        if not a.base:
            ap.error("--base é obrigatório no modo pasta")
        ids, info = from_folder(pipe, a.base)
        together, gap = None, 0
    else:
        ids, info, together = from_video(pipe, a.videos)
        gap = 5
    groups = {"todos": ids}
    if a.grupos and a.grupos.exists():
        by: dict[str, dict] = {}
        for row in csv.reader(a.grupos.open(encoding="utf-8"), delimiter=";"):
            if len(row) >= 2 and row[0] in ids:
                by.setdefault(row[1], {})[row[0]] = ids[row[0]]
        groups.update(by)
    res = {"modo": a.modo, "detector": a.detector, "recognizer": a.recognizer, "entrada": info,
           "grupos": {g: metrics(*pairs(v, impostors=together, min_gap=gap)) for g, v in groups.items()}}
    report(res, a.saida)
    a.saida.with_suffix(".json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    m = res["grupos"]["todos"]
    print(f"{a.recognizer}: EER {m['EER']:.2%} no limiar {m['limiar_EER']:.2f}; AUC {m['AUC']:.4f}; "
          f"FAR 1%: {m['FAR_alvo'].get('0.01')}; FAR 0,1%: {m['FAR_alvo'].get('0.001')} — {info}")


if __name__ == "__main__":
    main()
