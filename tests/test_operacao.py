"""Central de eventos, LPR (regras e correção), relatórios, métricas e backup."""
import json

import pytest

from conftest import ADMIN, login, new_user


@pytest.fixture(scope="module")
def setup(app_client, full_license):
    login(app_client, *ADMIN)
    cid = app_client.post("/api/cameras", json={"name": "Portão", "main_url": "rtsp://192.0.2.80/x",
                                                "record": False, "sector": "Garagem"}).json()["id"]
    new_user(app_client, "operador_ev", "operador")
    new_user(app_client, "supervisor_ev", "supervisor")
    return {"cam": cid}


def test_event_workflow(app_client, setup):
    from app import events

    e = events.record(setup["cam"], "intrusao", "Intrusão no portão (teste)")
    assert e["status"] == "novo" and e["priority"] == "alta" and e["category"] == "seguranca"
    login(app_client, "operador_ev", "Senha2026ok")
    act = lambda body: app_client.post(f"/api/events/{e['id']}/action", json=body)  # noqa: E731
    assert act({"action": "comment", "text": "Verificando pela câmera"}).status_code == 200
    assert act({"action": "forward", "username": "supervisor_ev"}).status_code == 403   # operador não encaminha
    login(app_client, "supervisor_ev", "Senha2026ok")
    assert act({"action": "forward", "username": "operador_ev", "text": "Ir ao local"}).status_code == 200
    r = act({"action": "status", "status": "resolvido", "text": "Vigilante conferiu"})
    d = r.json()
    assert d["status"] == "resolvido" and d["closed_by"] == "supervisor_ev"
    assert [n["action"] for n in d["notes"]] == ["comentario", "encaminhado", "status"]
    q = app_client.get("/api/events-queue").json()
    assert e["id"] not in [x["id"] for x in q["open"]]


def test_lpr_rules_and_correction(app_client, setup):
    from app import events, lpr_regras

    login(app_client, *ADMIN)
    assert app_client.post("/api/plates", json={"plate": "ABC1D23", "list": "monitorada", "owner": "Fictício"}).status_code == 200
    r = app_client.post("/api/lpr/rules", json={"name": "Não cadastrados na saída", "lists": ["nao_cadastrada"],
                                                 "direction": "saida", "priority": "media"})
    assert r.status_code == 200
    lpr_regras.invalidate()
    assert lpr_regras.evaluate(setup["cam"], "ABC1D23", "entrada")["type"] == "placa_monitorada"
    assert lpr_regras.evaluate(setup["cam"], "ZZZ9Z99", "saida")["type"] == "placa_nao_autorizada"
    assert lpr_regras.evaluate(setup["cam"], "ZZZ9Z99", "entrada")["type"] == "placa"
    # Entrada e saída: permanência calculada
    lpr_regras.passage(setup["cam"], "QWE1R23", "entrada", None, None)
    lpr_regras.passage(setup["cam"], "QWE1R23", "saida", None, None)
    rows = app_client.get("/api/lpr/passages", params={"plate": "QWE1R23"}).json()
    assert {r["direction"] for r in rows} == {"entrada", "saida"}
    assert any(r["entry_ts"] for r in rows if r["direction"] == "saida")
    # Correção humana com histórico
    e = events.record(setup["cam"], "placa", "Placa ABC1O23", {"plate": "ABC1O23", "confidence": 0.6})
    r = app_client.post("/api/lpr/corrections", json={"event_id": e["id"], "plate": "ABC1D23"})
    assert r.status_code == 200
    d = app_client.get(f"/api/events/{e['id']}").json()
    assert d["data"]["plate"] == "ABC1D23" and d["validation"] == "corrigida"
    assert app_client.get("/api/lpr/corrections").json()[0]["original"] == "ABC1O23"


def test_face_policy_required(app_client, setup):
    login(app_client, *ADMIN)
    r = app_client.put(f"/api/cameras/{setup['cam']}/analytics", json={"enabled": True, "face": {"enabled": True}})
    assert r.status_code == 400 and "base legal" in r.json()["detail"]
    pol = {"finalidade": "Controle de acesso de colaboradores", "base_legal": "Consentimento do titular (art. 11, I)",
           "retencao_eventos_dias": 30}
    assert app_client.put("/api/face/policy", json=pol).status_code == 200
    r = app_client.put(f"/api/cameras/{setup['cam']}/analytics", json={"enabled": True, "face": {"enabled": True}})
    assert r.status_code == 200
    audit = app_client.get("/api/audit", params={"action": "face_politica"}).json()["rows"]
    assert audit


@pytest.mark.parametrize("fmt,mime,magic", [("csv", "text/csv", b"\xef\xbb\xbf"),
                                            ("xlsx", "spreadsheetml", b"PK"),
                                            ("pdf", "application/pdf", b"%PDF")])
def test_report_exports(app_client, setup, fmt, mime, magic):
    login(app_client, *ADMIN)
    for kind in ("eventos", "placas", "fluxo", "disponibilidade", "auditoria"):
        r = app_client.get("/api/reports/export", params={"kind": kind, "fmt": fmt})
        assert r.status_code == 200, (kind, r.text[:200])
        assert mime in r.headers["content-type"] and r.content.startswith(magic)


def test_report_needs_export_permission(app_client, setup):
    login(app_client, "operador_ev", "Senha2026ok")
    assert app_client.get("/api/reports/export", params={"kind": "eventos"}).status_code == 403


def test_metrics_and_servers(app_client, setup):
    app_client.cookies.clear()
    assert app_client.get("/metrics").status_code == 401
    r = app_client.get("/metrics", headers={"Authorization": "Bearer token-de-teste"})
    assert r.status_code == 200 and "visionia_cpu_percent" in r.text
    login(app_client, *ADMIN)
    s = app_client.get("/api/servers").json()
    assert s["servers"][0]["sample"]["cpu_count"] >= 1
    assert app_client.get(f"/api/cameras/{setup['cam']}/health").status_code == 200
    assert app_client.get("/api/devices").json()["summary"]["total"] >= 1


def test_backup_and_restore(app_client, setup, tmp_path, monkeypatch):
    import zipfile

    from app import api_operacao

    login(app_client, *ADMIN)
    r = app_client.post("/api/backups")
    assert r.status_code == 200
    name = r.json()["name"]
    data = app_client.get(f"/api/backups/{name}").content
    p = tmp_path / name
    p.write_bytes(data)
    with zipfile.ZipFile(p) as z:
        assert {"vms.db", "secret.key", "backup.json"} <= set(z.namelist())
        assert json.loads(z.read("backup.json"))["versao"]
    login(app_client, "operador_ev", "Senha2026ok")
    assert app_client.get("/api/backups").status_code == 403
    # Restauração: um zip adulterado não consegue escrever fora da pasta de rostos
    from app import config

    evil = tmp_path / "adulterado.zip"
    with zipfile.ZipFile(p) as src, zipfile.ZipFile(evil, "w") as z:
        z.writestr("vms.db", src.read("vms.db"))
        z.writestr("faces/../../fora.jpg", b"x")
    # A restauração real roda com o serviço parado; no teste ela grava num banco à parte, para não trocar
    # o arquivo por baixo das conexões abertas do servidor de teste (isso corrompia o WAL).
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "restaurado.db")
    api_operacao.restore(str(evil))
    monkeypatch.undo()
    assert not (config.DATA_DIR / "fora.jpg").exists() and not (config.DATA_DIR.parent / "fora.jpg").exists()
    assert (config.FACES_DIR / "fora.jpg").exists()
    (config.FACES_DIR / "fora.jpg").unlink()


def test_openapi(app_client):
    spec = app_client.get("/api/openapi.json").json()
    assert "/api/login" in spec["paths"] and "/api/reports/export" in spec["paths"]
