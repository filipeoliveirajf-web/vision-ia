"""Mosaico salvo por usuário (segue o operador em qualquer estação) e modo de empresa única."""
from app import config, db, empresas

from conftest import ADMIN, login, new_user


def test_mosaico_por_usuario_e_por_janela(app_client, full_license):
    login(app_client, *ADMIN)
    new_user(app_client, "op_mosaico1", "operador")
    new_user(app_client, "op_mosaico2", "operador")

    login(app_client, "op_mosaico1", "Senha2026ok")
    assert app_client.get("/api/me/mosaico/1").json()["data"] is None
    d1 = {"layout": "9", "cells": [1, None, 3], "overlay": True, "quality": {"1": "hd"}}
    assert app_client.put("/api/me/mosaico/1", json=d1).status_code == 200
    d2 = {"layout": "4", "cells": [2]}
    assert app_client.put("/api/me/mosaico/2", json=d2).status_code == 200
    assert app_client.get("/api/me/mosaico/1").json()["data"]["layout"] == "9"
    assert app_client.get("/api/me/mosaico/1").json()["data"]["cells"] == [1, None, 3]
    assert app_client.get("/api/me/mosaico/2").json()["data"]["cells"] == [2]
    # gravar de novo substitui (não duplica)
    assert app_client.put("/api/me/mosaico/1", json={"layout": "16", "cells": []}).status_code == 200
    assert app_client.get("/api/me/mosaico/1").json()["data"]["layout"] == "16"

    # outro operador tem o próprio mosaico
    login(app_client, "op_mosaico2", "Senha2026ok")
    assert app_client.get("/api/me/mosaico/1").json()["data"] is None


def test_mosaico_valida_entrada(app_client, full_license):
    login(app_client, *ADMIN)
    for janela in (0, 50, -1):
        assert app_client.get(f"/api/me/mosaico/{janela}").status_code in (400, 404, 422)
        assert app_client.put(f"/api/me/mosaico/{janela}", json={"layout": "4", "cells": []}).status_code in (400, 404, 422)
    assert app_client.put("/api/me/mosaico/1", json={"layout": "4", "cells": "x"}).status_code in (400, 422)
    assert app_client.put("/api/me/mosaico/1", json={"layout": "4", "cells": ["a"]}).status_code in (400, 422)
    assert app_client.put("/api/me/mosaico/1", json={"layout": "4", "cells": list(range(65))}).status_code in (400, 422)
    assert app_client.put("/api/me/mosaico/1", json={"layout": "4", "cells": [], "quality": {"1": "x" * 30000}}).status_code in (400, 413, 422)
    # campos fora do mosaico são descartados
    assert app_client.put("/api/me/mosaico/1", json={"layout": "4", "cells": [], "lixo": 1}).status_code == 200
    assert "lixo" not in app_client.get("/api/me/mosaico/1").json()["data"]
    app_client.cookies.clear()
    assert app_client.get("/api/me/mosaico/1").status_code == 401


def test_mosaico_apagado_com_o_usuario(app_client, full_license):
    login(app_client, *ADMIN)
    u = new_user(app_client, "op_mosaico3", "operador")
    login(app_client, "op_mosaico3", "Senha2026ok")
    assert app_client.put("/api/me/mosaico/3", json={"layout": "4", "cells": [1]}).status_code == 200
    login(app_client, *ADMIN)
    assert app_client.delete(f"/api/users/{u['id']}").status_code == 200
    assert db.one("SELECT COUNT(*) AS n FROM user_mosaics WHERE user_id=?", (u["id"],))["n"] == 0


def test_modo_empresa_unica(app_client, full_license, monkeypatch):
    login(app_client, *ADMIN)
    monkeypatch.setattr(config, "MULTI_COMPANY", "0")
    assert empresas.multi_company() is False
    assert app_client.get("/api/me").json()["multiempresa"] is False
    monkeypatch.setattr(config, "MULTI_COMPANY", "1")
    assert app_client.get("/api/me").json()["multiempresa"] is True
    # automático: só mostra a gestão de clientes quando há mais de uma empresa cadastrada
    monkeypatch.setattr(config, "MULTI_COMPANY", "")
    n = db.one("SELECT COUNT(*) AS n FROM companies")["n"]
    assert app_client.get("/api/me").json()["multiempresa"] is (n > 1)
