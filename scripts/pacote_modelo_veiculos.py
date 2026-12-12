#!/usr/bin/env python3
"""Monta o pacote .zip que o Vision IA instala em Veículos → Administração → Modelos de IA.

Uso (marca/modelo):
  python scripts/pacote_modelo_veiculos.py vmmr --onnx modelo.onnx --labels classes.txt --id vmmr-br --nome "VMMR Brasil" \
      --versao 1.0 --licenca "CC BY-NC 4.0" --origem "https://..." --treinado-em "UFPR-VeSV" --tamanho 224 224 \
      --mean 0.485 0.456 0.406 --std 0.229 0.224 0.225 --saida logits --saida-zip vmmr-br-1.0.zip
  (classes.txt: uma linha por classe, na ordem das saídas da rede: "Marca|Modelo|Geração")

Uso (reidentificação):
  python scripts/pacote_modelo_veiculos.py reid --onnx reid.onnx --id reid-x --nome "Re-ID" --versao 1.0 --licenca MIT ...

O script confere se o .onnx abre e se o número de classes bate com a saída da rede, grava o SHA-256 no
manifest.json e monta o .zip. Respeite a licença do modelo e do conjunto de treino ao distribuí-lo.
"""
import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", choices=["vmmr", "reid"])
    ap.add_argument("--onnx", required=True)
    ap.add_argument("--labels", help="arquivo com uma classe por linha (vmmr)")
    ap.add_argument("--id", required=True)
    ap.add_argument("--nome", required=True)
    ap.add_argument("--versao", required=True)
    ap.add_argument("--licenca", required=True)
    ap.add_argument("--origem", default="")
    ap.add_argument("--treinado-em", default="")
    ap.add_argument("--tamanho", nargs=2, type=int, default=[224, 224], metavar=("ALTURA", "LARGURA"))
    ap.add_argument("--mean", nargs=3, type=float, default=[0.485, 0.456, 0.406])
    ap.add_argument("--std", nargs=3, type=float, default=[0.229, 0.224, 0.225])
    ap.add_argument("--escala", type=float, default=255.0)
    ap.add_argument("--saida", choices=["logits", "probs"], default="logits")
    ap.add_argument("--saida-zip", required=True)
    a = ap.parse_args()

    blob = Path(a.onnx).read_bytes()
    manifest = {"task": a.task, "id": a.id, "name": a.nome, "version": a.versao, "license": a.licenca,
                "source": a.origem, "trained_on": a.treinado_em, "sha256": hashlib.sha256(blob).hexdigest(),
                "input": {"size": a.tamanho, "mean": a.mean, "std": a.std, "scale": a.escala, "rgb": True, "layout": "NCHW"},
                "output": a.saida}
    if a.task == "vmmr":
        if not a.labels:
            sys.exit("--labels é obrigatório para vmmr")
        manifest["labels"] = [ln.strip() for ln in Path(a.labels).read_text(encoding="utf-8").splitlines() if ln.strip()]
    try:
        import numpy as np
        import os as _os
        _os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
        import onnxruntime as ort

        sess = ort.InferenceSession(a.onnx, providers=["CPUExecutionProvider"])
        h, w = a.tamanho
        out = sess.run(None, {sess.get_inputs()[0].name: np.zeros((1, 3, h, w), np.float32)})[0]
        print(f"Modelo abre; saída com {out.reshape(-1).shape[0]} valores")
        if a.task == "vmmr" and out.reshape(-1).shape[0] != len(manifest["labels"]):
            sys.exit(f"ERRO: a rede tem {out.reshape(-1).shape[0]} saídas e o arquivo lista {len(manifest['labels'])} classes")
    except ImportError:
        print("(onnxruntime ausente: pulando a conferência)")
    with zipfile.ZipFile(a.saida_zip, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("model.onnx", blob)
    print(f"Pacote criado: {a.saida_zip}  (SHA-256 do modelo {manifest['sha256'][:16]}…)")


if __name__ == "__main__":
    main()
