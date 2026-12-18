"""Varredura de todas as rotas da API: exige login, não quebra (500) e não deixa o operador alterar nada."""
import re

import pytest
from fastapi.routing import APIRoute

from conftest import ADMIN, login, new_user

PUBLICAS = {  # rotas que, por desenho, funcionam sem sessão
    ("POST", "/api/login"), ("GET", "/api/server"), ("GET", "/api/health"), ("GET", "/metrics"), ("GET", "/api/server/ping"),
    ("GET", "/api/info"), ("GET", "/api/branding"),
    ("GET", "/api/tls/certificado.crt"),   # certificado público do HTTPS (nunca a chave) para o navegador confiar
    ("POST", "/api/central/entrar"),       # D7: só entra com credencial assinada pela Central (curta, de uso único)
}
STREAMS = ("/api/events/stream", "/stream", "/mjpeg", "/live")           # respostas sem fim: fora da varredura de GET
PERIGOSAS = ("/api/atualizacao/reiniciar", "/api/logout")                 # derrubam o servidor ou a sessão de teste


def _todas(routes):
    """Achata as rotas: versões novas do FastAPI guardam os routers incluídos como um objeto à parte."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from _todas(inner.routes)
        else:
            yield r


def _rotas(app):
    out = set()
    for r in _todas(app.routes):
        if isinstance(r, APIRoute) and r.path.startswith(("/api", "/metrics", "/media")):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                out.add((m, r.path))
    return sorted(out)


def _url(path):
    return re.sub(r"\{[^}]*\}", "1", path)


@pytest.fixture(scope="module")
def rotas(app_client, full_license):
    from app import main

    new_user(login(app_client, *ADMIN) and app_client, "op_rotas", "operador")
    return _rotas(main.app)


def test_inventario(rotas):
    assert len(rotas) > 180
    assert any(p == "/api/servidor/painel" for _, p in rotas)


def test_toda_rota_exige_login(app_client, rotas):
    app_client.cookies.clear()
    abertas = []
    for m, p in rotas:
        if (m, p) in PUBLICAS or p in PERIGOSAS:
            continue
        r = app_client.request(m, _url(p), json={} if m in ("POST", "PUT", "PATCH") else None)
        if r.status_code not in (401, 403, 405) and not (r.status_code == 422 and (m, p) == ("POST", "/api/me/password")):
            abertas.append((m, p, r.status_code))
    assert not abertas, f"rotas acessíveis sem login: {abertas}"


def test_get_nao_quebra_como_admin(app_client, rotas):
    login(app_client, *ADMIN)
    quebradas = []
    for m, p in rotas:
        if m != "GET" or any(s in p for s in STREAMS) or p in PERIGOSAS:
            continue
        r = app_client.get(_url(p))
        if r.status_code >= 500:
            quebradas.append((p, r.status_code, r.text[:120]))
    assert not quebradas, quebradas


def test_injecao_sql_nos_parametros(app_client, rotas):
    login(app_client, *ADMIN)
    payload = "1' OR '1'='1'; DROP TABLE users;--"
    quebradas = []
    for m, p in rotas:
        if m != "GET" or any(s in p for s in STREAMS):
            continue
        for q in ("q", "plate", "placa", "user", "action", "type", "tipo", "status", "category", "camera_id", "group", "kind", "sort",
                  "order", "search", "text", "label", "name", "day", "start", "end", "since", "until"):
            r = app_client.get(_url(p), params={q: payload})
            if r.status_code >= 500:
                quebradas.append((p, q, r.status_code))
                break
    assert not quebradas, quebradas
    assert app_client.get("/api/users").status_code == 200                  # a tabela continua lá


def test_operador_nao_altera_nada(app_client, rotas):
    login(app_client, "op_rotas", "Senha2026ok")
    permitidas = []
    for m, p in rotas:
        if m == "GET" or p in PERIGOSAS or (m, p) in PUBLICAS or p.startswith(("/api/clients/ping", "/api/me", "/api/password", "/api/mfa", "/api/sessions", "/api/layouts", "/api/views", "/api/events/ack", "/api/events/{eid}/ack", "/api/prefs", "/api/favorites", "/api/painel")):
            continue
        r = app_client.request(m, _url(p), json={})
        if r.status_code < 400:
            permitidas.append((m, p, r.status_code))
    assert not permitidas, f"operador conseguiu executar: {permitidas}"
