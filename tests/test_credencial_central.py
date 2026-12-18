"""D6 — servidor aceita a credencial de vídeo emitida pela Central (operador multi-servidor).

* credencial válida: vídeo ao vivo direto, linha do tempo e imagem, só das câmeras listadas, com CORS liberado
  (a tela da Central é outra origem) e um registro na auditoria;
* recusas: outro servidor, vencida, prazo longo demais, assinatura adulterada, chave da Central trocada, servidor
  desligado da Central, operador revogado (inclusive com o vídeo já aberto), pedido que altera algo (POST);
* permissões fora da lista de leitura são ignoradas;
* buscas pedidas pela Central (placas) respeitam as câmeras autorizadas e ficam na auditoria;
* inventário leva o número local da câmera e o endereço de acesso.
"""
from __future__ import annotations

import base64
import json
import shutil
import time
import uuid

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.websockets import WebSocketDisconnect

from conftest import ADMIN, login
from test_ao_vivo_direto import _forget_camera, _receive_ts, _video


def _pub(k: Ed25519PrivateKey) -> str:
    return base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                        serialization.PublicFormat.Raw)).decode()


@pytest.fixture
def registrado(app_client):
    """Simula este servidor registrado numa Central (arquivos do agente) com a chave das credenciais."""
    from app import agente, credencial_central

    guardados = {f: f.read_bytes() for f in (agente.ESTADO, agente.CHAVE, agente.CERT, agente.AC,
                                             credencial_central.ARQUIVO) if f.exists()}
    agente.PASTA.mkdir(parents=True, exist_ok=True)
    for f in (agente.CHAVE, agente.CERT, agente.AC):
        f.write_bytes(b"teste")
    agente.ESTADO.write_text(json.dumps({"host": "127.0.0.1", "porta_grpc": 1}), encoding="utf-8")
    credencial_central.ARQUIVO.unlink(missing_ok=True)
    chave = Ed25519PrivateKey.generate()
    credencial_central.guardar_chave(_pub(chave))
    yield chave
    for f in (agente.ESTADO, agente.CHAVE, agente.CERT, agente.AC, credencial_central.ARQUIVO):
        f.unlink(missing_ok=True)
    for f, b in guardados.items():
        f.write_bytes(b)


@pytest.fixture
def cameras(admin, full_license, tmp_path):
    from app import db

    main = _video(tmp_path / "principal.mp4", size="1280x720")
    sub = _video(tmp_path / "extra.mp4")
    a = admin.post("/api/cameras", json={"name": "Portaria D6", "main_url": str(main), "sub_url": str(sub),
                                         "record": False}).json()["id"]
    b = admin.post("/api/cameras", json={"name": "Doca D6", "main_url": "rtsp://192.0.2.77/x", "record": False,
                                         "enabled": False}).json()["id"]
    uids = {c: db.one("SELECT uid FROM cameras WHERE id = ?", (c,))["uid"] for c in (a, b)}
    yield {"a": a, "b": b, "uid_a": uids[a], "uid_b": uids[b]}
    login(admin, *ADMIN)
    _forget_camera(admin, a)
    admin.delete(f"/api/cameras/{b}")


def _cred(chave, cams, perms=("live.view", "playback.view"), usr="op.joao", srv=None, iat=None, exp=None, **kw):
    from app import credencial_central, server

    agora = time.time()
    iat = agora if iat is None else iat
    dados = {"v": 1, "srv": srv or server.identity()["uid"], "usr": usr, "nome": "Operador de teste",
             "cams": list(cams), "perms": list(perms), "iat": iat, "exp": exp or iat + 600,
             "jti": uuid.uuid4().hex, **kw}
    return credencial_central.assinar(dados, chave)


def _recusa_ws(client, url):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect(url) as ws:
            ws.receive_bytes()
    return e.value.code


def test_credencial_da_central_abre_o_video_direto(app_client, registrado, cameras):
    from app import db

    app_client.cookies.clear()                       # sem sessão neste servidor: só a credencial
    cred = _cred(registrado, [cameras["uid_a"]])
    with app_client.websocket_connect(f"/api/cameras/{cameras['a']}/live/ts?credencial={cred}") as ws:
        data = _receive_ts(ws)
        assert len(data) >= 188 * 50 and data[0] == 0x47
    # vídeo em JPEG pela conexão única do mosaico: só a câmera autorizada chega
    with app_client.websocket_connect(f"/api/live/ws?credencial={cred}") as ws:
        ws.send_json({"subs": [{"cam": cameras["a"], "fps": 5}, {"cam": cameras["b"], "fps": 5}]})
        msg = ws.receive_bytes()
        assert int.from_bytes(msg[:4], "big") == cameras["a"] and msg[5:7] == b"\xff\xd8"
    # linha do tempo (gravações) com CORS liberado para a tela da Central
    agora = time.time()
    r = app_client.get(f"/api/cameras/{cameras['a']}/timeline?start={agora - 3600}&end={agora}&credencial={cred}")
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.json()["camera"]["name"] == "Portaria D6"
    # câmera fora da credencial: como se não existisse
    assert _recusa_ws(app_client, f"/api/cameras/{cameras['b']}/live/ts?credencial={cred}") == 4404
    r = app_client.get(f"/api/cameras/{cameras['b']}/timeline?start={agora - 60}&end={agora}&credencial={cred}")
    assert r.status_code == 404
    # só leitura: permissões fora da lista são ignoradas e nada que altere é aceito
    larga = _cred(registrado, [cameras["uid_a"]], perms=["live.view", "cameras.manage", "cameras.view",
                                                         "settings.manage"])
    assert app_client.get(f"/api/cameras?credencial={larga}").status_code == 403
    assert app_client.delete(f"/api/cameras/{cameras['a']}?credencial={larga}").status_code == 403
    assert app_client.post(f"/api/cameras/{cameras['a']}/ptz/stop?credencial={larga}").status_code == 403
    # auditoria: um registro por credencial (as duas usadas acima), não um por conexão
    regs = db.query("SELECT * FROM audit WHERE action = 'central_credencial' AND target = 'op.joao'")
    assert len(regs) == 2 and {r["username"] for r in regs} == {"op.joao (Central)"}


def test_credenciais_recusadas(app_client, registrado, cameras):
    from app import agente, credencial_central

    app_client.cookies.clear()
    cams = [cameras["uid_a"]]
    url = f"/api/cameras/{cameras['a']}/live/ts?credencial="
    agora = time.time()
    outra = Ed25519PrivateKey.generate()
    casos = {
        "outro servidor": _cred(registrado, cams, srv=str(uuid.uuid4())),
        "vencida": _cred(registrado, cams, iat=agora - 900, exp=agora - 300),
        "prazo longo demais": _cred(registrado, cams, exp=agora + 2 * 3600),
        "emitida no futuro": _cred(registrado, cams, iat=agora + 3600),
        "outra Central": _cred(outra, cams),
    }
    boa = _cred(registrado, cams)
    cab, corpo, ass = boa.split(".")
    dados = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
    dados["cams"].append(cameras["uid_b"])          # adulterada: acrescenta uma câmera
    casos["adulterada"] = cab + "." + base64.urlsafe_b64encode(json.dumps(dados).encode()).rstrip(b"=").decode() \
        + "." + ass
    casos["formato"] = "VC1.abc"
    for nome, cred in casos.items():
        assert _recusa_ws(app_client, url + cred) == 4401, nome
        r = app_client.get(f"/api/cameras/{cameras['a']}/snapshot.jpg?credencial={cred}")
        assert r.status_code == 401, (nome, r.text)
    # a boa funciona; trocar a chave da Central (registro novo) derruba as credenciais antigas
    with app_client.websocket_connect(url + boa) as ws:
        assert _receive_ts(ws, minimum=188)
    credencial_central.guardar_chave(_pub(outra))
    assert _recusa_ws(app_client, url + boa) == 4401
    with app_client.websocket_connect(url + _cred(outra, cams)) as ws:
        assert _receive_ts(ws, minimum=188)
    # servidor desligado da Central: nenhuma credencial vale
    agente.ESTADO.unlink()
    assert _recusa_ws(app_client, url + _cred(outra, cams)) == 4401


def test_revogacao_corta_o_video_aberto(app_client, registrado, cameras, monkeypatch):
    from app import busca_central, credencial_central

    app_client.cookies.clear()
    cred = _cred(registrado, [cameras["uid_a"]], usr="op.maria")
    outro = _cred(registrado, [cameras["uid_a"]], usr="op.pedro")
    monkeypatch.setattr(credencial_central, "INTERVALO_VIGIA", 0.2)
    with app_client.websocket_connect(f"/api/cameras/{cameras['a']}/live/ts?credencial={cred}") as ws:
        assert _receive_ts(ws, minimum=188)
        ok, detalhe, _ = busca_central.executar("credenciais.revogar", {"usuario": "op.maria", "ate": time.time()})
        assert ok, detalhe
        fim = time.time() + 15
        with pytest.raises(WebSocketDisconnect):
            while time.time() < fim:
                ws.receive_bytes()
    assert _recusa_ws(app_client, f"/api/cameras/{cameras['a']}/live/ts?credencial={cred}") == 4401
    # credencial emitida depois da revogação volta a valer; outro operador não foi afetado
    time.sleep(0.01)
    nova = _cred(registrado, [cameras["uid_a"]], usr="op.maria")
    for c in (nova, outro):
        with app_client.websocket_connect(f"/api/cameras/{cameras['a']}/live/ts?credencial={c}") as ws:
            assert _receive_ts(ws, minimum=188)


def test_busca_de_placas_pedida_pela_central(app_client, registrado, cameras, full_license):
    from app import busca_central, db, plates_log

    hoje = time.strftime("%Y-%m-%d")
    plates_log.record("RIO2A18", cameras["a"], 0.93, ts=time.time())
    plates_log.record("RIO2A19", cameras["b"], 0.91, ts=time.time())
    try:
        ok, _, r = busca_central.executar("busca.placas", {"q": "RIO2A1", "desde": hoje, "ate": hoje,
                                                           "cameras": [cameras["uid_a"]], "usuario": "op.joao"})
        assert ok
        assert [x["placa"] for x in r["resultados"]] == ["RIO2A18"]
        assert r["resultados"][0]["cameras"][0]["uid"] == cameras["uid_a"]
        ok, _, r = busca_central.executar("busca.placas", {"q": "RIO2A1", "cameras": [], "usuario": "op.joao"})
        assert ok and r["resultados"] == []
        ok, detalhe, _ = busca_central.executar("busca.placas", {"q": "X", "desde": "31/12/2026", "cameras": []})
        assert not ok and "data inválida" in detalhe
        ok, detalhe, _ = busca_central.executar("busca.faces", {"motivo": "curto", "foto": ""})
        assert not ok and "justificativa" in detalhe
        assert db.one("SELECT username FROM audit WHERE action = 'central_busca_placas' ORDER BY id DESC")[
            "username"] == "op.joao (Central)"
    finally:
        db.execute("DELETE FROM plate_reads WHERE plate IN ('RIO2A18', 'RIO2A19')")


def test_inventario_leva_numero_local_e_acesso(app_client, cameras):
    from app import agente

    inv = agente.inventario_pb()
    porta = {c.uid: c.id_local for c in inv.cameras}
    assert porta[cameras["uid_a"]] == cameras["a"]
    extra = json.loads(inv.json_extra)
    assert extra["acesso"]["porta"] > 0
    login(app_client, *ADMIN)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")
def test_sem_credencial_nada_muda(app_client, cameras):
    """Sem credencial e sem sessão continua tudo fechado (a credencial não abre brecha)."""
    app_client.cookies.clear()
    assert _recusa_ws(app_client, f"/api/cameras/{cameras['a']}/live/ts") == 4401
    assert app_client.get(f"/api/cameras/{cameras['a']}/snapshot.jpg").status_code == 401
    assert app_client.get(f"/api/cameras/{cameras['a']}/snapshot.jpg?credencial=").status_code == 401
    login(app_client, *ADMIN)
