"""Gera versões dos detectores YOLOX que aceitam várias imagens por chamada (lote).

Os arquivos oficiais do YOLOX têm o tamanho do lote fixo em 1. Aqui o primeiro eixo da entrada e
da saída passa a ser variável, e as três operações Reshape do final copiam o lote da entrada
(valor 0 no ONNX) em vez de usar 1. Os pesos não mudam: o resultado de cada imagem é idêntico.

Uso: python scripts/modelo_em_lote.py   (precisa do pacote "onnx" apenas na montagem)
"""
from __future__ import annotations

import sys
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "models"


def convert(src: Path, dst: Path) -> None:
    import onnx
    from onnx import numpy_helper

    m = onnx.load(str(src))
    inits = {i.name: i for i in m.graph.initializer}
    changed = 0
    for n in m.graph.node:
        if n.op_type == "Reshape" and n.input[1] in inits:
            shape = numpy_helper.to_array(inits[n.input[1]]).copy()
            if shape[0] == 1:
                shape[0] = 0
                inits[n.input[1]].CopyFrom(numpy_helper.from_array(shape, n.input[1]))
                changed += 1
    if not changed:
        raise RuntimeError(f"{src.name}: formato inesperado (nenhum Reshape com lote 1)")
    for v in list(m.graph.input) + list(m.graph.output):
        v.type.tensor_type.shape.dim[0].dim_param = "lote"
    del m.graph.value_info[:]
    onnx.checker.check_model(m)
    tmp = dst.with_suffix(".tmp")
    onnx.save(m, str(tmp))
    tmp.replace(dst)


def check(src: Path, dst: Path) -> float:
    """Diferença máxima entre o modelo original (uma imagem por vez) e o de lote."""
    import numpy as np
    import os as _os
    _os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador
    import onnxruntime as ort

    a = ort.InferenceSession(str(src), providers=["CPUExecutionProvider"])
    b = ort.InferenceSession(str(dst), providers=["CPUExecutionProvider"])
    size = a.get_inputs()[0].shape[2]
    x = (np.random.default_rng(1).random((2, 3, size, size)) * 255).astype(np.float32)
    ref = np.concatenate([a.run(None, {"images": x[i:i + 1]})[0] for i in range(2)])
    return float(np.abs(b.run(None, {"images": x})[0] - ref).max())


def main() -> int:
    try:
        import onnx  # noqa: F401
    except ImportError:
        print("aviso: pacote onnx ausente; o sistema usará os modelos sem lote (mais lento na placa de vídeo)")
        return 0
    for name in ("yolox_s", "yolox_tiny"):
        src, dst = MODELS / f"{name}.onnx", MODELS / f"{name}_lote.onnx"
        if not src.exists():
            continue
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            print(f"ok  {dst.name}")
            continue
        convert(src, dst)
        diff = check(src, dst)
        if diff > 1e-3:
            dst.unlink()
            raise SystemExit(f"{dst.name}: resultado diferente do original ({diff})")
        print(f"gerado {dst.name} (diferença {diff:.1e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
