"""Servidor web e API."""
from __future__ import annotations

import asyncio
import re
import struct
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timedelta

import cv2
import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import acesso, auditoria, auth, config, contratos, db, desempenho, empresas, events, hardware, licenca, recorder, seguranca, stats, webcam
from .acesso import need, need_any
from .analytics import AIService, merged_config
from .ai.agenda import distribuidor
from .ai.engine import IAIndisponivel
from .ai.runtime import plan as ai_plan, providers
from .camera import manager
from .stream import AsyncConsumer
from . import onvif

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vms")
_stop = threading.Event()


def _face_startup():
    try:
        from .face.api import startup_migration
        startup_migration()
    except Exception:  # noqa: BLE001
        log.exception("Vision Face: atualização dos dados biométricos")


def quiet_disconnects(loop) -> None:
    """Conexão fechada de forma abrupta pela estação (aba fechada, rede que caiu) não é erro do servidor.

    No Windows o asyncio registra cada uma como ERROR com rastreamento (`ConnectionResetError` em
    `_call_connection_lost`), o que enche o registro e parece defeito. Aqui elas viram uma linha de depuração; qualquer
    outro erro do laço de eventos continua sendo registrado como antes."""
    previous = loop.get_exception_handler()

    def handler(lp, context):
        exc = context.get("exception")
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            log.debug("conexão encerrada pela estação: %s", exc)
            return
        if previous is not None:
            previous(lp, context)
        else:
            lp.default_exception_handler(context)

    loop.set_exception_handler(handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    quiet_disconnects(asyncio.get_running_loop())
    from . import winjob
    winjob.mark_children()           # FFmpeg e processo de IA levam a marca deste servidor (limpeza depois de queda)
    db.init()
    from . import funcoes
    funcoes.carregar()               # vídeo, gravação, IA: valem até o próximo reinício (D3)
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
    await asyncio.to_thread(winjob.kill_orphans)   # gravadores de um servidor que caiu: antes de abrir as câmeras
    manager.start_all()
    from . import server
    server.start()
    from . import manutencao, saude
    saude.set_provider(_health_provider)
    manutencao.start(_stop)  # liga e vigia os serviços internos (gravação, saúde, backup, descoberta)
    from . import agente
    agente.ao_subir(_stop)  # Central de Infraestrutura (opcional): só liga se o servidor estiver registrado
    if funcoes.tem("ia_rede"):   # servidor de IA: atende as câmeras de outros servidores (D3)
        from .ai import rede
        rede.servir(funcoes.atuais()["porta"])
    from . import energia
    energia.start()          # Windows: não suspender por inatividade enquanto o servidor grava
    threading.Thread(target=_face_startup, daemon=True, name="face-migracao").start()
    yield
    from .face.pipeline import pipeline as face_pipeline
    face_pipeline.stop()
    _stop.set()
    energia.stop()
    manager.stop_all()
    from .ai import processo, rede
    rede.parar_servidor()
    processo.shutdown()  # encerra o processo de IA separado (se estiver rodando)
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
from . import cercas  # noqa: E402
from .cercas import router as _cercas_router  # noqa: E402
from .manutencao import router as _manutencao_router  # noqa: E402
from .veiculos import router as _veiculos_router  # noqa: E402
from .face.api import router as _face_router  # noqa: E402
from .agente import router as _agente_router  # noqa: E402
from .api_funcoes import router as _funcoes_router  # noqa: E402
from .face.ajustes import get as _face_settings  # noqa: E402
from . import saude as _saude  # noqa: E402

_saude.install_middleware(app)
from . import tls as _tls  # noqa: E402

app.add_middleware(_tls.RequireHttps)


@app.get("/api/info")
def info():
    from . import server

    return server.public_info()


@app.get("/api/tls/certificado.crt")
def tls_certificate():
    """Certificado HTTPS do servidor, só a parte pública (o mesmo que qualquer conexão HTTPS recebe; não é segredo),
    para instalar nas estações: com ele em "Autoridades de Certificação Raiz Confiáveis", o Edge e o Chrome deixam de
    mostrar o aviso de certificado. A chave nunca sai, mesmo se o arquivo da empresa tiver chave e certificado juntos."""
    import re
    import socket

    if not _tls.ACTIVE:
        raise HTTPException(404, "HTTPS desligado neste servidor")
    pem = Path(_tls.ACTIVE["cert"]).read_text(encoding="ascii", errors="ignore")
    certs = re.findall(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----", pem)
    if not certs:
        raise HTTPException(500, "certificado ilegível")
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", socket.gethostname() or "servidor")
    return Response("\n".join(certs[:1]) + "\n", media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": f'attachment; filename="VisionIA-{name}.crt"'})


# ====================================================================== servidor e estações (Vision IA Cliente)
class ServerIn(BaseModel):
    name: str


class PingIn(BaseModel):
    station: str = ""
    window: str = ""


@app.get("/api/server")
def server_status(ctx=need("dashboard.view")):
    from . import server

    return {**server.public_info(), "addresses": server.addresses(), "discovery_port": server.DISCOVERY_PORT,
            "stations": server.stations(None if ctx.superadmin else (ctx.company_id or -1))}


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


def _check_url(url: str | None, ctx=None):
    if not url:
        return
    url = url.strip()
    if webcam.is_webcam(url):
        if ctx is None:
            raise HTTPException(400, "a webcam só funciona no computador em que está ligada")
        if not webcam.supported():
            raise HTTPException(400, "Webcam USB: disponível só no servidor instalado no Windows")
        try:
            webcam.parse(url)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return
    if re.match(r"^(rtsp|rtsps|http|https|rtmp)://", url, re.I):
        return
    if re.match(r"^[A-Za-z]:[\\/]|^/", url):
        # Arquivo de vídeo como "câmera" (demonstração e testes): só o superadministrador, e nunca dentro da pasta
        # de dados (gravações e fotos de outras câmeras/empresas, rostos, banco).
        if ctx is not None and not ctx.superadmin:
            raise HTTPException(403, "Só o superadministrador cadastra um arquivo de vídeo como câmera")
        try:
            inside = Path(url).resolve().is_relative_to(config.DATA_DIR.resolve())
        except (OSError, ValueError):
            inside = True
        if inside:
            raise HTTPException(400, "Este arquivo não pode ser usado como câmera")
        return
    raise HTTPException(400, "Endereço inválido: use rtsp://, http:// ou o caminho de um arquivo")


def _exige_video():
    from . import funcoes

    if not funcoes.tem("video"):
        raise HTTPException(409, "Este servidor não tem a função de vídeo: cadastre as câmeras no servidor de vídeo. "
                                 "As funções ficam em Manutenção > Funções deste servidor.")


def _webcam_free(url: str, cid: int | None = None):
    """A webcam só pode ser aberta uma vez: não deixa cadastrar o mesmo aparelho em duas câmeras."""
    if not webcam.is_webcam(url):
        return
    name = webcam.parse(url)["name"]
    for c in db.query("SELECT id, name, main_url FROM cameras"):
        if c["id"] != cid and webcam.is_webcam(c["main_url"]) and webcam.parse(c["main_url"])["name"] == name:
            raise HTTPException(409, f"Esta webcam já está cadastrada na câmera {c['name']}")


@app.get("/api/webcams")
def list_webcams(ctx=need("cameras.manage")):
    """Webcams USB ligadas neste servidor, com as resoluções que cada uma aceita."""
    return {"supported": webcam.supported(), "devices": webcam.devices() if webcam.supported() else []}


@app.post("/api/cameras")
def create_camera(body: CameraIn, ctx=need("cameras.manage")):
    _exige_video()
    _check_url(body.main_url, ctx)
    _check_url(body.sub_url, ctx)
    _webcam_free(body.main_url)
    company = body.company_id if ctx.superadmin and body.company_id else ctx.new_company_id()
    try:
        licenca.check_cameras(1, company)
    except licenca.LicenseError as e:
        raise HTTPException(402, str(e))
    cid = db.insert_camera(
        ("name", "main_url", "sub_url", "enabled", "record", "analytics", "created_at", "group_name", "onvif_port",
         "live_stream", "analytics_stream", "company_id", "unit_id", "building", "floor", "sector", "area", "purpose",
         "location", "notes"),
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
    _check_url(main_url, ctx)
    _check_url(sub_url, ctx)
    _webcam_free(main_url, cid)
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
    # Estado em memória da câmera apagada (conexões ONVIF/PTZ, latência, índice de gravações)
    from . import ptz, recorder, saude
    onvif.forget(cid)
    ptz.forget(cid)
    saude.latency.pop(cid, None)
    recorder._indexed.pop(cid, None)
    auditoria.log_action(ctx, "camera_excluida", c["name"], {"id": cid}, company_id=c["company_id"])
    return {"ok": True}


ANALYTICS_MODULES = {"lpr": "LPR", "face": "FACE"}


@app.put("/api/cameras/{cid}/analytics")
def update_analytics(cid: int, cfg: dict, ctx=need("analytics.manage")):
    ctx.check_camera(cid)
    return cercas.apply(ctx, cid, cfg)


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

    if webcam.is_webcam(body.url):
        _check_url(body.url, ctx)
        w = manager.get(body.camera_id) if body.camera_id else None
        if w and ctx.check_camera(body.camera_id) is None and w.main.alive and webcam.is_webcam(w.main_url) and \
                webcam.parse(w.main_url)["name"] == webcam.parse(body.url)["name"]:
            # Já aberta por esta câmera: um segundo programa não conseguiria abrir
            return {"ok": True, "streams": [{"codec_type": "video", "codec_name": w.main.codec or "h264",
                                             "width": w.resolution[0], "height": w.resolution[1]}]}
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
        # Câmera já dada como fora do ar: espera pouco (antes eram 10 s presos por pedido, e as telas que
        # mostram várias câmeras ficavam lentas). Se ela voltar, a próxima tentativa já traz a imagem.
        deadline = time.time() + (2.0 if w.offline_reported else 10.0)
        while time.time() < deadline:
            if w.decoding and w.frame is not None and time.time() - w.frame_ts < 3:
                break
            time.sleep(0.2)
    data = w.jpeg(overlay=overlay, quality=90) if w else None
    if not data:
        raise HTTPException(404, "Sem imagem")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/cameras/{cid}/live")
async def live(request: Request, cid: int, overlay: bool = True, fps: float = 10, ctx=need("live.view")):
    """Vídeo ao vivo em MJPEG (funciona em qualquer navegador)."""
    ctx.check_camera(cid)
    watch = acesso.vigia(request, ctx)
    w = manager.get(cid)
    if not w:
        raise HTTPException(404, "Câmera não encontrada")
    interval = 1 / max(1.0, min(fps, 25.0))
    w.touch()

    async def gen():
        last = -1
        while True:
            if w.stop_event.is_set() or not watch.alive():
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

    Com o ao vivo direto (vídeo sem recodificar, /api/cameras/{id}/live/ts), o desenho dos analíticos é
    feito no navegador: {"cam": 1, "meta": true} faz chegar, em mensagens de texto, as caixas, cercas e
    linhas da câmera (sem imagem nenhuma).
    """
    ctx, watch = acesso.ctx_ws(ws)
    if ctx is None or not ctx.can("live.view"):
        await ws.close(code=4401)
        return
    allowed = ctx.camera_ids()
    await ws.accept()
    subs: dict[tuple[int, bool, bool, bool], dict] = {}
    metas: dict[int, dict] = {}  # câmeras com desenho dos analíticos feito no navegador

    async def reader():
        while True:
            msg = await ws.receive_json()
            new, new_meta = {}, {}
            for s in msg.get("subs", [])[:128]:
                if allowed is not None and int(s["cam"]) not in allowed:
                    continue
                if s.get("meta"):
                    new_meta[int(s["cam"])] = metas.get(int(s["cam"]), {"ref": None, "t": 0.0})
                    continue
                if len(new) >= 64:
                    continue
                # thumb: miniatura do painel, feita do quadro-chave sem decodificar o vídeo (camera.thumb)
                thumb = bool(s.get("thumb"))
                key = (int(s["cam"]), bool(s.get("overlay")) and not thumb, bool(s.get("hd")) and not thumb, thumb)
                st = subs.get(key, {"seq": -1, "t": 0.0})
                st["fps"] = max(1.0, min(25.0, float(s.get("fps", 8))))
                new[key] = st
            subs.clear()
            subs.update(new)
            metas.clear()
            metas.update(new_meta)

    task = asyncio.create_task(reader())
    try:
        while not task.done():
            if not watch.alive():
                await ws.close(code=4401)
                break
            now = time.monotonic()
            due = []
            for (cam, overlay, hd, thumb), st in list(subs.items()):
                w = manager.get(cam)
                if not w:
                    continue
                if thumb:
                    if now - st["t"] >= 1 / st["fps"]:
                        due.append((cam, overlay, hd, thumb, st, None, w))
                    continue
                w.touch()
                if hd:
                    w.request_hd()
                if not w.fresh(hd):
                    continue
                seq = w.seq(hd)
                if seq == st["seq"] or now - st["t"] < 1 / st["fps"]:
                    continue
                due.append((cam, overlay, hd, thumb, st, seq, w))
            # Prepara as imagens de todas as câmeras do mosaico ao mesmo tempo (uma de cada vez,
            # com o servidor ocupado, um mosaico de 16 ficava em 2 a 3 quadros por segundo)
            datas = await asyncio.gather(*(asyncio.to_thread(w.thumb) if thumb else asyncio.to_thread(w.jpeg, overlay, 75, hd)
                                           for cam, overlay, hd, thumb, st, seq, w in due))
            sent = False
            for (cam, overlay, hd, thumb, st, seq, w), data in zip(due, datas):
                if thumb:
                    st["t"] = now
                    seq, data = data
                    if seq is None or seq == st["seq"]:
                        continue
                if not data:
                    continue
                st["seq"], st["t"] = seq, now
                await ws.send_bytes(struct.pack(">IB", cam, (1 if overlay else 0) | (2 if hd else 0) | (4 if thumb else 0)) + data)
                sent = True
            for cam, st in list(metas.items()):
                w = manager.get(cam)
                if not w:
                    continue
                ov = w.analytics.overlay
                # Manda quando a análise produz um resultado novo (no máximo 10 vezes por segundo)
                # e, mesmo sem mudança, a cada 2 s (quem acabou de abrir recebe as cercas e linhas)
                if (ov is st["ref"] and now - st["t"] < 2) or now - st["t"] < 0.1:
                    continue
                st["ref"], st["t"] = ov, now
                await ws.send_text(json.dumps(_overlay_meta(w), separators=(",", ":")))
                sent = True
            await asyncio.sleep(0.01 if sent else 0.03)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()


def _overlay_meta(w) -> dict:
    """Desenho dos analíticos de uma câmera para o navegador (o mesmo do JPEG, em coordenadas)."""
    cfg = w.analytics.cfg
    if not cfg.get("enabled"):
        return {"t": "ov", "cam": w.id, "on": False}
    aw, ah = w.resolution if w.resolution[0] else (0, 0)
    counts = w.analytics.zone_counts
    return {
        "t": "ov", "cam": w.id, "on": True, "w": aw, "h": ah,
        # caixas na resolução analisada: [x1, y1, x2, y2, cor, texto]
        "b": [[*(round(float(v), 1) for v in o["box"][:4]),
               "#%02x%02x%02x" % tuple(int(c) for c in reversed(o["color"][:3])), o.get("text", "")]
              for o in list(w.analytics.overlay)],
        "z": [{"n": z.get("name", ""), "p": z["points"], "c": counts.get(z["id"], 0)}
              for z in cfg.get("zones", []) if len(z.get("points", [])) >= 3],
        # linha que conta: [entraram, saíram] hoje
        "l": [{"n": ln.get("name", ""), "a": ln["a"], "b": ln["b"],
               "c": list(events.line_today(w.id, ln["id"])) if ln.get("count", True) and ln.get("id") else None}
              for ln in cfg.get("lines", [])],
        "p": w.analytics.present,   # quantos há na imagem agora
    }


@app.websocket("/api/cameras/{cid}/live/ts")
async def live_ts(ws: WebSocket, cid: int, hd: bool = False):
    """Ao vivo direto: o vídeo da câmera (H.264/H.265) repassado ao navegador sem decodificar nem recodificar.

    O servidor só copia os pacotes MPEG-TS que já recebe da câmera (a mesma conexão da gravação ou dos
    analíticos); quem decodifica é o navegador (mpegts.js + Media Source). Nenhuma imagem JPEG é gerada,
    e uma câmera assistida em vários computadores continua com uma conexão só.
    """
    ctx, watch = acesso.ctx_ws(ws)
    if ctx is None or not ctx.can("live.view"):
        await ws.close(code=4401)
        return
    allowed = ctx.camera_ids()
    w = manager.get(cid)
    if (allowed is not None and cid not in allowed) or not w:
        await ws.close(code=4404)
        return
    await ws.accept()
    stream = w.ts_source(hd)
    consumer = stream.subscribe(AsyncConsumer())
    w.direct_viewers += 1

    async def closed():  # o navegador não manda nada: só espera a conexão fechar
        try:
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return
        except (WebSocketDisconnect, RuntimeError):
            return

    gone = asyncio.create_task(closed())
    try:
        while not gone.done():
            try:
                piece = await asyncio.wait_for(consumer.q.get(), timeout=2)
            except asyncio.TimeoutError:
                if not watch.alive() or w.stop_event.is_set() or w.ts_source(hd) is not stream:
                    break
                continue
            if w.ts_source(hd) is not stream:
                break  # o fluxo extra ficou instável (ou voltou): o navegador reconecta no fluxo certo
            pieces = [piece, *consumer.q.get_ready()]
            data = b"".join(p for p in pieces if p)
            if data:
                await ws.send_bytes(data)
            if None in pieces or w.stop_event.is_set():
                break  # câmera reiniciada ou removida: o navegador reconecta
            if not watch.alive():
                break  # saiu do sistema ou credencial revogada (conferido a cada 30 s, também com vídeo chegando)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        gone.cancel()
        stream.unsubscribe(consumer)
        w.direct_viewers = max(0, w.direct_viewers - 1)
        try:
            await ws.close()
        except RuntimeError:
            pass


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
    watch = acesso.vigia(request, ctx)
    q = events.bus.subscribe()
    allowed = ctx.camera_ids()

    def visible(p: dict) -> bool:
        if p.get("kind") == "notify":
            return p.get("user") == ctx.username
        if p.get("kind") == "vehicle":      # identificação visual: exige a permissão, a câmera e a empresa
            if not ctx.can("vehicles.view") or (allowed is not None and p.get("camera_id") not in allowed):
                return False
            return ctx.company_id is None or p.get("company_id") in (None, ctx.company_id)
        if p.get("kind") == "face":           # captura de rosto nova ou com foto melhor (só o aviso, sem dados)
            if not ctx.can("face.view") or (allowed is not None and p.get("camera_id") not in allowed):
                return False
            return ctx.company_id is None or p.get("company_id") in (None, ctx.company_id)
        if p.get("kind") == "analytics":     # regras alteradas em outra estação: só quem edita regras precisa saber
            if not ctx.can("analytics.manage") or (allowed is not None and p.get("camera_id") not in allowed):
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
                if not watch.alive() or events.bus.closing:
                    break
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=15)
                    if payload is None:          # servidor parando
                        break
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
        "face_model": _face_settings()["recognizer"],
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
        # Distribuição da capacidade entre as câmeras (app/ai/agenda.py)
        "agenda": distribuidor.status(),
    }


class AISettingsIn(BaseModel):
    model: str | None = None
    motion_saver: bool | None = None
    carga_max: int | None = Field(None, ge=50, le=95)
    gpus: list[int] | None = None
    sessoes_por_placa: int | None = Field(None, ge=1, le=4)


def _ai_gpus() -> list[dict]:
    """Placas de vídeo onde a IA pode rodar (nome, memória e uso agora), numeradas como o acelerador numera.

    DirectML (Windows): todas as placas, de qualquer fabricante, na ordem do próprio DirectML (DXGI).
    CUDA/TensorRT: placas NVIDIA na ordem do nvidia-smi (CUDA_DEVICE_ORDER=PCI_BUS_ID).
    """
    from . import dxgi
    from .face.hardware import gpu_usage, inventory

    usage = {g["index"]: g for g in gpu_usage()}
    if ai_plan().accelerator == "DmlExecutionProvider":
        found = dxgi.adapters_with_usage()
        if found:
            # uso e memória pelos contadores do Windows (qualquer fabricante); temperatura só pelo nvidia-smi
            out = []
            for a in found:
                u = dxgi.nvidia_match(a, found, list(usage.values()))
                out.append({"index": a["index"], "name": a["name"], "vendor": a["vendor"],
                            "mem_total_mb": a["vram_mb"] or u.get("mem_total_mb"),
                            "mem_used_mb": a["mem_used_mb"] if a["mem_used_mb"] is not None else u.get("mem_used_mb"),
                            "util": a["util"] if a["util"] is not None else u.get("util"), "temp_c": u.get("temp_c")})
            return out
    out = []
    for i, g in enumerate(inventory()["nvidia"]):
        u = usage.get(i, {})
        out.append({"index": i, "name": u.get("name") or g.get("name", f"Placa {i}"), "vendor": "nvidia",
                    "mem_total_mb": u.get("mem_total_mb") or g.get("memory_mb"), "mem_used_mb": u.get("mem_used_mb"),
                    "util": u.get("util"), "temp_c": u.get("temp_c")})
    return out


@app.get("/api/ai/settings")
def get_ai_settings(_=need("dashboard.view")):
    env = __import__("os").environ
    p = ai_plan()
    return {**desempenho.get(), "models": list(desempenho.MODELS),
            "env_model": bool(env.get("VMS_DETECTOR_MODEL")),
            "env_gpus": bool(config.AI_GPUS), "env_workers": bool(config.AI_WORKERS),
            "accelerator": p.accelerator, "devices_in_use": p.devices, "available_gpus": _ai_gpus()}


@app.put("/api/ai/settings")
def put_ai_settings(body: AISettingsIn, ctx=need("settings.manage")):
    auditoria.log_action(ctx, "configuracao", "desempenho da IA", body.model_dump())
    if body.model is not None and body.model not in desempenho.MODELS:
        raise HTTPException(400, "Modelo desconhecido")
    if body.gpus is not None:
        known = {g["index"] for g in _ai_gpus()}
        if any(g not in known for g in body.gpus):
            raise HTTPException(400, "Placa de vídeo não encontrada neste servidor")
    rev = desempenho.revisao()
    out = desempenho.update(model=body.model, motion_saver=body.motion_saver, carga_max=body.carga_max,
                            gpus=body.gpus, sessoes_por_placa=body.sessoes_por_placa)
    if (body.model is not None or desempenho.revisao() != rev) and AIService._detector is not None:
        # Troca o detector (modelo ou placas) já na próxima análise, sem reiniciar o servidor
        threading.Thread(target=AIService.detector, daemon=True).start()
    return out


@app.get("/api/ai/capacidade")
def get_ai_capacity(_=need("dashboard.view")):
    """Capacidade medida da IA, capacidade ao vivo e quantas câmeras cabem em cada ritmo de análise."""
    from .ai import capacidade

    st = ai_status()
    ag = st["agenda"]
    razao = st["detect_fps"] / st["done_fps"] if st["done_fps"] else 1.0
    d = AIService._detector
    atual = capacidade.para(d.model_file, d.provider, d.plan.devices) if d is not None else None
    ultima = capacidade.ultima()
    base = ag["capacidade"] or (atual or {}).get("capacidade") or 0.0
    return {"medicao": atual, "ultima": ultima, "em_andamento": capacidade.em_andamento(),
            "ao_vivo": ag["capacidade"] if ag["origem"] == "ao_vivo" else 0.0,
            "razao_detector": round(razao, 2), "carga_max": ag["carga_max"],
            "dimensionamento": capacidade.dimensionar(base, ag["carga_max"], razao)}


@app.post("/api/ai/capacidade/medir")
def measure_ai_capacity(ctx=need("settings.manage")):
    """Mede quantas imagens por segundo o detector aguenta, como está configurado agora (leva alguns segundos)."""
    from .ai import capacidade

    st = ai_status()
    det = st["engines"].get("detector") or {}
    auditoria.log_action(ctx, "configuracao", "medição de capacidade da IA", {"cameras": st["cameras"]})
    try:
        return capacidade.medir(cameras_ativas=st["cameras"], uso_antes=float(det.get("utilization") or 0.0))
    except capacidade.MedicaoEmAndamento as e:
        raise HTTPException(409, str(e))
    except IAIndisponivel as e:
        raise HTTPException(503, f"Processo de IA indisponível: {e}")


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
    _exige_video()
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
        if not re.match(r"^rtsps?://", ch.main_url or "", re.I) or (ch.sub_url and not re.match(r"^rtsps?://", ch.sub_url, re.I)):
            raise HTTPException(400, f"Canal {ch.channel}: endereço inválido (use rtsp://)")
        cid = db.insert_camera(
            ("name", "main_url", "sub_url", "enabled", "record", "analytics", "created_at", "group_name",
             "onvif_port", "recorder_id", "channel", "company_id"),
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
async def dvr_play(ws: WebSocket, cid: int, start: float, speed: float = 1):
    """Reproduz a gravação do DVR/NVR a partir de 'start': imagens JPEG (binário) e o horário atual (JSON)."""
    from datetime import datetime

    from . import velocidade_gravador as vel
    from .video import FFmpegReader

    ctx, _ = acesso.ctx_ws(ws)
    if ctx is None or not ctx.can("playback.view"):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        ctx.check_camera(cid)
        if speed not in vel.SPEEDS:
            raise HTTPException(400, "Velocidade inválida")
        cam, rec, ch = _camera_recorder(cid)
    except HTTPException as e:
        await ws.send_json({"error": e.detail})
        await ws.close()
        return
    begin = datetime.fromtimestamp(start)
    day_end = begin.replace(hour=23, minute=59, second=59)
    if speed != 1:
        await _dvr_play_speed(ws, rec, ch, start, day_end.timestamp(), speed)
        return
    url = rec.playback_url(ch, begin, day_end)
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


async def _dvr_play_speed(ws: WebSocket, rec, ch: int, start: float, end: float, speed: float):
    """Outra velocidade: pede ao gravador; se ele não obedecer, avança por quadros (um pedido por ponto do tempo)."""
    from datetime import datetime

    from . import velocidade_gravador as vel

    def url(ts: float) -> str:
        return rec.playback_url(ch, datetime.fromtimestamp(ts), datetime.fromtimestamp(max(end, ts + 1)))

    async def send(frame) -> None:
        ok, buf = await asyncio.to_thread(cv2.imencode, ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            await ws.send_bytes(buf.tobytes())

    pos, last_t = start, 0.0
    reader = vel.SpeedReader(url(start), speed)
    try:
        ok = await asyncio.to_thread(reader.open)
        while ok:
            frame = await asyncio.to_thread(reader.read)
            if frame is None or reader.relay.verdict == "ignorado":
                break
            await send(frame)
            pos = max(pos, start + reader.relay.elapsed())
            if time.monotonic() - last_t >= 0.25:
                last_t = time.monotonic()
                await ws.send_json({"t": pos})
        verdict, error = reader.relay.verdict, reader.error
        await asyncio.to_thread(reader.close)
        if speed < 1 or (verdict == "ok" and reader.frames):
            await ws.send_json({"end": True, "error": error or "o gravador não enviou o vídeo"})
            return
        log.info("gravador %s (canal %s) não acelera a reprodução; avançando por quadros", rec.host, ch)
        await ws.send_json({"mode": "quadros"})
        t0, base, fails = time.monotonic(), pos, 0
        while True:
            pos = base + (time.monotonic() - t0) * speed
            if pos >= min(end, time.time() - 5):
                await ws.send_json({"end": True})
                return
            frame, error = await asyncio.to_thread(vel.grab, url(pos))
            if frame is None:
                fails += 1
                if fails >= 3:
                    await ws.send_json({"end": True, "error": error or "o gravador não enviou o vídeo"})
                    return
                continue
            fails = 0
            await send(frame)
            await ws.send_json({"t": pos})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await asyncio.to_thread(reader.close)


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


# Mosaico em uso em cada janela (1 = principal, 2+ = janelas extras), guardado por usuário: o operador encontra o
# mesmo mosaico em qualquer estação, e operadores que dividem um computador não trocam o mosaico um do outro.
MOSAIC_KEYS = {"layout", "cells", "overlay", "quality"}


def _mosaic_window(janela: int) -> int:
    if not 1 <= janela <= 49:
        raise HTTPException(400, "Janela inválida")
    return janela


@app.get("/api/me/mosaico/{janela}")
def get_mosaic(janela: int, user=Depends(auth.current_user)):
    row = db.one("SELECT data, updated_at FROM user_mosaics WHERE user_id = ? AND window = ?",
                 (user["id"], _mosaic_window(janela)))
    return {"data": json.loads(row["data"]) if row else None, "updated_at": row["updated_at"] if row else None}


@app.put("/api/me/mosaico/{janela}")
def put_mosaic(janela: int, body: dict, user=Depends(auth.current_user)):
    data = {k: v for k, v in body.items() if k in MOSAIC_KEYS}
    cells = data.get("cells")
    if cells is not None and (not isinstance(cells, list) or len(cells) > 64
                              or any(c is not None and not isinstance(c, int) for c in cells)):
        raise HTTPException(400, "Mosaico inválido")
    text = db.dumps(data)
    if len(text) > 20000:
        raise HTTPException(400, "Mosaico grande demais")
    db.execute("INSERT INTO user_mosaics (user_id, window, data, updated_at) VALUES (?,?,?,?) "
               "ON CONFLICT(user_id, window) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
               (user["id"], _mosaic_window(janela), text, time.time()))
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
app.include_router(_agente_router)
app.include_router(_funcoes_router)
app.include_router(_operacao_router)
app.include_router(_marcadores_router)
app.include_router(_contratos_router)
app.include_router(_reproducao_router)
app.include_router(_painel_router)
app.include_router(_perfis_router)
app.include_router(_veiculos_router)
app.include_router(_cercas_router)
app.include_router(_manutencao_router)
app.include_router(_face_router)
