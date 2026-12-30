"""Registro diário de placas lidas: uma linha por placa por dia, atualizada a cada nova leitura.

Guarda a placa como texto (para busca), a primeira e a última leitura, a quantidade, as câmeras e a
foto da leitura mais confiável. A busca tolera as trocas comuns do OCR (O/0, I/1, B/8, S/5…).
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta

from . import db

KEEP_DAYS = int(os.environ.get("VMS_PLATE_LOG_DAYS", "365"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS plate_reads (
    day TEXT NOT NULL,
    plate TEXT NOT NULL,
    norm TEXT NOT NULL,
    first_ts REAL NOT NULL,
    last_ts REAL NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    cameras TEXT NOT NULL DEFAULT '[]',
    best_conf REAL NOT NULL DEFAULT 0,
    best_camera INTEGER,
    snapshot TEXT,
    PRIMARY KEY (day, plate)
);
CREATE INDEX IF NOT EXISTS idx_plate_reads_norm ON plate_reads(norm);
CREATE INDEX IF NOT EXISTS idx_plate_reads_ts ON plate_reads(last_ts);
"""

# Caracteres que o OCR costuma confundir viram um mesmo símbolo na comparação
_CONFUSABLE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5",
                             "B": "8", "G": "6", "T": "7", "A": "4"})


def normalize(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch.isalnum()).translate(_CONFUSABLE)


def clean(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch.isalnum())


def init():
    with db.transaction() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(plate_reads)")}
        # outras leituras do mesmo carro (app/placas_iguais.py), e as mesmas normalizadas para a busca
        for col in ("variants", "variants_norm"):
            if col not in cols:
                c.execute(f"ALTER TABLE plate_reads ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")


def has_snapshot(plate: str) -> bool:
    """A placa já tem foto hoje?"""
    return bool(db.one("SELECT 1 FROM plate_reads WHERE day = ? AND plate = ? AND snapshot IS NOT NULL",
                       (datetime.now().strftime("%Y-%m-%d"), clean(plate))))


def needs_snapshot(plate: str, conf: float, day: str | None = None) -> bool:
    day = day or datetime.now().strftime("%Y-%m-%d")
    row = db.one("SELECT best_conf, snapshot FROM plate_reads WHERE day = ? AND plate = ?", (day, plate))
    return not row or not row["snapshot"] or conf > (row["best_conf"] or 0) + 0.03


def record(plate: str, camera_id: int, conf: float, snapshot: str | None = None, ts: float | None = None,
           variant: str | None = None) -> bool:
    """Registra uma leitura (cria ou atualiza a linha do dia). variant: como a placa foi lida desta vez, se diferente.
    Devolve se criou a linha."""
    plate = clean(plate)
    if len(plate) < 5:
        return False
    ts = ts or time.time()
    day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    with db.transaction() as c:
        row = c.execute("SELECT cameras, best_conf FROM plate_reads WHERE day = ? AND plate = ?", (day, plate)).fetchone()
        if row is None:
            c.execute("INSERT INTO plate_reads (day, plate, norm, first_ts, last_ts, count, cameras, best_conf, best_camera, "
                      "snapshot) VALUES (?,?,?,?,?,1,?,?,?,?)",
                      (day, plate, normalize(plate), ts, ts, json.dumps([camera_id]), conf, camera_id, snapshot))
            if variant:
                _add_variants(c, day, plate, [variant])
            return True
        cams = json.loads(row["cameras"] or "[]")
        if camera_id not in cams:
            cams.append(camera_id)
        better = conf > (row["best_conf"] or 0)
        c.execute("UPDATE plate_reads SET last_ts = MAX(last_ts, ?), first_ts = MIN(first_ts, ?), count = count + 1, "
                  "cameras = ?, best_conf = MAX(best_conf, ?), "
                  "best_camera = CASE WHEN ? THEN ? ELSE best_camera END, "
                  "snapshot = CASE WHEN ? IS NOT NULL AND (? OR snapshot IS NULL) THEN ? ELSE snapshot END "
                  "WHERE day = ? AND plate = ?",
                  (ts, ts, json.dumps(cams), conf, better, camera_id, snapshot, better, snapshot, day, plate))
        if variant:
            _add_variants(c, day, plate, [variant])
    return False


def _add_variants(c, day: str, plate: str, texts: list[str]):
    r = c.execute("SELECT variants FROM plate_reads WHERE day = ? AND plate = ?", (day, plate)).fetchone()
    v = sorted({*(r["variants"] or "").split(), *(clean(t) for t in texts)} - {plate})
    c.execute("UPDATE plate_reads SET variants = ?, variants_norm = ? WHERE day = ? AND plate = ?",
              (" ".join(v), " ".join(normalize(t) for t in v), day, plate))


def rename(old: str, new: str, ts: float):
    """O carro era outra placa (leitura mais forte): o registro muda de nome, ou se junta ao que ela já tem no dia."""
    old, new = clean(old), clean(new)
    day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    with db.transaction() as c:
        a = c.execute("SELECT * FROM plate_reads WHERE day = ? AND plate = ?", (day, old)).fetchone()
        if a is None or old == new:
            return
        b = c.execute("SELECT * FROM plate_reads WHERE day = ? AND plate = ?", (day, new)).fetchone()
        if b is None:
            c.execute("UPDATE plate_reads SET plate = ?, norm = ? WHERE day = ? AND plate = ?",
                      (new, normalize(new), day, old))
        else:
            cams = json.loads(b["cameras"] or "[]")
            cams += [x for x in json.loads(a["cameras"] or "[]") if x not in cams]
            c.execute("UPDATE plate_reads SET first_ts = ?, last_ts = ?, count = ?, cameras = ?, snapshot = ? "
                      "WHERE day = ? AND plate = ?",
                      (min(a["first_ts"], b["first_ts"]), max(a["last_ts"], b["last_ts"]), a["count"] + b["count"],
                       json.dumps(cams), b["snapshot"] or a["snapshot"], day, new))
            c.execute("DELETE FROM plate_reads WHERE day = ? AND plate = ?", (day, old))
        _add_variants(c, day, new, [old, *(a["variants"] or "").split()])


def search(q: str = "", since: str | None = None, until: str | None = None, camera_id: int | None = None,
           limit: int = 300) -> list[dict]:
    sql, args = "SELECT * FROM plate_reads WHERE 1=1", []
    nq = normalize(q)
    if nq:
        sql += " AND (norm LIKE ? OR variants_norm LIKE ?)"
        args += [f"%{nq}%"] * 2
    if since:
        sql += " AND day >= ?"
        args.append(since)
    if until:
        sql += " AND day <= ?"
        args.append(until)
    if camera_id:
        sql += " AND cameras LIKE ?"
        args.append(f"%{camera_id}%")
    sql += " ORDER BY last_ts DESC LIMIT ?"
    args.append(min(limit, 2000))
    rows = db.query(sql, tuple(args))
    out = []
    for r in rows:
        r["cameras"] = json.loads(r["cameras"] or "[]")
        if camera_id and camera_id not in r["cameras"]:
            continue
        # leitura exatamente igual ao texto digitado aparece primeiro
        r["variants"] = (r.get("variants") or "").split()
        r.pop("variants_norm", None)
        r["exact"] = bool(q) and clean(q) in r["plate"]
        out.append(r)
    out.sort(key=lambda r: (not r["exact"], -r["last_ts"]))
    return out


def cleanup():
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    db.execute("DELETE FROM plate_reads WHERE day < ?", (cutoff,))
