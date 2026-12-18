"""D6 — operador multi-servidor na Central (PostgreSQL de verdade, servidores simulados).

* catálogo único: o operador vê as câmeras de 2 servidores (instalação, setor, nome) sem saber de qual servidor;
* permissões por instalação: operador de uma instalação não vê, não recebe credencial e não pesquisa a outra;
* credencial de vídeo: assinada com a chave da Central (a mesma anunciada aos servidores), uma por servidor, só
  com as câmeras e as permissões de leitura do operador, endereço do inventário ou o definido pelo administrador;
* servidor fora: câmeras indisponíveis, sem credencial, busca diz que não pesquisou; sem resposta a tempo também;
* buscas de placas e facial (com justificativa) juntam as respostas; nada da busca fica guardado no banco;
* operador alterado ou desativado: credenciais revogadas em todos os servidores;
* separação de papéis: operador não abre as telas de infraestrutura; somente leitura não abre a operação.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import threading
import time
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from apoio_central import _csr, _token, central, cweb, instalacao, postgres  # noqa: F401

SENHA = "Operacao2026ok"


class SessaoFalsa:
    """Canal aberto de um servidor simulado: responde aos comandos com a função dada (None = não responde)."""

    def __init__(self, c, uid, responder=None):
        self.c, self.uid, self.responder, self.recebidos = c, uid, responder, []

    def comandos_novos(self):
        threading.Thread(target=self._responder, daemon=True).start()

    def encerrar(self, motivo):
        pass

    def enviar(self, msg):
        pass

    def _responder(self):
        for cmd in self.c.comandos_pendentes(self.uid):
            self.c.comando_enviado(str(cmd["id"]))
            self.recebidos.append((cmd["tipo"], cmd["dados"]))
            if self.responder is None:
                continue
            r = self.responder(cmd["tipo"], cmd["dados"] or {})
            if r is not None:
                self.c.comando_concluido(self.uid, str(cmd["id"]), *r)


def _servidor(c, inst, nome, cams, enderecos=("10.1.0.5",), https=37443, sha="AB" * 32):
    uid = str(uuid.uuid4())
    _, csr = _csr(uid)
    c.registrar({"token": _token(c.criar_codigo(inst, "teste")["codigo"]), "csr_pem": csr, "servidor_uid": uid,
                 "nome": nome})
    c.inventario(uid, {"cameras": [{"uid": k["uid"], "id_local": str(k["id"]), "nome": k["nome"],
                                    "setor": k.get("setor", ""), "ativa": True, "online": True, "grava": True}
                                   for k in cams],
                       "redes": [{"nome": "eth0", "enderecos": ["127.0.0.1", "fe80::1", *enderecos]}],
                       "extra": {"acesso": {"porta": 37080, "https_port": https, "tls_sha256": sha}}})
    return uid


def _cam(n, nome, setor=""):
    return {"uid": str(uuid.uuid4()), "id": n, "nome": nome, "setor": setor}


@pytest.fixture(scope="module")
def cenario(central):
    c = central["central"]
    adm = _entrar_admin(central)
    i1 = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Matriz D6') RETURNING uid")["uid"])
    i2 = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Filial D6') RETURNING uid")["uid"])
    ca = [_cam(1, "Portaria", "Entrada"), _cam(2, "Doca", "Logística")]
    cb = [_cam(7, "Recepção", "Entrada")]
    a = _servidor(c, i1, "srv-matriz", ca)
    b = _servidor(c, i2, "srv-filial", cb, enderecos=("10.2.0.9",), https=37444, sha="CD" * 32)
    usuarios = {"op.geral": {"papel": "operador", "instalacoes": None, "permissoes": ["placas", "gravacoes"]},
                "op.matriz": {"papel": "operador", "instalacoes": [i1], "permissoes": []},
                "leitor": {"papel": "leitura"}}
    for nome, d in usuarios.items():
        r = adm.post("/api/usuarios", json={"usuario": nome, "nome": nome.title(), "senha": SENHA, **d})
        assert r.status_code == 200, r.text
    return {"c": c, "i1": i1, "i2": i2, "a": a, "b": b, "ca": ca, "cb": cb}


def _entrar(central, usuario):
    from fastapi.testclient import TestClient

    tc = TestClient(central["web"].criar_app(central["central"]), base_url="https://testserver")
    tc.__enter__()
    r = tc.post("/api/login", json={"usuario": usuario, "senha": SENHA})
    assert r.status_code == 200, r.text
    return tc


def _dados(cred: str, pub_b64: str) -> dict:
    cab, corpo, ass = cred.split(".")
    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64))
    pub.verify(base64.urlsafe_b64decode(ass + "=" * (-len(ass) % 4)), f"{cab}.{corpo}".encode())  # assinatura ok
    return json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))


@pytest.fixture
def online(cenario):
    c = cenario["c"]
    sess = {}

    def ligar(uid, responder=None):
        s = SessaoFalsa(c, uid, responder)
        c.abrir_sessao(uid, s)
        sess[uid] = s
        return s

    yield ligar
    for uid, s in sess.items():
        c.fechar_sessao(uid, s)


def test_catalogo_unico_sem_saber_o_servidor_e_permissoes_por_instalacao(central, cenario, online):
    online(cenario["a"])
    online(cenario["b"])
    geral = _entrar(central, "op.geral")
    cams = geral.get("/api/operador/cameras").json()
    assert {(x["instalacao"], x["setor"], x["nome"]) for x in cams} == {
        ("Matriz D6", "Entrada", "Portaria"), ("Matriz D6", "Logística", "Doca"), ("Filial D6", "Entrada", "Recepção")}
    texto = json.dumps(cams)
    assert "srv-matriz" not in texto and cenario["a"] not in texto     # o operador não precisa saber o servidor
    assert all(x["disponivel"] for x in cams)
    matriz = _entrar(central, "op.matriz")
    assert {x["nome"] for x in matriz.get("/api/operador/cameras").json()} == {"Portaria", "Doca"}

    # credenciais: uma por servidor, assinadas com a chave que os servidores recebem no canal
    pub = cenario["c"].operadores.chave_publica_b64()
    ac = geral.post("/api/operador/acesso").json()
    assert len(ac["servidores"]) == 2 and not ac["indisponiveis"]
    por_srv = {_dados(s["credencial"], pub)["srv"]: (s, _dados(s["credencial"], pub)) for s in ac["servidores"].values()}
    sa, da = por_srv[cenario["a"]]
    assert sa["url"] == "https://10.1.0.5:37443" and sa["sha256"] == "AB" * 32
    assert sorted(da["cams"]) == sorted(k["uid"] for k in cenario["ca"]) and da["usr"] == "op.geral"
    assert da["perms"] == ["events.view", "live.view", "lpr.view", "playback.view"]
    assert da["exp"] - da["iat"] <= 3600
    assert ac["cameras"][cenario["ca"][1]["uid"]] == 2 and ac["cameras"][cenario["cb"][0]["uid"]] == 7
    so = matriz.post("/api/operador/acesso").json()
    assert [_dados(s["credencial"], pub)["srv"] for s in so["servidores"].values()] == [cenario["a"]]
    assert _dados(next(iter(so["servidores"].values()))["credencial"], pub)["perms"] == ["live.view"]

    # endereço definido pelo administrador para as estações (NAT, nome na rede)
    adm = _entrar_admin(central)
    assert adm.put(f"/api/servidores/{cenario['b']}/endereco-operadores", json={"endereco": "a b"}).status_code == 400
    r = adm.put(f"/api/servidores/{cenario['b']}/endereco-operadores", json={"endereco": "filial.local:8443"})
    assert r.status_code == 200 and r.json()["url"] == "https://filial.local:8443"
    assert adm.get(f"/api/servidores/{cenario['b']}").json()["acesso_operadores"]["url"] == "https://filial.local:8443"
    ac = geral.post("/api/operador/acesso").json()
    assert {s["url"] for s in ac["servidores"].values()} == {"https://10.1.0.5:37443", "https://filial.local:8443"}

    # separação de papéis
    assert geral.get("/api/servidores").status_code == 403
    assert geral.get("/api/eventos").status_code == 403
    assert geral.get("/api/usuarios").status_code == 403
    assert geral.get("/api/eu").json()["permissoes"] == ["gravacoes", "placas"]
    leitor = _entrar(central, "leitor")
    assert leitor.get("/api/operador/cameras").status_code == 403
    assert leitor.post("/api/operador/acesso").status_code == 403
    assert leitor.get("/api/servidores").status_code == 200


def _entrar_admin(central):
    from fastapi.testclient import TestClient

    tc = TestClient(central["web"].criar_app(central["central"]), base_url="https://testserver")
    tc.__enter__()
    assert tc.post("/api/login", json={"usuario": "admin", "senha": "CentralTeste2026"}).status_code == 200
    return tc


def test_servidor_fora_e_buscas_em_todos_os_servidores(central, cenario, online, monkeypatch):
    from central import operadores

    c = cenario["c"]
    ca = cenario["ca"]

    def responde_a(tipo, dados):
        if tipo != "busca.placas":
            return True, "ok", {}
        assert sorted(dados["cameras"]) == sorted(k["uid"] for k in ca) and dados["usuario"] == "op.geral"
        return True, "1 placa(s)", {"resultados": [{"placa": "ABC1D23", "camera_uid": ca[0]["uid"], "camera": "x",
                                                    "ultima": time.time(), "exata": True, "foto": "2026-12-18/1_placa.jpg"}]}

    online(cenario["a"], responde_a)                    # a filial (b) está fora do ar
    geral = _entrar(central, "op.geral")
    cams = {x["nome"]: x for x in geral.get("/api/operador/cameras").json()}
    assert cams["Recepção"]["disponivel"] is False and "sem comunicação" in cams["Recepção"]["motivo"]
    assert cams["Portaria"]["disponivel"] is True
    ac = geral.post("/api/operador/acesso").json()
    assert len(ac["servidores"]) == 1 and len(ac["indisponiveis"]) == 1

    r = geral.post("/api/operador/busca/placas", json={"placa": "abc-1d", "desde": "2026-12-01"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert [x["placa"] for x in d["resultados"]] == ["ABC1D23"]
    res = d["resultados"][0]
    assert (res["camera"], res["instalacao"], res["setor"]) == ("Portaria", "Matriz D6", "Entrada")
    assert {s["estado"] for s in d["servidores"]} == {"ok", "fora"}
    # filial volta, mas não responde a tempo: aparece como "sem resposta" e o pedido não fica para depois
    monkeypatch.setattr(operadores, "ESPERA_BUSCA_S", 1.0)
    online(cenario["b"], None)
    d = geral.post("/api/operador/busca/placas", json={"placa": "ABC"}).json()
    assert {s["estado"] for s in d["servidores"]} == {"ok", "sem_resposta"}
    assert not c.comandos_pendentes(cenario["b"])
    sobras = c.banco.todos("SELECT dados, resultado FROM comandos WHERE tipo = 'busca.placas'")
    assert sobras and all(x["dados"] == {} and x["resultado"] is None for x in sobras)
    # sem permissão, data inválida, placa curta
    matriz = _entrar(central, "op.matriz")
    assert matriz.post("/api/operador/busca/placas", json={"placa": "ABC"}).status_code == 403
    assert geral.post("/api/operador/busca/placas", json={"placa": "ABC", "desde": "18/12/2026"}).status_code == 400
    assert geral.post("/api/operador/busca/placas", json={"placa": "A"}).status_code == 400
    assert geral.post("/api/operador/busca/faces", json={"foto": "", "motivo": "x" * 20}).status_code == 403
    ops = c.banco.todos("SELECT acao, alvo, usuario FROM operacoes WHERE acao = 'busca de placas'")
    assert ops and ops[-1]["usuario"] == "op.geral"


def test_busca_facial_justificada_e_revogacao(central, cenario, online, cweb):
    c = cenario["c"]
    recebidos = []

    def responde(tipo, dados):
        recebidos.append((tipo, dict(dados)))
        if tipo == "busca.faces":
            return True, "1 resultado(s)", {"resultados": [{"camera_uid": cenario["cb"][0]["uid"], "similaridade": 0.81,
                                                            "pessoa": None, "foto": "2026-12-18/7_rosto.jpg"}]}
        return True, "ok", {}

    online(cenario["a"], responde)
    online(cenario["b"], responde)
    uid = next(u["id"] for u in cweb.get("/api/usuarios").json() if u["usuario"] == "op.geral")
    r = cweb.put(f"/api/usuarios/{uid}", json={"permissoes": ["placas", "faces", "eventos"]})
    assert r.status_code == 200, r.text
    assert cweb.put(f"/api/usuarios/{uid}", json={"permissoes": ["tudo"]}).status_code == 400
    # alteração de acesso revoga as credenciais do operador em todos os servidores (inclusive os fora do ar)
    time.sleep(0.5)
    rev = [d for t, d in recebidos if t == "credenciais.revogar"]
    assert len(rev) >= 2 and rev[0]["usuario"] == "op.geral"
    geral = _entrar(central, "op.geral")
    foto = base64.b64encode(b"\xff\xd8\xff" + b"0" * 100).decode()
    assert geral.post("/api/operador/busca/faces", json={"foto": foto, "motivo": "curto"}).status_code == 400
    r = geral.post("/api/operador/busca/faces", json={"foto": foto, "motivo": "Ocorrência 123/2026 - furto na recepção"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(d["resultados"]) == 2 and d["resultados"][0]["camera"] == "Recepção"
    enviados = [d for t, d in recebidos if t == "busca.faces"]
    assert enviados and enviados[0]["motivo"].startswith("Ocorrência") and enviados[0]["foto"] == foto
    # a foto não fica no banco da Central (nem o resultado); o histórico guarda quem e por quê
    assert all(x["dados"] == {} for x in c.banco.todos("SELECT dados FROM comandos WHERE tipo = 'busca.faces'"))
    op = c.banco.um("SELECT detalhes FROM operacoes WHERE acao = 'busca facial' ORDER BY id DESC LIMIT 1")
    assert op["detalhes"]["motivo"].startswith("Ocorrência") and "foto" not in json.dumps(op["detalhes"])
    # desativar o operador: sessão encerrada e credenciais revogadas
    recebidos.clear()
    assert cweb.put(f"/api/usuarios/{uid}", json={"ativo": False}).status_code == 200
    assert geral.get("/api/operador/cameras").status_code == 401
    time.sleep(0.5)
    assert [t for t, _ in recebidos].count("credenciais.revogar") == 2
    assert cweb.put(f"/api/usuarios/{uid}", json={"ativo": True}).status_code == 200


def test_eventos_do_operador_respeitam_instalacao_e_permissao(central, cenario, cweb):
    c = cenario["c"]
    agora = dt.datetime.now(dt.timezone.utc)
    c.banco.garantir_particoes()
    for srv, inst, tipo, cam in ((cenario["a"], cenario["i1"], "placa_lista", "Portaria"),
                                 (cenario["a"], cenario["i1"], "rosto_conhecido", "Doca"),
                                 (cenario["a"], cenario["i1"], "intrusao", "Doca"),
                                 (cenario["b"], cenario["i2"], "placa_lista", "Recepção")):
        c.banco.executar("INSERT INTO eventos (uid, ts, servidor_uid, instalacao_uid, id_local, camera_nome, tipo, "
                         "titulo, seq_origem, foto) VALUES (%s,%s,%s,%s,1,%s,%s,%s,1,%s)",
                         (str(uuid.uuid4()), agora, srv, inst, cam, tipo, f"{tipo} em {cam}", f"d/{tipo}.jpg"))
    matriz = _entrar(central, "op.matriz")
    assert matriz.get("/api/operador/eventos").status_code == 403          # sem nenhuma permissão de eventos
    uid = next(u["id"] for u in cweb.get("/api/usuarios").json() if u["usuario"] == "op.matriz")
    assert cweb.put(f"/api/usuarios/{uid}", json={"permissoes": ["placas"]}).status_code == 200
    ev = matriz.get("/api/operador/eventos").json()
    assert [(e["tipo"], e["camera"]) for e in ev] == [("placa_lista", "Portaria")]
    assert ev[0]["foto"] == "d/placa_lista.jpg" and ev[0]["instalacao"] == "Matriz D6"
    assert cweb.put(f"/api/usuarios/{uid}", json={"permissoes": ["eventos"]}).status_code == 200
    assert {e["tipo"] for e in matriz.get("/api/operador/eventos").json()} == {"intrusao"}
    # instalações: volta a ver todas
    assert cweb.put(f"/api/usuarios/{uid}", json={"todas_instalacoes": True, "permissoes": ["eventos", "placas"]}
                    ).status_code == 200
    assert {e["camera"] for e in matriz.get("/api/operador/eventos").json()} == {"Portaria", "Doca", "Recepção"}
    assert cweb.put(f"/api/usuarios/{uid}", json={"instalacoes": [str(uuid.uuid4())]}).status_code == 404


def test_papel_operador_no_banco(central):
    c = central["central"]
    with pytest.raises(Exception):  # noqa: B017 — a restrição do banco recusa papel desconhecido
        c.banco.executar("INSERT INTO usuarios (usuario, senha, papel) VALUES ('x_d6', 'x', 'chefe')")
    c.banco.executar("INSERT INTO usuarios (usuario, senha, papel) VALUES ('y_d6', 'x', 'operador')")
    c.banco.executar("DELETE FROM usuarios WHERE usuario = 'y_d6'")


def test_parada_da_central_nao_fica_presa_em_conexao_aberta():
    """Uma conexão do Cliente que caiu sem avisar prendia a parada do serviço (a CI do Windows esperou 45 s)."""
    import ast
    from pathlib import Path

    import central.__main__ as principal

    fonte = Path(principal.__file__).read_text(encoding="utf-8")
    chamadas = [n for n in ast.walk(ast.parse(fonte)) if isinstance(n, ast.Call)
                and getattr(n.func, "attr", "") == "Config"]
    assert chamadas and any(k.arg == "timeout_graceful_shutdown" for c in chamadas for k in c.keywords)
    assert 0 < principal.PRAZO_PARADA_WEB < 45  # bem abaixo do prazo do serviço do Windows
