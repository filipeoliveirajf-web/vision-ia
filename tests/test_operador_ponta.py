"""D6 — operador multi-servidor de ponta a ponta, com dois servidores Vision IA de verdade (processos separados,
cada um com a sua pasta de dados e HTTPS próprio) registrados na mesma Central, em instalações diferentes.

* o operador vê as câmeras dos 2 servidores num catálogo só, sem saber qual servidor é qual;
* o vídeo ao vivo vem direto de cada servidor (WebSocket HTTPS) com a credencial que a Central assinou;
  o certificado que o navegador encontra é o que a Central anunciou;
* permissões por instalação: quem só vê a Matriz não recebe credencial da Filial, e a credencial de um servidor
  não vale no outro;
* busca de placas pergunta aos 2 servidores; com um servidor fora do ar, as câmeras dele aparecem indisponíveis
  e a busca avisa que aquele local não foi pesquisado.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import websockets

from apoio_central import _esperar, _porta_livre, central, postgres  # noqa: F401
from test_ao_vivo_direto import _video
from test_ia_rede import _http

ROOT = Path(__file__).resolve().parent.parent
SENHA = "Operacao2026ok"


class ServidorDeVideo:
    """Um Vision IA completo noutro processo (vídeo, gravação e IA), com HTTPS, em avaliação (sem licença)."""

    def __init__(self, base: Path, nome: str):
        self.base, self.nome = base, nome
        self.porta_web, self.porta_https = _porta_livre(), _porta_livre()
        self.proc = None
        self.cookie = ""

    def subir(self):
        env = dict(os.environ, VMS_DATA_DIR=str(self.base / "dados"), VMS_PORT=str(self.porta_web),
                   VMS_HTTPS_PORT=str(self.porta_https), VMS_HOST="127.0.0.1", VMS_DISCOVERY_PORT="0",
                   VMS_ADMIN_USER="admin", VMS_ADMIN_PASSWORD="Teste2026adm", VISIONIA_AGENTE_INTERVALO="1")
        for k in ("VMS_CONFIG", "VMS_HTTPS", "VMS_IA_REMOTA", "VMS_FUNCOES"):
            env.pop(k, None)
        log = open(self.base / "servidor.log", "ab")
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
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(20)

    def log(self) -> str:
        try:
            return (self.base / "servidor.log").read_text(errors="replace")[-3000:]
        except OSError:
            return ""


def _sha_do_certificado(porta: int) -> str:
    """Impressão digital do certificado que o servidor apresenta (o que o navegador vê)."""
    pem = ssl.get_server_certificate(("127.0.0.1", porta))
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()


def montar(central, tmp_path_factory, dois=True):
    """Central com as instalações Matriz e Filial, um servidor real em cada, uma câmera em cada servidor e os
    operadores op.geral (as duas) e op.matriz (só a Matriz). Usado também para conferir a tela no navegador."""
    c = central["central"]
    insts = {n: str(c.banco.um("INSERT INTO instalacoes (nome, cidade) VALUES (%s, 'Juiz de Fora') RETURNING uid",
                               (n,))["uid"]) for n in ("Matriz", "Filial Norte")}
    servidores = []
    for nome, inst, setor, cam in (("srv-matriz", "Matriz", "Portaria", "Entrada principal"),
                                   ("srv-filial", "Filial Norte", "Estacionamento", "Cancela de saída"))[:2 if dois else 1]:
        base = tmp_path_factory.mktemp(nome)
        s = ServidorDeVideo(base, nome)
        s.subir()
        st, r = s.api("POST", "/api/central/registrar", {"codigo": c.criar_codigo(insts[inst], nome)["codigo"]})
        assert st == 200, r
        video = _video(base / "camera.mp4", seconds=120)
        st, r = s.api("POST", "/api/cameras", {"name": cam, "sector": setor, "main_url": str(video), "record": False})
        assert st == 200, r
        s.camera_id = r["id"]
        servidores.append(s)
    # a Central conhece as câmeras pelo inventário de cada servidor
    def prontos():
        rows = c.banco.todos("SELECT s.uid, s.inventario FROM servidores s WHERE NOT s.revogado")
        achados = 0
        for r in rows:
            inv = r["inventario"] or {}
            if (inv.get("extra") or {}).get("acesso", {}).get("https_port") and \
                    any(x.get("id_local") for x in inv.get("cameras") or []):
                achados += 1
        return achados >= len(servidores)

    for r in c.banco.todos("SELECT uid FROM servidores WHERE NOT revogado"):
        c.criar_comando(str(r["uid"]), "inventario", {}, "teste")
    assert _esperar(prontos, 60), [s.log() for s in servidores]
    # as estações chegam aos servidores por 127.0.0.1 (cada servidor escuta só nele neste teste)
    for r in c.banco.todos("SELECT uid FROM servidores"):
        c.banco.executar("UPDATE servidores SET endereco_operadores = '127.0.0.1' WHERE uid = %s", (r["uid"],))
    adm = _entrar(central, "admin", "CentralTeste2026")
    for usuario, inst, perms in (("op.geral", None, ["gravacoes", "eventos", "placas", "faces"]),
                                 ("op.matriz", [insts["Matriz"]], ["placas"])):
        r = adm.post("/api/usuarios", json={"usuario": usuario, "nome": usuario, "senha": SENHA, "papel": "operador",
                                            "instalacoes": inst, "permissoes": perms})
        assert r.status_code == 200, r.text
        c.banco.executar("UPDATE usuarios SET trocar_senha = FALSE WHERE usuario = %s", (usuario,))
    adm.__exit__(None, None, None)
    return {"c": c, "insts": insts, "servidores": servidores}


def _entrar(central, usuario, senha=SENHA):
    from fastapi.testclient import TestClient

    tc = TestClient(central["web"].criar_app(central["central"]), base_url="https://testserver")
    tc.__enter__()
    r = tc.post("/api/login", json={"usuario": usuario, "senha": senha})
    assert r.status_code == 200, r.text
    return tc


@pytest.fixture(scope="module")
def cenario(central, tmp_path_factory):
    cen = montar(central, tmp_path_factory)
    yield cen
    for s in cen["servidores"]:
        s.derrubar()


def _quadros(url: str, credencial: str, cam: int, n=2, sha="") -> list[bytes]:
    """Abre o ao vivo direto como a tela do operador faz e devolve as primeiras imagens JPEG."""
    async def ir():
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE          # autoassinado: conferido pela impressão digital abaixo
        alvo = url.replace("https://", "wss://") + "/api/live/ws?credencial=" + credencial
        async with websockets.connect(alvo, ssl=ctx, open_timeout=15) as ws:
            if sha:
                der = ws.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
                assert hashlib.sha256(der).hexdigest().upper() == sha
            await ws.send(json.dumps({"subs": [{"cam": cam, "fps": 8}]}))
            out = []
            while len(out) < n:
                m = await asyncio.wait_for(ws.recv(), 30)
                if isinstance(m, bytes):
                    assert int.from_bytes(m[:4], "big") == cam
                    out.append(m[5:])
            return out
    return asyncio.run(ir())


def test_operador_ve_as_cameras_dos_dois_servidores_sem_saber_qual(central, cenario):
    op = _entrar(central, "op.geral")
    cams = op.get("/api/operador/cameras").json()
    assert {c["nome"] for c in cams} == {"Entrada principal", "Cancela de saída"}
    assert {c["instalacao"] for c in cams} == {"Matriz", "Filial Norte"}
    for c in cams:     # nada que identifique o servidor: só a chave opaca de cada um
        assert set(c) == {"uid", "nome", "setor", "instalacao_uid", "instalacao", "online", "grava", "disponivel",
                          "motivo", "s"}
        assert c["disponivel"] and c["s"].startswith("s")
    assert len({c["s"] for c in cams}) == 2
    a = op.post("/api/operador/acesso").json()
    assert set(a["servidores"]) == {c["s"] for c in cams} and not a["indisponiveis"]
    portas = {s.porta_https: s for s in cenario["servidores"]}
    for c in cams:
        srv = a["servidores"][c["s"]]
        porta = int(srv["url"].rsplit(":", 1)[1])
        assert srv["url"].startswith("https://127.0.0.1:") and porta in portas
        assert srv["sha256"] == _sha_do_certificado(porta)       # o certificado anunciado é o que o servidor usa
        cam = a["cameras"][c["uid"]]
        assert cam == portas[porta].camera_id
        jpg = _quadros(srv["url"], srv["credencial"], cam, sha=srv["sha256"])
        assert all(x[:2] == b"\xff\xd8" for x in jpg)          # imagens JPEG da câmera daquele servidor
        # linha do tempo direto do servidor (a tela da Central é outra origem: CORS liberado)
        r = httpx.get(f"{srv['url']}/api/cameras/{cam}/timeline", verify=False, timeout=20,
                      params={"start": time.time() - 3600, "end": time.time(), "credencial": srv["credencial"]})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
    # a auditoria de cada servidor registra o operador da Central
    for s in cenario["servidores"]:
        st, aud = s.api("GET", "/api/audit?limit=50")
        assert st == 200
        linhas = aud["rows"]
        assert any("op.geral (Central)" in json.dumps(x, ensure_ascii=False) for x in linhas), linhas[:3]


def test_permissao_por_instalacao(central, cenario):
    op = _entrar(central, "op.matriz")
    cams = op.get("/api/operador/cameras").json()
    assert [c["nome"] for c in cams] == ["Entrada principal"]
    a = op.post("/api/operador/acesso").json()
    assert list(a["servidores"]) == [cams[0]["s"]]
    srv = a["servidores"][cams[0]["s"]]
    assert "playback.view" not in json.dumps(srv)               # sem "gravacoes": não assiste gravação
    cam = a["cameras"][cams[0]["uid"]]
    r = httpx.get(f"{srv['url']}/api/cameras/{cam}/timeline", verify=False, timeout=20,
                  params={"start": time.time() - 3600, "end": time.time(), "credencial": srv["credencial"]})
    assert r.status_code == 403
    # a credencial da Matriz não abre o servidor da Filial
    outro = next(s for s in cenario["servidores"] if str(s.porta_https) not in srv["url"])
    r = httpx.get(f"https://127.0.0.1:{outro.porta_https}/api/cameras/{outro.camera_id}/timeline", verify=False,
                  timeout=20, params={"start": 0, "end": 1, "credencial": srv["credencial"]})
    assert r.status_code == 401
    # nem a busca nem os eventos passam da Matriz
    r = op.post("/api/operador/busca/placas", json={"placa": "ABC"})
    assert r.status_code == 200, r.text
    assert len(r.json()["servidores"]) == 1 and r.json()["servidores"][0]["estado"] == "ok"
    assert op.post("/api/operador/busca/faces", json={"foto": "AAAA", "motivo": "investigação de teste"}).status_code == 403


def test_busca_em_todos_e_servidor_fora(central, cenario):
    op = _entrar(central, "op.geral")
    r = op.post("/api/operador/busca/placas", json={"placa": "XYZ1234"}).json()
    assert sorted(x["estado"] for x in r["servidores"]) == ["ok", "ok"], r
    filial = cenario["servidores"][1]
    filial.derrubar()
    c = cenario["c"]
    assert _esperar(lambda: len([s for s in c.banco.todos("SELECT uid FROM servidores WHERE NOT revogado")
                                 if c.online(str(s["uid"]))]) == 1, 30)
    cams = {x["nome"]: x for x in op.get("/api/operador/cameras").json()}
    assert cams["Entrada principal"]["disponivel"]
    assert not cams["Cancela de saída"]["disponivel"] and "sem comunicação" in cams["Cancela de saída"]["motivo"]
    a = op.post("/api/operador/acesso").json()
    assert list(a["indisponiveis"]) == [cams["Cancela de saída"]["s"]]
    assert list(a["servidores"]) == [cams["Entrada principal"]["s"]]
    r = op.post("/api/operador/busca/placas", json={"placa": "XYZ1234"}).json()
    assert sorted(x["estado"] for x in r["servidores"]) == ["fora", "ok"], r
    # o vídeo do servidor que ficou continua chegando
    srv = a["servidores"][cams["Entrada principal"]["s"]]
    assert _quadros(srv["url"], srv["credencial"], a["cameras"][cams["Entrada principal"]["uid"]], n=1)


def test_central_anuncia_o_proprio_certificado(central):
    """O Vision IA Cliente fixa o certificado da Central pela impressão digital anunciada em /api/central/info."""
    porta = central["config"].PORTA_WEB
    r = httpx.get(f"https://127.0.0.1:{porta}/api/central/info", verify=False, timeout=10).json()
    assert r["produto"] == "central" and r["https_port"] == porta
    assert r["tls_sha256"] == _sha_do_certificado(porta)
