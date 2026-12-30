"""O motivo de uma câmera sem sinal nunca mostra o endereço, o usuário ou a senha dela."""
from __future__ import annotations

import logging

import pytest

from app import db, video
from vision_ia import SemCredencial

URL = "rtsp://admin:S3nha%40404@192.168.40.1:554/cam/realmonitor?channel=5&subtype=0"


@pytest.mark.parametrize("texto, esperado", [
    (f"{URL}: Invalid data found when processing input", "não enviou vídeo"),
    (f"[in#0 @ 0001] Error opening input: {URL}: erro nunca visto", "não foi possível abrir"),
    (f"{URL}: Connection refused", "conexão recusada"),
    ("[rtsp @ 1] method DESCRIBE failed: 401 Unauthorized", "usuário ou senha incorretos"),
])
def test_motivo_em_portugues_sem_endereco(texto, esperado):
    m = video.friendly_error(texto)
    assert esperado in m
    assert "://" not in m and "S3nha" not in m and "192.168" not in m


def test_motivo_do_proprio_sistema_passa_igual():
    for m in ("a câmera parou de enviar vídeo", "webcam não encontrada: confira se está ligada na USB deste servidor"):
        assert video.friendly_error(m) == m


@pytest.mark.parametrize("url", [URL, "rtsp://admin:a@b@10.0.0.1/x", "rtsp://admin@10.0.0.1/x"])
def test_log_sem_senha(url):
    r = logging.LogRecord("x", logging.WARNING, "", 0, "câmera %s caiu: %s token=abc", (1, url), None)
    assert SemCredencial().filter(r)
    for m in (r.getMessage(), video.sem_senha(url)):
        assert "admin" not in m and "S3nha" not in m and "a@b" not in m and "rtsp://***@" in m
    assert "abc" not in r.getMessage()


def test_historico_antigo_e_limpo_na_atualizacao(tmp_path, monkeypatch):
    import sqlite3
    c = sqlite3.connect(tmp_path / "a.db")
    db.migrate(c)
    c.execute("PRAGMA foreign_keys=OFF")
    c.execute("DELETE FROM settings WHERE key = 'migracao:saude_sem_endereco'")
    c.execute("INSERT INTO camera_health (camera_id, ts, online, error) VALUES (1, 1, 0, ?)", (f"{URL}: x",))
    c.execute("INSERT INTO camera_health (camera_id, ts, online, error) VALUES (1, 2, 0, 'amostra')")
    db.migrate(c)
    assert [r[0] for r in c.execute("SELECT error FROM camera_health ORDER BY ts")] == [
        "não foi possível abrir o vídeo da câmera", "amostra"]
