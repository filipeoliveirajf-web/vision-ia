"""Vision LPR: listas, regras por câmera/setor/sentido e registro de entradas e saídas."""
from __future__ import annotations

import json
import time

from . import db, events

LIST_NAMES = {"permitida": "liberada", "monitorada": "suspeita"}     # nome na tela; no banco ficam os antigos

_rules_cache: tuple[float, list[dict]] = (0.0, [])
_cam_cache: dict[int, tuple[float, dict]] = {}


def _rules() -> list[dict]:
    global _rules_cache
    if time.time() - _rules_cache[0] > 20:
        rows = db.query("SELECT * FROM lpr_rules WHERE active = 1 ORDER BY id")
        for r in rows:
            r["lists"] = json.loads(r["lists"] or "[]")
            r["cameras"] = json.loads(r["cameras"]) if r["cameras"] else None
        _rules_cache = (time.time(), rows)
    return _rules_cache[1]


def invalidate():
    global _rules_cache
    _rules_cache = (0.0, [])


def _camera(cid: int) -> dict:
    hit = _cam_cache.get(cid)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    c = db.one("SELECT id, company_id, sector FROM cameras WHERE id = ?", (cid,)) or {}
    _cam_cache[cid] = (time.time(), c)
    return c


def lookup(plate: str, company_id: int | None) -> dict | None:
    """Cadastro do veículo na empresa da câmera (cadastros sem empresa valem para todas)."""
    rows = db.query("SELECT * FROM plates WHERE plate = ? AND (company_id = ? OR company_id IS NULL) "
                    "ORDER BY company_id IS NULL", (plate, company_id))
    return rows[0] if rows else None


def effective_list(info: dict | None) -> str | None:
    if not info:
        return None
    if info["list"] in ("permitida", "visitante") and info.get("valid_until") and info["valid_until"] < time.time():
        return "vencida"
    return info["list"]


def evaluate(camera_id: int, plate: str, direction: str = "ambos") -> dict:
    """Decide o tipo e a prioridade do evento da leitura."""
    cam = _camera(camera_id)
    comp = cam.get("company_id")
    info = lookup(plate, comp)
    lst = effective_list(info)
    key = lst if lst in ("bloqueada", "monitorada", "permitida", "visitante") else "nao_cadastrada"
    for r in _rules():
        if r["company_id"] and comp and r["company_id"] != comp:
            continue
        if r["cameras"] and camera_id not in r["cameras"]:
            continue
        if r["sector"] and (cam.get("sector") or "") != r["sector"]:
            continue
        if r["direction"] != "ambos" and direction not in (r["direction"], "ambos"):
            continue
        if key not in r["lists"]:
            continue
        type_ = {"bloqueada": "placa_bloqueada", "monitorada": "placa_monitorada"}.get(key, "placa_nao_autorizada")
        return {"type": type_, "priority": r["priority"], "rule": r, "info": info, "list": lst}
    # Sem regra específica: lista bloqueada e monitorada sempre alertam
    if key == "bloqueada":
        return {"type": "placa_bloqueada", "priority": "alta", "rule": None, "info": info, "list": lst}
    if key == "monitorada":
        return {"type": "placa_monitorada", "priority": "media", "rule": None, "info": info, "list": lst}
    return {"type": "placa", "priority": None, "rule": None, "info": info, "list": lst}


def passage(camera_id: int, plate: str, direction: str, lst: str | None, info: dict | None):
    """Entrada/saída: na saída, liga com a última entrada da mesma placa e calcula a permanência."""
    now = time.time()
    comp = _camera(camera_id).get("company_id")
    entry_ts = stay = None
    if direction == "saida":
        e = db.one("SELECT ts FROM plate_passages WHERE plate = ? AND direction = 'entrada' AND ts > ? "
                   "AND (company_id IS ? OR company_id = ?) ORDER BY ts DESC LIMIT 1",
                   (plate, now - 7 * 86400, comp, comp))
        if e:
            done = db.one("SELECT id FROM plate_passages WHERE plate = ? AND direction = 'saida' AND entry_ts = ?",
                          (plate, e["ts"]))
            if not done:
                entry_ts, stay = e["ts"], now - e["ts"]
    db.execute("INSERT INTO plate_passages (ts, camera_id, company_id, plate, direction, list, owner, entry_ts, stay_s) "
               "VALUES (?,?,?,?,?,?,?,?,?)",
               (now, camera_id, comp, plate, direction, lst, (info or {}).get("owner"), entry_ts, stay))


def inside(company_id: int | None, hours: int = 72) -> list[dict]:
    """Veículos que entraram e ainda não saíram."""
    since = time.time() - hours * 3600
    sql = ("SELECT p.* FROM plate_passages p WHERE p.direction = 'entrada' AND p.ts > ? AND NOT EXISTS "
           "(SELECT 1 FROM plate_passages s WHERE s.plate = p.plate AND s.direction = 'saida' AND s.ts > p.ts)")
    args: list = [since]
    if company_id is not None:
        sql += " AND p.company_id = ?"
        args.append(company_id)
    rows = db.query(sql + " ORDER BY p.ts DESC", tuple(args))
    seen, out = set(), []
    for r in rows:
        if r["plate"] not in seen:
            seen.add(r["plate"])
            out.append(r)
    return out


def correct(event_id: int, original: str, corrected: str, username: str) -> dict:
    """Correção humana de uma leitura: registra, ajusta o evento e reavalia as listas."""
    e = db.one("SELECT * FROM events WHERE id = ?", (event_id,))
    data = json.loads(e["data"] or "{}") if e else {}
    db.execute("INSERT INTO plate_corrections (ts, camera_id, read_ts, original, corrected, username, event_id) "
               "VALUES (?,?,?,?,?,?,?)",
               (time.time(), e["camera_id"] if e else None, e["ts"] if e else None, original, corrected, username,
                event_id))
    if e:
        r = evaluate(e["camera_id"], corrected, data.get("direction") or "ambos") if e["camera_id"] else None
        data.update({"plate": corrected, "plate_original": original, "corrected_by": username,
                     "list": r["list"] if r else data.get("list")})
        title = f"Placa {corrected} (corrigida de {original})"
        db.execute("UPDATE events SET data = ?, title = ?, validation = 'corrigida' WHERE id = ?",
                   (json.dumps(data, ensure_ascii=False), title, event_id))
        db.execute("UPDATE plate_passages SET plate = ? WHERE plate = ? AND camera_id = ? AND ABS(ts - ?) < 5",
                   (corrected, original, e["camera_id"], e["ts"]))
        db.execute("INSERT INTO event_notes (event_id, ts, username, action, text) VALUES (?,?,?,?,?)",
                   (event_id, time.time(), username, "correcao", f"Placa corrigida: {original} → {corrected}"))
        if r and r["type"] != "placa" and e["type"] == "placa":
            events.record(e["camera_id"], r["type"], f"Placa {corrected} ({r['list'] or 'não cadastrada'}) "
                          "após correção manual", {**data, "event_origem": event_id}, priority=r["priority"])
    return data
