"""Cercas e Analíticos 2.0: validação, versão de edição, licença, lote, cópia, importação/exportação,
histórico e o comportamento real do motor (horário, dias, confiança por regra, regra desligada)."""
import json
import time
from datetime import datetime

import numpy as np
import pytest

from conftest import ADMIN, login, new_user

SQUARE = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]


def zone(name="Área", **kw):
    return {"name": name, "points": SQUARE, "classes": ["pessoa"], "mode": "intrusao", **kw}


def line(name="Linha", **kw):
    return {"name": name, "a": [0.1, 0.5], "b": [0.9, 0.5], "classes": ["pessoa"], **kw}


@pytest.fixture(scope="module")
def cc(app_client, full_license):
    login(app_client, *ADMIN)
    cams = []
    for i in range(3):
        r = app_client.post("/api/cameras", json={"name": f"Cerca {i + 1}", "main_url": f"rtsp://192.0.2.7{i}/x", "record": False})
        cams.append(r.json()["id"])
    new_user(app_client, "op_cerca", "operador")
    new_user(app_client, "sup_cerca", "supervisor")
    return {"cams": cams}


def put(c, cid, **cfg):
    return c.put(f"/api/cameras/{cid}/analytics", json=cfg)


def get_cfg(c, cid):
    return next(x for x in c.get("/api/cameras").json() if x["id"] == cid)["analytics"]


# ------------------------------------------------------------------ validação
def test_normaliza_regras(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][0]
    r = put(app_client, cid, enabled=True, zones=[zone("A", points=[[-1, 0.1], [2, 0.1], [0.5, 3]], id="x y!", priority="critica",
                                                       min_confidence="0.9", classes=["pessoa", "ufo"])],
            lines=[line("L", direction="diagonal")])
    assert r.status_code == 200, r.text
    z = r.json()["zones"][0]
    assert all(0 <= v <= 1 for p in z["points"] for v in p)          # coordenadas sempre de 0 a 1
    assert z["id"] != "x y!" and len(z["id"]) == 8                     # id inválido é substituído
    assert z["priority"] is None and z["classes"] == ["pessoa"] and z["min_confidence"] == 0.9
    assert r.json()["lines"][0]["direction"] == "ambos"
    assert z["enabled"] is True and z["popup"] is True


@pytest.mark.parametrize("bad,msg", [
    (dict(zones=[{"name": "x", "points": [[0, 0], [1, 1]]}]), "3 a"),
    (dict(zones=[zone(points=[[0.1, 0.1], [0.1001, 0.1], [0.1, 0.1002]])]), "pequena"),
    (dict(zones=[zone(points=[["a", 1], [1, 1], [1, 0]])]), "inválido"),
    (dict(zones=[zone(classes=[])]), "pelo menos um"),
    (dict(zones=[zone(mode="lotacao", max_objects=0)]), "lotação"),
    (dict(zones=[zone(schedule={"start": "25:00", "end": "08:00"})]), "HH:MM"),
    (dict(lines=[line(a=[0.5, 0.5], b=[0.5, 0.505])]), "curta"),
    (dict(zones=[zone(f"Z{i}") for i in range(61)]), "Limite"),
])
def test_regras_invalidas_sao_recusadas(app_client, cc, bad, msg):
    login(app_client, *ADMIN)
    r = put(app_client, cc["cams"][0], enabled=True, **bad)
    assert r.status_code == 422, r.text
    assert msg.lower() in r.json()["detail"].lower()


def test_ids_repetidos_ficam_unicos(app_client, cc):
    login(app_client, *ADMIN)
    r = put(app_client, cc["cams"][0], enabled=True, zones=[zone("A", id="abc"), zone("B", id="abc")], lines=[line(id="abc")])
    ids = [z["id"] for z in r.json()["zones"]] + [ln["id"] for ln in r.json()["lines"]]
    assert len(set(ids)) == 3


# ------------------------------------------------------------------ edição simultânea
def test_versao_de_edicao_evita_sobrescrever(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][1]
    a = put(app_client, cid, enabled=True, zones=[zone("A")]).json()
    rev = a["rev"]
    b = put(app_client, cid, **{**a, "zones": a["zones"] + [zone("B")]}).json()   # primeira pessoa salva
    assert b["rev"] == rev + 1
    r = put(app_client, cid, **{**a, "zones": [zone("C")]})                       # segunda ainda tem a versão antiga
    assert r.status_code == 409 and "outra pessoa" in r.json()["detail"]
    assert [z["name"] for z in get_cfg(app_client, cid)["zones"]] == ["A", "B"]
    assert put(app_client, cid, enabled=True, zones=[zone("D")]).status_code == 200   # sem versão: aceito (clientes antigos)


# ------------------------------------------------------------------ licença
def test_linhas_exigem_flow(app_client, cc, monkeypatch):
    from app import licenca

    login(app_client, *ADMIN)
    cid = cc["cams"][1]
    real = licenca.module_ok
    monkeypatch.setattr(licenca, "module_ok", lambda m, c=None: False if m == "FLOW" else real(m, c))
    assert put(app_client, cid, enabled=True, lines=[line("Sem licença")]).status_code == 402
    # Áreas são do núcleo e continuam permitidas
    assert put(app_client, cid, enabled=True, zones=[zone("Ok")], lines=[]).status_code == 200
    m = app_client.get("/api/cercas/modulos").json()
    assert m[str(cid)] == {"LPR": real("LPR"), "FACE": real("FACE"), "FLOW": False}


# ------------------------------------------------------------------ visão geral, lote, cópia
def seed_events(cid, rule, n=3):
    from app import db, events

    for i in range(n):
        events.record(cid, "intrusao", f"Pessoa entrou em {rule['name']}", {"zone": rule["id"], "zone_name": rule["name"], "label": "pessoa"})
    events.add_count(cid, rule["id"], "pessoa", "entrada")
    events.add_count(cid, rule["id"], "pessoa", "saida")
    db.execute("SELECT 1")


def test_visao_geral_com_numeros_reais(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][2]
    cfg = put(app_client, cid, enabled=True, zones=[zone("Pátio")], lines=[line("Portão")]).json()
    z, ln = cfg["zones"][0], cfg["lines"][0]
    seed_events(cid, z, 3)
    seed_events(cid, ln, 0)
    rows = app_client.get("/api/cercas/regras", params={"camera_id": cid}).json()
    by = {r["name"]: r for r in rows}
    assert by["Pátio"]["events_24h"] == 3 and by["Pátio"]["last_ts"] and by["Pátio"]["active"] is True
    assert by["Portão"]["flow_24h"] == {"entrada": 1, "saida": 1} and by["Portão"]["events_24h"] == 0
    assert [r["name"] for r in app_client.get("/api/cercas/regras", params={"camera_id": cid, "tipo": "linha"}).json()] == ["Portão"]
    assert [r["name"] for r in app_client.get("/api/cercas/regras", params={"camera_id": cid, "q": "pát"}).json()] == ["Pátio"]  # sem diferenciar maiúsculas
    assert [r["name"] for r in app_client.get("/api/cercas/regras", params={"camera_id": cid, "q": "Pátio"}).json()] == ["Pátio"]


def test_lote_ligar_desligar_excluir(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][0]
    cfg = put(app_client, cid, enabled=True, zones=[zone("L1"), zone("L2")], lines=[line("L3")]).json()
    items = [{"camera_id": cid, "id": r["id"]} for r in cfg["zones"] + cfg["lines"]]
    r = app_client.post("/api/cercas/lote", json={"action": "desligar", "items": items})
    assert r.json()["alteradas"] == 3
    cur = get_cfg(app_client, cid)
    assert all(not r["enabled"] for r in cur["zones"] + cur["lines"])
    rows = app_client.get("/api/cercas/regras", params={"camera_id": cid, "estado": "inativas"}).json()
    assert len(rows) == 3
    app_client.post("/api/cercas/lote", json={"action": "ligar", "items": items[:1]})
    assert get_cfg(app_client, cid)["zones"][0]["enabled"] is True
    app_client.post("/api/cercas/lote", json={"action": "excluir", "items": items[1:]})
    cur = get_cfg(app_client, cid)
    assert [z["name"] for z in cur["zones"]] == ["L1"] and cur["lines"] == []
    assert app_client.post("/api/cercas/lote", json={"action": "apagar-tudo", "items": items}).status_code == 422
    assert app_client.post("/api/cercas/lote", json={"action": "ligar", "items": []}).status_code == 422


def test_copiar_para_outras_cameras(app_client, cc):
    login(app_client, *ADMIN)
    src, t1, t2 = cc["cams"]
    cfg = put(app_client, src, enabled=True, zones=[zone("Copiar", dwell_seconds=33, mode="permanencia")], lines=[line("Linha copiada")]).json()
    ids = [cfg["zones"][0]["id"], cfg["lines"][0]["id"]]
    put(app_client, t1, enabled=False, zones=[zone("Antiga")], lines=[])
    r = app_client.post("/api/cercas/copiar", json={"camera_id": src, "rule_ids": ids, "targets": [t1, t2], "replace": True,
                                                    "enable_analytics": True})
    assert r.status_code == 200, r.text
    assert r.json()["regras"] == 2 and not r.json()["falhas"]
    for tid in (t1, t2):
        c = get_cfg(app_client, tid)
        assert [z["name"] for z in c["zones"]] == ["Copiar"] and c["zones"][0]["dwell_seconds"] == 33
        assert c["zones"][0]["id"] != ids[0] and c["zones"][0]["points"] == SQUARE      # ids novos, coordenadas iguais
        assert c["enabled"] is True and [x["name"] for x in c["lines"]] == ["Linha copiada"]
    # Sem "substituir": acrescenta
    app_client.post("/api/cercas/copiar", json={"camera_id": src, "rule_ids": ids[:1], "targets": [t1]})
    assert len(get_cfg(app_client, t1)["zones"]) == 2
    assert app_client.post("/api/cercas/copiar", json={"camera_id": src, "rule_ids": ["nao-existe"], "targets": [t1]}).status_code == 404
    assert app_client.post("/api/cercas/copiar", json={"camera_id": src, "rule_ids": ids, "targets": []}).status_code == 422
    r = app_client.post("/api/cercas/copiar", json={"camera_id": src, "rule_ids": ids, "targets": [999999]})
    assert r.json()["falhas"] and not r.json()["copiadas"]


def test_exportar_e_importar(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][1]
    put(app_client, cid, enabled=True, zones=[zone("Exp", min_confidence=0.7, schedule={"start": "22:00", "end": "06:00", "days": [0, 1, 2]})],
        lines=[line("ExpL", direction="entrada")])
    r = app_client.get("/api/cercas/exportar", params={"camera_id": cid})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    doc = r.json()
    assert doc["formato"] == "vision-ia-regras" and doc["regras"]["zonas"][0]["schedule"]["days"] == [0, 1, 2]
    other = cc["cams"][2]
    r = app_client.post("/api/cercas/importar", json={"camera_id": other, "documento": doc, "modo": "substituir"})
    assert r.status_code == 200 and r.json()["importadas"] == 2
    c = get_cfg(app_client, other)
    assert c["zones"][0]["min_confidence"] == 0.7 and c["lines"][0]["direction"] == "entrada"
    # Arquivos que não são do produto, ou adulterados, são recusados e nada muda
    assert app_client.post("/api/cercas/importar", json={"camera_id": other, "documento": {"formato": "outro"}}).status_code == 422
    bad = json.loads(json.dumps(doc))
    bad["regras"]["zonas"][0]["points"] = [[0, 0]]
    before = get_cfg(app_client, other)
    assert app_client.post("/api/cercas/importar", json={"camera_id": other, "documento": bad}).status_code == 422
    assert get_cfg(app_client, other)["zones"] == before["zones"]
    assert app_client.post("/api/cercas/importar", json={"camera_id": other, "documento": doc, "modo": "x"}).status_code == 422


# ------------------------------------------------------------------ histórico, permissões
def test_historico_com_foto_e_filtro_por_regra(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][2]
    cfg = put(app_client, cid, enabled=True, zones=[zone("H1"), zone("H2")], lines=[]).json()
    h1, h2 = cfg["zones"]
    seed_events(cid, h1, 2)
    seed_events(cid, h2, 1)
    r = app_client.get("/api/cercas/historico", params={"camera_id": cid, "regra": h1["id"]}).json()
    assert r["total"] == 2 and all(i["rule_id"] == h1["id"] and i["rule_name"] == "H1" for i in r["items"])
    r = app_client.get("/api/cercas/historico", params={"camera_id": cid, "tipo": "linha"}).json()
    assert r["total"] == 0
    r = app_client.get("/api/cercas/historico", params={"camera_id": cid, "limit": 1, "offset": 1}).json()
    assert len(r["items"]) == 1 and r["total"] >= 3


def test_permissoes_e_escopo(app_client, cc):
    login(app_client, "op_cerca", "Senha2026ok")
    assert app_client.get("/api/cercas/regras").status_code == 403
    assert app_client.post("/api/cercas/lote", json={"action": "ligar", "items": [{"camera_id": 1, "id": "x"}]}).status_code == 403
    login(app_client, *ADMIN)
    only = cc["cams"][0]
    new_user(app_client, "sup_restr_cerca", "supervisor", scope={"cameras": [only]})
    login(app_client, "sup_restr_cerca", "Senha2026ok")
    assert {r["camera_id"] for r in app_client.get("/api/cercas/regras").json()} <= {only}
    assert app_client.get("/api/cercas/regras", params={"camera_id": cc["cams"][1]}).json() == []
    assert app_client.get("/api/cercas/exportar", params={"camera_id": cc["cams"][1]}).status_code == 404
    other = cc["cams"][1]
    assert app_client.post("/api/cercas/copiar", json={"camera_id": only, "rule_ids": ["x"], "targets": [other]}).status_code == 404
    login(app_client, *ADMIN)


def test_alteracoes_ficam_na_auditoria(app_client, cc):
    login(app_client, *ADMIN)
    cid = cc["cams"][0]
    put(app_client, cid, enabled=True, zones=[zone("Auditada")], lines=[])
    rows = app_client.get("/api/audit", params={"action": "analiticos_alterados"}).json()["rows"]
    assert any("Auditada" in json.dumps(r, ensure_ascii=False) for r in rows)


# ------------------------------------------------------------------ motor
def test_horario_e_dias_da_semana():
    from app.analytics import _in_schedule

    seg_10h = datetime(2026, 12, 7, 10, 0)    # segunda-feira
    sab_23h = datetime(2026, 12, 12, 23, 30)  # sábado
    dom_02h = datetime(2026, 12, 13, 2, 0)    # madrugada de domingo
    assert _in_schedule({}, seg_10h) and _in_schedule({"schedule": None}, seg_10h)
    assert _in_schedule({"schedule": {"start": "08:00", "end": "18:00"}}, seg_10h)
    assert not _in_schedule({"schedule": {"start": "08:00", "end": "09:00"}}, seg_10h)
    assert not _in_schedule({"schedule": {"days": [5, 6]}}, seg_10h)                       # só fim de semana
    assert _in_schedule({"schedule": {"days": [5, 6]}}, sab_23h)
    noite = {"schedule": {"start": "22:00", "end": "06:00", "days": [5]}}               # noites de sábado
    assert _in_schedule(noite, sab_23h)
    assert _in_schedule(noite, dom_02h)                                                    # a madrugada é da noite de sábado
    assert not _in_schedule(noite, seg_10h)
    assert not _in_schedule({"schedule": {"start": "22:00", "end": "06:00", "days": [4]}}, dom_02h)


def _track(label="pessoa", score=0.9, pos=(0.5, 0.5), tid=1):
    from app.ai.tracker import Track

    return Track(id=tid, label=label, box=np.array([80.0, 60.0, 120.0, 140.0]), score=score, first_seen=time.time(),
                 last_seen=time.time(), history=[pos], hits=3)


def _engine(zones=(), lines=()):
    from app.analytics import CameraAnalytics

    a = CameraAnalytics(1, "t", {"enabled": True, "zones": list(zones), "lines": list(lines), "classes": ["pessoa", "carro"]})
    return a


@pytest.fixture
def rec(monkeypatch):
    from app import events

    got = []
    monkeypatch.setattr(events, "record", lambda cam, typ, title, data=None, frame=None, box=None, **kw: got.append((typ, title, data, kw)))
    return got


def test_motor_respeita_regra_desligada_e_confianca(rec):
    base = {"id": "z1", "name": "Pátio", "points": [[0, 0], [1, 0], [1, 1], [0, 1]], "classes": ["pessoa"], "mode": "intrusao"}
    frame = np.zeros((200, 200, 3), np.uint8)
    def run(zone_cfg, track):
        rec.clear()
        eng = _engine([zone_cfg])
        eng._zones(frame, [track], 200, 200, [])
        return list(rec)

    assert len(run(base, _track())) == 1
    assert run({**base, "enabled": False}, _track()) == []
    assert run({**base, "min_confidence": 0.95}, _track(score=0.9)) == []
    got = run({**base, "min_confidence": 0.5, "priority": "alta", "popup": False}, _track(score=0.9))
    assert len(got) == 1 and got[0][3]["priority"] == "alta" and got[0][2]["silent"] is True
    assert run({**base, "classes": ["carro"]}, _track()) == []


def test_motor_lotacao_nao_gera_intrusao(rec):
    z = {"id": "z2", "name": "Fila", "points": [[0, 0], [1, 0], [1, 1], [0, 1]], "classes": ["pessoa"],
         "mode": "lotacao", "max_objects": 1}
    eng = _engine([z])
    frame = np.zeros((200, 200, 3), np.uint8)
    eng._zones(frame, [_track(tid=1), _track(tid=2)], 200, 200, [])
    assert [r[0] for r in rec] == ["lotacao"]
    assert eng.zone_counts["z2"] == 2


def test_motor_linha_desligada_e_sentido(rec, monkeypatch):
    from app import events

    counted = []
    monkeypatch.setattr(events, "add_count", lambda *a, **k: counted.append(a))
    ln = {"id": "l1", "name": "Portão", "a": [0.0, 0.5], "b": [1.0, 0.5], "classes": ["pessoa"], "direction": "ambos",
          "count": True, "alert": True}
    frame = np.zeros((200, 200, 3), np.uint8)
    t = _track()
    t.history = [(0.5, 0.4), (0.5, 0.6)]
    eng = _engine(lines=[{**ln, "enabled": False}])
    eng._lines(frame, [t])
    assert counted == [] and rec == []
    eng = _engine(lines=[ln])
    eng._lines(frame, [t])
    assert len(counted) == 1 and rec[0][0] == "linha"
