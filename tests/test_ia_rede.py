"""D3 — funções por servidor e IA pela rede.

* Funções: combinações válidas, servidor sem vídeo não abre câmeras, sem gravação não grava, a Central recebe as
  funções reais.
* Codificação da IA pela rede sem pickle (tipos conferidos) e caminhos presos às pastas do servidor de IA.
* Dois servidores de verdade registrados na mesma Central: um só de IA (outro processo, outra pasta de dados) e este
  com vídeo usando a IA dele pela rede. Pedido de acesso, autorização, resultado igual ao da IA local, revogação.
* IA remota caindo com câmera gravando e analisando: o ao vivo e a gravação continuam; a IA volta sozinha quando o
  servidor de IA sobe de novo.
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from apoio_central import (  # noqa: F401
    _esperar,
    _porta_livre,
    central,
    instalacao,
    postgres,
)
from conftest import ADMIN, login

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
precisa_modelo = pytest.mark.skipif(not (MODELS / "yolox_tiny.onnx").exists(), reason="modelos não baixados")


def _frame():
    import cv2

    img = np.full((360, 640, 3), 90, np.uint8)
    cv2.rectangle(img, (250, 80), (330, 330), (40, 40, 160), -1)
    return img


def _ia_do_zero():
    """Descarta o detector e as placas guardados por testes anteriores: no servidor de verdade a troca de função
    só vale ao reiniciar, então nada carregado antes sobrevive; aqui o processo de teste é o mesmo."""
    from app.analytics import AIService

    with AIService._lock:
        if AIService._detector is not None:
            AIService._detector.close()
        AIService._detector = None
        AIService._plates = None


@pytest.fixture
def funcoes_limpas(app_client):
    """Volta ao servidor completo depois do teste (as funções valem para o servidor de teste inteiro)."""
    from app import funcoes

    _ia_do_zero()
    yield funcoes
    funcoes.salvar(list(funcoes.PADRAO), "", funcoes.PORTA_IA_PADRAO)
    funcoes.carregar()
    _ia_do_zero()


# ====================================================================== funções
def test_combinacoes_de_funcoes(funcoes_limpas):
    f = funcoes_limpas
    assert f.validar(["video", "gravacao", "ia"], "", 37510) == []
    assert f.validar(["ia", "ia_rede"], "", 37510) == []                       # servidor só de IA
    assert f.validar(["video", "gravacao"], "10.0.0.5", 37510) == []           # vídeo com IA em outro
    assert f.validar(["video"], "", 37510) == []                               # só ao vivo, sem IA
    assert f.validar(["gravacao"], "", 37510)                                   # gravação sem vídeo
    assert f.validar(["video", "ia_rede"], "", 37510)                           # atender IA sem ter IA
    assert f.validar(["ia"], "", 37510)                                         # não faz nada
    assert f.validar(["video", "ia", "ia_rede"], "10.0.0.5", 37510)             # cadeia de IA remota
    assert f.validar(["video"], "10.0.0.5:99999", 37510)
    assert f.validar(["video"], "", 80)
    assert f.separar_endereco("ia01.local") == ("ia01.local", 37510)
    assert f.separar_endereco("10.0.0.5:4000") == ("10.0.0.5", 4000)
    assert f.separar_endereco("[fe80::1]:4000") == ("fe80::1", 4000)
    with pytest.raises(ValueError):
        f.separar_endereco("http://x/y")
    with pytest.raises(ValueError):
        f.salvar(["gravacao"])
    f.salvar(["ia", "ia_rede"], "", 40000)
    assert f.atuais()["ativas"] == list(f.PADRAO)          # só vale ao reiniciar
    assert f.situacao()["reiniciar"] is True
    f.carregar()
    assert f.tem("ia_rede") and not f.tem("video") and f.ia_das_cameras() == "local"
    assert f.lista_para_central(True) == ["ia", "ia_rede", "banco", "agente"]
    f.salvar(["video", "gravacao"], "10.0.0.5", 37510)
    f.carregar()
    assert f.ia_das_cameras() == "remota" and f.ia_remota() == ("10.0.0.5", 37510)
    assert f.lista_para_central(False) == ["video", "gravacao", "armazenamento", "gateway", "ia_remota", "banco"]


def test_valor_da_instalacao_vale_quando_muda(funcoes_limpas, monkeypatch):
    f = funcoes_limpas
    f.salvar(["video", "gravacao", "ia"])
    monkeypatch.setenv("VMS_FUNCOES", "video,gravacao")
    monkeypatch.setenv("VMS_IA_REMOTA", "10.1.1.1:4100")
    assert f.salvas() == {"ativas": ["video", "gravacao"], "ia_remota": "10.1.1.1:4100", "porta": 37510}
    f.salvar(["video", "gravacao", "ia"])                  # mudança pela tela depois da instalação: vale a da tela
    assert f.salvas()["ativas"] == ["video", "gravacao", "ia"]
    monkeypatch.setenv("VMS_FUNCOES", "lixo")              # valor inválido do arquivo não estraga o que existe
    assert f.salvas()["ativas"] == ["video", "gravacao", "ia"]


def test_servidor_sem_video_nao_abre_cameras_e_sem_gravacao_nao_grava(app_client, full_license, funcoes_limpas,
                                                                     tmp_path):
    from app import db
    from app.camera import manager

    f = funcoes_limpas
    login(app_client, *ADMIN)
    video = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=10", "-t", "20", "-c:v", "libx264", "-preset", "ultrafast",
                    str(video)], check=True)
    f.salvar(["ia", "ia_rede"])
    f.carregar()
    r = app_client.post("/api/cameras", json={"name": "Sem vídeo", "main_url": str(video), "record": True})
    assert r.status_code == 409 and "função de vídeo" in r.json()["detail"]
    f.salvar(["video"])                                    # só ao vivo
    f.carregar()
    r = app_client.post("/api/cameras", json={"name": "Só ao vivo", "main_url": str(video), "record": True})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        w = manager.get(cid)
        assert w is not None and not w.record_enabled
        # Sem IA neste servidor (nem remota): os analíticos ligados só são pulados; a imagem continua chegando
        assert app_client.put(f"/api/cameras/{cid}/analytics", json={"enabled": True, "fps": 4}).status_code == 200
        w = manager.get(cid)
        assert _esperar(lambda: w.frame_seq > 10, 30)
        time.sleep(2)
        assert w.analytics.stats["detections"] == 0
        assert not w.main.recording
        from app.ai import processo

        assert processo.process().status()["state"] == "desligada"
        f.salvar(["ia", "ia_rede"])
        f.carregar()
        manager.restart(cid)                               # como depois de reiniciar com outra função
        assert manager.get(cid) is None
        assert db.one("SELECT enabled FROM cameras WHERE id = ?", (cid,))["enabled"] == 1   # cadastro intacto
    finally:
        f.salvar(list(f.PADRAO))
        f.carregar()
        from test_ao_vivo_direto import _forget_camera

        _forget_camera(app_client, cid)


def test_api_de_funcoes(app_client, funcoes_limpas):
    login(app_client, *ADMIN)
    r = app_client.get("/api/funcoes")
    assert r.status_code == 200
    d = r.json()
    assert d["em_uso"]["ativas"] == ["video", "gravacao", "ia"] and d["ia_das_cameras"] == "local"
    r = app_client.put("/api/funcoes", json={"ativas": ["gravacao"], "ia_remota": "", "porta": 37510})
    assert r.status_code == 400 and "vídeo" in r.json()["detail"]
    r = app_client.put("/api/funcoes", json={"ativas": ["video", "gravacao"], "ia_remota": "10.0.0.9", "porta": 37510})
    assert r.status_code == 200 and r.json()["reiniciar"] is True
    assert r.json()["salvas"]["ia_remota"] == "10.0.0.9"
    t = app_client.post("/api/funcoes/testar-ia-remota", json={"endereco": "127.0.0.1:1"}).json()
    assert t["ok"] is False and t["erro"]
    assert app_client.post("/api/ia-rede/pedidos/naoexiste/autorizar").status_code == 404
    from app import db

    acoes = [r["action"] for r in db.query("SELECT action FROM audit ORDER BY id DESC LIMIT 5")]
    assert "funcoes_alteradas" in acoes


# ====================================================================== codificação e caminhos
def _ctx_teste(tmp_path, servidor: bool) -> ssl.SSLContext:
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    chave, cert = tmp_path / "k.pem", tmp_path / "c.pem"
    if not cert.exists():
        k = ec.generate_private_key(ec.SECP256R1())
        nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "teste")])
        agora = datetime.datetime.now(datetime.UTC)
        c = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(k.public_key())
             .serial_number(1).not_valid_before(agora).not_valid_after(agora + datetime.timedelta(days=1))
             .sign(k, hashes.SHA256()))
        chave.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
        cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if servidor else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if servidor:
        ctx.load_cert_chain(cert, chave)
    return ctx


def test_mensagem_que_chega_junto_do_fim_do_aperto_de_mao(tmp_path):
    """O último pacote do aperto de mão TLS e o olá chegando na mesma leitura: o olá não pode ficar esquecido
    dentro do TLS (as duas pontas ficavam esperando uma à outra; aparecia sob carga)."""
    import threading

    from app.ai.rede import Canal

    class Lento:
        """Soquete que demora a ler: o cliente termina o aperto de mão e manda o olá antes de o servidor ler."""

        def __init__(self, s):
            self.s = s

        def recv(self, n):
            time.sleep(0.3)
            return self.s.recv(n)

        def sendall(self, b):
            return self.s.sendall(b)

        def close(self):
            self.s.close()

    a, b = socket.socketpair()
    a.settimeout(5)
    b.settimeout(5)
    ctx_s, ctx_c = _ctx_teste(tmp_path, True), _ctx_teste(tmp_path, False)
    srv = Canal(Lento(a), ctx_s, servidor=True)
    cli = Canal(b, ctx_c, servidor=False)

    def cliente():
        cli.aperto_tls()
        cli.enviar({"op": "ola", "n": 1})

    t = threading.Thread(target=cliente)
    t.start()
    srv.aperto_tls()
    assert srv.receber() == {"op": "ola", "n": 1}
    t.join(5)
    srv.enviar({"ok": True})
    assert cli.receber() == {"ok": True}
    srv.fechar()
    cli.fechar()


def test_codificacao_sem_pickle():
    from app.ai import rede
    from app.ai.engine import SessionInfo
    from app.ai.plates import PlateRead

    obj = {"a": np.arange(12, dtype=np.float32).reshape(3, 4), 7: (b"\x00\x01", [1, 2.5, None, True]),
           "u": np.zeros((1, 3, 4, 4), np.uint8), "vazio": np.zeros((0, 4), np.float32), "n": np.float32(1.5),
           "si": SessionInfo([("x", [1, 3, 640, 640])], [("y", [1, 8400, 85])], ["CPUExecutionProvider"]),
           "pr": [PlateRead("ABC1D23", 0.9, np.array([1.0, 2, 3, 4]), True, 0.8)], "b": np.array([True, False])}
    texto, bufs = rede.empacotar(obj)
    back = rede.desempacotar(texto, [bytes(b) for b in bufs])
    assert np.array_equal(back["a"], obj["a"]) and back["a"].dtype == np.float32
    assert back[7] == (b"\x00\x01", [1, 2.5, None, True])
    assert back["u"].shape == (1, 3, 4, 4) and back["vazio"].shape == (0, 4) and back["n"] == 1.5
    assert back["si"].get_inputs()[0].shape == [1, 3, 640, 640] and back["si"].get_providers() == ["CPUExecutionProvider"]
    assert back["pr"][0].text == "ABC1D23" and np.array_equal(back["pr"][0].box, [1, 2, 3, 4])
    assert back["b"].dtype == bool
    with pytest.raises(rede.ErroProtocolo):
        rede.empacotar(np.array([object()], dtype=object))
    with pytest.raises(rede.ErroProtocolo):
        rede.empacotar({"f": len})                         # objetos quaisquer não passam
    with pytest.raises(rede.ErroProtocolo):
        rede.desempacotar(json.dumps({"py": "os.system"}).encode(), [])
    with pytest.raises(rede.ErroProtocolo):                # tamanho que não confere com o formato
        rede.desempacotar(json.dumps({"a": [0, [10], "<f4"]}).encode(), [b"\x00" * 8])
    with pytest.raises((rede.ErroProtocolo, TypeError)):
        rede.desempacotar(json.dumps({"a": [0, [1], "|O"]}).encode(), [b"\x00" * 8])


def test_recorte_da_borda_sem_perda():
    from app.ai import rede

    blob = np.full((1, 3, 640, 640), 114, np.uint8)
    blob[0, :, :360, :640] = np.random.default_rng(2).integers(0, 255, (3, 360, 640), dtype=np.uint8)
    env = rede.recortar(blob)
    assert isinstance(env, dict) and env["recorte"].shape == (1, 3, 360, 640)
    texto, bufs = rede.empacotar(env)
    assert sum(len(b) for b in bufs) == 3 * 360 * 640          # 0,69 MB em vez de 1,23 MB
    assert np.array_equal(rede.completar(rede.desempacotar(texto, [bytes(b) for b in bufs])), blob)
    cheio = np.random.default_rng(3).integers(0, 255, (1, 3, 64, 64), dtype=np.uint8)
    assert rede.recortar(cheio) is cheio                       # sem borda: vai inteiro
    f = np.zeros((1, 3, 112, 112), np.float32)
    assert rede.recortar(f) is f                               # só imagens de 8 bits
    with pytest.raises(rede.ErroProtocolo):
        rede.completar({"recorte": np.zeros((1, 3, 700, 10), np.uint8), "forma": [1, 3, 640, 640]})


def test_caminhos_presos_as_pastas_do_servidor():
    from app import config
    from app.ai import rede

    p = config.DATA_DIR / "modelos_veiculos" / "vmmr" / "x" / "1"
    rel = rede.caminho_relativo(str(p))
    assert rel == "@dados/modelos_veiculos/vmmr/x/1"
    assert rede.resolver(rel) == p.resolve()
    assert rede.caminho_relativo(str(config.MODELS_DIR / "yolox_s.onnx")) == "@modelos/yolox_s.onnx"
    for ruim in ("@dados/../segredo", "@dados/a/../../b", "/etc/passwd", "@outro/x", "@dados/", "@modelos/a\\..\\b",
                 "@dados/./x"):
        with pytest.raises(PermissionError):
            rede.resolver(ruim)
    with pytest.raises(rede.ErroProtocolo):
        rede.caminho_relativo("/etc/passwd")
    with pytest.raises(PermissionError):
        rede._nome_simples("../yolox_s.onnx")


# ====================================================================== dois servidores de verdade
def _http(porta, metodo, caminho, corpo=None, cookie=""):
    c = http.client.HTTPConnection("127.0.0.1", porta, timeout=60)
    h = {"Content-Type": "application/json"}
    if cookie:
        h["Cookie"] = cookie
    c.request(metodo, caminho, json.dumps(corpo) if corpo is not None else None, h)
    r = c.getresponse()
    dados = r.read()
    try:
        return r.status, json.loads(dados or b"null"), r.getheader("set-cookie")
    finally:
        c.close()


class ServidorDeIA:
    """Outro Vision IA, noutro processo e noutra pasta de dados, só com as funções de IA."""

    def __init__(self, base: Path):
        self.base, self.porta_web, self.porta_ia = base, _porta_livre(), _porta_livre()
        self.proc = None
        self.cookie = ""

    def subir(self):
        env = dict(os.environ, VMS_DATA_DIR=str(self.base / "dados"), VMS_PORT=str(self.porta_web),
                   VMS_HTTPS_PORT=str(_porta_livre()), VMS_HOST="127.0.0.1", VMS_DISCOVERY_PORT="0",
                   VMS_ADMIN_USER="admin", VMS_ADMIN_PASSWORD="Teste2026adm", VMS_FUNCOES="ia,ia_rede",
                   VMS_IA_PORTA=str(self.porta_ia), VISIONIA_AGENTE_INTERVALO="1")
        for k in ("VMS_CONFIG", "VMS_HTTPS", "VMS_IA_REMOTA"):
            env.pop(k, None)
        log = open(self.base / "servidor-ia.log", "ab")
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "vision_ia.py"), "--worker"], cwd=str(ROOT), env=env,
                                     stdout=log, stderr=subprocess.STDOUT)
        log.close()
        assert _esperar(lambda: _http(self.porta_web, "GET", "/api/info")[0] == 200, 90), self.log()
        st, _, ck = _http(self.porta_web, "POST", "/api/login", {"username": "admin", "password": "Teste2026adm",
                                                                 "code": ""})
        assert st == 200
        self.cookie = ck.split(";")[0]

    def api(self, metodo, caminho, corpo=None):
        return _http(self.porta_web, metodo, caminho, corpo, self.cookie)[:2]

    def derrubar(self):
        self.proc.kill()
        self.proc.wait(20)

    def log(self) -> str:
        try:
            return (self.base / "servidor-ia.log").read_text(errors="replace")[-3000:]
        except OSError:
            return ""


@pytest.fixture(scope="module")
def dois_servidores(central, instalacao, app_client, license_key, tmp_path_factory):  # noqa: F811
    """Servidor de IA (outro processo) e este servidor (vídeo), os dois registrados na mesma Central."""
    from conftest import make_license

    from app import agente, funcoes, licenca
    from app.ai import processo, rede

    mp = pytest.MonkeyPatch()
    mp.setattr(rede, "ESPERAS", (0.5, 1))
    mp.setattr(rede, "ESPERA_PENDENTE", 1.0)
    mp.setattr(agente, "ESPERA_MAX", 2.0)
    c = central["central"]
    ia = ServidorDeIA(tmp_path_factory.mktemp("servidor-ia"))
    ia.subir()
    st, r = ia.api("POST", "/api/central/registrar", {"codigo": c.criar_codigo(instalacao, "ia")["codigo"]})
    assert st == 200, r
    login(app_client, *ADMIN)
    assert app_client.post("/api/license", json={"content": make_license(license_key, {m: None for m in
                                                                                       licenca.MODULES})}).status_code == 200
    funcoes.salvar(["video", "gravacao"], f"127.0.0.1:{ia.porta_ia}")
    funcoes.carregar()                                   # como depois de reiniciar com as funções novas
    r = app_client.post("/api/central/registrar", json={"codigo": c.criar_codigo(instalacao, "video")["codigo"]})
    assert r.status_code == 200, r.text
    _ia_do_zero()
    yield {"ia": ia, "central": c}
    _ia_do_zero()
    funcoes.salvar(list(funcoes.PADRAO), "", funcoes.PORTA_IA_PADRAO)
    funcoes.carregar()
    if processo._fora is not None:
        processo._fora.shutdown()
        processo._fora = None
    login(app_client, *ADMIN)
    app_client.delete("/api/central")
    if ia.proc.poll() is None:
        ia.derrubar()
    mp.undo()


def _autorizar(ia: ServidorDeIA, uid: str):
    st, d = ia.api("GET", "/api/funcoes")
    assert st == 200, d
    assert uid in [p["uid"] for p in d["pedidos"]], d["pedidos"]
    st, d = ia.api("POST", f"/api/ia-rede/pedidos/{uid}/autorizar")
    assert st == 200, d
    assert uid in [a["uid"] for a in d["autorizados"]]


@precisa_modelo
def test_video_num_servidor_e_ia_em_outro(dois_servidores, app_client, monkeypatch):
    from app import config, server
    from app.ai import processo, rede
    from app.ai.detector import Detector
    from app.ai.engine import BatchEngine
    from app.ai.processo import RemoteEngine, RemotePlateService

    ia = dois_servidores["ia"]
    meu_uid = server.identity()["uid"]
    end = f"127.0.0.1:{ia.porta_ia}"
    # 1. Antes de autorizar: recusado, e o pedido aparece lá com o identificador deste servidor
    t = rede.testar(end)
    assert t["ok"] is False and t["pendente"] is True and "autoriz" in t["erro"], t
    _autorizar(ia, meu_uid)
    t = rede.testar(end)
    assert t["ok"] is True and t["plano"]["acelerador"], t
    # 2. O detector daqui roda lá, com o mesmo resultado da IA local
    remoto = processo.process()
    assert isinstance(remoto, rede.IARemota) and processo.group() == [remoto]
    det = Detector("yolox_tiny.onnx")
    assert isinstance(det.engine, RemoteEngine) and remoto.state == "ok"
    monkeypatch.setattr(config, "AI_PROCESS", False)
    monkeypatch.setattr(processo, "origem", lambda: "local")
    local = Detector("yolox_tiny.onnx")
    monkeypatch.undo()
    assert isinstance(local.engine, BatchEngine)
    img = _frame()
    a, b = det.detect(img, 0.05), local.detect(img, 0.05)
    assert [d.label for d in a] == [d.label for d in b]
    assert all(np.allclose(x.box, y.box, atol=1e-3) for x, y in zip(a, b))
    blob = np.random.default_rng(1).integers(0, 255, (1, 3, det.size, det.size), dtype=np.uint8)
    ra, rb = det.engine.infer(blob), local.engine.infer(blob)     # saída crua do modelo: igual
    assert ra.shape == rb.shape and np.allclose(ra, rb, atol=1e-3)
    local.close()
    for _ in range(20):
        det.detect(img, 0.3)
    assert _esperar(lambda: det.engine.metrics().get("per_second", 0) > 0, 10), det.engine.metrics()
    # 3. Leitura de placas lá também
    placas = RemotePlateService()
    assert placas.provider and placas.read(np.full((240, 320, 3), 128, np.uint8)) == []
    # 4. O servidor de IA mostra quem está usando; a Central recebe as funções reais de cada um
    st, d = ia.api("GET", "/api/funcoes")
    lig = d["servidor_ia"]["conectados"]
    assert [x["uid"] for x in lig] == [meu_uid] and lig[0]["modelos"] >= 1, d["servidor_ia"]
    c = dois_servidores["central"]
    assert _esperar(lambda: set(c.banco.um("SELECT funcoes FROM servidores WHERE uid = %s",
                                           (meu_uid,))["funcoes"]) >= {"video", "ia_remota"}, 20)
    outro = c.banco.um("SELECT funcoes FROM servidores WHERE uid <> %s AND NOT revogado ORDER BY registrado DESC "
                       "LIMIT 1", (meu_uid,))
    assert "ia_rede" in outro["funcoes"] and "video" not in outro["funcoes"], outro
    login(app_client, *ADMIN)
    painel = {s["name"]: s for s in app_client.get("/api/servidor/painel").json()["servicos"]}
    assert painel["processo_ia"]["state"] == "ok" and "IA remota" in painel["processo_ia"]["detail"]
    # 5. Acesso revogado lá: para na hora; aqui as análises são puladas (sem erro) até autorizar de novo
    st, _ = ia.api("DELETE", f"/api/ia-rede/autorizados/{meu_uid}")
    assert st == 200
    assert _esperar(lambda: remoto.state != "ok", 10)
    with pytest.raises(processo.IAIndisponivel):
        det.detect(img)
    assert _esperar(lambda: remoto.par.get("pendente"), 15)
    _autorizar(ia, meu_uid)
    assert _esperar(lambda: remoto.state == "ok", 20), remoto.status()
    assert _esperar(lambda: _detecta(det, img), 20)
    det.close()


def _detecta(det, img) -> bool:
    try:
        return isinstance(det.detect(img, 0.05), list)
    except Exception:  # noqa: BLE001
        return False


@precisa_modelo
def test_outro_computador_no_endereco_e_recusado(dois_servidores):
    """O identificador do servidor de IA fica guardado: outro computador (certificado válido, outro uid) no mesmo
    endereço é recusado."""
    from app.ai import rede

    ia = dois_servidores["ia"]
    with pytest.raises(rede.ErroProtocolo, match="identificador"):
        rede.aperto("127.0.0.1", ia.porta_ia, fixado="0" * 32)


def test_cliente_sem_certificado_da_central_e_recusado(dois_servidores):
    ia = dois_servidores["ia"]
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    # No TLS 1.3 o cliente só fica sabendo da recusa depois do aperto de mão: ou dá erro, ou a conexão fecha sem
    # resposta. Nos dois casos, nada passa; e o servidor de IA anota a recusa.
    with socket.create_connection(("127.0.0.1", ia.porta_ia), timeout=5) as s:
        try:
            with ctx.wrap_socket(s) as t:
                t.sendall(b"\x00" * 8)
                resposta = t.recv(10)
        except (ssl.SSLError, ConnectionError, OSError):
            resposta = b""
    assert resposta == b""
    st, d = ia.api("GET", "/api/funcoes")
    assert st == 200 and any(r["motivo"].startswith("TLS:") for r in d["servidor_ia"]["recusas"]), d["servidor_ia"]


@precisa_modelo
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")
def test_ia_remota_caindo_o_video_continua(dois_servidores, app_client, tmp_path):
    from app.ai import processo
    from app.camera import manager

    ia = dois_servidores["ia"]
    remoto = processo.process()
    login(app_client, *ADMIN)
    video = tmp_path / "cam.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=15", "-t", "60", "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "15", str(video)], check=True)
    r = app_client.post("/api/cameras", json={"name": "IA remota caindo", "main_url": str(video), "record": True})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        assert app_client.put(f"/api/cameras/{cid}/analytics", json={"enabled": True, "fps": 4}).status_code == 200
        w = manager.get(cid)
        assert _esperar(lambda: w.analytics.stats["detections"] >= 3, 90), (remoto.status(), ia.log())
        rec = w.main.proc
        ia.derrubar()                                     # servidor de IA desligado de repente
        assert _esperar(lambda: remoto.state in ("reiniciando", "falhou"), 15), remoto.status()
        seq, det = w.frame_seq, w.analytics.stats["detections"]
        time.sleep(3)
        assert w.frame_seq > seq + 15, "o vídeo parou junto com a IA remota"
        assert w.main.proc is rec and rec.poll() is None, "a gravação foi interrompida"
        painel = {s["name"]: s for s in app_client.get("/api/servidor/painel").json()["servicos"]}
        assert painel["processo_ia"]["state"] != "ok" and "o vídeo e a gravação continuam" in painel["processo_ia"]["detail"]
        ia.subir()                                        # volta (mesma pasta: mesma identidade e autorizações)
        assert _esperar(lambda: remoto.state == "ok", 60), remoto.status()
        assert _esperar(lambda: w.analytics.stats["detections"] > det + 3, 60), "as análises não voltaram"
        assert any(h["evento"] == "reconectado" for h in remoto.history)
    finally:
        from test_ao_vivo_direto import _forget_camera

        _forget_camera(app_client, cid)


@precisa_modelo
def test_vision_face_e_veiculos_pela_rede(dois_servidores, app_client):
    """Motores do Vision Face (fábrica própria, com a escolha de placa feita LÁ) e modelos de veículos, que só
    existem aqui: o servidor de IA recebe os arquivos (SHA-256 conferido) na primeira vez e guarda."""
    from test_veiculos import package, solid

    from app import config
    from app.ai import processo
    from app.ai import vehicles as ai
    from app.ai.engine import BatchEngine, SessionSpec, build_local, motor
    from app.ai.processo import RemoteEngine
    from app.face import hardware

    assert processo.origem() == "remota"
    choice = hardware.choose({"backend": "cpu"})
    spec = SessionSpec("face.sessao", {"model": "face_recognition_sface_2021dec.onnx", "choice": choice,
                                       "threads": 1}, devices=[None])
    remoto = motor("assinatura-facial", spec, "first", workers=1, max_batch=4)
    local = build_local("assinatura-facial", spec, "first", workers=1, max_batch=4)
    assert isinstance(remoto, RemoteEngine) and isinstance(local, BatchEngine)
    x = np.random.default_rng(3).random((1, 3, 112, 112), dtype=np.float32)
    a, b = remoto.infer(x), local.infer(x)
    assert a.shape == b.shape and np.allclose(a, b, atol=1e-4)
    remoto.close()
    local.close()
    # Veículos: instalar um pacote aqui faz o autoteste lá (o modelo viaja pela rede uma vez)
    login(app_client, *ADMIN)
    versao = f"9.{int(time.time()) % 100000}"
    r = app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", package(version=versao))})
    assert r.status_code == 200, r.text
    pasta = ai.MODELS_DIR / "vmmr" / "teste-vmmr" / versao
    m = ai._RemoteModel(pasta, json.loads((pasta / "manifest.json").read_text(encoding="utf-8")))
    import cv2

    out = m.run([cv2.resize(solid((0, 0, 255)), (32, 32))])[0]
    assert int(np.argmax(out)) == 0                        # vermelho -> primeira classe (Argo)
    recebidos = Path(dois_servidores["ia"].base) / "dados" / "ia_rede" / "veiculos"
    assert len([p for p in recebidos.iterdir() if p.is_dir() and not p.name.startswith(".")]) >= 1
    assert not (config.DATA_DIR / "ia_rede").exists()      # nada disso fica no servidor de vídeo
