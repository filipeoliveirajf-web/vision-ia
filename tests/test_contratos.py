"""Contrato do cliente: ampliação de câmeras e módulos sem reinstalar, suspensão, vencimento, histórico e integridade."""
from datetime import date, timedelta

import pytest

from conftest import ADMIN, login, new_user


def _cam(client, company_id, n):
    return client.post("/api/cameras", json={"name": f"Cam contrato {company_id}-{n}", "record": False,
                                             "main_url": f"rtsp://admin:x@192.0.2.{n}:554/x", "company_id": company_id})


@pytest.fixture(scope="module")
def cliente(app_client, full_license):
    login(app_client, *ADMIN)
    c = app_client.post("/api/companies", json={"name": "Shopping Teste Contrato", "document": "00.000.000/0001-00"}).json()
    new_user(app_client, "adm_contrato", "admin_empresa", company_id=c["id"])
    new_user(app_client, "op_contrato", "operador", company_id=c["id"])
    return c


def _put(client, cid, **over):
    base = {"name": "Shopping Teste Contrato", "plan": "Completo", "max_cameras": 2, "modules": ["CORE", "LPR"],
            "contract_start": "2026-01-01", "contract_end": (date.today() + timedelta(days=200)).isoformat()}
    base.update(over)
    return client.put(f"/api/companies/{cid}/contract", json=base)


def test_expansion_32_to_64_flow(app_client, cliente):
    login(app_client, *ADMIN)
    cid = cliente["id"]
    r = _put(app_client, cid)
    assert r.status_code == 200 and r.json()["max_cameras"] == 2
    assert _cam(app_client, cid, 1).status_code == 200 and _cam(app_client, cid, 2).status_code == 200
    blocked = _cam(app_client, cid, 3)
    assert blocked.status_code in (402, 403) and "Limite" in blocked.text
    # o administrador master amplia o contrato: vale na hora, sem reinstalar
    r = _put(app_client, cid, max_cameras=4, plan="Completo 4 câmeras", price=1500.0)
    assert r.status_code == 200
    hist = r.json()["history"]
    assert hist[0]["action"] == "ampliacao" and "2 → 4" in hist[0]["text"]
    assert _cam(app_client, cid, 3).status_code == 200
    # novo módulo de IA
    r = _put(app_client, cid, max_cameras=4, modules=["CORE", "LPR", "FACE"])
    assert r.json()["history"][0]["action"] == "modulos"
    # sem mudança: não cria histórico
    n = len(r.json()["history"])
    assert len(_put(app_client, cid, max_cameras=4, modules=["CORE", "LPR", "FACE"]).json()["history"]) == n


def test_contract_needs_master(app_client, cliente):
    login(app_client, "adm_contrato", "Senha2026ok")
    assert _put(app_client, cliente["id"], max_cameras=999).status_code == 403
    assert app_client.get(f"/api/companies/{cliente['id']}/contract").status_code == 403
    assert app_client.post(f"/api/companies/{cliente['id']}/status", json={"status": "suspenso"}).status_code == 403


def test_suspend_blocks_users_and_reactivate(app_client, cliente):
    login(app_client, *ADMIN)
    cid = cliente["id"]
    login(app_client, "op_contrato", "Senha2026ok")
    assert app_client.get("/api/cameras").status_code == 200
    login(app_client, *ADMIN)
    r = app_client.post(f"/api/companies/{cid}/status", json={"status": "suspenso", "reason": "inadimplência"})
    assert r.status_code == 200 and r.json()["state"]["state"] == "suspenso"
    assert r.json()["history"][0]["action"] == "suspensao"
    resp = login(app_client, "op_contrato", "Senha2026ok")
    assert resp.status_code == 403 and "suspens" in resp.text.lower()
    login(app_client, *ADMIN)
    assert _cam(app_client, cid, 9).status_code in (402, 403)           # cadastros bloqueados
    r = app_client.post(f"/api/companies/{cid}/status", json={"status": "ativo"})
    assert r.json()["history"][0]["action"] == "reativacao"
    assert login(app_client, "op_contrato", "Senha2026ok").status_code == 200


def test_expired_contract_blocks_registration_after_grace(app_client, cliente):
    login(app_client, *ADMIN)
    cid = cliente["id"]
    _put(app_client, cid, max_cameras=10, contract_end=(date.today() - timedelta(days=3)).isoformat())
    assert _cam(app_client, cid, 20).status_code == 200                  # carência (7 dias)
    r = _put(app_client, cid, max_cameras=10, contract_end=(date.today() - timedelta(days=30)).isoformat())
    assert r.json()["state"]["state"] == "vencido"
    assert _cam(app_client, cid, 21).status_code in (402, 403)
    r = _put(app_client, cid, max_cameras=10, contract_end=(date.today() + timedelta(days=365)).isoformat())
    assert r.json()["history"][0]["action"] == "renovacao" and r.json()["state"]["state"] == "ativo"
    assert _cam(app_client, cid, 21).status_code == 200


def test_tampering_detected(app_client, cliente):
    from app import db

    login(app_client, *ADMIN)
    cid = cliente["id"]
    _put(app_client, cid, max_cameras=20)
    db.execute("UPDATE companies SET max_cameras = 9999 WHERE id = ?", (cid,))   # alteração por fora do sistema
    r = app_client.get(f"/api/companies/{cid}/contract").json()
    assert r["state"]["state"] == "violacao"
    assert _cam(app_client, cid, 30).status_code in (402, 403)
    db.execute("UPDATE companies SET max_cameras = 20 WHERE id = ?", (cid,))     # volta ao valor assinado
    assert app_client.get(f"/api/companies/{cid}/contract").json()["state"]["state"] == "ativo"


def test_company_list_has_state_and_license_headroom(app_client, cliente):
    login(app_client, *ADMIN)
    rows = app_client.get("/api/companies").json()
    me = next(c for c in rows if c["id"] == cliente["id"])
    assert me["state"]["state"] in ("ativo", "carencia") and "contract_sig" not in me
    v = app_client.get(f"/api/companies/{cliente['id']}/contract").json()
    assert "cameras" in v and v["license_max_cameras"] is not None
    # Etapa 7: contratar mais do que a licença permite é recusado (antes só gerava aviso)
    over = _put(app_client, cliente["id"], max_cameras=10 ** 6)
    assert over.status_code == 400 and "Disponível para este cliente" in over.text


def _cam_ia(client, cid):
    from app.analytics import merged_config

    cfg = merged_config({})
    cfg["enabled"] = True
    return client.put(f"/api/cameras/{cid}/analytics", json=cfg)


def test_distribuicao_da_licenca_entre_clientes(app_client, cliente):
    """A soma do que os clientes contratam não passa da licença; o limite de IA do cliente vale no servidor."""
    from app import contratos, db, licenca

    login(app_client, *ADMIN)
    total = licenca.state()["max_cameras"]
    outro = app_client.post("/api/companies", json={"name": "Cliente Distribuição B"}).json()
    others = (db.one("SELECT COALESCE(SUM(max_cameras), 0) AS n FROM companies WHERE id NOT IN (?, ?)",
                     (cliente["id"], outro["id"])) or {})["n"]
    mine = db.one("SELECT max_cameras FROM companies WHERE id = ?", (cliente["id"],))["max_cameras"] or 0
    livre = total - others - mine
    assert livre > 1
    r = app_client.put(f"/api/companies/{outro['id']}/contract",
                       json={"name": "Cliente Distribuição B", "max_cameras": livre + 1, "modules": ["CORE"]})
    assert r.status_code == 400 and f"Disponível para este cliente: {livre}" in r.text
    r = app_client.put(f"/api/companies/{outro['id']}/contract",
                       json={"name": "Cliente Distribuição B", "max_cameras": livre, "max_cameras_ia": 1, "modules": ["CORE"]})
    assert r.status_code == 200, r.text
    assert r.json()["max_cameras_ia"] == 1 and r.json()["history"][0]["text"].count("Câmeras com IA") == 1
    assert r.json()["state"]["state"] == "ativo"                       # assinatura inclui o campo novo

    d = app_client.get("/api/license/distribuicao").json()
    assert d["max_cameras"]["free"] == 0 and d["max_cameras"]["allocated"] == total
    linha = next(c for c in d["companies"] if c["id"] == outro["id"])
    assert linha["max_cameras_ia"] == 1 and linha["cameras"] == 0

    # limite de câmeras com IA do cliente
    c1 = _cam(app_client, outro["id"], 101).json()["id"]
    c2 = _cam(app_client, outro["id"], 102).json()["id"]
    assert _cam_ia(app_client, c1).status_code == 200
    r = _cam_ia(app_client, c2)
    assert r.status_code == 402 and "contratado pela empresa" in r.text
    assert app_client.get("/api/license/distribuicao").json()["max_cameras_ia"]["used"] >= 1

    # alteração do limite de IA por fora do sistema quebra a assinatura
    db.execute("UPDATE companies SET max_cameras_ia = 50 WHERE id = ?", (outro["id"],))
    assert contratos.state(outro["id"])["state"] == "violacao"
    db.execute("UPDATE companies SET max_cameras_ia = 1 WHERE id = ?", (outro["id"],))
    assert contratos.state(outro["id"])["state"] == "ativo"

    # reduzir libera espaço; contrato antigo acima do total ainda salva se não aumentar
    for cam in (c1, c2):
        app_client.delete(f"/api/cameras/{cam}")
    assert app_client.put(f"/api/companies/{outro['id']}/contract",
                          json={"name": "Cliente Distribuição B", "max_cameras": 1, "modules": ["CORE"]}).status_code == 200
    assert app_client.get("/api/license/distribuicao").json()["max_cameras"]["free"] == livre - 1


def test_assinatura_antiga_sem_campo_novo_continua_valida(app_client, cliente):
    from app import contratos, db

    login(app_client, *ADMIN)
    row = db.one("SELECT * FROM companies WHERE id = ?", (cliente["id"],))
    assert row["max_cameras_ia"] is None
    legado = dict(row)
    legado.pop("max_cameras_ia")                    # como o banco era antes da migração
    assert contratos._sig(legado) == contratos._sig(row) == row["contract_sig"]


def test_modulo_sem_licenca_nao_pode_ser_contratado(app_client, cliente, monkeypatch):
    from app import licenca

    login(app_client, *ADMIN)
    real = licenca.state

    def sem_lpr(*a, **k):
        st = real(*a, **k)
        return {**st, "modulos": {m: i for m, i in st["modulos"].items() if m != "HEATMAP"}}

    monkeypatch.setattr(licenca, "state", sem_lpr)
    r = _put(app_client, cliente["id"], max_cameras=20, modules=["CORE", "LPR", "HEATMAP"])
    assert r.status_code == 400 and "Heatmap" in r.text
