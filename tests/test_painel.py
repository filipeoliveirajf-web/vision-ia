"""Painel 2.0: indicadores reais, séries por período, escopo por permissão e configuração salva no servidor."""
import time

import pytest

from conftest import ADMIN, login, new_user

PASSWORD = "Senha2026ok"


@pytest.fixture(scope="module")
def pn(app_client, full_license):
    import types

    from app import atividade, db, events, painel

    # Os movimentos ficam "10 minutos atrás": logo depois da meia-noite isso cairia no dia anterior e o indicador
    # de hoje daria zero. Nos primeiros 15 minutos do dia, o "agora" do painel avança só neste teste.
    real = time.time()
    early = real - painel._day_start(real)
    offset = 900 - early if early < 900 else 0.0
    mp = pytest.MonkeyPatch()
    if offset:
        fake = {k: getattr(time, k) for k in dir(time) if not k.startswith("_")}
        fake["time"] = lambda: time.time() + offset
        mp.setattr(painel, "time", types.SimpleNamespace(**fake))
    login(app_client, *ADMIN)
    cams = []
    for i in range(3):
        r = app_client.post("/api/cameras", json={"name": f"Painel {i + 1}", "main_url": f"rtsp://192.0.2.7{i}/x",
                                                  "record": False, "building": "Bloco A", "floor": "Térreo"})
        cams.append(r.json()["id"])
    now = time.time() + offset
    events.record(cams[0], "intrusao", "Intrusão na doca")           # alarme (prioridade alta)
    events.record(cams[0], "placa", "Placa ABC1D23")
    events.record(cams[1], "rosto_desconhecido", "Rosto não cadastrado")
    # movimento: dois episódios separados por mais de 35 s na mesma câmera; um na outra
    base = int(now) // 10 * 10 - 600
    # o painel soma o dia inteiro: movimento que sobrou de câmeras de vídeo dos outros testes não entra na conta
    atividade.flush()
    db.execute("DELETE FROM atividade_ia")
    atividade.observe(cams[0], True, 1, 0, now=base)
    atividade.observe(cams[0], True, 0, 0, now=base + 10)
    atividade.observe(cams[0], True, 0, 0, now=base + 200)
    atividade.observe(cams[1], True, 0, 1, now=base + 5)
    atividade.flush()
    new_user(app_client, "op_painel", "operador")
    new_user(app_client, "sup_painel", "supervisor")
    yield {"cams": cams, "base": base}
    mp.undo()


def test_painel_indicadores_reais(app_client, pn):
    login(app_client, *ADMIN)
    r = app_client.get("/api/painel", params={"days": 1})
    assert r.status_code == 200, r.text
    j = r.json()
    k = j["kpis"]
    assert k["eventos"]["value"] >= 3
    assert k["alarmes"]["value"] >= 1                       # a intrusão ainda não foi reconhecida
    assert k["alarmes"]["total_today"] >= 1
    assert k["offline"]["value"] + k["cameras"]["value"] == k["cameras"]["of"]
    assert k["movimentos"]["value"] == 3                     # 2 episódios + 1
    assert len(k["eventos"]["spark"]) == 7 and len(j["chart"]["eventos"]) == 24
    assert sum(j["chart"]["movimento"]) == 3 and sum(j["chart"]["alarmes"]) >= 1
    cats = {i["key"]: i["n"] for i in j["distribution"]["items"]}
    assert cats.get("seguranca", 0) >= 1 and cats.get("lpr", 0) >= 1 and cats.get("face", 0) >= 1
    assert j["distribution"]["total"] == sum(cats.values())
    assert j["latest"][0]["camera"] and "type_name" in j["latest"][0]
    # destaque: as câmeras escolhidas pelo administrador, com a localização cadastrada
    pc = __import__("app.painel", fromlist=["x"])
    assert app_client.put("/api/painel/config", json={"cards": list(pc.CARDS), "panels": list(pc.PANELS),
                                                      "featured": [pn["cams"][0]]}).status_code == 200
    f = app_client.get("/api/painel", params={"days": 1}).json()["featured"]
    assert [x["id"] for x in f] == [pn["cams"][0]] and f[0]["location"] == "Bloco A · Térreo"
    app_client.put("/api/painel/config", json={"cards": list(pc.CARDS), "panels": list(pc.PANELS)})


def test_periodos(app_client, pn):
    login(app_client, *ADMIN)
    d7 = app_client.get("/api/painel", params={"days": 7}).json()["chart"]
    d30 = app_client.get("/api/painel", params={"days": 30}).json()["chart"]
    assert len(d7["labels"]) == 7 and len(d30["labels"]) == 30
    assert d7["granularity"] == "dia" and sum(d7["eventos"]) >= 3
    assert sum(d30["eventos"]) >= sum(d7["eventos"])
    assert app_client.get("/api/painel", params={"days": 99}).json()["days"] == 1   # inválido: usa o padrão salvo


def test_saude_por_perfil(app_client, pn):
    login(app_client, "op_painel", PASSWORD)
    h = app_client.get("/api/painel").json()["health"]
    assert h["status"] in ("ok", "atencao", "critico")
    assert "cpu" not in h and "services" not in h           # operador não recebe medições técnicas
    login(app_client, "sup_painel", PASSWORD)
    h = app_client.get("/api/painel").json()["health"]
    assert "cpu" in h and "ffmpeg" in h["services"] and "ia" in h["services"]


def test_configuracao_no_servidor(app_client, pn):
    login(app_client, "sup_painel", PASSWORD)
    cfg = {"cards": ["alarmes", "cameras"], "panels": ["eventos"], "refresh": 10, "period": 7, "featured": [pn["cams"][2]]}
    assert app_client.put("/api/painel/config", json=cfg).status_code == 403   # só quem administra
    login(app_client, *ADMIN)
    r = app_client.put("/api/painel/config", json={**cfg, "featured": [pn["cams"][2], 99999]})
    assert r.status_code == 200 and r.json()["featured"] == [pn["cams"][2]]    # câmera inexistente é descartada
    login(app_client, "op_painel", PASSWORD)                                   # vale para todas as estações
    j = app_client.get("/api/painel").json()
    assert j["config"]["cards"] == ["alarmes", "cameras"] and j["days"] == 7
    assert [f["id"] for f in j["featured"]] == [pn["cams"][2]]
    assert app_client.get("/api/painel/config").json()["can_edit"] is False
    login(app_client, *ADMIN)
    for bad in ({**cfg, "cards": ["x"]}, {**cfg, "cards": []}, {**cfg, "refresh": 3}, {**cfg, "period": 5}):
        assert app_client.put("/api/painel/config", json=bad).status_code == 400, bad
    app_client.put("/api/painel/config", json={"cards": list(__import__("app.painel", fromlist=["x"]).CARDS),
                                               "panels": list(__import__("app.painel", fromlist=["x"]).PANELS)})


def test_ping(app_client, pn):
    login(app_client, "op_painel", PASSWORD)
    from app import painel

    t = app_client.get("/api/painel/ping").json()["t"]
    assert abs(t - painel.time.time()) < 5          # relógio do servidor (deslocado só perto da meia-noite, ver pn)
