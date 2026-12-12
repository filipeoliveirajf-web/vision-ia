"""Licenciamento comercial do Vision IA.

Cada instalação tem um código próprio (Configurações → Licenciamento). O fornecedor emite um arquivo
de licença (.vlic) assinado digitalmente (Ed25519) com a ferramenta scripts/licencas.py; o servidor
confere a assinatura com a chave pública embutida (app/licenca_publica.pem). Nada disso depende de
internet: a licença vale offline até a data de vencimento.

Módulos: CORE (plataforma), FACE (reconhecimento facial), LPR (placas), FLOW (contagem e fluxo) e
HEATMAP (mapa de calor). Cada módulo tem vencimento próprio. A validação é feita no servidor, nas
APIs e no processamento de vídeo (não só na interface).

Sem licença, a instalação funciona em avaliação por 30 dias (todos os módulos, até 16 câmeras).
Licença vencida: a gravação e o ao vivo das câmeras já cadastradas continuam (segurança em primeiro
lugar), mas cadastros e módulos pagos ficam bloqueados até a renovação.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from datetime import date, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from . import config, db

log = logging.getLogger("vms.licenca")

MODULES = {
    "CORE": "Vision IA Core — câmeras, monitoramento, eventos, usuários e relatórios",
    "FACE": "Vision Face — reconhecimento facial",
    "LPR": "Vision LPR — leitura de placas",
    "FLOW": "Vision Flow — contagem e fluxo de pessoas e veículos",
    "HEATMAP": "Vision Heatmap — mapas de calor e circulação",
}
PUBLIC_KEY_FILE = Path(__file__).with_name("licenca_publica.pem")
LICENSE_FILE = config.DATA_DIR / "licenca.vlic"
TRIAL_DAYS = 30
TRIAL_CAMERAS = 16
TRIAL_USERS = 10
TRIAL_FACE_CAMERAS = 4
TRIAL_FACE_PERSONS = 50
GRACE_DAYS = 7  # após vencer, avisa por 7 dias antes de bloquear os módulos

_lock = threading.Lock()
_cache: dict | None = None
_cache_t = 0.0


class LicenseError(Exception):
    pass


# ------------------------------------------------------------------ identificação da instalação
def installation_id() -> str:
    from . import server

    raw = server.identity()["id"].upper()
    raw = (raw + "0" * 12)[:12]
    return f"VIA-{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


# ------------------------------------------------------------------ assinatura
def canonical(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def verify(doc: dict) -> dict:
    """Confere a assinatura e devolve os dados da licença."""
    if not isinstance(doc, dict) or "dados" not in doc or "assinatura" not in doc:
        raise LicenseError("Arquivo de licença inválido")
    try:
        key = load_pem_public_key(PUBLIC_KEY_FILE.read_bytes())
        key.verify(base64.b64decode(doc["assinatura"]), canonical(doc["dados"]))
    except (InvalidSignature, ValueError, TypeError):
        raise LicenseError("Assinatura da licença inválida (arquivo alterado ou de outro fornecedor)")
    except OSError:
        raise LicenseError("Chave pública de licenciamento ausente nesta instalação")
    data = doc["dados"]
    if data.get("instalacao") != installation_id():
        raise LicenseError(f"Esta licença é da instalação {data.get('instalacao')}, "
                           f"e esta instalação é {installation_id()}")
    return data


def _parse_date(s: str | None) -> date | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date() if s else None
    except ValueError:
        return None


# ------------------------------------------------------------------ avaliação (sem licença)
def _setting(key: str) -> str | None:
    r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return r["value"] if r else None


def _set_setting(key: str, value: str):
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (key, value))


def _trial_start() -> float:
    from . import auth

    raw = _setting("avaliacao_inicio")
    if raw and "." in raw:
        t, sig = raw.rsplit(".", 1)
        if hmac.compare_digest(hmac.new(auth.SECRET, t.encode(), hashlib.sha256).hexdigest()[:16], sig):
            return float(t)
        return 0.0  # adulterado: avaliação encerrada
    t = str(int(time.time()))
    _set_setting("avaliacao_inicio", t + "." + hmac.new(auth.SECRET, t.encode(), hashlib.sha256).hexdigest()[:16])
    history("avaliacao", "Início do período de avaliação", None)
    return float(t)


# ------------------------------------------------------------------ situação atual
def state(force: bool = False) -> dict:
    """Situação da licença (com cache de 30 s)."""
    global _cache, _cache_t
    with _lock:
        if _cache is not None and not force and time.time() - _cache_t < 30:
            return _cache
        _cache = _compute()
        _cache_t = time.time()
        return _cache


def _compute() -> dict:
    today = date.today()
    base = {"instalacao": installation_id(), "modulos_disponiveis": MODULES}
    if LICENSE_FILE.exists():
        try:
            data = verify(json.loads(LICENSE_FILE.read_text(encoding="utf-8")))
        except (LicenseError, ValueError, OSError) as e:
            return {**base, "status": "invalida", "erro": str(e), "modulos": {}, "max_cameras": 0, "max_usuarios": 1,
                    "cliente": None, "plano": None, "vencimento": None}
        mods = {}
        for m, info in (data.get("modulos") or {}).items():
            if m not in MODULES:
                continue
            exp = _parse_date((info or {}).get("vencimento") or data.get("vencimento"))
            days = (exp - today).days if exp else None
            st = "ativo" if days is None or days >= 0 else ("carencia" if days >= -GRACE_DAYS else "vencido")
            mods[m] = {"vencimento": exp.isoformat() if exp else None, "dias": days, "status": st,
                       "ativo": st in ("ativo", "carencia")}
            # Recursos e limites próprios do módulo (ex.: FACE: recursos, max_cameras, max_cadastros)
            for k in ("recursos", "max_cameras", "max_cadastros"):
                if (info or {}).get(k) is not None:
                    mods[m][k] = info[k]
        exp = _parse_date(data.get("vencimento"))
        days = (exp - today).days if exp else None
        status = "ativa" if days is None or days >= 0 else ("carencia" if days >= -GRACE_DAYS else "vencida")
        return {**base, "status": status, "dias": days, "id": data.get("id"), "cliente": data.get("cliente"),
                "plano": data.get("plano"), "emitida": data.get("emitida"),
                "vencimento": exp.isoformat() if exp else None, "modulos": mods,
                "max_cameras": int(data.get("max_cameras") or 0), "max_usuarios": int(data.get("max_usuarios") or 0),
                "max_empresas": int(data.get("max_empresas") or 0),
                "max_cameras_ia": int(data.get("max_cameras_ia") or 0), "observacoes": data.get("observacoes", "")}
    start = _trial_start()
    left = TRIAL_DAYS - int((time.time() - start) // 86400) if start else -1
    active = left >= 0
    mods = {m: {"vencimento": None, "dias": left, "status": "avaliacao" if active else "vencido", "ativo": active}
            for m in MODULES}
    # Avaliação do Vision Face: todos os recursos, com limites de demonstração
    mods["FACE"].update(max_cameras=TRIAL_FACE_CAMERAS, max_cadastros=TRIAL_FACE_PERSONS)
    return {**base, "status": "avaliacao" if active else "avaliacao_encerrada", "dias": left, "cliente": None,
            "plano": "Avaliação", "vencimento": None, "modulos": mods, "max_cameras": TRIAL_CAMERAS,
            "max_usuarios": TRIAL_USERS, "max_empresas": 1, "max_cameras_ia": 0}


def module_ok(module: str, company_id: int | None = None) -> bool:
    """O módulo pode ser usado? (licença da instalação e, se houver, contrato da empresa)."""
    st = state()
    m = st["modulos"].get(module)
    if not m or not m["ativo"]:
        return False
    if company_id:
        from . import empresas

        from . import contratos

        if not contratos.ok(company_id):
            return False
        allowed = empresas.modules(company_id)
        if allowed is not None and module not in allowed:
            return False
    return True


def core_writable() -> bool:
    """Cadastros e configurações liberados (licença ativa, em carência ou em avaliação)."""
    return module_ok("CORE")


def check_cameras(adding: int = 1, company_id: int | None = None):
    st = state()
    if not core_writable():
        raise LicenseError("Licença vencida ou inválida: cadastros bloqueados até a renovação "
                           "(gravação e ao vivo continuam funcionando)")
    total = (db.one("SELECT COUNT(*) AS n FROM cameras") or {"n": 0})["n"]
    if st["max_cameras"] and total + adding > st["max_cameras"]:
        raise LicenseError(f"Limite da licença: {st['max_cameras']} câmeras (hoje: {total}). "
                           "Fale com o fornecedor para ampliar.")
    if company_id:
        from . import contratos, empresas

        if not contratos.ok(company_id):
            raise LicenseError(contratos.block_reason(company_id))
        lim = empresas.max_cameras(company_id)
        used = (db.one("SELECT COUNT(*) AS n FROM cameras WHERE company_id = ?", (company_id,)) or {"n": 0})["n"]
        if lim and used + adding > lim:
            raise LicenseError(f"Limite contratado pela empresa: {lim} câmeras (hoje: {used})")


def check_users(adding: int = 1):
    st = state()
    if not core_writable():
        raise LicenseError("Licença vencida ou inválida: cadastros bloqueados até a renovação")
    total = (db.one("SELECT COUNT(*) AS n FROM users WHERE active = 1") or {"n": 0})["n"]
    if st["max_usuarios"] and total + adding > st["max_usuarios"]:
        raise LicenseError(f"Limite da licença: {st['max_usuarios']} usuários ativos (hoje: {total})")


def usage() -> dict:
    q = lambda sql: (db.one(sql) or {"n": 0})["n"]  # noqa: E731
    cams = db.query("SELECT analytics FROM cameras")
    per = {"FACE": 0, "LPR": 0, "FLOW": 0, "HEATMAP": 0, "IA": 0}
    for c in cams:
        a = json.loads(c["analytics"] or "{}")
        if not a.get("enabled"):
            continue
        per["IA"] += 1
        if (a.get("face") or {}).get("enabled"):
            per["FACE"] += 1
        if (a.get("lpr") or {}).get("enabled"):
            per["LPR"] += 1
        if a.get("lines") or (a.get("count") or {}).get("enabled"):
            per["FLOW"] += 1
        if (a.get("heatmap") or {}).get("enabled", True):
            per["HEATMAP"] += 1
    return {"cameras": len(cams), "usuarios": q("SELECT COUNT(*) AS n FROM users WHERE active = 1"),
            "empresas": q("SELECT COUNT(*) AS n FROM companies"), "por_modulo": per}


# ------------------------------------------------------------------ instalar / histórico
def install(text: str, user: dict | None) -> dict:
    try:
        doc = json.loads(text)
    except ValueError:
        raise LicenseError("Arquivo de licença ilegível")
    data = verify(doc)
    old = state(force=True)
    LICENSE_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    new = state(force=True)
    action = "renovacao" if old.get("id") and old.get("id") == data.get("id") else (
        "atualizacao" if old["status"] not in ("avaliacao", "avaliacao_encerrada") else "ativacao")
    mods = ", ".join(sorted(new["modulos"]))
    history(action, f"Licença {data.get('id')} — plano {data.get('plano')}, módulos {mods}, "
                    f"{new['max_cameras']} câmeras, vence {new['vencimento'] or 'sem vencimento'}", user,
            {"antes": {k: old.get(k) for k in ("id", "plano", "status", "max_cameras", "vencimento")},
             "depois": {k: new.get(k) for k in ("id", "plano", "status", "max_cameras", "vencimento")},
             "modulos": new["modulos"]})
    log.warning("licença instalada: %s", data.get("id"))
    return new


def history(action: str, text: str, user: dict | None, details: dict | None = None):
    db.execute("INSERT INTO license_history (ts, action, text, username, details) VALUES (?,?,?,?,?)",
               (time.time(), action, text, (user or {}).get("username"), db.dumps(details or {})))


def history_list(limit: int = 200) -> list[dict]:
    rows = db.query("SELECT * FROM license_history ORDER BY ts DESC LIMIT ?", (limit,))
    for r in rows:
        r["details"] = json.loads(r["details"] or "{}")
    return rows


def expiring_alerts() -> list[str]:
    """Avisos para o administrador (módulos vencendo em até 15 dias, vencidos ou em carência)."""
    st = state()
    out = []
    if st["status"] == "avaliacao":
        out.append(f"Período de avaliação: faltam {st['dias']} dia(s).")
    elif st["status"] == "avaliacao_encerrada":
        out.append("Período de avaliação encerrado: instale a licença para liberar os cadastros e os módulos.")
    elif st["status"] == "invalida":
        out.append(f"Licença inválida: {st.get('erro')}")
    for m, info in st["modulos"].items():
        if info["status"] == "carencia":
            out.append(f"Módulo {m} vencido em {info['vencimento']}: em carência por mais {GRACE_DAYS + info['dias']} dia(s).")
        elif info["status"] == "vencido" and st["status"] not in ("avaliacao_encerrada",):
            out.append(f"Módulo {m} vencido em {info['vencimento']}.")
        elif info["dias"] is not None and 0 <= info["dias"] <= 15 and st["status"] != "avaliacao":
            out.append(f"Módulo {m} vence em {info['dias']} dia(s).")
    from . import contratos

    return out + contratos.alerts()
