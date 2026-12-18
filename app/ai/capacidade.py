"""Medição da capacidade real da IA neste computador (botão "Medir capacidade" no Desempenho da IA).

Não presume quanto a placa de vídeo aguenta: cria as mesmas sessões do detector (mesmo modelo, mesmas
placas, mesmo número de sessões em paralelo) e mede, para cada tamanho de lote, quantas imagens por
segundo saem, o tempo de cada lote e a memória de vídeo usada por sessão. O resultado:

* vira o ponto de partida do distribuidor de carga (app/ai/agenda.py) antes de haver carga ao vivo;
* dimensiona o servidor: "até N câmeras a X análises por segundo";
* fica guardado em DATA_DIR/ia_capacidade.json, por modelo, acelerador e placas.

A medição roda no processo de IA (app/ai/trabalhador.py, função "capacidade.medir") quando ele está
ligado, para medir exatamente onde as análises rodam. Com câmeras analisando ao mesmo tempo o resultado
sai menor que a capacidade livre; isso fica registrado junto da medição.
"""
from __future__ import annotations

import json
import logging
import statistics
import threading
import time
from pathlib import Path

import numpy as np

from .. import config

log = logging.getLogger("vms.ai")

FILE = config.DATA_DIR / "ia_capacidade.json"
LOTES = (1, 2, 4, 8)
_lock = threading.Lock()        # uma medição por vez
_file_lock = threading.Lock()
_rodando = {"desde": 0.0}


class MedicaoEmAndamento(RuntimeError):
    pass


# ------------------------------------------------------------------ medição (roda onde as sessões ficam)
def _vram() -> dict[int, float]:
    """Memória de vídeo em uso por placa, com o número que o acelerador usa."""
    from .runtime import providers

    if providers()[0] == "DmlExecutionProvider":
        from .. import dxgi

        dxgi._pdh.cache = (0.0, {})  # leitura nova
        found = dxgi.adapters_with_usage()
        if any(a["mem_used_mb"] is not None for a in found):
            return {a["index"]: a["mem_used_mb"] or 0.0 for a in found}
    from ..face.hardware import gpu_usage
    from ..face import hardware

    hardware._gpu_cache = (0.0, [])  # leitura nova (sem o cache de 5 s)
    return {g["index"]: g["mem_used_mb"] or 0.0 for g in gpu_usage()}


def medir_aqui(model_file: str, devices: list, workers: int, threads: int,
               lotes: tuple = LOTES, segundos: float = 2.0) -> dict:
    """Cria as sessões e mede. devices vazio (ou [None]) = processador."""
    from .engine import make_runner
    from .runtime import batch_variant, session

    lote_file = batch_variant(model_file)
    batched = lote_file is not None
    mf = lote_file or model_file
    devices = list(devices) or [None]
    antes = _vram()
    t0 = time.monotonic()
    sessoes = [session(mf, devices[i % len(devices)], threads) for i in range(workers)]
    carga_s = time.monotonic() - t0
    depois = _vram()
    try:
        provider = sessoes[0].get_providers()[0]
        inp = sessoes[0].get_inputs()[0]
        size = int(inp.shape[2])
        run = make_runner("first", float32=True)
        rng = np.random.default_rng(1)
        resultados = []
        for b in (lotes if batched else (1,)):
            blob = rng.integers(0, 255, (b, 3, size, size), dtype=np.uint8)
            for s in sessoes:   # aquecimento: a primeira execução de cada formato é bem mais lenta
                run(s, blob)
            tempos: list[float] = []
            feitos = [0]
            tl = threading.Lock()
            fim = time.monotonic() + segundos

            def laço(s):
                while time.monotonic() < fim:
                    a = time.monotonic()
                    run(s, blob)
                    d = time.monotonic() - a
                    with tl:
                        tempos.append(d)
                        feitos[0] += b

            ini = time.monotonic()
            ths = [threading.Thread(target=laço, args=(s,), daemon=True) for s in sessoes]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            dur = time.monotonic() - ini
            tempos.sort()
            resultados.append({
                "lote": b,
                "imagens_s": round(feitos[0] / dur, 1),
                "ms_lote": round(statistics.median(tempos) * 1000, 1),
                "ms_lote_p95": round(tempos[min(len(tempos) - 1, int(len(tempos) * 0.95))] * 1000, 1),
            })
        # Tempo de uma imagem sozinha numa sessão livre (o menor atraso possível de uma análise)
        um = rng.integers(0, 255, (1, 3, size, size), dtype=np.uint8)
        lat = []
        for _ in range(5):
            a = time.monotonic()
            run(sessoes[0], um)
            lat.append(time.monotonic() - a)
        por_placa: dict = {}
        for d in devices:
            if d is None:
                continue
            n = sum(1 for i in range(workers) if devices[i % len(devices)] == d)
            usado = max(0.0, depois.get(d, 0.0) - antes.get(d, 0.0))
            por_placa[str(d)] = {"sessoes": n, "vram_mb": round(usado), "vram_por_sessao_mb": round(usado / n) if n else 0}
        melhor = max(resultados, key=lambda r: r["imagens_s"])
        return {
            "modelo": model_file, "modelo_lote": batched, "provider": provider,
            "placas": [d for d in devices if d is not None], "sessoes": workers, "threads": threads,
            "entrada": size, "carregar_s": round(carga_s, 1), "lotes": resultados,
            "melhor_lote": melhor["lote"], "capacidade": melhor["imagens_s"],
            "ms_uma_imagem": round(statistics.median(lat) * 1000, 1), "por_placa": por_placa,
        }
    finally:
        del sessoes


def remoto_medir(params: dict) -> dict:
    """Chamado pelo servidor dentro do processo de IA (só parâmetros conferidos)."""
    model = str(params.get("model_file", ""))
    if Path(model).name != model or not model.endswith(".onnx") or not (config.MODELS_DIR / model).exists():
        raise ValueError("modelo inválido para a medição")
    devices = [None if d is None else int(d) for d in params.get("devices") or []][:8]
    workers = min(16, max(1, int(params.get("workers", 1))))
    threads = min(64, max(1, int(params.get("threads", 1))))
    segundos = min(10.0, max(0.5, float(params.get("segundos", 2.0))))
    lotes = tuple(b for b in (int(x) for x in params.get("lotes") or LOTES) if 1 <= b <= 32) or (1,)
    return medir_aqui(model, devices, workers, threads, lotes, segundos)


# ------------------------------------------------------------------ servidor: pedir, guardar e consultar
def _chave(model: str, provider: str, placas: list) -> str:
    return f"{model}|{provider}|{','.join(str(p) for p in placas) or 'cpu'}"


def _ler() -> dict:
    with _file_lock:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def _gravar(data: dict):
    with _file_lock:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(FILE)


def medir(cameras_ativas: int = 0, uso_antes: float = 0.0, segundos: float = 2.0) -> dict:
    """Mede a capacidade do detector como ele está configurado agora e guarda o resultado."""
    from .. import desempenho
    from .runtime import plan

    if not _lock.acquire(blocking=False):
        raise MedicaoEmAndamento("Já existe uma medição em andamento")
    try:
        _rodando["desde"] = time.time()
        p = plan()
        params = {"model_file": desempenho.detector_model(), "devices": p.devices or [None],
                  "workers": p.workers, "threads": p.threads, "segundos": segundos,
                  "lotes": [b for b in LOTES if b <= max(1, p.max_batch)]}
        from . import processo

        if processo.externo():
            r = processo.call("capacidade.medir", params, timeout=600)
        else:
            r = remoto_medir(params)
        r |= {"quando": time.time(), "cameras_ativas": int(cameras_ativas), "uso_antes": round(float(uso_antes), 3),
              "acelerador": r.get("acelerador") or p.accelerator}   # IA remota: o acelerador do servidor de IA
        data = _ler()
        data.setdefault("medicoes", {})[_chave(r["modelo"], r["provider"], r["placas"])] = r
        data["ultima"] = r
        _gravar(data)
        log.info("capacidade medida: %s em %s, %d sessão(ões): %.1f imagens/s (lote %d)", r["modelo"],
                 r["provider"], r["sessoes"], r["capacidade"], r["melhor_lote"])
        return r
    finally:
        _rodando["desde"] = 0.0
        _lock.release()


def em_andamento() -> float:
    return _rodando["desde"]


def ultima() -> dict | None:
    return _ler().get("ultima")


def para(model: str, provider: str, placas: list) -> dict | None:
    return _ler().get("medicoes", {}).get(_chave(model, provider, placas))


def capacidade_atual() -> float:
    """Capacidade medida para o detector como está configurado agora (0 = nunca medida)."""
    from ..analytics import AIService

    d = AIService._detector
    if d is None:
        return 0.0
    m = para(d.model_file, d.provider, d.plan.devices)
    return float(m["capacidade"]) if m else 0.0


def dimensionar(capacidade: float, carga_max: float, razao: float, ritmos=(1, 2, 5, 10)) -> list[dict]:
    """Quantas câmeras cabem em cada ritmo de análise (com e sem a economia por movimento atual)."""
    out = []
    for f in ritmos:
        sem = int(capacidade * carga_max // f) if capacidade else 0
        com = int(capacidade * carga_max // (f * razao)) if capacidade and 0 < razao < 1 else sem
        out.append({"fps": f, "cameras": sem, "cameras_com_economia": com})
    return out
