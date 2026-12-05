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
from datetime import datetime

import cv2
import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, config, db, events, recorder
from .analytics import AIService, merged_config
from .ai.runtime import providers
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
    auth.ensure_admin()
    config.forget_admin_password()
    events.bus.loop = asyncio.get_running_loop()
    manager.start_all()
    threading.Thread(target=recorder.maintenance_loop, args=(_stop,), daemon=True).start()
    yield
    _stop.set()
    manager.stop_all()


app = FastAPI(title=config.APP_NAME, lifespan=lifespan)
User = Depends(auth.current_user)
Admin = Depends(auth.require_admin)


# ====================================================================== login
class LoginIn(BaseModel):
    username: str
    password: str
    remember: bool = False


@app.post("/api/login")
def login(body: LoginIn):
    u = db.one("SELECT * FROM users WHERE username = ?", (body.username,))
    if not u or not auth.verify_password(body.password, u["password_hash"]):
        time.sleep(1)
        raise HTTPException(401, "Usuário ou senha inválidos")
    resp = JSONResponse({"username": u["username"], "role": u["role"]})
    seconds = auth.REMEMBER_SECONDS if body.remember else auth.SESSION_SECONDS
    resp.set_cookie(auth.COOKIE, auth.make_token(u, seconds), httponly=True, samesite="strict",
                    max_age=seconds)
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/api/me")
def me(user=User):
    return {**user, "app_name": config.APP_NAME}


@app.get("/api/info")
def info():
    return {"app_name": config.APP_NAME, "version": config.VERSION}


class PasswordIn(BaseModel):
    current: str
    new: str


@app.post("/api/me/password")
def change_password(body: PasswordIn, user=User):
    u = db.one("SELECT * FROM users WHERE id = ?", (user["id"],))
    if not auth.verify_password(body.current, u["password_hash"]):
        raise HTTPException(400, "Senha atual incorreta")
    if len(body.new) < 8:
        raise HTTPException(400, "A nova senha precisa ter ao menos 8 caracteres")
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(body.new), user["id"]))
    return {"ok": True}


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "operador"


@app.get("/api/users")
def list_users(_=Admin):
    return db.query("SELECT id, username, role, created_at FROM users ORDER BY id")


@app.post("/api/users")
def create_user(body: UserIn, _=Admin):
    if body.role not in ("admin", "operador"):
        raise HTTPException(400, "Perfil inválido")
    if len(body.password) < 8:
        raise HTTPException(400, "A senha precisa ter ao menos 8 caracteres")
    try:
        uid = db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                         (body.username, auth.hash_password(body.password), body.role, time.time()))
    except Exception:
        raise HTTPException(400, "Usuário já existe")
    return {"id": uid}


@app.delete("/api/users/{uid}")
def delete_user(uid: int, user=Admin):
    if uid == user["id"]:
        raise HTTPException(400, "Você não pode excluir o próprio usuário")
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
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


def _camera_out(c: dict, recorders: dict | None = None) -> dict:
    c = dict(c)
    if c.get("recorder_id"):
        rec = (recorders or {}).get(c["recorder_id"]) or db.one("SELECT id, name, brand FROM recorders WHERE id = ?",
                                                                 (c["recorder_id"],))
        c["recorder"] = {"id": rec["id"], "name": rec["name"], "brand": rec["brand"]} if rec else None
    c["analytics"] = merged_config(json.loads(c["analytics"] or "{}"))
    w = manager.get(c["id"])
    c["status"] = w.status() if w else {"online": False}
    return c


def _stream(value: str, default: str) -> str:
    return value if value in ("auto", "main", "sub") else default


@app.get("/api/cameras")
def list_cameras(_=User):
    recs = {r["id"]: r for r in db.query("SELECT id, name, brand FROM recorders")}
    return [_camera_out(c, recs) for c in db.query("SELECT * FROM cameras ORDER BY id")]


@app.post("/api/cameras")
def create_camera(body: CameraIn, _=Admin):
    cid = db.execute(
        "INSERT INTO cameras (name, main_url, sub_url, enabled, record, analytics, created_at, group_name, onvif_port, "
        "live_stream, analytics_stream) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (body.name, body.main_url, body.sub_url or None, int(body.enabled), int(body.record), "{}", time.time(),
         body.group_name.strip() or "Grupo Padrão", body.onvif_port, _stream(body.live_stream, "auto"),
         _stream(body.analytics_stream, "sub")))
    manager.restart(cid)
    return _camera_out(db.one("SELECT * FROM cameras WHERE id = ?", (cid,)))


@app.put("/api/cameras/{cid}")
def update_camera(cid: int, body: CameraIn, _=Admin):
    db.execute("UPDATE cameras SET name=?, main_url=?, sub_url=?, enabled=?, record=?, group_name=?, onvif_port=?, "
               "live_stream=?, analytics_stream=? WHERE id=?",
               (body.name, body.main_url, body.sub_url or None, int(body.enabled), int(body.record),
                body.group_name.strip() or "Grupo Padrão", body.onvif_port, _stream(body.live_stream, "auto"),
                _stream(body.analytics_stream, "sub"), cid))
    onvif.forget(cid)
    from . import ptz
    ptz.forget(cid)
    manager.restart(cid)
    return _camera_out(db.one("SELECT * FROM cameras WHERE id = ?", (cid,)))


@app.delete("/api/cameras/{cid}")
def delete_camera(cid: int, _=Admin):
    manager.remove(cid)
    db.execute("DELETE FROM cameras WHERE id = ?", (cid,))
    return {"ok": True}


@app.put("/api/cameras/{cid}/analytics")
def update_analytics(cid: int, cfg: dict, _=Admin):
    if not db.one("SELECT id FROM cameras WHERE id = ?", (cid,)):
        raise HTTPException(404, "Câmera não encontrada")
    cfg = merged_config(cfg)
    db.execute("UPDATE cameras SET analytics = ? WHERE id = ?", (db.dumps(cfg), cid))
    w = manager.get(cid)
    if w:
        w.analytics.update_config(cfg)
    return cfg


@app.post("/api/cameras/{cid}/lpr/test")
def lpr_test(cid: int, _=Admin):
    """Lê as placas da imagem atual da câmera (fluxo principal) e devolve o resultado com a foto marcada."""
    import base64

    from .analytics import roi_pixels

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


@app.post("/api/cameras/probe")
def probe_camera(body: ProbeIn, _=Admin):
    """Testa a conexão com a câmera e informa codec e resolução."""
    from .video import probe

    info, err = probe(body.url)
    if not info:
        return {"ok": False, "error": err}
    return {"ok": True, "streams": [{**info, "codec_type": "video"}]}


@app.get("/api/cameras/{cid}/snapshot.jpg")
def snapshot(cid: int, overlay: bool = False, _=User):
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
async def live(cid: int, overlay: bool = True, fps: float = 10, _=User):
    """Vídeo ao vivo em MJPEG (funciona em qualquer navegador)."""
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
            if w.frame_seq != last:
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
    if not user:
        await ws.close(code=4401)
        return
    await ws.accept()
    subs: dict[tuple[int, bool], dict] = {}

    async def reader():
        while True:
            msg = await ws.receive_json()
            new = {}
            for s in msg.get("subs", [])[:64]:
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
            sent = False
            for (cam, overlay, hd), st in list(subs.items()):
                w = manager.get(cam)
                if not w:
                    continue
                w.touch()
                if hd:
                    w.request_hd()
                seq = w.seq(hd)
                if seq == st["seq"] or now - st["t"] < 1 / st["fps"]:
                    continue
                data = await asyncio.to_thread(w.jpeg, overlay, 75, hd)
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
                until: float | None = None, q: str | None = None, limit: int = 100, offset: int = 0, _=User):
    sql, args = "SELECT * FROM events WHERE 1=1", []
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
    return rows


@app.get("/api/event-types")
def event_types(_=User):
    return events.EVENT_TYPES


@app.post("/api/events/{eid}/ack")
def ack_event(eid: int, _=User):
    db.execute("UPDATE events SET acknowledged = 1 WHERE id = ?", (eid,))
    return {"ok": True}


@app.get("/api/events/stream")
async def event_stream(request: Request, _=User):
    q = events.bus.subscribe()

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/media/snapshots/{day}/{name}")
def snapshot_file(day: str, name: str, _=User):
    p = (config.SNAPSHOTS_DIR / day / name).resolve()
    if config.SNAPSHOTS_DIR.resolve() not in p.parents or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")


# ====================================================================== contagem
@app.get("/api/counts")
def counts(camera_id: int | None = None, since: float | None = None, until: float | None = None,
           group: str = "hour", _=User):
    size = {"minute": 60, "hour": 3600, "day": 86400}.get(group, 3600)
    since = since or time.time() - 86400
    until = until or time.time()
    sql = f"""SELECT camera_id, rule_id, (bucket / {size}) * {size} AS t, label, direction, SUM(value) AS n
              FROM counts WHERE bucket >= ? AND bucket <= ?"""
    args: list = [int(since), int(until)]
    if camera_id:
        sql += " AND camera_id = ?"; args.append(camera_id)
    sql += " GROUP BY camera_id, rule_id, t, label, direction ORDER BY t"
    return db.query(sql, tuple(args))


# ====================================================================== pessoas (rostos)
def _person_out(p: dict) -> dict:
    p = dict(p)
    p["photos"] = [r["photo"] for r in db.query(
        "SELECT photo FROM face_embeddings WHERE person_id = ? AND photo IS NOT NULL", (p["id"],))]
    return p


@app.get("/api/persons")
def list_persons(_=User):
    return [_person_out(p) for p in db.query("SELECT * FROM persons ORDER BY name")]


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
    cv2.imwrite(str(config.FACES_DIR / name), crop if crop.size else aligned)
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
                        photos: list[UploadFile] = File(...), _=Admin):
    images = [_decode_upload(await f.read()) for f in photos]
    pid = db.execute("INSERT INTO persons (name, list, notes, created_at) VALUES (?,?,?,?)",
                     (name, list, notes, time.time()))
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
async def add_person_photo(pid: int, photo: UploadFile = File(...), _=Admin):
    if not db.one("SELECT id FROM persons WHERE id = ?", (pid,)):
        raise HTTPException(404)
    await asyncio.to_thread(_enroll, pid, _decode_upload(await photo.read()))
    AIService.reload_gallery()
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@app.post("/api/persons/from-event/{eid}")
async def person_from_event(eid: int, name: str = Form(...), list: str = Form("conhecido"), _=Admin):
    """Cadastra uma pessoa a partir da foto de um evento (ex.: rosto desconhecido)."""
    e = db.one("SELECT * FROM events WHERE id = ?", (eid,))
    if not e or not e["snapshot"]:
        raise HTTPException(404, "Evento sem foto")
    img = cv2.imread(str(config.SNAPSHOTS_DIR / e["snapshot"]))
    pid = db.execute("INSERT INTO persons (name, list, notes, created_at) VALUES (?,?,?,?)",
                     (name, list, f"Cadastrado pelo evento {eid}", time.time()))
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
def update_person(pid: int, body: PersonUpdate, _=Admin):
    db.execute("UPDATE persons SET name=?, list=?, notes=? WHERE id=?", (body.name, body.list, body.notes, pid))
    return _person_out(db.one("SELECT * FROM persons WHERE id = ?", (pid,)))


@app.delete("/api/persons/{pid}")
def delete_person(pid: int, _=Admin):
    for r in db.query("SELECT photo FROM face_embeddings WHERE person_id = ?", (pid,)):
        if r["photo"]:
            (config.FACES_DIR / r["photo"]).unlink(missing_ok=True)
    db.execute("DELETE FROM persons WHERE id = ?", (pid,))
    AIService.reload_gallery()
    return {"ok": True}


@app.get("/media/faces/{name}")
def face_file(name: str, _=User):
    p = (config.FACES_DIR / name).resolve()
    if config.FACES_DIR.resolve() != p.parent or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")


# ====================================================================== placas
class PlateIn(BaseModel):
    plate: str
    list: str = "permitida"
    owner: str = ""
    notes: str = ""


def _norm_plate(p: str) -> str:
    return "".join(ch for ch in p.upper() if ch.isalnum())


@app.get("/api/plates")
def list_plates(_=User):
    return db.query("SELECT * FROM plates ORDER BY plate")


@app.post("/api/plates")
def create_plate(body: PlateIn, _=Admin):
    try:
        pid = db.execute("INSERT INTO plates (plate, list, owner, notes, created_at) VALUES (?,?,?,?,?)",
                         (_norm_plate(body.plate), body.list, body.owner, body.notes, time.time()))
    except Exception:
        raise HTTPException(400, "Placa já cadastrada")
    return db.one("SELECT * FROM plates WHERE id = ?", (pid,))


@app.put("/api/plates/{pid}")
def update_plate(pid: int, body: PlateIn, _=Admin):
    db.execute("UPDATE plates SET plate=?, list=?, owner=?, notes=? WHERE id=?",
               (_norm_plate(body.plate), body.list, body.owner, body.notes, pid))
    return db.one("SELECT * FROM plates WHERE id = ?", (pid,))


@app.delete("/api/plates/{pid}")
def delete_plate(pid: int, _=Admin):
    db.execute("DELETE FROM plates WHERE id = ?", (pid,))
    return {"ok": True}


# ====================================================================== registro diário de placas
@app.get("/api/plate-reads")
def plate_reads(q: str = "", since: str | None = None, until: str | None = None, camera_id: int | None = None,
                limit: int = 300, _=User):
    from . import plates_log

    rows = plates_log.search(q, since, until, camera_id, limit)
    lists = {r["plate"]: r for r in db.query("SELECT plate, list, owner FROM plates")}
    for r in rows:
        info = lists.get(r["plate"])
        r["list"], r["owner"] = (info["list"], info["owner"]) if info else (None, None)
    return rows


@app.get("/api/plate-reads.csv")
def plate_reads_csv(q: str = "", since: str | None = None, until: str | None = None, camera_id: int | None = None,
                    _=User):
    import csv
    import io
    from datetime import datetime

    from . import plates_log

    names = {c["id"]: c["name"] for c in db.query("SELECT id, name FROM cameras")}
    buf = io.StringIO()
    wr = csv.writer(buf, delimiter=";")
    wr.writerow(["Placa", "Dia", "Primeira leitura", "Última leitura", "Leituras", "Câmeras", "Confiança"])
    for r in plates_log.search(q, since, until, camera_id, 2000):
        wr.writerow([r["plate"], datetime.strptime(r["day"], "%Y-%m-%d").strftime("%d/%m/%Y"),
                     datetime.fromtimestamp(r["first_ts"]).strftime("%H:%M:%S"),
                     datetime.fromtimestamp(r["last_ts"]).strftime("%H:%M:%S"), r["count"],
                     ", ".join(names.get(c, f"Câmera {c}") for c in r["cameras"]), f"{r['best_conf']:.2f}"])
    # BOM para o Excel abrir os acentos corretamente
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="placas.csv"'})


# ====================================================================== gravações
@app.get("/api/recordings/days")
def recording_days(camera_id: int, _=User):
    rows = db.query("SELECT DISTINCT date(start_ts, 'unixepoch', 'localtime') AS d FROM recordings "
                    "WHERE camera_id = ? ORDER BY d DESC", (camera_id,))
    return [r["d"] for r in rows]


@app.get("/api/recordings")
def list_recordings(camera_id: int, date: str | None = None, _=User):
    day = datetime.strptime(date, "%Y-%m-%d") if date else datetime.now().replace(hour=0, minute=0, second=0)
    start = day.timestamp()
    rows = db.query("SELECT * FROM recordings WHERE camera_id = ? AND start_ts >= ? AND start_ts < ? "
                    "ORDER BY start_ts", (camera_id, start, start + 86400))
    evts = db.query("SELECT id, ts, type, title FROM events WHERE camera_id = ? AND ts >= ? AND ts < ? "
                    "ORDER BY ts", (camera_id, start, start + 86400))
    return {"segments": rows, "events": evts}


@app.get("/media/recordings/{cam}/{day}/{name}")
def recording_file(cam: str, day: str, name: str, _=User):
    try:
        p = recorder.segment_path(f"{cam}/{day}/{name}")
    except ValueError:
        raise HTTPException(400)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="video/mp4")


class ExportIn(BaseModel):
    camera_id: int
    start: float
    end: float


@app.post("/api/recordings/export")
def export_clip(body: ExportIn, _=User):
    """Gera um único MP4 do intervalo pedido (para entregar como prova, por exemplo)."""
    if body.end <= body.start or body.end - body.start > 3 * 3600:
        raise HTTPException(400, "Intervalo inválido (máximo 3 horas)")
    segs = db.query("SELECT * FROM recordings WHERE camera_id = ? AND end_ts >= ? AND start_ts <= ? "
                    "ORDER BY start_ts", (body.camera_id, body.start, body.end))
    if not segs:
        raise HTTPException(404, "Sem gravação nesse intervalo")
    out_dir = config.DATA_DIR / "exports"
    out_dir.mkdir(exist_ok=True)
    lst = out_dir / f"list_{int(time.time() * 1000)}.txt"
    lst.write_text("".join(f"file '{(config.RECORDINGS_DIR / s['path']).as_posix()}'\n" for s in segs))
    offset = max(0.0, body.start - segs[0]["start_ts"])
    name = f"camera{body.camera_id}_{datetime.fromtimestamp(body.start):%Y%m%d_%H%M%S}.mp4"
    out = out_dir / name
    cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
           "-ss", f"{offset:.2f}", "-t", f"{body.end - body.start:.2f}", "-c", "copy",
           "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=recorder.NO_WINDOW)
    lst.unlink(missing_ok=True)
    if r.returncode != 0 or not out.exists():
        raise HTTPException(500, f"Falha ao exportar: {r.stderr.strip()[-300:]}")
    return FileResponse(out, media_type="video/mp4", filename=name)


# ====================================================================== sistema
@app.get("/api/system")
def system(_=User):
    import os

    load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
    return {
        "app_name": config.APP_NAME,
        "version": config.VERSION,
        "ai_providers": providers(),
        "detector_model": config.DETECTOR_MODEL,
        "face_model": config.FACE_REC_MODEL,
        "cpu_count": os.cpu_count(),
        "load": load,
        "storage": recorder.storage_info(),
        "cameras": {cid: w.status() for cid, w in manager.workers.items()},
    }


# ====================================================================== busca de câmeras na rede
@app.get("/api/discovery")
def discover_cameras(_=Admin):
    from urllib.parse import urlparse

    from . import discovery

    hosts = {urlparse(c["main_url"]).hostname for c in db.query("SELECT main_url FROM cameras")}
    return discovery.discover({h for h in hosts if h})


class OnvifStreamsIn(BaseModel):
    ip: str
    onvif_port: int = 80
    username: str = ""
    password: str = ""


@app.post("/api/discovery/streams")
def discover_streams(body: OnvifStreamsIn, _=Admin):
    """Pergunta à câmera (ONVIF) os endereços RTSP exatos."""
    cam = onvif.OnvifCamera(body.ip.strip(), body.onvif_port, body.username, body.password)
    try:
        return cam.stream_uris()
    except onvif.OnvifError as e:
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
def scan_recorder(body: RecorderIn, _=Admin):
    """Lê os canais do gravador (com os nomes cadastrados nele)."""
    from . import nvr

    rec = nvr.Recorder(body.brand, body.host, body.http_port, body.rtsp_port, body.username, body.password)
    return _recorder_call(rec.info)


class ProbeManyIn(BaseModel):
    urls: list[str]


@app.post("/api/recorders/probe")
def probe_many(body: ProbeManyIn, _=Admin):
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
def import_recorder(body: RecorderImport, _=Admin):
    """Cadastra o gravador e todas as câmeras escolhidas de uma vez."""
    if not body.channels:
        raise HTTPException(400, "Escolha pelo menos um canal")
    rid = db.execute(
        "INSERT INTO recorders (name, brand, host, http_port, rtsp_port, username, password, model, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (body.name.strip() or body.host, body.brand, body.host.strip(), body.http_port, body.rtsp_port,
         body.username, body.password, body.model, time.time()))
    group = body.group_name.strip() or body.name.strip() or body.host
    ids = []
    for ch in body.channels:
        cid = db.execute(
            "INSERT INTO cameras (name, main_url, sub_url, enabled, record, analytics, created_at, group_name, "
            "onvif_port, recorder_id, channel) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ch.name.strip() or f"Canal {ch.channel}", ch.main_url, ch.sub_url or None, 1, int(body.record), "{}",
             time.time(), group, body.http_port, rid, ch.channel))
        ids.append(cid)
    for cid in ids:
        manager.restart(cid)
    return {"id": rid, "cameras": len(ids)}


@app.get("/api/recorders")
def list_recorders(_=User):
    rows = db.query("SELECT r.id, r.name, r.brand, r.host, r.http_port, r.rtsp_port, r.model, "
                    "(SELECT COUNT(*) FROM cameras c WHERE c.recorder_id = r.id) AS cameras FROM recorders r ORDER BY r.name")
    return rows


@app.delete("/api/recorders/{rid}")
def delete_recorder(rid: int, cameras: bool = False, _=Admin):
    if cameras:
        for c in db.query("SELECT id FROM cameras WHERE recorder_id = ?", (rid,)):
            manager.remove(c["id"])
        db.execute("DELETE FROM cameras WHERE recorder_id = ?", (rid,))
    else:
        db.execute("UPDATE cameras SET recorder_id = NULL, channel = NULL WHERE recorder_id = ?", (rid,))
    db.execute("DELETE FROM recorders WHERE id = ?", (rid,))
    return {"ok": True}


def _camera_recorder(cid: int):
    from . import nvr

    cam = db.one("SELECT * FROM cameras WHERE id = ?", (cid,))
    if not cam:
        raise HTTPException(404, "Câmera não encontrada")
    rec = db.one("SELECT * FROM recorders WHERE id = ?", (cam["recorder_id"],)) if cam.get("recorder_id") else None
    if not rec or not cam.get("channel"):
        raise HTTPException(400, "Esta câmera não está ligada a um DVR/NVR")
    r = nvr.from_row(rec)
    if not r.supports_playback():
        raise HTTPException(400, "Gravações do aparelho disponíveis só para Intelbras/Dahua e Hikvision")
    return cam, r


@app.get("/api/cameras/{cid}/dvr/records")
def dvr_records(cid: int, date: str, _=User):
    from . import nvr

    cam, rec = _camera_recorder(cid)
    start, end = nvr.day_bounds(date)
    return {"segments": _recorder_call(lambda: rec.find_records(cam["channel"], start, end))}


@app.websocket("/api/cameras/{cid}/dvr/play")
async def dvr_play(ws: WebSocket, cid: int, start: float):
    """Reproduz a gravação do DVR/NVR a partir de 'start': imagens JPEG (binário) e o horário atual (JSON)."""
    from datetime import datetime

    from .video import FFmpegReader

    if not auth.read_token(ws.cookies.get(auth.COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        cam, rec = _camera_recorder(cid)
    except HTTPException as e:
        await ws.send_json({"error": e.detail})
        await ws.close()
        return
    begin = datetime.fromtimestamp(start)
    url = rec.playback_url(cam["channel"], begin, begin.replace(hour=23, minute=59, second=59))
    reader = FFmpegReader(url)
    try:
        if not await asyncio.to_thread(reader.open):
            await ws.send_json({"error": reader.error or "o gravador não enviou o vídeo"})
            return
        await ws.send_json({"started": start, "width": reader.width, "height": reader.height})
        t0 = None
        last_t = 0.0
        while True:
            frame = await asyncio.to_thread(reader.read)
            if frame is None:
                await ws.send_json({"end": True, "error": reader.error})
                break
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
def dvr_export(cid: int, start: float, end: float, _=User):
    """Baixa um trecho da gravação do DVR/NVR em MP4."""
    from datetime import datetime

    from .recorder import _ffmpeg_input_args

    if end <= start or end - start > 30 * 60:
        raise HTTPException(400, "Intervalo inválido (máximo 30 minutos)")
    cam, rec = _camera_recorder(cid)
    url = rec.playback_url(cam["channel"], datetime.fromtimestamp(start), datetime.fromtimestamp(end))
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
def ptz_info(cid: int, _=User):
    try:
        c = _ptz(cid)
    except HTTPException as e:
        if e.status_code == 404:
            raise
        return {"supported": False, "error": e.detail}
    return {"supported": True, "method": c.method, "features": c.features}


@app.post("/api/cameras/{cid}/ptz/move")
def ptz_move(cid: int, body: PtzMove, _=User):
    c = _ptz(cid)
    _ptz_call(lambda: c.move(body.pan, body.tilt, body.zoom, body.focus, body.iris))
    return {"ok": True}


@app.post("/api/cameras/{cid}/ptz/stop")
def ptz_stop(cid: int, _=User):
    c = _ptz(cid)
    _ptz_call(c.stop)
    return {"ok": True}


@app.get("/api/cameras/{cid}/ptz/presets")
def ptz_presets(cid: int, _=User):
    c = _ptz(cid)
    return _ptz_call(c.presets)


@app.post("/api/cameras/{cid}/ptz/presets/{token}/goto")
def ptz_goto(cid: int, token: str, _=User):
    c = _ptz(cid)
    _ptz_call(lambda: c.goto_preset(token))
    return {"ok": True}


class PresetIn(BaseModel):
    name: str


@app.post("/api/cameras/{cid}/ptz/presets")
def ptz_set_preset(cid: int, body: PresetIn, _=Admin):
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
def list_layouts(user=User):
    rows = db.query("SELECT id, name, data FROM layouts WHERE user_id = ? ORDER BY id", (user["id"],))
    for r in rows:
        r.update(json.loads(r.pop("data")))
    return rows


@app.post("/api/layouts")
def save_layout(body: LayoutIn, user=User):
    data = _valid_layout(body)
    lid = db.execute("INSERT INTO layouts (user_id, name, data, created_at) VALUES (?,?,?,?)",
                     (user["id"], body.name.strip()[:40] or "Meu mosaico", db.dumps(data), time.time()))
    return {"id": lid, "name": body.name, **data}


@app.delete("/api/layouts/{lid}")
def delete_layout(lid: int, user=User):
    db.execute("DELETE FROM layouts WHERE id = ? AND user_id = ?", (lid, user["id"]))
    return {"ok": True}


# ====================================================================== favoritos (mosaicos salvos)
class ViewIn(BaseModel):
    name: str
    data: dict


@app.get("/api/views")
def list_views(user=User):
    rows = db.query("SELECT id, name, data FROM views WHERE user_id = ? ORDER BY name", (user["id"],))
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


@app.post("/api/views")
def save_view(body: ViewIn, user=User):
    name = body.name.strip()[:60] or "Mosaico"
    existing = db.one("SELECT id FROM views WHERE user_id = ? AND name = ?", (user["id"], name))
    if existing:
        db.execute("UPDATE views SET data = ? WHERE id = ?", (db.dumps(body.data), existing["id"]))
        return {"id": existing["id"], "name": name}
    vid = db.execute("INSERT INTO views (user_id, name, data, created_at) VALUES (?,?,?,?)",
                     (user["id"], name, db.dumps(body.data), time.time()))
    return {"id": vid, "name": name}


@app.delete("/api/views/{vid}")
def delete_view(vid: int, user=User):
    db.execute("DELETE FROM views WHERE id = ? AND user_id = ?", (vid, user["id"]))
    return {"ok": True}


# ====================================================================== abrir ao iniciar o Windows
class AutostartIn(BaseModel):
    enabled: bool
    fullscreen: bool = False


@app.get("/api/system/autostart")
def get_autostart(_=User):
    from . import autostart

    return autostart.status()


@app.put("/api/system/autostart")
def put_autostart(body: AutostartIn, _=Admin):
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
