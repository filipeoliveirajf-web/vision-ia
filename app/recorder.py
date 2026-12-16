"""Gravação contínua com FFmpeg, copiando o vídeo da câmera sem recodificar (uso mínimo de CPU)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config, db
from .winjob import kill_on_close_job

log = logging.getLogger("vms.recorder")
# No Windows, evita abrir uma janela de console para cada FFmpeg
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


_assign_to_job = kill_on_close_job()


def timeout_args(url: str) -> list[str]:
    """Tempo sem resposta da câmera até o FFmpeg desistir (VMS_CAMERA_TIMEOUT_S), em microssegundos."""
    us = str(int(config.CAMERA_TIMEOUT_S * 1_000_000))
    if url.startswith("rtsp"):
        return ["-rtsp_transport", "tcp", "-timeout", us]
    if url.startswith(("http", "rtmp")):
        return ["-rw_timeout", us]
    return []


def _ffmpeg_input_args(url: str) -> list[str]:
    args = ["-hide_banner", "-loglevel", "error"]
    if url.startswith(("rtsp", "http", "rtmp")):
        args += timeout_args(url)
    else:  # arquivo local (útil para demonstrações)
        args += ["-re", "-stream_loop", "-1"]
    return args + ["-fflags", "+genpts", "-i", url]


# Último (fim, tamanho) gravado no banco de cada segmento recente: só o que mudou volta ao banco
# (antes, a cada 30 s, todos os arquivos de hoje e de ontem de todas as câmeras eram regravados).
_indexed: dict[int, dict[str, tuple[float, int]]] = {}


def _index_cam_dir(cam_dir, full: bool = False):
    recent = {datetime.now().strftime("%Y%m%d"), datetime.fromtimestamp(time.time() - 86400).strftime("%Y%m%d")}
    cam_id = int(cam_dir.name)
    known = _indexed.setdefault(cam_id, {})
    current: dict[str, tuple[float, int]] = {}
    rows = []
    for day in (d for d in cam_dir.iterdir() if d.is_dir() and (full or d.name in recent)):
        files = []
        for f in day.glob("*.mp4"):
            try:
                files.append((datetime.strptime(f.parent.name + f.stem, "%Y%m%d%H%M%S").timestamp(), f, f.stat()))
            except (ValueError, FileNotFoundError):
                continue
        files.sort(key=lambda x: x[0])
        for i, (start, f, st) in enumerate(files):
            rel = f.relative_to(config.RECORDINGS_DIR).as_posix()
            sig = (st.st_mtime, st.st_size)
            if day.name in recent:
                current[rel] = sig
            if full or known.get(rel) != sig:
                nxt = files[i + 1][0] if i + 1 < len(files) else None
                rows.append((cam_id, rel, start, segment_end(start, st.st_mtime, nxt), st.st_size))
    _indexed[cam_id] = current   # o que saiu de "hoje/ontem" deixa de ocupar memória
    if rows:
        with db.transaction() as c:
            c.executemany(
                """INSERT INTO recordings (camera_id, path, start_ts, end_ts, size) VALUES (?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET end_ts=excluded.end_ts, size=excluded.size""", rows)


def segment_end(start: float, mtime: float, next_start: float | None = None) -> float:
    """Fim de um trecho gravado: a data de modificação do arquivo, limitada ao que o gravador produz.

    A data de modificação deixa de ser o fim real quando a pasta de gravações é copiada para outro disco
    sem preservar as datas (ou o relógio do computador mudou): um trecho de 5 minutos passaria a "durar"
    horas na linha do tempo e um pedido de imagem nesse intervalo cairia depois do fim do arquivo. O
    trecho nunca passa do início do seguinte nem do dobro do tamanho configurado.
    """
    end = min(max(mtime, start), start + 2 * config.SEGMENT_SECONDS)
    if next_start is not None and next_start > start:
        end = min(end, next_start)
    return end


def index_recordings(full: bool = False):
    """Registra no banco os segmentos gravados (início, fim e tamanho).

    Normalmente só olha as pastas de hoje e de ontem (as outras não mudam mais): com 100 câmeras e
    15 dias são centenas de milhares de arquivos. full=True confere tudo (ao iniciar o servidor).
    """
    for cam_dir in config.RECORDINGS_DIR.iterdir():
        if cam_dir.is_dir() and cam_dir.name.isdigit():
            _index_cam_dir(cam_dir, full)


_last_cam_index: dict[int, float] = {}


def index_camera(cam_id: int, min_interval: float = 5.0):
    """Atualiza o índice de uma câmera só (a linha do tempo precisa ver o trecho que acabou de começar)."""
    now = time.time()
    if now - _last_cam_index.get(cam_id, 0) < min_interval:
        return
    _last_cam_index[cam_id] = now
    d = config.RECORDINGS_DIR / str(cam_id)
    if d.is_dir():
        _index_cam_dir(d)


def min_free_bytes() -> int:
    if config.MIN_FREE_GB > 0:
        return int(config.MIN_FREE_GB * 1024 ** 3)
    total = shutil.disk_usage(config.RECORDINGS_DIR).total
    return int(min(50 * 1024 ** 3, max(2 * 1024 ** 3, total * 0.03)))


# Gravação marcada pelo operador (com "manter"): não é apagada pela limpeza por dias; no aperto de disco é a última a sair
PROTECTED_SQL = ("EXISTS (SELECT 1 FROM markers m WHERE m.keep = 1 AND m.camera_id = recordings.camera_id "
                 "AND m.ts BETWEEN recordings.start_ts - 60 AND COALESCE(recordings.end_ts, recordings.start_ts + 600) + 60)")


def _has_protected() -> bool:
    return bool(db.one("SELECT 1 AS x FROM markers WHERE keep = 1 LIMIT 1"))


# Último erro da manutenção (limpeza por espaço e por dias): o painel de serviços mostra e avisa. O laço continua
# vivo depois de um erro, então só o sinal de vida não basta.
last_error: dict = {}


def enforce_space():
    """Limite de espaço e disco quase cheio: apaga as gravações mais antigas (conferido a cada 30 s).

    Com muitas câmeras o disco enche rápido (100 câmeras a 4 Mbps = 3 GB a cada 2 minutos), então
    isso não pode esperar a limpeza por dias, que roda a cada 10 minutos.
    """
    limit = config.MAX_STORAGE_GB * 1024 ** 3 if config.MAX_STORAGE_GB > 0 else None
    total = (db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings") or {"s": 0})["s"]
    free = shutil.disk_usage(config.RECORDINGS_DIR).free
    need_free = min_free_bytes()
    over = (limit is not None and total > limit) or free < need_free
    if not over:
        return
    deleted = 0
    protect = _has_protected()
    while True:
        # protegidas por último (só se houver marcador com "manter"). Atenção: número no ORDER BY é o número da
        # coluna no SQLite ("ORDER BY 0" dava erro e a limpeza por espaço nunca rodava sem marcadores).
        order = f"{PROTECTED_SQL}, start_ts" if protect else "start_ts"
        batch = db.query(f"SELECT id, path, size FROM recordings ORDER BY {order} LIMIT 200")
        if not batch:
            break
        for rec in batch:
            if (limit is None or total <= limit * 0.95) and free >= need_free * 1.2:
                break
            _delete(rec)
            size = rec.get("size") or 0
            total -= size
            free += size
            deleted += 1
        else:
            continue
        break
    if deleted:
        log.info("espaço: %d gravações antigas apagadas (livre: %.1f GB)", deleted,
                 shutil.disk_usage(config.RECORDINGS_DIR).free / 1024 ** 3)


def enforce_retention():
    """Apaga gravações antigas (por dias)."""
    cutoff = time.time() - config.RETENTION_DAYS * 86400
    keep = f" AND NOT {PROTECTED_SQL}" if _has_protected() else ""
    for rec in db.query("SELECT id, path FROM recordings WHERE start_ts < ?" + keep, (cutoff,)):
        _delete(rec)
    enforce_space()
    # Remove pastas de dias vazias
    for d in config.RECORDINGS_DIR.glob("*/*"):
        if d.is_dir() and not any(d.iterdir()) and d.name < datetime.now().strftime("%Y%m%d"):
            shutil.rmtree(d, ignore_errors=True)
    # Registro diário de placas tem prazo próprio (VMS_PLATE_LOG_DAYS, padrão 365 dias)
    from . import plates_log
    plates_log.cleanup()
    from . import veiculos
    veiculos.cleanup()
    # Fotos de eventos seguem a mesma retenção
    cutoff_day = datetime.fromtimestamp(cutoff).strftime("%Y%m%d")
    for d in config.SNAPSHOTS_DIR.iterdir():
        if d.is_dir() and d.name < cutoff_day:
            shutil.rmtree(d, ignore_errors=True)


def _delete(rec: dict):
    try:
        (config.RECORDINGS_DIR / rec["path"]).unlink(missing_ok=True)
    except OSError as e:
        log.warning("falha ao apagar %s: %s", rec["path"], e)
    db.execute("DELETE FROM recordings WHERE id = ?", (rec["id"],))


def maintenance_loop(stop: threading.Event):
    last_retention = 0.0
    from . import servicos

    full = True  # na primeira volta confere todas as pastas (arquivos de antes de reiniciar)
    while not stop.is_set():
        servicos.beat("gravacao")
        try:
            index_recordings(full)
            from . import capturas

            capturas.flush()
            from . import atividade

            atividade.flush()
            full = False
            if time.time() - last_retention > 600:
                enforce_retention()
                last_retention = time.time()
            else:
                enforce_space()
            last_error.clear()
        except Exception as e:
            log.exception("erro na manutenção das gravações")
            last_error.update(ts=time.time(), erro=f"{type(e).__name__}: {e}"[:200])
        stop.wait(30)


def storage_info() -> dict:
    usage = shutil.disk_usage(config.RECORDINGS_DIR)
    used = (db.one("SELECT COALESCE(SUM(size),0) AS s FROM recordings") or {"s": 0})["s"]
    return {"recordings_bytes": used, "disk_total": usage.total, "disk_free": usage.free,
            "retention_days": config.RETENTION_DAYS, "max_storage_gb": config.MAX_STORAGE_GB,
            "min_free_bytes": min_free_bytes()}


def segment_path(rel: str) -> Path:
    p = (config.RECORDINGS_DIR / rel).resolve()
    if config.RECORDINGS_DIR.resolve() not in p.parents:
        raise ValueError("caminho inválido")
    return p
