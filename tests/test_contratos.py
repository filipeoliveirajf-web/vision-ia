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
    over = _put(app_client, cliente["id"], max_cameras=10 ** 6).json()
    assert over["warnings"]
