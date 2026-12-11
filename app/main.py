"""Servidor web e API."""
from __future__ import annotations

import asyncio
import re
import struct
import json
import logging
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import cv2
import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import acesso, auditoria, auth, capturas, config, contratos, db, desempenho, empresas, events, hardware, licenca, recorder, seguranca, stats
from .acesso import need, need_any
from .analytics import AIService, merged_config
from .ai.runtime import plan as ai_plan, providers
from .camera import manager
from . import onvif

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vms")
_stop = threading.Event()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    from . import plates_log
    plates_log.init()
    stats.init()
    auth.ensure_admin()
    empresas.ensure_default()
    contratos.sign_all()
    seguranca.seal_stored()
    licenca.state(force=True)
    config.forget_admin_password()
    events.bus.loop = asyncio.get_running_loop()
    hardware.ensure_tested()  # testa a aceleração de vídeo em segundo plano; até aprovar, usa o processador
    manager.start_all()
    from . import server
    server.start()
    threading.Thread(target=recorder.maintenance_loop, args=(_stop,), daemon=True).start()
    from . import api_operacao, saude
    saude.set_provider(_health_provider)
    saude.start(_stop)
    threading.Thread(target=api_operacao.backup_loop, args=(_stop,), daemon=True).start()
    yield
    _stop.set()
    manager.stop_all()
    try:
        stats.flush()
    except Exception:  # noqa: BLE001
        log.exception("estatísticas")


app = FastAPI(title=f"{config.APP_NAME} API", version=config.VERSION, lifespan=lifespan,
              docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json",
              description="API do Vision IA. Autenticação por sessão (POST /api/login). Todas as rotas exigem "
                          "login e permissão do perfil; módulos FACE, LPR, FLOW e HEATMAP exigem licença.")
from .api_acesso import router as _acesso_router  # noqa: E402
from .api_operacao import router as _operacao_router  # noqa: E402
from .marcadores import router as _marcadores_router  # noqa: E402
from .contratos import router as _contratos_router  # noqa: E402
from .reproducao import router as _reproducao_router  # noqa: E402
from .painel import router as _painel_router
from .perfis import router as _perfis_router
from .veiculos import router as _veiculos_router  # noqa: E402
from . import saude as _saude  # noqa: E402

_saude.install_middleware(app)


@app.get("/api/info")
def info():
    from . import server

    return server.public_info()


# ====================================================================== servidor e estações (Vision IA Cliente)
class ServerIn(BaseModel):
    name: str


class PingIn(BaseModel):
    station: str = ""
    window: str = ""


@app.get("/api/server")
def server_status(_=need("dashboard.view")):
    from . import server

    return {**server.public_info(), "addresses": server.addresses(), "discovery_port": server.DISCOVERY_PORT,
            "stations": server.stations()}


@app.put("/api/server")
def server_rename(body: ServerIn, _=need("settings.manage")):
    from . import server

    return server.set_name(body.name)


@app.post("/api/clients/ping")
def client_ping(body: PingIn, request: Request, user=Depends(auth.current_user)):
    from . import server

    ip = request.client.host if request.client else ""
    server.ping(user, ip, body.station, request.headers.get("user-agent", ""), body.window)
    return {"ok": True}


# ====================================================================== câmeras
class CameraIn(BaseModel):
    name: str
    main_url: str
    sub_url: str | None = None
    enabled: bool = True
    record: bool = True
    group_name: str = "Grupo Padrão"
    onvif_port: int = 80
    live_stream: str = "auto"
    analytics_stream: str = "sub"
    unit_id: int | None = None
    building: str = ""
    floor: str = ""
    sector: str = ""
    area: str = ""
    purpose: str = ""
    location: str = ""
    notes: str = ""
    company_id: int | None = None


CAMERA_ORG = ("unit_id", "building", "floor", "sector", "area", "purpose", "location", "notes")


def _org_values(body: CameraIn, ctx) -> tuple:
    if body.unit_id:
        u = db.one("SELECT company_id FROM units WHERE id = ?", (body.unit_id,))
        if not u:
            raise HTTPException(400, "Unidade inválida")
        ctx.own_company(u["company_id"])
    return (body.unit_id or None, body.building.strip()[:80], body.floor.strip()[:40], body.sector.strip()[:80],
            body.area.strip()[:80], body.purpose.strip()[:120], body.location.strip()[:200], body.notes.strip()[:500])


def _camera_out(c: dict, recorders: dict | None = None) -> dict:
    c = dict(c)
    rec = None
    if c.get("recorder_id"):
        rec = (recorders or {}).get(c["recorder_id"]) or db.one("SELECT id, name, brand FROM recorders WHERE id = ?",
                                                                 (c["recorder_id"],))
        c["recorder"] = {"id": rec["id"], "name": rec["name"], "brand": rec["brand"]} if rec else None
    # Aparelho de onde dá para assistir as gravações (gravador importado ou o NVD do endereço RTSP)
    c["dvr"] = _dvr_label(c, rec)
    c["analytics"] = merged_config(json.loads(c["analytics"] or "{}"))
    # A senha da câmera nunca sai do servidor (a interface mostra ******** e mantém a guardada)
    c["main_url"] = seguranca.mask_url(seguranca.open_url(c["main_url"]))
    c["sub_url"] = seguranca.mask_url(seguranca.open_url(c["sub_url"]))
    w = manager.get(c["id"])
    c["status"] = w.status() if w else {"online": False}
    return c


def _stream(value: str, default: str) -> str:
    return value if value in ("auto", "main", "sub") else default


@app.get("/api/cameras")
def list_cameras(ctx=need("cameras.view")):
    recs = {r["id"]: r for r in db.query("SELECT id, name, brand FROM recorders")}
    s_, a_ = ctx.camera_sql("id")
    units = {u["id"]: u["name"] for u in db.query("SELECT id, name FROM units")}
    out = []
    for c in db.query("SELECT * FROM cameras WHERE 1=1" + s_ + " ORDER BY id", tuple(a_)):
        c = _camera_out(c, recs)
        c["unit_name"] = units.get(c.get("unit_id"))
        out.append(c)
    return out


def _check_url(url: str | None):
    if url and not re.match(r"^(rtsp|rtsps|http|https|rtmp)://|^[A-Za-z]:[\\/]|^/", url.strip()):
        raise HTTPException(400, "Endereço inválido: use rtsp://, http:// ou o caminho de um arquivo")


@app.post("/api/cameras")
def create_camera(body: CameraIn, ctx=need("cameras.manage")):
    _check_url(body.main_url)
    _check_url(body.sub_url)
    company = body.company_id if ctx.superadmin and body.company_id else ctx.new_company_id()
    try:
        licenca.check_cameras(1, company)
    except licenca.LicenseError as e:
        raise HTTPException(402, str(e))
    cid = db.execute(
        "INSERT INTO cameras (name, main_url, sub_url, enabled, record, analytics, created_at, group_name, onvif_port, "
        "live_stream, analytics_stream, company_id, unit_id, building, floor, sector, area, purpose, location, notes) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.name, seguranca.seal_url(body.main_url), seguranca.seal_url(body.sub_url or None), int(body.enabled),
         int(body.record), "{}", time.time(), body.group_name.strip() or "Grupo Padrão", body.onvif_port,
         _stream(body.live_stream, "auto"), _stream(body.analytics_stream, "sub"), company, *_org_values(body, ctx)))
    manager.restart(cid)
    auditoria.log_action(ctx, "camera_criada", body.name, {"id": cid, "endereco": seguranca.mask_url(body.main_url)},
                         company_id=company)
    return _camera_out(db.one("SELECT * FROM cameras WHERE id = ?", (cid,)))


@app.put("/api/cameras/{cid}")
def update_camera(cid: int, body: CameraIn, ctx=need("cameras.manage")):
    ctx.check_camera(cid)
    old = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    main_url = seguranca.keep_password(body.main_url, old["main_url"])
    sub_url = seguranca.keep_password(body.sub_url or None, old["sub_url"] or old["main_url"])
    _check_url(main_url)
    _check_url(sub_url)
    company = body.company_id if ctx.superadmin and body.company_id else old["company_id"]
    db.execute("UPDATE cameras SET name=?, main_url=?, sub_url=?, enabled=?, record=?, group_name=?, onvif_port=?, "
               "live_stream=?, analytics_stream=?, company_id=?, unit_id=?, building=?, floor=?, sector=?, area=?, "
               "purpose=?, location=?, notes=? WHERE id=?",
               (body.name, seguranca.seal_url(main_url), seguranca.seal_url(sub_url), int(body.enabled),
                int(body.record), body.group_name.strip() or "Grupo Padrão", body.onvif_port,
                _stream(body.live_stream, "auto"), _stream(body.analytics_stream, "sub"), company,
                *_org_values(body, ctx), cid))
    onvif.forget(cid)
    from . import ptz
    ptz.forget(cid)
    manager.restart(cid)
    auditoria.log_action(ctx, "camera_alterada", body.name, {"id": cid}, company_id=company)
    return _camera_out(db.one("SELECT * FROM cameras WHERE id = ?", (cid,)))


@app.delete("/api/cameras/{cid}")
def delete_camera(cid: int, ctx=need("cameras.manage")):
    ctx.check_camera(cid)
    c = db.one("SELECT name, company_id FROM cameras WHERE id = ?", (cid,))
    manager.remove(cid)
    db.execute("DELETE FROM cameras WHERE id = ?", (cid,))
    auditoria.log_action(ctx, "camera_excluida", c["name"], {"id": cid}, company_id=c["company_id"])
    return {"ok": True}


ANALYTICS_MODULES = {"lpr": "LPR", "face": "FACE"}


@app.put("/api/cameras/{cid}/analytics")
def update_analytics(cid: int, cfg: dict, ctx=need("analytics.manage")):
    ctx.check_camera(cid)
    cam = db.one("SELECT company_id, analytics FROM cameras WHERE id = ?", (cid,))
    cfg = merged_config(cfg)
    old = merged_config(json.loads(cam["analytics"] or "{}"))
    # Módulos pagos só podem ser ligados com licença (e o facial só com a política LGPD preenchida)
    for key, mod in ANALYTICS_MODULES.items():
        if cfg[key].get("enabled") and not old[key].get("enabled") and not licenca.module_ok(mod, cam["company_id"]):
            raise HTTPException(402, f"Módulo {mod} não licenciado para esta empresa")
    if cfg.get("lines") and cfg["lines"] != old.get("lines") and not licenca.module_ok("FLOW", cam["company_id"]):
        raise HTTPException(402, "Linhas de contagem exigem o módulo FLOW")
    if cfg.get("enabled") and not old.get("enabled"):
        limit = int(licenca.state().get("max_cameras_ia") or 0)
        if limit:
            using = sum(1 for r in db.query("SELECT id, analytics FROM cameras WHERE id != ?", (cid,))
                        if json.loads(r["analytics"] or "{}").get("enabled"))
            if using >= limit:
                raise HTTPException(402, f"Limite da licença: {limit} câmera(s) com analíticos")
    if cfg["face"].get("enabled") and not old["face"].get("enabled"):
        pol = empresas.face_policy(cam["company_id"])
        if not (pol.get("finalidade") and pol.get("base_legal")):
            raise HTTPException(400, "Antes de ligar o reconhecimento facial, registre a finalidade e a base legal "
                                     "(LGPD) em Vision Face → Política de uso")
    db.execute("UPDATE cameras SET analytics = ? WHERE id = ?", (db.dumps(cfg), cid))
    auditoria.log_action(ctx, "analiticos_alterados", str(cid),
                         {"ligado": cfg.get("enabled"), "placas": cfg["lpr"].get("enabled"),
                          "rostos": cfg["face"].get("enabled"), "linhas": len(cfg.get("lines") or []),
                          "zonas": len(cfg.get("zones") or [])}, company_id=cam["company_id"])
    w = manager.get(cid)
    if w:
        w.analytics.update_config(cfg)
    return cfg


@app.post("/api/cameras/{cid}/lpr/test")
def lpr_test(cid: int, ctx=need("lpr.manage")):
    """Lê as placas da imagem atual da câmera (fluxo principal) e devolve o resultado com a foto marcada."""
    import base64

    from .analytics import roi_pixels

    ctx.check_camera(cid)
    w = manager.get(cid)
    if not w:
        raise HTTPException(404, "Câmera não encontrada ou desativada")
    w.touch(60)
    use_hd = w.view_url != w.main_url
    frame, source = None, ""
    deadline = time.time() + 15
    while time.time() < deadline and frame is None:
        if use_hd:
            w.request_hd(viewer=False)
            if w.hd_ready():
                frame, source = w.hd_frame, "principal"
        elif w.frame is not None and time.time() - w.frame_ts < 3:
            frame, source = w.frame, "principal"
        if frame is None:
            time.sleep(0.2)
    note = ""
    if frame is None and w.frame is not None and time.time() - w.frame_ts < 5:
        frame, source = w.frame, "extra"
        note = f"O fluxo principal não respondeu ({w.hd_error or 'sem imagem'}); teste feito no fluxo extra, de baixa resolução."
    if frame is None:
        raise HTTPException(503, f"Sem imagem da câmera agora: {w.live_error or w.hd_error or 'aguarde e tente de novo'}")
    frame = frame.copy()
    lcfg = w.analytics.cfg["lpr"]
    min_conf = float(lcfg.get("min_confidence", 0.6))
    fh, fw = frame.shape[:2]
    x1, y1, x2, y2 = roi_pixels(lcfg.get("roi"), fw, fh)
    t0 = time.time()
    try:
        reads = AIService.plates().read(frame[y1:y2, x1:x2], scan=True)
    except Exception as e:  # noqa: BLE001
        log.exception("teste de leitura de placas")
        raise HTTPException(500, f"Falha ao carregar o leitor de placas: {e}")
    ms = (time.time() - t0) * 1000
    img = frame.copy()
    thick = max(2, fw // 640)
    if lcfg.get("roi"):
        cv2.rectangle(img, (x1, y1), (x2 - 1, y2 - 1), (0, 220, 255), thick)
    plates = []
    for p in reads:
        b = (p.box + np.array([x1, y1, x1, y1])).astype(int)
        ok = p.confidence >= min_conf and p.valid_br
        color = (80, 220, 80) if ok else (0, 160, 255)
        cv2.rectangle(img, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), color, thick)
        cv2.putText(img, f"{p.text} {p.confidence * 100:.0f}%", (int(b[0]), max(20, int(b[1]) - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, max(0.6, fw / 1600), color, thick)
        plates.append({"text": p.text, "confidence": round(p.confidence, 3), "valid_br": p.valid_br,
                       "box": b.tolist(), "width_px": int(b[2] - b[0]), "accepted": ok})
    plates.sort(key=lambda x: -x["confidence"])
    scale = min(1.0, 1280 / fw)
    if scale < 1:
        img = cv2.resize(img, (int(fw * scale), int(fh * scale)), interpolation=cv2.INTER_AREA)
    ok_, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    tips = []
    if source == "extra" or fw < 1000:
        tips.append(f"A imagem usada tem só {fw}×{fh}. Para ler placas, use uma câmera com fluxo principal de 1080p ou mais.")
    if not plates:
        tips.append("Nenhuma placa encontrada. Confira se há um veículo com a placa visível na imagem agora.")
    small = [p for p in plates if p["width_px"] < 70]
    if small:
        tips.append(f"Placa pequena na imagem ({small[0]['width_px']} px de largura). O ideal é 100 px ou mais: "
                    "aproxime o zoom da câmera ou desenhe a área de leitura perto do portão.")
    if plates and not any(p["accepted"] for p in plates):
        tips.append(f"Placas encontradas com confiança abaixo de {min_conf * 100:.0f}% ou fora do padrão brasileiro. "
                    "Ajuste o foco, o ângulo (até ~30°) e a iluminação noturna (IR).")
    return {"source": source, "resolution": [fw, fh], "ms": round(ms), "plates": plates, "note": note,
            "tips": tips, "min_confidence": min_conf, "roi": lcfg.get("roi"),
            "image": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok_ else ""}


class ProbeIn(BaseModel):
    url: str
    camera_id: int | None = None


def _with_saved_password(url: str, camera_id: int | None, ctx) -> str:
    """Teste de uma câmera já cadastrada sem redigitar a senha (campo com ********)."""
    if camera_id and seguranca.MASK in (url or ""):
        ctx.check_camera(camera_id)
        c = db.one("SELECT main_url FROM cameras WHERE id = ?", (camera_id,))
        return seguranca.keep_password(url, c["main_url"]) if c else url
    return url


@app.post("/api/cameras/probe")
def probe_camera(body: ProbeIn, ctx=need("cameras.manage")):
    """Testa a conexão com a câmera e informa codec e resolução."""
    from .video import probe

    info, err = probe(_with_saved_password(body.url, body.camera_id, ctx))
    if not info:
        return {"ok": False, "error": err}
    return {"ok": True, "streams": [{**info, "codec_type": "video"}]}


@app.get("/api/cameras/{cid}/snapshot.jpg")
def snapshot(cid: int, overlay: bool = False, ctx=need_any("live.view", "playback.view", "analytics.manage")):
    ctx.check_camera(cid)
    w = manager.get(cid)
    if w and (w.frame is None or time.time() - w.frame_ts > 3 or not w.decoding):
        w.touch(15)  # câmera em espera: liga o vídeo e aguarda a primeira imagem
        for _i in range(40):
            if w.decoding and w.frame is not None and time.time() - w.frame_ts < 3:
                break
            time.sleep(0.25)
    data = w.jpeg(overlay=overlay, quality=90) if w else None
    if not data:
        raise HTTPException(404, "Sem imagem")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/cameras/{cid}/live")
async def live(cid: int, overlay: bool = True, fps: float = 10, ctx=need("live.view")):
    """Vídeo ao vivo em MJPEG (funciona em qualquer navegador)."""
    ctx.check_camera(cid)
    w = manager.get(cid)
    if not w:
        raise HTTPException(404, "Câmera não encontrada")
    interval = 1 / max(1.0, min(fps, 25.0))
    w.touch()

    async def gen():
        last = -1
        while True:
            if w.stop_event.is_set():
                break
            w.touch()
            if w.frame_seq != last and w.fresh():
                last = w.frame_seq
                data = await asyncio.to_thread(w.jpeg, overlay)
                if data:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode() + \
                        b"\r\n\r\n" + data + b"\r\n"
            await asyncio.sleep(interval)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


@app.websocket("/api/live/ws")
async def live_ws(ws: WebSocket):
    """Vídeo ao vivo de várias câmeras por uma única conexão.

    O navegador limita a 6 as conexões simultâneas com o mesmo servidor; com um MJPEG por quadro,
    mosaicos grandes travariam. Aqui o navegador envia {"subs": [{"cam": 1, "overlay": true, "fps": 8}, ...]}
    e recebe mensagens binárias: 4 bytes com o id da câmera, 1 byte (analíticos sim/não) e a imagem JPEG.
    """
    user = auth.read_token(ws.cookies.get(auth.COOKIE))
    ctx = acesso.build(None, user, ws.headers.get("x-empresa")) if user else None
    if not user or user["must_change"] or not ctx.can("live.view"):
        await ws.close(code=4401)
        return
    allowed = ctx.camera_ids()
    await ws.accept()
    subs: dict[tuple[int, bool], dict] = {}

    async def reader():
        while True:
            msg = await ws.receive_json()
            new = {}
            for s in msg.get("subs", [])[:64]:
                if allowed is not None and int(s["cam"]) not in allowed:
                    continue
                key = (int(s["cam"]), bool(s.get("overlay")), bool(s.get("hd")))
                st = subs.get(key, {"seq": -1, "t": 0.0})
                st["fps"] = max(1.0, min(25.0, float(s.get("fps", 8))))
                new[key] = st
            subs.clear()
            subs.update(new)

    task = asyncio.create_task(reader())
    try:
        while not task.done():
            now = time.monotonic()
            due = []
            for (cam, overlay, hd), st in list(subs.items()):
                w = manager.get(cam)
                if not w:
                    continue
                w.touch()
                if hd:
                    w.request_hd()
                if not w.fresh(hd):
                    continue
                seq = w.seq(hd)
                if seq == st["seq"] or now - st["t"] < 1 / st["fps"]:
                    continue
                due.append((cam, overlay, hd, st, seq, w))
            # Prepara as imagens de todas as câmeras do mosaico ao mesmo tempo (uma de cada vez,
            # com o servidor ocupado, um mosaico de 16 ficava em 2 a 3 quadros por segundo)
            datas = await asyncio.gather(*(asyncio.to_thread(w.jpeg, overlay, 75, hd)
                                           for cam, overlay, hd, st, seq, w in due))
            sent = False
            for (cam, overlay, hd, st, seq, w), data in zip(due, datas):
                if not data:
                    continue
                st["seq"], st["t"] = seq, now
                await ws.send_bytes(struct.pack(">IB", cam, (1 if overlay else 0) | (2 if hd else 0)) + data)
                sent = True
            await asyncio.sleep(0.01 if sent else 0.03)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()


# ====================================================================== eventos
@app.get("/api/events")
def list_events(camera_id: int | None = None, type: str | None = None, since: float | None = None,
                until: float | None = None, q: str | None = None, limit: int = 100, offset: int = 0,
                status: str | None = None, priority: str | None = None, category: str | None = None,
                ctx=need("events.view")):
    sql, args = "SELECT * FROM events WHERE 1=1", []
    s_, a_ = _event_scope(ctx)
    sql += s_
    args += a_
    if status:
        st = status.split(",")
        sql += f" AND status IN ({','.join('?' * len(st))})"; args += st
    if priority:
        pr = priority.split(",")
        sql += f" AND priority IN ({','.join('?' * len(pr))})"; args += pr
    if category:
        ca = category.split(",")
        sql += f" AND category IN ({','.join('?' * len(ca))})"; args += ca
    if camera_id:
        sql += " AND camera_id = ?"; args.append(camera_id)
    if type:
        types = type.split(",")
        sql += f" AND type IN ({','.join('?' * len(types))})"; args += types
    if since:
        sql += " AND ts >= ?"; args.append(since)
    if until:
        sql += " AND ts <= ?"; args.append(until)
    if q:
        sql += " AND (title LIKE ? OR data LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
    args += [min(limit, 500), offset]
    rows = db.query(sql, tuple(args))
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
    if type and any(t.startswith("rosto") for t in type.split(",")):
        auditoria.log_action(ctx, "face_consulta", "eventos faciais", {"filtro": type, "q": q})
    return rows


_event_scope = acesso.event_scope


@app.get("/api/event-types")
def event_types(_=need("events.view")):
    return events.EVENT_TYPES


@app.post("/api/events/{eid}/ack")
def ack_event(eid: int, ctx=need("events.handle")):
    s_, a_ = _event_scope(ctx)
    if not db.one("SELECT id FROM events WHERE id = ?" + s_, (eid, *a_)):
        raise HTTPException(404, "Evento não encontrado")
    db.execute("UPDATE events SET acknowledged = 1, ack_ts = COALESCE(ack_ts, ?), ack_by = COALESCE(ack_by, ?), "
               "status = CASE WHEN status = 'novo' THEN 'em_atendimento' ELSE status END, "
               "assigned_to = COALESCE(assigned_to, ?) WHERE id = ?",
               (time.time(), ctx.username, ctx.username, eid))
    db.execute("INSERT INTO event_notes (event_id, ts, username, action, text) VALUES (?,?,?,?,?)",
               (eid, time.time(), ctx.username, "status", "Reconhecido"))
    return {"ok": True}


@app.post("/api/events/ack-all")
def ack_all_alerts(ctx=need("events.handle")):
    """Reconhece todos os alertas pendentes de hoje."""
    d0 = _day_start()
    s_, a_ = _event_scope(ctx)
    db.execute(f"UPDATE events SET acknowledged = 1, ack_ts = ?, ack_by = ?, "
               f"status = CASE WHEN status = 'novo' THEN 'em_atendimento' ELSE status END "
               f"WHERE acknowledged = 0 AND ts >= ? AND type IN ({','.join('?' * len(events.ALERT_TYPES))})" + s_,
               (time.time(), ctx.username, d0, *events.ALERT_TYPES, *a_))
    return {"ok": True}


# ====================================================================== painel principal
def _day_start(ts: float | None = None) -> float:
    d = datetime.fromtimestamp(ts or time.time())
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


@app.get("/api/dashboard")
def dashboard(ctx=need("dashboard.view")):
    from .ai.detector import VEHICLES

    now = time.time()
    d0 = _day_start(now)
    day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    cs_, ca_ = ctx.camera_sql("id")
    cams = db.query("SELECT id, name, enabled, record, analytics FROM cameras WHERE 1=1" + cs_, tuple(ca_))
    es_, ea_ = _event_scope(ctx)
    cam_ids = [c["id"] for c in cams] if ctx.camera_ids() is not None else None
    status = {c["id"]: (manager.get(c["id"]).status() if manager.get(c["id"]) else None) for c in cams}
    online = sum(1 for st in status.values() if st and st["online"])
    recording = sum(1 for st in status.values() if st and st["recording"])
    with_ai = sum(1 for c in cams if c["enabled"] and json.loads(c["analytics"] or "{}").get("enabled"))
    q1 = lambda sql, args=(): (db.one(sql, args) or {}).get("n") or 0  # noqa: E731
    alert_in = f"type IN ({','.join('?' * len(events.ALERT_TYPES))})"
    ev_today = q1("SELECT COUNT(*) AS n FROM events WHERE ts >= ?" + es_, (d0, *ea_))
    ev_yday = q1("SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND ts < ?" + es_, (d0 - 86400, now - 86400, *ea_))
    alerts_today = q1(f"SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND {alert_in}" + es_,
                      (d0, *events.ALERT_TYPES, *ea_))
    alerts_open = q1(f"SELECT COUNT(*) AS n FROM events WHERE ts >= ? AND acknowledged = 0 AND {alert_in}" + es_,
                     (d0, *events.ALERT_TYPES, *ea_))
    resp = db.one(f"SELECT AVG(ack_ts - ts) AS s, COUNT(*) AS n FROM events WHERE ack_ts IS NOT NULL AND ts >= ? "
                  f"AND {alert_in}" + es_, (now - 7 * 86400, *events.ALERT_TYPES, *ea_)) or {}
    by_type = {r["type"]: r["n"] for r in db.query(
        "SELECT type, COUNT(*) AS n FROM events WHERE ts >= ?" + es_ + " GROUP BY type", (d0, *ea_))}
    ev_hour = [0] * 24
    for r in db.query("SELECT ts FROM events WHERE ts >= ?" + es_, (d0, *ea_)):
        ev_hour[min(23, datetime.fromtimestamp(r["ts"]).hour)] += 1
    act = stats.activity_by_hour(day, cameras=cam_ids)
    people = act.get("pessoa", [0] * 24)
    vehicles = [sum(act.get(lb, [0] * 24)[h] for lb in VEHICLES) for h in range(24)]
    plates_today = 0
    if ctx.can("lpr.view"):
        plates_today = sum(1 for r in db.query("SELECT cameras FROM plate_reads WHERE day = ?", (day,))
                           if cam_ids is None or set(json.loads(r["cameras"] or "[]")) & set(cam_ids))
    timeline = db.query("SELECT id, ts, camera_id, type, title, snapshot, acknowledged, data, status, priority "
                        "FROM events WHERE ts >= ?" + es_ + " ORDER BY ts DESC LIMIT 500", (d0, *ea_))
    for r in timeline:
        r["data"] = json.loads(r["data"] or "{}")
    return {
        "now": now, "day_start": d0,
        "cameras": {"total": len(cams), "enabled": sum(1 for c in cams if c["enabled"]), "online": online,
                    "recording": recording, "analytics": with_ai,
                    "list": [{"id": c["id"], "name": c["name"], "online": bool(status[c["id"]] and status[c["id"]]["online"])}
                             for c in cams if c["enabled"]]},
        "events": {"today": ev_today, "yesterday_same_time": ev_yday, "by_type": by_type, "by_hour": ev_hour},
        "alerts": {"today": alerts_today, "open": alerts_open,
                   "avg_response_s": round(resp.get("s") or 0, 1) if resp.get("n") else None,
                   "responded": resp.get("n") or 0},
        "activity": {"pessoas": people, "veiculos": vehicles, "by_label": act},
        "identification": {
            "pessoas": sum(people), "veiculos": sum(vehicles), "placas": plates_today,
            "rostos_conhecidos": by_type.get("rosto_conhecido", 0) + by_type.get("rosto_bloqueado", 0),
            "rostos_desconhecidos": by_type.get("rosto_desconhecido", 0),
            "placas_bloqueadas": by_type.get("placa_bloqueada", 0),
        },
        "heat_cameras": [c for c in stats.heat_cameras([day]) if cam_ids is None or c in cam_ids]
        if ctx.can("heatmap.view") else [],
        "infra": _saude.dashboard_summary() if ctx.can("servers.view") else None,
        "timeline": timeline,
    }


@app.get("/api/analytics")
def analytics_summary(day: str | None = None, camera_id: int | None = None, ctx=need("dashboard.view")):
    """Movimentação por hora e por tipo, eventos e tendência dos últimos 7 dias."""
    try:
        d = datetime.strptime(day, "%Y-%m-%d") if day else datetime.now()
    except ValueError:
        raise HTTPException(400, "Data inválida (use AAAA-MM-DD)")
    day = d.strftime("%Y-%m-%d")
    if camera_id:
        ctx.check_camera(camera_id)
    cam_ids = None if camera_id or ctx.camera_ids() is None else sorted(ctx.camera_ids())
    t0 = d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    es_, ea_ = _event_scope(ctx)
    sql, args = "SELECT ts, type FROM events WHERE ts >= ? AND ts < ?" + es_, [t0, t0 + 86400, *ea_]
    if camera_id:
        sql += " AND camera_id = ?"; args.append(camera_id)
    ev_hour, by_type = [0] * 24, {}
    for r in db.query(sql, tuple(args)):
        ev_hour[min(23, datetime.fromtimestamp(r["ts"]).hour)] += 1
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    week_from = (d - timedelta(days=6)).strftime("%Y-%m-%d")
    totals = stats.activity_totals(week_from, day, camera_id, cameras=cam_ids)
    week = [{"day": (d - timedelta(days=i)).strftime("%Y-%m-%d"),
             "labels": totals.get((d - timedelta(days=i)).strftime("%Y-%m-%d"), {})} for i in range(6, -1, -1)]
    return {"day": day, "by_hour": stats.activity_by_hour(day, camera_id, cameras=cam_ids), "events_by_hour": ev_hour,
            "events_by_type": by_type, "week": week}


def _days_back(n: int) -> list[str]:
    today = datetime.now()
    return [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(max(1, min(n, 90)))]


@app.get("/api/heatmap/cameras")
def heatmap_cameras(days: int = 1, ctx=need("heatmap.view")):
    ids = ctx.camera_ids()
    return [c for c in stats.heat_cameras(_days_back(days)) if ids is None or c in ids]


@app.get("/api/cameras/{cid}/heatmap.jpg")
def heatmap_image(cid: int, days: int = 1, kind: str = "passagem", start: str | None = None, end: str | None = None,
                  ctx=need("heatmap.view")):
    ctx.check_camera(cid)
    w = manager.get(cid)
    live = w.frame if w and w.frame is not None and time.time() - w.frame_ts < 10 else None
    day_list = _day_range(start, end) if start and end else _days_back(days)
    return Response(stats.render_heatmap(cid, day_list, live, kind), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


def _day_range(start: str, end: str) -> list[str]:
    try:
        d1, d2 = datetime.strptime(start, "%Y-%m-%d"), datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Datas inválidas (use AAAA-MM-DD)")
    if d2 < d1:
        d1, d2 = d2, d1
    return [(d1 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(min(366, (d2 - d1).days + 1))]


# ====================================================================== relatórios
def _report_rows(start: str, end: str, ctx=None) -> list[dict]:
    from .ai.detector import VEHICLES

    try:
        d1, d2 = datetime.strptime(start, "%Y-%m-%d"), datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Datas inválidas (use AAAA-MM-DD)")
    if d2 < d1:
        d1, d2 = d2, d1
    if (d2 - d1).days > 366:
        raise HTTPException(400, "Período máximo: 1 ano")
    t1, t2 = d1.timestamp(), (d2 + timedelta(days=1)).timestamp()
    rows: dict[str, dict] = {}
    d = d1
    while d <= d2:
        k = d.strftime("%Y-%m-%d")
        rows[k] = {"dia": k, "eventos": 0, "alertas": 0, "reconhecidos": 0, "tempo_resposta_s": None,
                   "intrusoes": 0, "linha": 0, "permanencia": 0, "lotacao": 0, "placas_lidas": 0,
                   "placas_distintas": 0, "placas_bloqueadas": 0, "rostos_conhecidos": 0, "rostos_desconhecidos": 0,
                   "pessoas": 0, "veiculos": 0, "entradas": 0, "saidas": 0, "quedas_camera": 0}
        d += timedelta(days=1)
    tmap = {"intrusao": "intrusoes", "linha": "linha", "permanencia": "permanencia", "lotacao": "lotacao",
            "placa_bloqueada": "placas_bloqueadas", "rosto_conhecido": "rostos_conhecidos",
            "rosto_bloqueado": "rostos_conhecidos", "rosto_desconhecido": "rostos_desconhecidos",
            "camera_offline": "quedas_camera"}
    resp: dict[str, list[float]] = {}
    es_, ea_ = _event_scope(ctx) if ctx else ("", [])
    cam_ids = sorted(ctx.camera_ids()) if ctx and ctx.camera_ids() is not None else None
    for r in db.query("SELECT ts, type, acknowledged, ack_ts FROM events WHERE ts >= ? AND ts < ?" + es_,
                      (t1, t2, *ea_)):
        k = datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d")
        row = rows.get(k)
        if not row:
            continue
        row["eventos"] += 1
        if r["type"] in events.ALERT_TYPES:
            row["alertas"] += 1
            if r["acknowledged"]:
                row["reconhecidos"] += 1
            if r["ack_ts"]:
                resp.setdefault(k, []).append(r["ack_ts"] - r["ts"])
        if r["type"] in tmap:
            row[tmap[r["type"]]] += 1
    for k, v in resp.items():
        rows[k]["tempo_resposta_s"] = round(sum(v) / len(v), 1)
    if not ctx or ctx.can("lpr.view"):
        for r in db.query("SELECT day, cameras, count FROM plate_reads WHERE day BETWEEN ? AND ?",
                          (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d"))):
            if r["day"] in rows and (cam_ids is None or set(json.loads(r["cameras"] or "[]")) & set(cam_ids)):
                rows[r["day"]]["placas_distintas"] += 1
                rows[r["day"]]["placas_lidas"] += r["count"] or 0
    for k, labels in stats.activity_totals(d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d"), cameras=cam_ids).items():
        if k in rows:
            rows[k]["pessoas"] = labels.get("pessoa", 0)
            rows[k]["veiculos"] = sum(labels.get(lb, 0) for lb in VEHICLES)
    cs_, ca_ = ctx.camera_sql("camera_id") if ctx else ("", [])
    for r in db.query("SELECT bucket, direction, SUM(value) AS n FROM counts WHERE bucket >= ? AND bucket < ?" + cs_ +
                      " GROUP BY bucket, direction", (t1, t2, *ca_)):
        k = datetime.fromtimestamp(r["bucket"]).strftime("%Y-%m-%d")
        if k in rows:
            rows[k]["entradas" if r["direction"] == "entrada" else "saidas"] += r["n"]
    return list(rows.values())


@app.get("/api/reports")
def reports(start: str, end: str, ctx=need("reports.view")):
    rows = _report_rows(start, end, ctx)
    keys = [k for k in rows[0] if k != "dia"] if rows else []
    totals = {k: sum(r[k] for r in rows if isinstance(r[k], (int, float)) and k != "tempo_resposta_s") for k in keys}
    resp = [r["tempo_resposta_s"] for r in rows if r["tempo_resposta_s"] is not None]
    totals["tempo_resposta_s"] = round(sum(resp) / len(resp), 1) if resp else None
    top = []
    ids = ctx.camera_ids()
    if ctx.can("lpr.view"):
        agg: dict[str, list[int]] = {}
        for r in db.query("SELECT plate, count, cameras FROM plate_reads WHERE day BETWEEN ? AND ?",
                          (min(start, end), max(start, end))):
            if ids is None or set(json.loads(r["cameras"] or "[]")) & ids:
                a = agg.setdefault(r["plate"], [0, 0])
                a[0] += r["count"] or 0
                a[1] += 1
        top = [{"plate": p, "n": v[0], "dias": v[1]} for p, v in sorted(agg.items(), key=lambda kv: -kv[1][0])[:10]]
    es_, ea_ = _event_scope(ctx)
    cams = db.query("SELECT camera_id, COUNT(*) AS n FROM events WHERE ts >= ? AND ts < ? AND camera_id IS NOT NULL" + es_ +
                    " GROUP BY camera_id ORDER BY n DESC LIMIT 10",
                    (datetime.strptime(min(start, end), "%Y-%m-%d").timestamp(),
                     (datetime.strptime(max(start, end), "%Y-%m-%d") + timedelta(days=1)).timestamp(), *ea_))
    return {"rows": rows, "totals": totals, "top_plates": top, "top_cameras": cams}


@app.get("/api/reports.csv")
def reports_csv(start: str, end: str, ctx=need("reports.export")):
    import csv
    import io

    rows = _report_rows(start, end, ctx)
    auditoria.log_action(ctx, "relatorio_exportado", "resumo diário", {"inicio": start, "fim": end, "formato": "csv"})
    buf = io.StringIO()
    if rows:
        wr = csv.DictWriter(buf, fieldnames=list(rows[0]), delimiter=";")
        wr.writeheader()
        for r in rows:
            wr.writerow({k: ("" if v is None else str(v).replace(".", ",") if isinstance(v, float) else v)
                         for k, v in r.items()})
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="relatorio_{start}_{end}.csv"'})


@app.get("/api/events/stream")
async def event_stream(request: Request, ctx=need("events.view")):
    q = events.bus.subscribe()
    allowed = ctx.camera_ids()

    def visible(p: dict) -> bool:
        if p.get("kind") == "notify":
            return p.get("user") == ctx.username
        if p.get("kind") == "vehicle":      # identificação visual: exige a permissão, a câmera e a empresa
            if not ctx.can("vehicles.view") or (allowed is not None and p.get("camera_id") not in allowed):
                return False
            return ctx.company_id is None or p.get("company_id") in (None, ctx.company_id)
        cam = p.get("camera_id") if "camera_id" in p else (p.get("event") or {}).get("camera_id")
        if cam is not None and allowed is not None and cam not in allowed:
            return False
        if cam is None and ctx.company_id is not None:
            comp = (p.get("event") or {}).get("company_id")
            if comp not in (None, ctx.company_id):
                return False
        t = (p.get("event") or {}).get("type") or ""
        return ctx.event_type_ok(t)

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=15)
                    if not visible(payload):
                        continue
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/media/snapshots/{day}/{name}")
def snapshot_file(day: str, name: str, ctx=need("events.view")):
    p = (config.SNAPSHOTS_DIR / day / name).resolve()
    if config.SNAPSHOTS_DIR.resolve() not in p.parents or not p.exists():
        raise HTTPException(404)
    # Evidência: só de câmeras que o usuário pode ver (o nome do arquivo começa pelo id da câmera)
    cam = name.split("_", 1)[0]
    if cam.isdigit() and int(cam):
        ctx.check_camera(int(cam))
        if "_rosto" in name and not ctx.can("face.view"):
            raise HTTPException(404)
        if "_placa" in name and not ctx.can("lpr.view"):
            raise HTTPException(404)
    elif ctx.company_id is not None and not ctx.superadmin:
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")


# ====================================================================== contagem
@app.get("/api/counts")
def counts(camera_id: int | None = None, since: float | None = None, until: float | None = None,
           group: str = "hour", ctx=need("flow.view")):
    size = {"minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400}.get(group, 3600)
    since = since or time.time() - 86400
    until = until or time.time()
    sql = f"""SELECT camera_id, rule_id, (bucket / {size}) * {size} AS t, label, direction, SUM(value) AS n
              FROM counts WHERE bucket >= ? AND bucket <= ?"""
    args: list = [int(since), int(until)]
    if camera_id:
        ctx.check_camera(camera_id)
        sql += " AND camera_id = ?"; args.append(camera_id)
    s_, a_ = ctx.camera_sql("camera_id")
    sql += s_
    args += a_
    sql += " GROUP BY camera_id, rule_id, t, label, direction ORDER BY t"
    return db.query(sql, tuple(args))


# ====================================================================== pessoas (rostos)
def _person_out(p: dict) -> dict:
    p = dict(p)
    p["photos"] = [r["photo"] for r in db.query(
        "SELECT photo FROM face_embeddings WHERE person_id = ? AND photo IS NOT NULL", (p["id"],))]
    return p


@app.get("/api/persons")
def list_persons(ctx=need("face.view")):
    s_, a_ = ctx.company_sql()
    auditoria.log_action(ctx, "face_consulta", "cadastro de pessoas")
    return [_person_out(p) for p in db.query("SELECT * FROM persons WHERE 1=1" + s_ + " ORDER BY name", tuple(a_))]


def _person_check(ctx, pid: int) -> dict:
    p = db.one("SELECT * FROM persons WHERE id = ?", (pid,))
    if not p:
        raise HTTPException(404)
    ctx.own_company(p["company_id"])
    return p


def _enroll(person_id: int, image: np.ndarray) -> str:
    from .ai.faces import align

    fdet, femb, _ = AIService.faces()
    faces = fdet.detect(image, 0.6)
    if not faces:
        raise HTTPException(400, "Nenhum rosto encontrado na foto")
    face = max(faces, key=lambda f: (f.box[2] - f.box[0]) * (f.box[3] - f.box[1]))
    aligned = align(image, face.landmarks)
    emb = femb.embed(aligned).astype(np.float32)
    name = f"{person_id}_{int(time.time() * 1000)}.jpg"
    x1, y1, x2, y2 = face.box.astype(int)
    m = int((x2 - x1) * 0.3)
    crop = image[max(0, y1 - m): y2 + m, max(0, x1 - m): x2 + m]
    capturas.write_jpeg(config.FACES_DIR / name, crop if crop.size else aligned, 0, "rosto", 90, force=True)
    db.execute("INSERT INTO face_embeddings (person_id, model, embedding, photo, created_at) VALUES (?,?,?,?,?)",
               (person_id, femb.model_file, emb.tobytes(), name, time.time()))
    return name


def _decode_upload(data: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Arquivo de imagem inválido")
    return img


@app.post("/api/persons")
async def create_person(name: str = Form(...), list: str = Form("conhecido"), notes: str = Form(""),
                        legal_basis: str = Form(""), purpose: str = Form(""), consent: bool = Form(False),
                        photos: list[UploadFile] = File(...), ctx=need("face.manage")):
    company = ctx.new_company_id()
    pol = empresas.face_policy(company)
    if not (pol.get("finalidade") and pol.get("base_legal")):
        raise HTTPException(400, "Registre antes a finalidade e a base legal do reconhecimento facial "
                                 "(Vision Face → Política de uso)")
    images = [_decode_upload(await f.read()) for f in photos[:10]]
    days = int(pol.get("retencao_cadastro_dias") or 0)
    pid = db.execute("INSERT INTO persons (name, list, notes, created_at, company_id, legal_basis, purpose, consent, "
                     "expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (name, list, notes, time.time(), company, legal_basis or pol.get("base_legal"),
                      purpose or pol.get("finalidade"), int(consent), time.time() + days * 86400 if days else None))
    auditoria.log_action(ctx, "pessoa_criada", name, {"id": pid, "lista": list, "fotos": len(images)})
    errors = []
    for i, img in enumerate(images):
        try:
            await asyncio.to_thread(_enroll, pid, img)
        except HTTPException as e:
            errors.append(f"foto {i + 1}: {e.detail}")
    if len(errors) == len(images):
        db.execute("DELETE FROM persons WHERE id = ?", (pid,))
        raise HTTPException(400, "; ".join(errors))
    AIService.reload_gallery()
    return {**_person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,))), "errors": errors}


@app.post("/api/persons/{pid}/photos")
async def add_person_photo(pid: int, photo: UploadFile = File(...), ctx=need("face.manage")):
    _person_check(ctx, pid)
    auditoria.log_action(ctx, "pessoa_alterada", str(pid), {"foto": "adicionada"})
    await asyncio.to_thread(_enroll, pid, _decode_upload(await photo.read()))
    AIService.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@app.post("/api/persons/from-event/{eid}")
async def person_from_event(eid: int, name: str = Form(...), list: str = Form("conhecido"), ctx=need("face.manage")):
    """Cadastra uma pessoa a partir da foto de um evento (ex.: rosto desconhecido)."""
    s_, a_ = _event_scope(ctx)
    e = db.one("SELECT * FROM events WHERE id = ?" + s_, (eid, *a_))
    if not e or not e["snapshot"]:
        raise HTTPException(404, "Evento sem foto")
    company = e.get("company_id") or ctx.new_company_id()
    pol = empresas.face_policy(company)
    if not (pol.get("finalidade") and pol.get("base_legal")):
        raise HTTPException(400, "Registre antes a finalidade e a base legal (Vision Face → Política de uso)")
    img = cv2.imread(str(config.SNAPSHOTS_DIR / e["snapshot"]))
    pid = db.execute("INSERT INTO persons (name, list, notes, created_at, company_id, legal_basis, purpose) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (name, list, f"Cadastrado pelo evento {eid}", time.time(), company, pol.get("base_legal"),
                      pol.get("finalidade")))
    auditoria.log_action(ctx, "pessoa_criada", name, {"id": pid, "evento": eid})
    try:
        await asyncio.to_thread(_enroll, pid, img)
    except HTTPException:
        db.execute("DELETE FROM persons WHERE id = ?", (pid,))
        raise
    AIService.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


class PersonUpdate(BaseModel):
    name: str
    list: str = "conhecido"
    notes: str = ""


@app.put("/api/persons/{pid}")
def update_person(pid: int, body: PersonUpdate, ctx=need("face.manage")):
    _person_check(ctx, pid)
    auditoria.log_action(ctx, "pessoa_alterada", body.name, {"id": pid, "lista": body.list})
    db.execute("UPDATE persons SET name=?, list=?, notes=? WHERE id=?", (body.name, body.list, body.notes, pid))
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@app.delete("/api/persons/{pid}")
def delete_person(pid: int, ctx=need("face.manage")):
    p = _person_check(ctx, pid)
    auditoria.log_action(ctx, "pessoa_excluida", p["name"], {"id": pid})
    _saude.delete_person(pid)
    return {"ok": True}


@app.get("/media/faces/{name}")
def face_file(name: str, ctx=need("face.view")):
    p = (config.FACES_DIR / name).resolve()
    if config.FACES_DIR.resolve() != p.parent or not p.exists():
        raise HTTPException(404)
    pid = name.split("_", 1)[0]
    if pid.isdigit():
        _person_check(ctx, int(pid))
    return FileResponse(p, media_type="image/jpeg")


# ====================================================================== placas
class PlateIn(BaseModel):
    plate: str
    list: str = "permitida"
    owner: str = ""
    notes: str = ""
    model: str = ""
    color: str = ""
    unit: str = ""
    valid_until: float | None = None


PLATE_LISTS = ("permitida", "bloqueada", "monitorada", "visitante")


def _plate_check(ctx, pid: int) -> dict:
    p = db.one("SELECT * FROM plates WHERE id = ?", (pid,))
    if not p:
        raise HTTPException(404)
    ctx.own_company(p["company_id"])
    return p


def _norm_plate(p: str) -> str:
    return "".join(ch for ch in p.upper() if ch.isalnum())


@app.get("/api/plates")
def list_plates(ctx=need("lpr.view")):
    s_, a_ = ctx.company_sql()
    return db.query("SELECT * FROM plates WHERE 1=1" + s_ + " ORDER BY plate", tuple(a_))


@app.post("/api/plates")
def create_plate(body: PlateIn, ctx=need("lpr.manage")):
    plate = _norm_plate(body.plate)
    if not re.fullmatch(r"[A-Z0-9]{5,8}", plate):
        raise HTTPException(400, "Placa inválida")
    if body.list not in PLATE_LISTS:
        raise HTTPException(400, "Lista inválida")
    try:
        pid = db.execute("INSERT INTO plates (plate, list, owner, notes, created_at, company_id, model, color, unit, "
                         "valid_until) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (plate, body.list, body.owner, body.notes, time.time(), ctx.new_company_id(),
                          body.model, body.color, body.unit, body.valid_until))
    except Exception:
        raise HTTPException(400, "Placa já cadastrada")
    auditoria.log_action(ctx, "placa_cadastrada", plate, {"lista": body.list})
    return db.one("SELECT * FROM plates WHERE id = ?", (pid,))


@app.put("/api/plates/{pid}")
def update_plate(pid: int, body: PlateIn, ctx=need("lpr.manage")):
    old = _plate_check(ctx, pid)
    if body.list not in PLATE_LISTS:
        raise HTTPException(400, "Lista inválida")
    db.execute("UPDATE plates SET plate=?, list=?, owner=?, notes=?, model=?, color=?, unit=?, valid_until=? WHERE id=?",
               (_norm_plate(body.plate), body.list, body.owner, body.notes, body.model, body.color, body.unit,
                body.valid_until, pid))
    auditoria.log_action(ctx, "placa_alterada", old["plate"], {"lista": [old["list"], body.list]})
    return db.one("SELECT * FROM plates WHERE id = ?", (pid,))


@app.delete("/api/plates/{pid}")
def delete_plate(pid: int, ctx=need("lpr.manage")):
    old = _plate_check(ctx, pid)
    db.execute("DELETE FROM plates WHERE id = ?", (pid,))
    auditoria.log_action(ctx, "placa_excluida", old["plate"])
    return {"ok": True}


# ====================================================================== registro diário de placas
@app.get("/api/plate-reads")
def plate_reads(q: str = "", since: str | None = None, until: str | None = None, camera_id: int | None = None,
                limit: int = 300, ctx=need("lpr.view")):
    from . import plates_log

    if camera_id:
        ctx.check_camera(camera_id)
    ids = ctx.camera_ids()
    rows = [r for r in plates_log.search(q, since, until, camera_id, limit)
            if ids is None or set(r["cameras"]) & ids]
    s_, a_ = ctx.company_sql()
    lists = {r["plate"]: r for r in db.query("SELECT plate, list, owner FROM plates WHERE 1=1" + s_, tuple(a_))}
    for r in rows:
        info = lists.get(r["plate"])
        r["list"], r["owner"] = (info["list"], info["owner"]) if info else (None, None)
    return rows


@app.get("/api/plate-reads.csv")
def plate_reads_csv(q: str = "", since: str | None = None, until: str | None = None, camera_id: int | None = None,
                    ctx=need("lpr.view", "reports.export")):
    import csv
    import io
    from datetime import datetime

    from . import plates_log

    names = {c["id"]: c["name"] for c in db.query("SELECT id, name FROM cameras")}
    ids = ctx.camera_ids()
    auditoria.log_action(ctx, "relatorio_exportado", "placas", {"formato": "csv", "q": q})
    buf = io.StringIO()
    wr = csv.writer(buf, delimiter=";")
    wr.writerow(["Placa", "Dia", "Primeira leitura", "Última leitura", "Leituras", "Câmeras", "Confiança"])
    for r in plates_log.search(q, since, until, camera_id, 2000):
        if ids is not None and not set(r["cameras"]) & ids:
            continue
        wr.writerow([r["plate"], datetime.strptime(r["day"], "%Y-%m-%d").strftime("%d/%m/%Y"),
                     datetime.fromtimestamp(r["first_ts"]).strftime("%H:%M:%S"),
                     datetime.fromtimestamp(r["last_ts"]).strftime("%H:%M:%S"), r["count"],
                     ", ".join(names.get(c, f"Câmera {c}") for c in r["cameras"]), f"{r['best_conf']:.2f}"])
    # BOM para o Excel abrir os acentos corretamente
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="placas.csv"'})


# ====================================================================== gravações
@app.get("/api/recordings/days")
def recording_days(camera_id: int, ctx=need("playback.view")):
    ctx.check_camera(camera_id)
    rows = db.query("SELECT DISTINCT date(start_ts, 'unixepoch', 'localtime') AS d FROM recordings "
                    "WHERE camera_id = ? ORDER BY d DESC", (camera_id,))
    return [r["d"] for r in rows]


@app.get("/api/recordings")
def list_recordings(camera_id: int, date: str | None = None, ctx=need("playback.view")):
    ctx.check_camera(camera_id)
    day = datetime.strptime(date, "%Y-%m-%d") if date else datetime.now().replace(hour=0, minute=0, second=0)
    start = day.timestamp()
    rows = db.query("SELECT * FROM recordings WHERE camera_id = ? AND start_ts >= ? AND start_ts < ? "
                    "ORDER BY start_ts", (camera_id, start, start + 86400))
    evts = db.query("SELECT id, ts, type, title FROM events WHERE camera_id = ? AND ts >= ? AND ts < ? "
                    "ORDER BY ts", (camera_id, start, start + 86400))
    return {"segments": rows, "events": evts}


@app.get("/media/recordings/{cam}/{day}/{name}")
def recording_file(cam: str, day: str, name: str, h264: int = 0, ss: float = 0, ctx=need("playback.view")):
    """Trecho gravado. h264=1: versão compatível (convertida para H.264) para quem não toca o formato original."""
    if cam.isdigit():
        ctx.check_camera(int(cam))
    elif ctx.camera_ids() is not None:
        raise HTTPException(404)
    try:
        p = recorder.segment_path(f"{cam}/{day}/{name}")
    except ValueError:
        raise HTTPException(400)
    if not p.exists():
        raise HTTPException(404)
    if h264:
        from . import compat

        try:
            body = compat.stream(p, max(0.0, ss))
        except compat.CompatError as e:
            raise HTTPException(503, f"Não foi possível converter a gravação para H.264: {e}")
        return StreamingResponse(body, media_type="video/mp4", headers={"Cache-Control": "no-store"})
    return FileResponse(p, media_type="video/mp4")


class ExportIn(BaseModel):
    camera_id: int
    start: float
    end: float
    h264: bool = False     # converte para H.264 (abre em qualquer computador); senão, formato original


@app.post("/api/recordings/export")
def export_clip(body: ExportIn, ctx=need("recordings.export")):
    """Gera um único MP4 do intervalo pedido (para entregar como prova, por exemplo)."""
    ctx.check_camera(body.camera_id)
    auditoria.log_action(ctx, "video_exportado", str(body.camera_id),
                         {"inicio": datetime.fromtimestamp(body.start).isoformat(),
                          "fim": datetime.fromtimestamp(body.end).isoformat(), "h264": body.h264})
    if body.end <= body.start or body.end - body.start > 3 * 3600:
        raise HTTPException(400, "Intervalo inválido (máximo 3 horas)")
    segs = db.query("SELECT * FROM recordings WHERE camera_id = ? AND end_ts >= ? AND start_ts <= ? "
                    "ORDER BY start_ts", (body.camera_id, body.start, body.end))
    if not segs:
        raise HTTPException(404, "Sem gravação nesse intervalo")
    out_dir = config.DATA_DIR / "exports"
    out_dir.mkdir(exist_ok=True)
    lst = out_dir / f"list_{int(time.time() * 1000)}.txt"
    offset = max(0.0, body.start - segs[0]["start_ts"])
    # Cópia direta: "inpoint" no primeiro trecho faz o corte incluir o quadro-chave anterior (sem ele o vídeo
    # sai vazio). Conversão para H.264: o FFmpeg decodifica tudo e corta no instante exato (-ss na saída).
    entries = []
    for i, s in enumerate(segs):
        entries.append(f"file '{(config.RECORDINGS_DIR / s['path']).as_posix()}'\n")
        if i == 0 and offset > 0 and not body.h264:
            entries.append(f"inpoint {offset:.3f}\n")
    lst.write_text("".join(entries))
    name = f"camera{body.camera_id}_{datetime.fromtimestamp(body.start):%Y%m%d_%H%M%S}.mp4"
    out = out_dir / name
    cut = ["-ss", f"{offset:.2f}"] if body.h264 else []
    cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
           *cut, "-t", f"{body.end - body.start:.2f}", "-c", "copy",
           "-movflags", "+faststart", str(out)]
    if body.h264:
        from . import compat

        i = cmd.index("-c")
        cmd[i:i + 2] = compat.export_args()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600 if body.h264 else 600,
                       creationflags=recorder.NO_WINDOW)
    lst.unlink(missing_ok=True)
    if r.returncode != 0 or not out.exists():
        raise HTTPException(500, f"Falha ao exportar: {r.stderr.strip()[-300:]}")
    if out.stat().st_size < 2048:
        out.unlink(missing_ok=True)
        raise HTTPException(500, "O arquivo exportado ficou sem vídeo. Tente um intervalo um pouco maior.")
    from .reproducao import _sha256

    cam = db.one("SELECT name FROM cameras WHERE id = ?", (body.camera_id,)) or {"name": f"#{body.camera_id}"}
    db.execute("INSERT INTO exports (ts, user_id, username, company_id, kind, source, camera_ids, camera_names, "
               "start_ts, end_ts, stamped, h264, filename, size, sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (time.time(), ctx.user.get("id"), ctx.user.get("username"), ctx.company_id, "mp4", "local",
                json.dumps([body.camera_id]), json.dumps([cam["name"]], ensure_ascii=False), body.start, body.end,
                0, int(body.h264), name, out.stat().st_size, _sha256(out)))
    return FileResponse(out, media_type="video/mp4", filename=name)


# ====================================================================== sistema
@app.get("/api/system")
def system(ctx=need("dashboard.view")):
    import os

    load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
    return {
        "app_name": config.APP_NAME,
        "version": config.VERSION,
        "ai_providers": providers(),
        "detector_model": desempenho.detector_model(),
        "face_model": config.FACE_REC_MODEL,
        "cpu_count": os.cpu_count(),
        "load": load,
        "storage": recorder.storage_info(),
        "cameras": {cid: w.status() for cid, w in manager.workers.items()
                    if ctx.camera_ids() is None or cid in ctx.camera_ids()},
        "ai": ai_status(),
    }


def ai_status() -> dict:
    """Carga da IA: o que está ligado, quanto está sendo feito e se o servidor está no limite."""
    p = ai_plan()
    cams = [w for w in manager.workers.values() if w.analytics.cfg.get("enabled")]
    wanted = done = detected = 0.0
    behind = 0
    for w in cams:
        target = float(w.analytics.cfg.get("fps", 5))
        got, det = w.analytics.rates()
        wanted += target
        done += got
        detected += det
        if w.online and got < target * 0.7:
            behind += 1
    return {
        "settings": desempenho.get(),
        "plan": {"accelerator": p.accelerator, "devices": p.devices, "workers": p.workers,
                 "threads": p.threads, "max_batch": p.max_batch, "plate_workers": p.plate_workers},
        "engines": AIService.metrics(),
        "cameras": len(cams),
        "lpr_cameras": sum(1 for w in cams if w.analytics.cfg["lpr"].get("enabled")),
        "face_cameras": sum(1 for w in cams if w.analytics.cfg["face"].get("enabled")),
        "wanted_fps": round(wanted, 1),
        "done_fps": round(done, 1),
        "detect_fps": round(detected, 1),
        # Câmeras recebendo menos de 70% das análises pedidas (servidor no limite)
        "behind": behind,
    }


class AISettingsIn(BaseModel):
    model: str | None = None
    motion_saver: bool | None = None


@app.get("/api/ai/settings")
def get_ai_settings(_=need("dashboard.view")):
    return {**desempenho.get(), "models": list(desempenho.MODELS),
            "env_model": bool(__import__("os").environ.get("VMS_DETECTOR_MODEL"))}


@app.put("/api/ai/settings")
def put_ai_settings(body: AISettingsIn, ctx=need("settings.manage")):
    auditoria.log_action(ctx, "configuracao", "desempenho da IA", body.model_dump())
    if body.model is not None and body.model not in desempenho.MODELS:
        raise HTTPException(400, "Modelo desconhecido")
    out = desempenho.update(model=body.model, motion_saver=body.motion_saver)
    if body.model is not None and AIService._detector is not None:
        # Troca o detector já na próxima análise (sem reiniciar o servidor)
        threading.Thread(target=AIService.detector, daemon=True).start()
    return out


# ====================================================================== busca de câmeras na rede
@app.get("/api/discovery")
def discover_cameras(_=need("cameras.manage")):
    from urllib.parse import urlparse

    from . import discovery

    hosts = set()
    for c in db.query("SELECT main_url FROM cameras"):
        try:
            hosts.add(urlparse(c["main_url"]).hostname)
        except ValueError:
            pass
    return discovery.discover({h for h in hosts if h})


class OnvifStreamsIn(BaseModel):
    ip: str
    onvif_port: int = 80
    username: str = ""
    password: str = ""
    camera_id: int | None = None


def _saved_password(password: str, camera_id: int | None, ctx) -> str:
    if password == seguranca.MASK and camera_id:
        ctx.check_camera(camera_id)
        from .onvif import credentials_from_rtsp

        c = db.one("SELECT main_url FROM cameras WHERE id = ?", (camera_id,))
        return credentials_from_rtsp(seguranca.open_url(c["main_url"]))[2] if c else ""
    return password


@app.post("/api/discovery/streams")
def discover_streams(body: OnvifStreamsIn, ctx=need("cameras.manage")):
    """Pergunta à câmera (ONVIF) os endereços RTSP exatos."""
    cam = onvif.OnvifCamera(body.ip.strip(), body.onvif_port, body.username,
                            _saved_password(body.password, body.camera_id, ctx))
    try:
        return cam.stream_uris()
    except onvif.OnvifError as e:
        raise HTTPException(400, str(e))


class RtspDetectIn(BaseModel):
    ip: str
    port: int = 554
    username: str = ""
    password: str = ""
    channel: int = 1
    brand: str = ""
    camera_id: int | None = None


@app.post("/api/discovery/rtsp")
def discover_rtsp(body: RtspDetectIn, ctx=need("cameras.manage")):
    """Acha o endereço RTSP da câmera sem ONVIF (testa os caminhos dos fabricantes direto na porta RTSP)."""
    from . import rtsp_detect

    try:
        r = rtsp_detect.detect(body.ip, body.port, body.username,
                               _saved_password(body.password, body.camera_id, ctx), body.channel, body.brand)
        if body.camera_id and body.password == seguranca.MASK:
            r["main_url"], r["sub_url"] = seguranca.mask_url(r["main_url"]), seguranca.mask_url(r["sub_url"])
        return r
    except rtsp_detect.DetectError as e:
        raise HTTPException(400, str(e))


# ====================================================================== gravadores DVR/NVR
class RecorderIn(BaseModel):
    brand: str = "intelbras"
    host: str
    http_port: int = 80
    rtsp_port: int = 554
    username: str = ""
    password: str = ""


def _recorder_call(fn):
    from . import nvr

    try:
        return fn()
    except nvr.RecorderError as e:
        raise HTTPException(400, str(e))


@app.post("/api/recorders/scan")
def scan_recorder(body: RecorderIn, _=need("cameras.manage")):
    """Lê os canais do gravador (com os nomes cadastrados nele)."""
    from . import nvr

    rec = nvr.Recorder(body.brand, body.host, body.http_port, body.rtsp_port, body.username, body.password)
    return _recorder_call(rec.info)


class ProbeManyIn(BaseModel):
    urls: list[str]


@app.post("/api/recorders/probe")
def probe_many(body: ProbeManyIn, _=need("cameras.manage")):
    """Testa vários canais ao mesmo tempo (quais têm câmera ligada)."""
    from concurrent.futures import ThreadPoolExecutor

    from .video import probe

    def one(url):
        if not url:
            return {"ok": False, "error": "sem endereço"}
        info, err = probe(url)
        return {"ok": bool(info), "error": err, **(info or {})}

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, body.urls[:128]))


class ChannelIn(BaseModel):
    channel: int
    name: str
    main_url: str
    sub_url: str = ""


class RecorderImport(RecorderIn):
    name: str
    model: str = ""
    group_name: str = ""
    record: bool = False
    channels: list[ChannelIn]


@app.post("/api/recorders")
def import_recorder(body: RecorderImport, ctx=need("cameras.manage")):
    """Cadastra o gravador e todas as câmeras escolhidas de uma vez."""
    if not body.channels:
        raise HTTPException(400, "Escolha pelo menos um canal")
    company = ctx.new_company_id()
    try:
        licenca.check_cameras(len(body.channels), company)
    except licenca.LicenseError as e:
        raise HTTPException(402, str(e))
    rid = db.execute(
        "INSERT INTO recorders (name, brand, host, http_port, rtsp_port, username, password, model, created_at, "
        "company_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (body.name.strip() or body.host, body.brand, body.host.strip(), body.http_port, body.rtsp_port,
         body.username, seguranca.encrypt(body.password), body.model, time.time(), company))
    auditoria.log_action(ctx, "gravador_criado", body.name or body.host, {"canais": len(body.channels)})
    group = body.group_name.strip() or body.name.strip() or body.host
    ids = []
    for ch in body.channels:
        cid = db.execute(
            "INSERT INTO cameras (name, main_url, sub_url, enabled, record, analytics, created_at, group_name, "
            "onvif_port, recorder_id, channel, company_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (ch.name.strip() or f"Canal {ch.channel}", seguranca.seal_url(ch.main_url),
             seguranca.seal_url(ch.sub_url or None), 1, int(body.record), "{}", time.time(), group, body.http_port, rid,
             ch.channel, company))
        ids.append(cid)
    for cid in ids:
        manager.restart(cid)
    return {"id": rid, "cameras": len(ids)}


@app.get("/api/recorders")
def list_recorders(ctx=need("cameras.view")):
    s_, a_ = ctx.company_sql("r.company_id")
    rows = db.query("SELECT r.id, r.name, r.brand, r.host, r.http_port, r.rtsp_port, r.model, r.company_id, "
                    "(SELECT COUNT(*) FROM cameras c WHERE c.recorder_id = r.id) AS cameras FROM recorders r WHERE 1=1"
                    + s_ + " ORDER BY r.name", tuple(a_))
    return rows


@app.delete("/api/recorders/{rid}")
def delete_recorder(rid: int, cameras: bool = False, ctx=need("cameras.manage")):
    rec = db.one("SELECT * FROM recorders WHERE id = ?", (rid,))
    if not rec:
        raise HTTPException(404)
    ctx.own_company(rec["company_id"])
    auditoria.log_action(ctx, "gravador_excluido", rec["name"], {"cameras_removidas": cameras})
    if cameras:
        for c in db.query("SELECT id FROM cameras WHERE recorder_id = ?", (rid,)):
            manager.remove(c["id"])
        db.execute("DELETE FROM cameras WHERE recorder_id = ?", (rid,))
    else:
        db.execute("UPDATE cameras SET recorder_id = NULL, channel = NULL WHERE recorder_id = ?", (rid,))
    db.execute("DELETE FROM recorders WHERE id = ?", (rid,))
    return {"ok": True}


def _device_of(cam: dict, rec_row: dict | None):
    """Aparelho que guarda as gravações da câmera e o canal dela nele (ou None).

    - Câmera importada de um gravador Intelbras/Dahua ou Hikvision: o gravador cadastrado.
    - Gravador que entrou como ONVIF, mas o endereço é do padrão Intelbras/Hikvision: usa a API do fabricante.
    - Câmera cadastrada direto pelo endereço RTSP do NVD/NVR (ou de uma câmera com cartão): o próprio aparelho.
    """
    from . import nvr

    by_url = nvr.device_from_url(seguranca.open_url(cam.get("main_url")))
    if by_url and cam.get("onvif_port"):
        by_url[0].http_port = int(cam["onvif_port"])  # nos Intelbras/Dahua e Hikvision, ONVIF e HTTP usam a mesma porta
    if rec_row and cam.get("channel"):
        r = nvr.from_row(rec_row)
        if r.supports_playback():
            return r, cam["channel"]
        if by_url and by_url[0].host == r.host:
            r.brand = by_url[0].brand
            return r, cam["channel"]
    return by_url


def _dvr_label(cam: dict, rec_row: dict | None) -> dict | None:
    from . import nvr

    url = seguranca.open_url(cam.get("main_url"))
    if rec_row and cam.get("channel") and (rec_row["brand"] in ("intelbras", "hikvision") or nvr.device_from_url(url)):
        return {"name": rec_row["name"], "channel": cam["channel"]}
    dev = nvr.device_from_url(url)
    if dev:
        return {"name": f"{'Intelbras/Dahua' if dev[0].brand == 'intelbras' else 'Hikvision'} {dev[0].host}",
                "channel": dev[1]}
    return None


def _camera_recorder(cid: int):
    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    if not cam:
        raise HTTPException(404, "Câmera não encontrada")
    rec = db.one("SELECT * FROM recorders WHERE id = ?", (cam["recorder_id"],)) if cam.get("recorder_id") else None
    dev = _device_of(cam, rec)
    if not dev:
        raise HTTPException(400, "Esta câmera não está ligada a um DVR/NVR Intelbras/Dahua ou Hikvision")
    return cam, dev[0], dev[1]


@app.get("/api/cameras/{cid}/timeline")
def camera_timeline(cid: int, start: float, end: float, dvr: bool = False, ctx=need("playback.view")):
    """Dados da linha do tempo de uma câmera num intervalo (carregados sob demanda, só o que está na tela):
    trechos gravados no Vision IA, trechos do gravador (se pedido), eventos e marcadores."""
    ctx.check_camera(cid)
    if end <= start or end - start > 3 * 86400:
        raise HTTPException(400, "Intervalo inválido (máximo 3 dias)")
    now = time.time()
    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    seg_len = config.SEGMENT_SECONDS
    if end > now - 3600:
        try:
            recorder.index_camera(cid)
        except OSError:
            pass
    local = []
    for r in db.query("SELECT path, start_ts, end_ts FROM recordings WHERE camera_id = ? AND start_ts < ? "
                      "AND COALESCE(end_ts, start_ts + ?) > ? ORDER BY start_ts LIMIT 3000",
                      (cid, end, seg_len, start)):
        e = r["end_ts"] or r["start_ts"] + seg_len
        if e >= now - 45:       # trecho que ainda está sendo gravado: vai até agora
            e = max(r["start_ts"], min(now, r["start_ts"] + seg_len + 5))
        local.append({"path": r["path"], "start": r["start_ts"], "end": e})
    rec_row = db.one("SELECT * FROM recorders WHERE id = ?", (cam["recorder_id"],)) if cam.get("recorder_id") else None
    device = _device_of(cam, rec_row)
    nvr_info = {"available": bool(device)}
    if device and dvr:
        from . import nvr

        try:
            nvr_info["segments"] = [{"start": x["start"], "end": x["end"]} for x in
                                    device[0].find_records(device[1], datetime.fromtimestamp(start),
                                                           datetime.fromtimestamp(end))]
        except nvr.RecorderError as e:
            log.warning("timeline: gravador %s (canal %s): %s", device[0].host, device[1], e)
            nvr_info.update(segments=[], warning=str(e))
    ev_sql, ev_args = acesso.event_scope(ctx)
    evts = db.query("SELECT id, ts, type, title, priority FROM events WHERE camera_id = ? AND ts >= ? AND ts < ?"
                    + ev_sql + " ORDER BY ts LIMIT 600", (cid, start, end, *ev_args))
    marks = db.query("SELECT id, ts, title, category, username FROM markers WHERE camera_id = ? AND ts >= ? AND ts < ? "
                     "ORDER BY ts", (cid, start, end))
    from . import atividade

    motion = [{"start": x["start"], "end": x["end"]} for x in atividade.intervals(cid, start, end, "movimento")]
    w = manager.get(cid)
    status = w.status() if w else {"online": False}
    return {"camera": {"id": cid, "name": cam["name"], "enabled": bool(cam["enabled"]), "record": bool(cam["record"]),
                       "online": bool(status.get("online")), "error": status.get("live_error")},
            "start": start, "end": end, "now": now, "local": local, "nvr": nvr_info, "events": evts, "markers": marks,
            "motion": motion}


@app.get("/api/cameras/{cid}/dvr/records")
def dvr_records(cid: int, date: str, ctx=need("playback.view")):
    from . import nvr

    ctx.check_camera(cid)
    cam, rec, ch = _camera_recorder(cid)
    start, end = nvr.day_bounds(date)
    try:
        return {"segments": rec.find_records(ch, start, end)}
    except nvr.RecorderError as e:
        # A lista vem pela API HTTP; o vídeo vem pelo RTSP. Sem a lista, ainda dá para assistir por horário.
        log.warning("lista de gravações do gravador %s (canal %s): %s", rec.host, ch, e)
        return {"segments": [], "warning": str(e)}


@app.websocket("/api/cameras/{cid}/dvr/play")
async def dvr_play(ws: WebSocket, cid: int, start: float):
    """Reproduz a gravação do DVR/NVR a partir de 'start': imagens JPEG (binário) e o horário atual (JSON)."""
    from datetime import datetime

    from .video import FFmpegReader

    user = auth.read_token(ws.cookies.get(auth.COOKIE))
    ctx = acesso.build(None, user) if user else None
    if not user or user["must_change"] or not ctx.can("playback.view"):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        ctx.check_camera(cid)
        cam, rec, ch = _camera_recorder(cid)
    except HTTPException as e:
        await ws.send_json({"error": e.detail})
        await ws.close()
        return
    begin = datetime.fromtimestamp(start)
    url = rec.playback_url(ch, begin, begin.replace(hour=23, minute=59, second=59))
    reader = FFmpegReader(url)
    try:
        if not await asyncio.to_thread(reader.open):
            await ws.send_json({"error": reader.error or "o gravador não enviou o vídeo"})
            return
        t0 = None
        last_t = 0.0
        while True:
            frame = await asyncio.to_thread(reader.read)
            if frame is None:
                await ws.send_json({"end": True, "error": reader.error or "o gravador não enviou o vídeo"})
                break
            if t0 is None:
                await ws.send_json({"started": start, "width": reader.width, "height": reader.height})
            t0 = t0 or time.monotonic()
            ok, buf = await asyncio.to_thread(cv2.imencode, ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                await ws.send_bytes(buf.tobytes())
            now = time.monotonic()
            if now - last_t >= 0.5:
                last_t = now
                await ws.send_json({"t": start + (now - t0)})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        reader.close()


@app.get("/api/cameras/{cid}/dvr/export")
def dvr_export(cid: int, start: float, end: float, ctx=need("recordings.export")):
    """Baixa um trecho da gravação do DVR/NVR em MP4."""
    ctx.check_camera(cid)
    auditoria.log_action(ctx, "video_exportado", str(cid), {"origem": "gravador", "inicio": start, "fim": end})
    from datetime import datetime

    from .recorder import _ffmpeg_input_args

    if end <= start or end - start > 30 * 60:
        raise HTTPException(400, "Intervalo inválido (máximo 30 minutos)")
    cam, rec, ch = _camera_recorder(cid)
    url = rec.playback_url(ch, datetime.fromtimestamp(start), datetime.fromtimestamp(end))
    out_dir = config.DATA_DIR / "exports"
    out_dir.mkdir(exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", cam["name"]).strip("._") or "camera"
    name = f"{safe}_{datetime.fromtimestamp(start):%Y%m%d_%H%M%S}.mp4"
    out = out_dir / f"dvr_{int(time.time() * 1000)}.mp4"
    cmd = [config.FFMPEG, "-y", *_ffmpeg_input_args(url), "-t", f"{end - start:.0f}", "-map", "0:v:0",
           "-c:v", "copy", "-an", "-movflags", "+faststart", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=(end - start) + 120,
                           creationflags=recorder.NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "O gravador demorou demais para enviar o trecho")
    if r.returncode != 0 or not out.exists() or out.stat().st_size < 1024:
        raise HTTPException(500, f"Falha ao baixar do gravador: {(r.stderr or '').strip()[-300:]}")
    return FileResponse(out, media_type="video/mp4", filename=name)


# ====================================================================== PTZ
def _ptz(cid: int):
    """Controlador PTZ da câmera (Intelbras/Dahua HTTP, Hikvision ISAPI ou ONVIF)."""
    from . import ptz

    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    if not cam:
        raise HTTPException(404, "Câmera não encontrada")
    rec = db.one("SELECT * FROM recorders WHERE id = ?", (cam["recorder_id"],)) if cam.get("recorder_id") else None
    try:
        return ptz.for_camera(cam, rec)
    except ptz.PtzError as e:
        raise HTTPException(400, str(e))


def _ptz_call(fn):
    from . import ptz

    try:
        return fn()
    except ptz.PtzError as e:
        raise HTTPException(400, str(e))


class PtzMove(BaseModel):
    pan: float = 0
    tilt: float = 0
    zoom: float = 0
    focus: float = 0
    iris: float = 0


@app.get("/api/cameras/{cid}/ptz")
def ptz_info(cid: int, ctx=need("live.view")):
    ctx.check_camera(cid)
    try:
        c = _ptz(cid)
    except HTTPException as e:
        if e.status_code == 404:
            raise
        return {"supported": False, "error": e.detail}
    return {"supported": True, "method": c.method, "features": c.features}


@app.post("/api/cameras/{cid}/ptz/move")
def ptz_move(cid: int, body: PtzMove, ctx=need("ptz.control")):
    ctx.check_camera(cid)
    c = _ptz(cid)
    _ptz_call(lambda: c.move(body.pan, body.tilt, body.zoom, body.focus, body.iris))
    return {"ok": True}


@app.post("/api/cameras/{cid}/ptz/stop")
def ptz_stop(cid: int, ctx=need("ptz.control")):
    ctx.check_camera(cid)
    c = _ptz(cid)
    _ptz_call(c.stop)
    return {"ok": True}


@app.get("/api/cameras/{cid}/ptz/presets")
def ptz_presets(cid: int, ctx=need("ptz.control")):
    ctx.check_camera(cid)
    c = _ptz(cid)
    return _ptz_call(c.presets)


@app.post("/api/cameras/{cid}/ptz/presets/{token}/goto")
def ptz_goto(cid: int, token: str, ctx=need("ptz.control")):
    ctx.check_camera(cid)
    c = _ptz(cid)
    _ptz_call(lambda: c.goto_preset(token))
    return {"ok": True}


class PresetIn(BaseModel):
    name: str


@app.post("/api/cameras/{cid}/ptz/presets")
def ptz_set_preset(cid: int, body: PresetIn, ctx=need("ptz.manage")):
    ctx.check_camera(cid)
    c = _ptz(cid)
    token = _ptz_call(lambda: c.set_preset(body.name))
    return {"token": token}


# ====================================================================== mosaicos desenhados pelo usuário
class LayoutIn(BaseModel):
    name: str
    c: int
    r: int
    t: list[list[int]]


def _valid_layout(body: LayoutIn) -> dict:
    """Confere a grade: quadros dentro dela e sem sobreposição."""
    if not (1 <= body.c <= 12 and 1 <= body.r <= 12) or not (1 <= len(body.t) <= 64):
        raise HTTPException(400, "Grade inválida (até 12×12 e 64 quadros)")
    used = set()
    tiles = []
    for t in body.t:
        if len(t) != 4:
            raise HTTPException(400, "Quadro inválido")
        x, y, w, h = t
        if w < 1 or h < 1 or x < 0 or y < 0 or x + w > body.c or y + h > body.r:
            raise HTTPException(400, "Quadro fora da grade")
        cells = {(i, j) for i in range(x, x + w) for j in range(y, y + h)}
        if cells & used:
            raise HTTPException(400, "Quadros sobrepostos")
        used |= cells
        tiles.append([x, y, w, h])
    return {"c": body.c, "r": body.r, "t": tiles}


@app.get("/api/layouts")
def list_layouts(user=Depends(auth.current_user)):
    rows = db.query("SELECT id, name, data FROM layouts WHERE user_id = ? ORDER BY id", (user["id"],))
    for r in rows:
        r.update(json.loads(r.pop("data")))
    return rows


@app.post("/api/layouts")
def save_layout(body: LayoutIn, user=Depends(auth.current_user)):
    data = _valid_layout(body)
    lid = db.execute("INSERT INTO layouts (user_id, name, data, created_at) VALUES (?,?,?,?)",
                     (user["id"], body.name.strip()[:40] or "Meu mosaico", db.dumps(data), time.time()))
    return {"id": lid, "name": body.name, **data}


@app.delete("/api/layouts/{lid}")
def delete_layout(lid: int, user=Depends(auth.current_user)):
    db.execute("DELETE FROM layouts WHERE id = ? AND user_id = ?", (lid, user["id"]))
    return {"ok": True}


# ====================================================================== favoritos (mosaicos salvos)
class ViewIn(BaseModel):
    name: str
    data: dict


@app.get("/api/views")
def list_views(user=Depends(auth.current_user)):
    rows = db.query("SELECT id, name, data FROM views WHERE user_id = ? ORDER BY name", (user["id"],))
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


@app.post("/api/views")
def save_view(body: ViewIn, user=Depends(auth.current_user)):
    name = body.name.strip()[:60] or "Mosaico"
    existing = db.one("SELECT id FROM views WHERE user_id = ? AND name = ?", (user["id"], name))
    if existing:
        db.execute("UPDATE views SET data = ? WHERE id = ?", (db.dumps(body.data), existing["id"]))
        return {"id": existing["id"], "name": name}
    vid = db.execute("INSERT INTO views (user_id, name, data, created_at) VALUES (?,?,?,?)",
                     (user["id"], name, db.dumps(body.data), time.time()))
    return {"id": vid, "name": name}


@app.delete("/api/views/{vid}")
def delete_view(vid: int, user=Depends(auth.current_user)):
    db.execute("DELETE FROM views WHERE id = ? AND user_id = ?", (vid, user["id"]))
    return {"ok": True}


# ====================================================================== abrir ao iniciar o Windows
class AutostartIn(BaseModel):
    enabled: bool
    fullscreen: bool = False


@app.get("/api/system/autostart")
def get_autostart(_=need("dashboard.view")):
    from . import autostart

    return autostart.status()


@app.put("/api/system/autostart")
def put_autostart(body: AutostartIn, ctx=need("settings.manage")):
    auditoria.log_action(ctx, "configuracao", "abrir ao iniciar", body.model_dump())
    from . import autostart

    try:
        return autostart.set_enabled(body.enabled, body.fullscreen)
    except RuntimeError as e:
        raise HTTPException(400, str(e))


# ====================================================================== interface
app.mount("/static", StaticFiles(directory=config.WEB_DIR), name="static")


@app.get("/")
def index():
    # A versão no endereço dos arquivos força o navegador a buscar a interface nova após uma atualização
    html = (config.WEB_DIR / "index.html").read_text(encoding="utf-8")
    for ext in (".js", ".css"):
        html = html.replace(f'{ext}"', f'{ext}?v={config.VERSION}"')
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})


def _health_provider() -> dict:
    """Estado das câmeras e da IA para a amostra de saúde do servidor (Servidores e /metrics)."""
    workers = list(manager.workers.values())
    states = {w.id: bool(w.online) for w in workers}
    fps = 0.0
    queue = 0
    try:
        a = ai_status()
        fps = float(a.get("done_fps") or 0)
        queue = sum(int(e.get("queue") or 0) for e in (a.get("engines") or {}).values() if isinstance(e, dict))
        behind, ai_cams = a.get("behind", 0), a.get("cameras", 0)
    except Exception:  # noqa: BLE001
        behind = ai_cams = 0
    return {"cameras_total": len(workers), "cameras_online": sum(states.values()), "camera_states": states,
            "fps": fps, "ai_queue": queue, "ai_behind": behind, "ai_cameras": ai_cams,
            "recording": sum(1 for w in workers if getattr(w, "record_enabled", False))}


# Rotas da plataforma (depois das antigas: /api/events/stream precisa vir antes de /api/events/{id})
app.include_router(_acesso_router)
app.include_router(_operacao_router)
app.include_router(_marcadores_router)
app.include_router(_contratos_router)
app.include_router(_reproducao_router)
app.include_router(_painel_router)
app.include_router(_perfis_router)
app.include_router(_veiculos_router)
