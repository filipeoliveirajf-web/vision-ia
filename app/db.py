"""Banco de dados SQLite (arquivo único, sem servidor)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_local = threading.local()
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operador',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cameras (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    main_url TEXT NOT NULL,
    sub_url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    record INTEGER NOT NULL DEFAULT 1,
    analytics TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    snapshot TEXT,
    acknowledged INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_cam ON events(camera_id, ts);
CREATE TABLE IF NOT EXISTS counts (
    camera_id INTEGER NOT NULL,
    rule_id TEXT NOT NULL,
    bucket INTEGER NOT NULL,          -- início do minuto (epoch)
    label TEXT NOT NULL,
    direction TEXT NOT NULL,          -- 'entrada' / 'saida'
    value INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (camera_id, rule_id, bucket, label, direction)
);
CREATE TABLE IF NOT EXISTS persons (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    list TEXT NOT NULL DEFAULT 'conhecido',   -- conhecido / bloqueado / vip
    notes TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS face_embeddings (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    embedding BLOB NOT NULL,
    photo TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plates (
    id INTEGER PRIMARY KEY,
    plate TEXT UNIQUE NOT NULL,
    list TEXT NOT NULL DEFAULT 'permitida',  -- permitida / bloqueada / monitorada
    owner TEXT,
    notes TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY,
    camera_id INTEGER NOT NULL,
    path TEXT UNIQUE NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL,
    size INTEGER
);
CREATE INDEX IF NOT EXISTS idx_rec_cam ON recordings(camera_id, start_ts);
CREATE TABLE IF NOT EXISTS recorders (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    brand TEXT NOT NULL,
    host TEXT NOT NULL,
    http_port INTEGER NOT NULL DEFAULT 80,
    rtsp_port INTEGER NOT NULL DEFAULT 554,
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    model TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS layouts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS views (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

# Colunas adicionadas depois da primeira versão (atualização automática do banco)
MIGRATIONS = [
    ("cameras", "group_name", "TEXT NOT NULL DEFAULT 'Grupo Padrão'"),
    ("cameras", "onvif_port", "INTEGER NOT NULL DEFAULT 80"),
    ("cameras", "recorder_id", "INTEGER"),
    ("cameras", "channel", "INTEGER"),
    ("cameras", "live_stream", "TEXT NOT NULL DEFAULT 'auto'"),       # auto / main / sub
    ("cameras", "analytics_stream", "TEXT NOT NULL DEFAULT 'sub'"),   # sub / main
    ("events", "ack_ts", "REAL"),                                     # quando o alerta foi reconhecido
    ("events", "ack_by", "TEXT"),
]


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def init():
    with _write_lock:
        conn().executescript(SCHEMA)
        for table, column, ddl in MIGRATIONS:
            cols = {r[1] for r in conn().execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                conn().execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        conn().commit()


def query(sql: str, args: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def execute(sql: str, args: tuple = ()) -> int:
    with _write_lock:
        cur = conn().execute(sql, args)
        conn().commit()
        return cur.lastrowid


@contextmanager
def transaction():
    with _write_lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def now() -> float:
    return time.time()


def dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False)
