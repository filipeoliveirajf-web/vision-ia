"""Revisão antes da 2.0.2: credencial fora do log, nomes da auditoria, prazo real da LGPD e idioma padrão."""
from __future__ import annotations

import logging
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_credencial_de_video_nao_vai_para_o_log():
    import vision_ia

    filtro = vision_ia.SemCredencial()
    rec = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, '%s - "WebSocket %s" [accepted]',
                            ("127.0.0.1", "/api/live/ws?credencial=VC1.abc-DEF_9&q=1"), None)
    assert filtro.filter(rec)
    msg = rec.getMessage()
    assert "VC1" not in msg and "credencial=***&q=1" in msg
    comum = logging.LogRecord("x", logging.INFO, "", 0, "câmera %s pronta", (3,), None)
    assert filtro.filter(comum) and comum.getMessage() == "câmera 3 pronta"


def test_toda_acao_registrada_tem_nome_na_auditoria():
    from app import auditoria

    usadas = set()
    for f in (ROOT / "app").rglob("*.py"):
        usadas |= set(re.findall(r'log_action\([^,(){}]+,\s*"([a-z_0-9]+)"', f.read_text(encoding="utf-8")))
    assert len(usadas) > 20
    assert not sorted(usadas - set(auditoria.ACTIONS))


def test_avaliacao_so_vira_alerta_na_ultima_semana(monkeypatch):
    from app import contratos, licenca

    monkeypatch.setattr(contratos, "alerts", lambda: [])
    st = {"status": "avaliacao", "dias": 30, "modulos": {}}
    monkeypatch.setattr(licenca, "state", lambda *a, **k: st)
    assert not [a for a in licenca.expiring_alerts() if "avaliação" in a]
    st["dias"] = licenca.TRIAL_WARN_DAYS
    assert [a for a in licenca.expiring_alerts() if "avaliação" in a]


def test_prazo_da_lgpd_e_o_menor_dos_dois(monkeypatch):
    from app import empresas
    from app.face import ajustes, lgpd

    monkeypatch.setattr(ajustes, "get", lambda *a, **k: {"match_retention_days": 90})
    monkeypatch.setattr(empresas, "face_policy", lambda c: {"retencao_eventos_dias": 30})
    assert lgpd.retention_days(1) == 30
    monkeypatch.setattr(empresas, "face_policy", lambda c: {})
    assert lgpd.retention_days(1) == 90


def test_interface_abre_em_portugues():
    js = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    assert "navigator.language" not in js
