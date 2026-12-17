"""Perfis personalizados: criação, aplicação imediata no servidor, exceções por usuário e anti-escalada."""
import pytest

from conftest import ADMIN, login, new_user

PW = "Senha2026ok"


@pytest.fixture(scope="module")
def pf(app_client, full_license):
    login(app_client, *ADMIN)
    new_user(app_client, "adm_pf", "admin_empresa")
    new_user(app_client, "sup_pf", "supervisor")
    return True


def _create(c, name, perms, **kw):
    return c.post("/api/roles", json={"name": name, "perms": perms, **kw})


def test_lista_padrao_e_grupos(app_client, pf):
    login(app_client, *ADMIN)
    r = app_client.get("/api/roles").json()
    ids = {x["id"]: x for x in r["roles"]}
    assert ids["operador"]["builtin"] is True and ids["operador"]["description"]
    assert r["can_manage"] is True
    g = {x["id"]: x for x in r["groups"]}
    assert "roles.manage" in g["roles"]["perms"]
    assert sum(len(x["perms"]) for x in r["groups"]) == len(r["permissions"])


def test_perfil_proprio_vale_na_hora(app_client, pf):
    login(app_client, *ADMIN)
    r = _create(app_client, "Portaria", ["dashboard.view", "live.view", "cameras.view", "events.view"],
                description="Só vigia a entrada")
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert rid.startswith("perfil:") and r.json()["builtin"] is False
    new_user(app_client, "porteiro", rid)
    login(app_client, "porteiro", PW)
    me = app_client.get("/api/me").json()
    assert me["role_name"] == "Portaria"
    assert set(me["perms"]) == {"dashboard.view", "live.view", "cameras.view", "events.view"}
    assert app_client.get("/api/users").status_code == 403
    # o administrador acrescenta uma permissão: o porteiro passa a ter na hora, sem novo login
    login(app_client, *ADMIN)
    cur = app_client.get("/api/roles").json()["roles"]
    mine = next(x for x in cur if x["id"] == rid)
    assert mine["users"] == 1
    r = app_client.put(f"/api/roles/{rid}", json={"name": "Portaria", "perms": mine["perms"] + ["playback.view"]})
    assert r.status_code == 200, r.text
    login(app_client, "porteiro", PW)
    assert "playback.view" in app_client.get("/api/me").json()["perms"]


def test_nome_unico_padrao_imutavel_e_em_uso(app_client, pf):
    login(app_client, *ADMIN)
    assert _create(app_client, "portaria", ["live.view"]).status_code == 409
    assert _create(app_client, "Operador de CFTV", ["live.view"]).status_code == 409
    assert app_client.put("/api/roles/operador", json={"name": "X1", "perms": []}).status_code == 400
    assert app_client.delete("/api/roles/operador").status_code == 400
    rid = next(x["id"] for x in app_client.get("/api/roles").json()["roles"] if x["name"] == "Portaria")
    assert app_client.delete(f"/api/roles/{rid}").status_code == 409     # tem o porteiro
    assert _create(app_client, "Inválido", ["nao.existe"]).status_code == 400
    assert _create(app_client, "Empresas", ["companies.manage"]).status_code == 400


def test_duplicar_e_excluir(app_client, pf):
    login(app_client, *ADMIN)
    r = app_client.post("/api/roles/supervisor/duplicate")
    assert r.status_code == 200, r.text
    dup = r.json()
    assert dup["name"].startswith("Supervisor de segurança (cópia)") and dup["base"] == "supervisor"
    base = next(x for x in app_client.get("/api/roles").json()["roles"] if x["id"] == "supervisor")
    assert dup["perms"] == base["perms"]
    assert app_client.post("/api/roles/supervisor/duplicate").json()["name"] != dup["name"]
    assert app_client.delete(f"/api/roles/{dup['id']}").status_code == 200
    assert app_client.delete("/api/roles/perfil:99999").status_code == 404


def test_sem_escalada_de_privilegio(app_client, pf):
    login(app_client, *ADMIN)
    big = _create(app_client, "Gerente TI", ["dashboard.view", "users.view", "users.manage", "roles.manage",
                                              "settings.manage"]).json()["id"]
    new_user(app_client, "ger_ti", big)
    # supervisor não tem roles.manage
    login(app_client, "sup_pf", PW)
    assert _create(app_client, "Meu", ["live.view"]).status_code == 403
    # quem gerencia perfis só concede o que possui: o gerente não tem 'audit.view'
    login(app_client, "ger_ti", PW)
    assert _create(app_client, "Auditoria extra", ["audit.view"]).status_code == 403
    ok = _create(app_client, "Dentro do limite", ["dashboard.view", "settings.manage"])
    assert ok.status_code == 200, ok.text
    # nem atribuir a um usuário um perfil acima do próprio poder
    r = app_client.post("/api/users", json={"username": "x_esc", "password": PW, "role": "supervisor",
                                            "must_change": False})
    assert r.status_code == 403
    r = app_client.post("/api/users", json={"username": "x_esc2", "password": PW, "role": "operador",
                                            "perm_grant": ["audit.view"], "must_change": False})
    assert r.status_code == 403
    # o gerente não edita o perfil de outro que tenha permissão acima da dele
    login(app_client, *ADMIN)
    top = _create(app_client, "Topo", ["audit.view", "dashboard.view"]).json()["id"]
    login(app_client, "ger_ti", PW)
    assert app_client.put(f"/api/roles/{top}", json={"name": "Topo", "perms": ["dashboard.view"]}).status_code == 403


def test_excecoes_por_usuario(app_client, pf):
    login(app_client, *ADMIN)
    u = new_user(app_client, "op_exc", "operador")
    r = app_client.put(f"/api/users/{u['id']}", json={
        "role": "operador", "perm_grant": ["reports.view"], "perm_deny": ["ptz.control", "reports.view"]})
    assert r.status_code == 200, r.text
    assert r.json()["perm_deny"] == ["ptz.control", "reports.view"] and r.json()["perm_grant"] == []
    app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "perm_grant": ["reports.view"],
                                                  "perm_deny": ["ptz.control"]})
    login(app_client, "op_exc", PW)
    perms = set(app_client.get("/api/me").json()["perms"])
    assert "reports.view" in perms and "ptz.control" not in perms and "live.view" in perms
    # o servidor barra o que foi bloqueado
    login(app_client, *ADMIN)
    assert app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "perm_grant": ["xx"]}).status_code == 400


def test_auditoria_e_perfil_removido_vira_leitura(app_client, pf):
    login(app_client, *ADMIN)
    rows = app_client.get("/api/audit", params={"limit": 500}).json()["rows"]
    acts = {a["action"] for a in rows}
    assert {"perfil_criado", "perfil_alterado"} <= acts
    from app import acesso, db
    rid = _create(app_client, "Efêmero", ["live.view"]).json()["id"]
    u = new_user(app_client, "efemero", rid)
    db.execute("DELETE FROM perfis WHERE id = ?", (int(rid.split(":")[1]),))
    acesso.invalidate_roles()
    login(app_client, "efemero", PW)
    assert app_client.get("/api/me").json()["perms"] == sorted(acesso.ROLES["leitura"]["perms"])


def test_interface_simples_do_operador(app_client, pf):
    """O operador entra na tela simples; o perfil define o padrão e o cadastro do usuário pode fixar outra."""
    from app import acesso
    login(app_client, *ADMIN)
    roles = {x["id"]: x for x in app_client.get("/api/roles").json()["roles"]}
    assert roles["operador"]["interface"] == "simples"
    assert all(roles[k]["interface"] == "completa" for k in ("superadmin", "admin_empresa", "supervisor", "leitura"))
    u = new_user(app_client, "op_tela", "operador")
    row = next(x for x in app_client.get("/api/users").json() if x["id"] == u["id"])
    assert row["interface"] == "" and row["interface_efetiva"] == "simples"
    login(app_client, "op_tela", PW)
    me = app_client.get("/api/me").json()
    assert me["interface"] == "simples"
    # a tela simples não tira permissão: a API continua valendo pelo perfil
    assert "playback.view" in me["perms"] and app_client.get("/api/cameras").status_code == 200
    assert app_client.get("/api/users").status_code == 403

    # o administrador fixa a interface completa só para este operador, e depois devolve ao padrão do perfil
    login(app_client, *ADMIN)
    r = app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "interface": "completa"})
    assert r.status_code == 200 and r.json()["interface_efetiva"] == "completa", r.text
    # alteração que não fala de interface (versão anterior do Cliente) não mexe nela
    r = app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "full_name": "Operador da tela"})
    assert r.json()["interface"] == "completa"
    login(app_client, "op_tela", PW)
    assert app_client.get("/api/me").json()["interface"] == "completa"
    login(app_client, *ADMIN)
    r = app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "interface": ""})
    assert r.json()["interface"] == "" and r.json()["interface_efetiva"] == "simples"
    assert app_client.put(f"/api/users/{u['id']}", json={"role": "operador", "interface": "outra"}).status_code == 422

    # perfil próprio com a tela simples; a cópia leva a escolha; desmarcar vale na hora
    r = _create(app_client, "Vigia noturno", ["live.view", "events.view", "events.handle"], interface="simples")
    assert r.status_code == 200 and r.json()["interface"] == "simples", r.text
    rid = r.json()["id"]
    new_user(app_client, "vigia_n", rid)
    login(app_client, "vigia_n", PW)
    assert app_client.get("/api/me").json()["interface"] == "simples"
    login(app_client, *ADMIN)
    dup = app_client.post(f"/api/roles/{rid}/duplicate").json()
    assert dup["interface"] == "simples"
    assert app_client.post("/api/roles/operador/duplicate").json()["interface"] == "simples"
    r = app_client.put(f"/api/roles/{rid}", json={"name": "Vigia noturno", "perms": ["live.view", "events.view"]})
    assert r.json()["interface"] == "completa"
    login(app_client, "vigia_n", PW)
    assert app_client.get("/api/me").json()["interface"] == "completa"

    # quem administra nunca fica preso na tela simples, mesmo que o cadastro peça
    login(app_client, *ADMIN)
    adm = next(x for x in app_client.get("/api/users").json() if x["username"] == "adm_pf")
    r = app_client.put(f"/api/users/{adm['id']}", json={"role": "admin_empresa", "interface": "simples"})
    assert r.json()["interface"] == "simples" and r.json()["interface_efetiva"] == "completa"
    assert acesso.user_interface({"role": "superadmin", "interface": "simples"}) == "completa"
    assert acesso.user_interface({"role": "leitura", "interface": "simples"}) == "simples"
    assert acesso.user_interface({"role": "operador", "perm_grant": '["users.manage"]'}) == "completa"
    assert acesso.clean_interface(" Simples ") == "simples" and acesso.clean_interface("x") == ""
