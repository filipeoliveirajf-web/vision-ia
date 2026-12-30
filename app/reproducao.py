"""Reprodução: busca inteligente nas gravações, imagens dos momentos e exportação de evidências.

- Busca: eventos realmente gravados no banco (rostos, placas, analíticos, alarmes) e a atividade registrada pela
  IA (movimento, pessoas, veículos), na câmera e no intervalo pedidos.
- Quadro: uma imagem JPG tirada da gravação no instante exato (miniaturas dos momentos e captura de evidência),
  sem guardar arquivo no servidor.
- Exportação: MP4 ou JPG de uma ou várias câmeras, opcionalmente com data, hora e câmera gravadas na imagem,
  com SHA-256 de cada arquivo e histórico de exportações.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import acesso, atividade, auditoria, compat, config, db, events
from .acesso import need, need_any
from .video import sem_senha

log = logging.getLogger("vms.reproducao")
router = APIRouter()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FONT = Path(__file__).parent / "assets" / "fonts" / "DejaVuSans-Bold.ttf"
EXPORT_DIR = config.DATA_DIR / "exports"
STAMP_DIR = config.DATA_DIR / "stamp"          # fonte + textos do carimbo (caminhos curtos, sem "C:")

TYPES = {
    "movimento": "Movimento", "pessoa": "Pessoa", "veiculo": "Veículo", "face": "Reconhecimento facial",
    "placa": "Leitura de placa", "analitico": "Analítico", "alarme": "Alarme",
}


# ====================================================================== utilidades
def _segment_at(cid: int, ts: float) -> dict | None:
    seg_len = config.SEGMENT_SECONDS
    return db.one("SELECT * FROM recordings WHERE camera_id = ? AND start_ts <= ? "
                  "AND COALESCE(end_ts, start_ts + ?) > ? ORDER BY start_ts DESC LIMIT 1", (cid, ts, seg_len, ts))


def _cam(cid: int) -> dict:
    cam = db.one("SELECT id, name FROM cameras WHERE id = ?", (cid,))
    if not cam:
        raise HTTPException(404, "Câmera não encontrada")
    return cam


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name or "").strip("._") or "camera"


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stamp_setup() -> Path:
    STAMP_DIR.mkdir(parents=True, exist_ok=True)
    font = STAMP_DIR / "fonte.ttf"
    if not font.exists() and FONT.exists():
        shutil.copyfile(FONT, font)
    return STAMP_DIR


def stamp_filter(camera_name: str, start_epoch: float, job: str) -> str:
    """Carimbo com data/hora (do relógio da gravação) e nome da câmera. Os arquivos ficam em STAMP_DIR e o FFmpeg
    roda com essa pasta como atual: nenhum caminho com "C:" ou aspas entra no filtro."""
    d = _stamp_setup()
    (d / f"{job}.txt").write_text(camera_name.replace("%", "%%"), encoding="utf-8")
    fmt = r"%d/%m/%Y %H\\\:%M\\\:%S"
    box = "fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=8"
    return (f"drawtext=fontfile=fonte.ttf:textfile={job}.txt:x=16:y=h-th-16:fontsize=h/28:{box},"
            f"drawtext=fontfile=fonte.ttf:text='%{{pts\\:localtime\\:{int(start_epoch)}\\:{fmt}}}':"
            f"x=16:y=16:fontsize=h/24:{box}")


def _cleanup_stamp(job: str):
    try:
        (STAMP_DIR / f"{job}.txt").unlink()
    except OSError:
        pass


# ====================================================================== busca inteligente
def _event_moments(ctx, cams: list[int], start: float, end: float, types: set[str]) -> list[dict]:
    conds = []
    if "face" in types:
        conds.append("category = 'face'")
    if "placa" in types:
        conds.append("category = 'lpr'")
    if "analitico" in types:
        conds.append("category IN ('seguranca', 'fluxo')")
    if "alarme" in types:
        conds.append("priority IN ('alta', 'critica')")
    if not conds:
        return []
    ev_sql, ev_args = acesso.event_scope(ctx)
    rows = db.query(f"SELECT id, ts, camera_id, type, title, snapshot, category, priority FROM events "
                    f"WHERE camera_id IN ({','.join('?' * len(cams))}) AND ts >= ? AND ts < ? "
                    f"AND ({' OR '.join(conds)}){ev_sql} ORDER BY ts LIMIT 1000",
                    (*cams, start, end, *ev_args))
    out = []
    for r in rows:
        if r["priority"] in ("alta", "critica") and "alarme" in types:
            kind = "alarme"
        elif r["category"] == "face":
            kind = "face"
        elif r["category"] == "lpr":
            kind = "placa"
        else:
            kind = "analitico"
        if kind not in types:                 # ex.: alarme de rosto quando só "face" foi pedido
            kind = "face" if r["category"] == "face" else "placa" if r["category"] == "lpr" else "analitico"
        out.append({"id": f"ev{r['id']}", "event_id": r["id"], "camera_id": r["camera_id"], "ts": r["ts"],
                    "end": r["ts"], "type": kind, "type_name": TYPES[kind], "title": r["title"],
                    "event_type": r["type"], "event_name": events.EVENT_TYPES.get(r["type"], r["type"]),
                    "snapshot": f"/media/snapshots/{r['snapshot']}" if r["snapshot"] else None})
    return out


def _activity_moments(cams: list[int], start: float, end: float, types: set[str]) -> list[dict]:
    out = []
    for kind in ("movimento", "pessoa", "veiculo"):
        if kind not in types:
            continue
        for cid in cams:
            for iv in atividade.intervals(cid, start, end, kind, limit=400):
                n = iv["peak"]
                title = {"movimento": "Movimento na imagem",
                         "pessoa": f"{n} pessoa{'s' if n != 1 else ''} na imagem",
                         "veiculo": f"{n} veículo{'s' if n != 1 else ''} na imagem"}[kind]
                dur = int(iv["end"] - iv["start"])
                if dur >= 60:
                    title += f" por {dur // 60} min"
                out.append({"id": f"{kind}{cid}_{int(iv['start'])}", "event_id": None, "camera_id": cid,
                            "ts": iv["start"], "end": iv["end"], "type": kind, "type_name": TYPES[kind],
                            "title": title, "snapshot": None})
    return out


@router.get("/api/playback/search")
def search(cameras: str, start: float, end: float, types: str = "", limit: int = 400,
           ctx=need("playback.view")):
    """Momentos encontrados nas câmeras e no intervalo pedidos (eventos reais e atividade da IA)."""
    cams = []
    for x in cameras.split(","):
        if x.strip().isdigit():
            cid = int(x)
            ctx.check_camera(cid)
            cams.append(cid)
    if not cams:
        raise HTTPException(400, "Escolha ao menos uma câmera")
    if end <= start or end - start > 7 * 86400:
        raise HTTPException(400, "Intervalo inválido (máximo 7 dias)")
    wanted = {t for t in types.split(",") if t in TYPES} or set(TYPES)
    if not ctx.can("face.view"):
        wanted.discard("face")
    if not ctx.can("lpr.view"):
        wanted.discard("placa")
    moments = _event_moments(ctx, cams, start, end, wanted) + _activity_moments(cams, start, end, wanted)
    moments.sort(key=lambda m: m["ts"])
    total = len(moments)
    moments = moments[: max(1, min(limit, 1000))]
    names = {c["id"]: c["name"] for c in db.query(
        f"SELECT id, name FROM cameras WHERE id IN ({','.join('?' * len(cams))})", tuple(cams))}
    for m in moments:
        m["camera"] = names.get(m["camera_id"], f"#{m['camera_id']}")
        seg = _segment_at(m["camera_id"], m["ts"] + 0.5)
        m["recorded"] = bool(seg)
        if not m["snapshot"] and seg:
            m["thumb"] = f"/api/playback/frame?camera_id={m['camera_id']}&ts={m['ts'] + 1:.1f}&w=320"
        else:
            m["thumb"] = m["snapshot"]
    counts: dict[str, int] = {}
    for m in moments:
        counts[m["type"]] = counts.get(m["type"], 0) + 1
    ai_cams = [cid for cid in cams if db.one("SELECT 1 FROM atividade_ia WHERE camera_id = ? LIMIT 1", (cid,))]
    return {"moments": moments, "total": total, "counts": counts, "types": sorted(wanted),
            "activity_cameras": ai_cams}


# ====================================================================== quadro da gravação (JPG)
_thumbs: OrderedDict[tuple, bytes] = OrderedDict()
_thumbs_lock = threading.Lock()
_frame_slots = threading.BoundedSemaphore(4)


def extract_frame(cid: int, ts: float, width: int = 0, stamp: bool = False, cam_name: str = "") -> bytes:
    seg = _segment_at(cid, ts)
    if not seg:
        raise HTTPException(404, "Sem gravação neste horário")
    path = config.RECORDINGS_DIR / seg["path"]
    if not path.exists():
        raise HTTPException(404, "Arquivo da gravação não encontrado")
    offset = max(0.0, ts - seg["start_ts"])
    vf = []
    if width:
        vf.append(f"scale={int(width)}:-2")
    job = uuid.uuid4().hex[:12]
    if stamp:
        vf.append(stamp_filter(cam_name, ts, job))
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{offset:.3f}", "-i", str(path),
           "-frames:v", "1", *(["-vf", ",".join(vf)] if vf else []), "-q:v", "3", "-f", "image2", "-c:v", "mjpeg",
           "pipe:1"]
    if not _frame_slots.acquire(timeout=20):
        raise HTTPException(503, "Servidor ocupado gerando imagens; tente de novo")
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30, cwd=str(STAMP_DIR) if stamp else None,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "A gravação demorou para responder")
    finally:
        _frame_slots.release()
        if stamp:
            _cleanup_stamp(job)
    if r.returncode == 0 and not r.stdout:
        # o instante pedido fica depois do fim real do arquivo (trecho mais curto que o registrado)
        raise HTTPException(404, "Sem gravação neste horário")
    if r.returncode != 0 or not r.stdout:
        log.warning("imagem da gravação: %s", sem_senha(r.stderr.decode(errors="ignore").strip()[-300:]))
        raise HTTPException(500, "Não foi possível tirar a imagem da gravação")
    return r.stdout


@router.get("/api/playback/frame")
def frame(camera_id: int, ts: float, w: int = 320, ctx=need("playback.view")):
    """Miniatura de um instante da gravação (para a faixa de momentos). Guardada só na memória."""
    ctx.check_camera(camera_id)
    w = max(80, min(w, 640))
    key = (camera_id, round(ts, 1), w)
    with _thumbs_lock:
        data = _thumbs.get(key)
        if data:
            _thumbs.move_to_end(key)
    if not data:
        data = extract_frame(camera_id, ts, w)
        with _thumbs_lock:
            _thumbs[key] = data
            while len(_thumbs) > 400:
                _thumbs.popitem(last=False)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ====================================================================== exportação
class ExportIn(BaseModel):
    cameras: list[int]
    start: float
    end: float = 0            # para JPG: só "start" (o instante da captura)
    format: str = "mp4"       # mp4 / jpg
    stamp: bool = True        # data, hora e câmera gravadas na imagem
    h264: bool = False        # vídeo compatível com qualquer computador
    source: str = "local"     # local (Vision IA) / dvr (gravador)


def _duration(path: Path) -> float | None:
    """Duração real de um arquivo gravado (ffprobe); None se não deu para ler."""
    try:
        r = subprocess.run([config.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(path)], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        return float(r.stdout.strip())
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def _local_clip(cid: int, start: float, end: float, out: Path, stamp: bool, h264: bool, cam_name: str):
    segs = db.query("SELECT * FROM recordings WHERE camera_id = ? AND COALESCE(end_ts, start_ts + ?) > ? "
                    "AND start_ts < ? ORDER BY start_ts", (cid, config.SEGMENT_SECONDS, start, end))
    segs = [s for s in segs if (config.RECORDINGS_DIR / s["path"]).exists()]
    # O fim registrado vem da data do arquivo; se o corte começa no meio do primeiro trecho, confere a duração
    # real (cópia sem preservar datas): senão a cópia direta sairia com imagens de outro horário.
    while segs and start > segs[0]["start_ts"]:
        real = _duration(config.RECORDINGS_DIR / segs[0]["path"])
        if real is None or segs[0]["start_ts"] + real > start:
            break
        segs.pop(0)
    if not segs:
        raise HTTPException(404, f"{cam_name}: sem gravação nesse intervalo")
    offset = max(0.0, start - segs[0]["start_ts"])
    transcode = stamp or h264
    job = uuid.uuid4().hex[:12]
    lst = STAMP_DIR / f"{job}.lst"
    _stamp_setup()
    entries = []
    for i, s in enumerate(segs):
        entries.append(f"file '{(config.RECORDINGS_DIR / s['path']).as_posix()}'\n")
        if i == 0 and offset > 0 and not transcode:
            entries.append(f"inpoint {offset:.3f}\n")      # cópia: inclui o quadro-chave anterior ao corte
    lst.write_text("".join(entries), encoding="utf-8")
    dur = end - start
    if transcode:
        args = compat.export_args()
        if stamp:
            i = args.index("-vf")
            args[i + 1] += "," + stamp_filter(cam_name, segs[0]["start_ts"], job)
        cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst.name,
               "-ss", f"{offset:.2f}", "-t", f"{dur:.2f}", *args, "-movflags", "+faststart", str(out)]
    else:
        cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst.name,
               "-t", f"{dur:.2f}", "-c", "copy", "-movflags", "+faststart", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=max(600, dur * 3), cwd=str(STAMP_DIR),
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"{cam_name}: a exportação demorou demais")
    finally:
        lst.unlink(missing_ok=True)
        _cleanup_stamp(job)
    if r.returncode == 0 and (not out.exists() or out.stat().st_size < 2048):
        out.unlink(missing_ok=True)       # o intervalo fica depois do fim real dos arquivos
        raise HTTPException(404, f"{cam_name}: sem gravação nesse intervalo")
    if r.returncode != 0 or not out.exists() or out.stat().st_size < 2048:
        out.unlink(missing_ok=True)
        log.warning("%s: exportação falhou: %s", cam_name, sem_senha((r.stderr or "arquivo sem vídeo").strip()[-300:]))
        raise HTTPException(500, f"{cam_name}: não foi possível exportar este trecho")


def _dvr_clip(cid: int, start: float, end: float, out: Path, stamp: bool, h264: bool, cam_name: str):
    from . import main as m
    from .recorder import _ffmpeg_input_args

    if end - start > 30 * 60:
        raise HTTPException(400, "Do DVR/NVR, no máximo 30 minutos por exportação")
    cam, rec, ch = m._camera_recorder(cid)
    url = rec.playback_url(ch, datetime.fromtimestamp(start), datetime.fromtimestamp(end))
    job = uuid.uuid4().hex[:12]
    if stamp or h264:
        args = compat.export_args()
        if stamp:
            i = args.index("-vf")
            args[i + 1] += "," + stamp_filter(cam_name, start, job)
    else:
        args = ["-map", "0:v:0", "-c:v", "copy", "-an"]
    cmd = [config.FFMPEG, "-y", *_ffmpeg_input_args(url), "-t", f"{end - start:.0f}", *args,
           "-movflags", "+faststart", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=(end - start) + 180, cwd=str(_stamp_setup()),
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"{cam_name}: o gravador demorou demais para enviar o trecho")
    finally:
        _cleanup_stamp(job)
    if r.returncode != 0 or not out.exists() or out.stat().st_size < 2048:
        out.unlink(missing_ok=True)
        log.warning("%s: download do gravador falhou: %s", cam_name, sem_senha((r.stderr or "").strip()[-300:]))
        raise HTTPException(500, f"{cam_name}: não foi possível baixar este trecho do gravador")


def _dvr_frame(cid: int, ts: float, stamp: bool, cam_name: str) -> bytes:
    from . import main as m
    from .recorder import _ffmpeg_input_args

    cam, rec, ch = m._camera_recorder(cid)
    url = rec.playback_url(ch, datetime.fromtimestamp(ts), datetime.fromtimestamp(ts + 60))
    job = uuid.uuid4().hex[:12]
    vf = ["-vf", stamp_filter(cam_name, ts, job)] if stamp else []
    cmd = [config.FFMPEG, *_ffmpeg_input_args(url), "-frames:v", "1", *vf, "-q:v", "3", "-f", "image2",
           "-c:v", "mjpeg", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=40, cwd=str(_stamp_setup()), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"{cam_name}: o gravador não enviou a imagem")
    finally:
        _cleanup_stamp(job)
    if r.returncode != 0 or not r.stdout:
        raise HTTPException(500, f"{cam_name}: não foi possível tirar a imagem do gravador")
    return r.stdout


def _record_export(ctx, request: Request, body: ExportIn, kind: str, names: list[str], fname: str,
                   path: Path, sha: str) -> int:
    u = ctx.user
    return db.execute(
        "INSERT INTO exports (ts, user_id, username, company_id, kind, source, camera_ids, camera_names, start_ts, "
        "end_ts, stamped, h264, filename, size, sha256, ip) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (time.time(), u.get("id"), u.get("username"), ctx.company_id, kind, body.source, json.dumps(body.cameras),
         json.dumps(names, ensure_ascii=False), body.start, body.end or body.start, int(body.stamp), int(body.h264),
         fname, path.stat().st_size, sha, request.client.host if request.client else ""))


def _cleanup_exports():
    """Arquivos de exportação ficam no servidor só o tempo de serem baixados (1 hora)."""
    if not EXPORT_DIR.exists():
        return
    now = time.time()
    for f in EXPORT_DIR.iterdir():
        try:
            age = now - f.stat().st_mtime
            if f.is_file() and age > 3600:          # inclui sobras de versões antigas (camera*, dvr_*)
                f.unlink()
            elif f.is_dir() and age > 6 * 3600:     # pasta temporária de uma exportação interrompida
                shutil.rmtree(f, ignore_errors=True)
        except OSError:
            pass


@router.post("/api/playback/export")
def export(body: ExportIn, request: Request, ctx=need_any("recordings.export", "snapshots.export")):
    """Exporta MP4 (trecho) ou JPG (instante) de uma ou mais câmeras. Várias câmeras: arquivo ZIP com um
    manifesto (câmeras, período, SHA-256 de cada arquivo, quem exportou)."""
    fmt = body.format.lower()
    if fmt not in ("mp4", "jpg"):
        raise HTTPException(400, "Formato inválido (use mp4 ou jpg)")
    ctx.require("recordings.export" if fmt == "mp4" else "snapshots.export")
    cams = list(dict.fromkeys(body.cameras))
    if not cams or len(cams) > 16:
        raise HTTPException(400, "Escolha de 1 a 16 câmeras")
    for cid in cams:
        ctx.check_camera(cid)
    if fmt == "mp4":
        if body.end <= body.start:
            raise HTTPException(400, "O fim precisa ser depois do início")
        limit = 3 * 3600 if len(cams) == 1 else 3600
        if body.end - body.start > limit:
            raise HTTPException(400, f"Intervalo máximo: {limit // 3600} hora(s) {'' if len(cams) == 1 else 'com várias câmeras'}".strip())
    if body.source not in ("local", "dvr"):
        raise HTTPException(400, "Origem inválida")
    _cleanup_exports()
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    _stamp_setup()
    stamp_txt = datetime.fromtimestamp(body.start).strftime("%Y%m%d_%H%M%S")
    files: list[tuple[Path, str, str]] = []           # (arquivo, nome no download, câmera)
    names = []
    try:
        for cid in cams:
            cam = _cam(cid)
            names.append(cam["name"])
            base = f"{_safe(cam['name'])}_{stamp_txt}"
            out = EXPORT_DIR / f"ev_{uuid.uuid4().hex}.{fmt}"
            if fmt == "jpg":
                data = (_dvr_frame(cid, body.start, body.stamp, cam["name"]) if body.source == "dvr"
                        else extract_frame(cid, body.start, 0, body.stamp, cam["name"]))
                out.write_bytes(data)
            elif body.source == "dvr":
                _dvr_clip(cid, body.start, body.end, out, body.stamp, body.h264, cam["name"])
            else:
                _local_clip(cid, body.start, body.end, out, body.stamp, body.h264, cam["name"])
            files.append((out, f"{base}.{fmt}", cam["name"]))
        if len(files) == 1:
            final, fname, kind = files[0][0], files[0][1], fmt
        else:
            final = EXPORT_DIR / f"ev_{uuid.uuid4().hex}.zip"
            fname = f"evidencias_{stamp_txt}.zip"
            kind = "zip"
            lines = ["Vision IA — exportação de evidências",
                     f"Exportado em: {datetime.now():%d/%m/%Y %H:%M:%S} por {ctx.user.get('username')}",
                     f"Origem: {'DVR/NVR' if body.source == 'dvr' else 'Servidor Vision IA'}",
                     f"Período: {datetime.fromtimestamp(body.start):%d/%m/%Y %H:%M:%S}"
                     + (f" a {datetime.fromtimestamp(body.end):%d/%m/%Y %H:%M:%S}" if fmt == "mp4" else ""),
                     f"Carimbo de data/hora na imagem: {'sim' if body.stamp else 'não'}", "",
                     "Arquivo | Câmera | SHA-256"]
            with zipfile.ZipFile(final, "w", zipfile.ZIP_STORED) as z:
                for path, name, camname in files:
                    z.write(path, name)
                    lines.append(f"{name} | {camname} | {_sha256(path)}")
                z.writestr("manifesto.txt", "\n".join(lines) + "\n")
    finally:
        for path, _, _ in files:
            if len(files) > 1:
                path.unlink(missing_ok=True)
    sha = _sha256(final)
    eid = _record_export(ctx, request, body, kind, names, fname, final, sha)
    auditoria.log_action(ctx, "video_exportado" if fmt == "mp4" else "captura_exportada", ", ".join(names),
                         {"exportacao": eid, "inicio": datetime.fromtimestamp(body.start).isoformat(),
                          "fim": datetime.fromtimestamp(body.end).isoformat() if fmt == "mp4" else None,
                          "cameras": cams, "origem": body.source, "carimbo": body.stamp, "sha256": sha})
    media = {"mp4": "video/mp4", "jpg": "image/jpeg", "zip": "application/zip"}[kind]
    return FileResponse(final, media_type=media, filename=fname,
                        headers={"X-Export-Id": str(eid), "X-SHA256": sha})


@router.get("/api/playback/exports")
def exports_history(limit: int = 200, ctx=need_any("recordings.export", "snapshots.export", "exports.history")):
    """Histórico de exportações: as próprias, ou de todos com a permissão "exports.history"."""
    sql, args = "", []
    if not ctx.can("exports.history"):
        sql += " AND user_id = ?"
        args.append(ctx.user.get("id"))
    elif ctx.company_id is not None:
        sql += " AND company_id = ?"
        args.append(ctx.company_id)
    rows = db.query(f"SELECT * FROM exports WHERE 1=1{sql} ORDER BY ts DESC LIMIT ?", (*args, max(1, min(limit, 1000))))
    ids = ctx.camera_ids()
    out = []
    for r in rows:
        r["camera_ids"] = json.loads(r["camera_ids"] or "[]")
        r["camera_names"] = json.loads(r["camera_names"] or "[]")
        if ids is not None and not set(r["camera_ids"]) <= ids:
            continue
        out.append(r)
    return out


@router.get("/api/playback/sources")
def sources(cameras: str, ctx=need("playback.view")):
    """Origens de gravação disponíveis para as câmeras escolhidas."""
    from . import main as m

    out = {"local": [], "dvr": []}
    for x in cameras.split(","):
        if not x.strip().isdigit():
            continue
        cid = int(x)
        ctx.check_camera(cid)
        cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
        if db.one("SELECT 1 FROM recordings WHERE camera_id = ? LIMIT 1", (cid,)) or cam.get("record"):
            out["local"].append(cid)
        rec = db.one("SELECT * FROM recorders WHERE id = ?", (cam["recorder_id"],)) if cam.get("recorder_id") else None
        if m._device_of(cam, rec):
            out["dvr"].append(cid)
    return out

