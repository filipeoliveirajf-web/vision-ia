"""Capturas de rosto: a foto de cada passagem nas câmeras com reconhecimento facial (como o registro de placas).

Uma linha por passagem, com o melhor quadro (a foto é trocada quando aparece uma mais nítida). Guarda também quem
não está no cadastro e, quando nenhum quadro serviu para comparar, a melhor foto disponível (marcada como tal).

A foto (recorte da cabeça e dos ombros) e a assinatura ficam cifradas, fora do backup, com prazo e espaço próprios.
Capturar não cadastra ninguém nem gera alerta: quem compara, confirma ou cadastra é o operador.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime

import cv2
import numpy as np

from .. import capturas as politica
from .. import config, db, empresas
from . import ajustes, cripto
from . import licenca as face_lic

log = logging.getLogger("vms.face")
MARGIN = 0.9            # margem em volta do rosto, em larguras do rosto (cabeça e ombros)
MAX_SIDE = 640          # lado maior da foto guardada
CHECK_EVERY = 100       # a cada tantas capturas novas, confere o limite de espaço
STATUSES = {"": "Não conferida", "confirmado": "Confirmada pelo operador", "descartado": "Não é a pessoa"}

_lock = threading.Lock()
_since_check = 0


def crop(frame: np.ndarray, box: np.ndarray) -> bytes | None:
    """Recorte com margem, sem desenho por cima (a foto precisa servir para comparar e cadastrar)."""
    x1, y1, x2, y2 = [float(v) for v in box]
    m = max(x2 - x1, y2 - y1) * MARGIN
    h, w = frame.shape[:2]
    img = frame[int(max(0, y1 - m)): int(min(h, y2 + m)), int(max(0, x1 - m)): int(min(w, x2 + m))]
    if img.size == 0:
        return None
    r = MAX_SIDE / max(img.shape[:2])
    if r < 1:
        img = cv2.resize(img, None, fx=r, fy=r, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return buf.tobytes() if ok else None


def _store(jpeg: bytes, camera_id: int, ts: float) -> tuple[str, int]:
    name = f"{datetime.fromtimestamp(ts):%Y%m%d}/{camera_id}_{int(ts * 1000)}_{os.urandom(3).hex()}.vfi"
    path = config.FACE_CAPTURES_DIR / name
    blob = cripto.seal_image(jpeg)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(blob)
    tmp.replace(path)
    politica.count_saved(camera_id, "rosto_camera", len(blob))
    return name, len(blob)


def _template(emb: np.ndarray | None, model: str, company_id: int | None) -> bytes | None:
    if emb is None or not ajustes.get()["store_match_templates"] or not face_lic.feature_ok("FORENSICS", company_id):
        return None
    return cripto.seal_template(emb, model)


def create(ts: float, camera_id: int, company_id: int | None, jpeg: bytes, quality: dict, emb: np.ndarray | None,
           model: str, model_version: str, person_id: int | None = None, similarity: float | None = None,
           match_id: int | None = None) -> int:
    global _since_check
    photo, size = _store(jpeg, camera_id, ts)
    try:
        cid = db.execute(
            "INSERT INTO face_captures (ts, last_ts, camera_id, company_id, person_id, match_id, similarity, comparable, "
            "score, quality, model, model_version, template, photo, bytes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, ts, camera_id, company_id, person_id, match_id, _num(similarity), int(bool(quality.get("ok"))),
             _num(quality.get("score")), json.dumps(quality, ensure_ascii=False), model, model_version,
             _template(emb, model, company_id), photo, size))
    except Exception:
        remove_file(photo)       # sem a linha no banco a foto ficaria órfã (e o reenvio gravaria outra)
        raise
    with _lock:
        _since_check += 1
        check = _since_check >= CHECK_EVERY
        if check:
            _since_check = 0
    if check:
        enforce_storage()
    return cid


def improve(cid: int, ts: float, jpeg: bytes, quality: dict, emb: np.ndarray | None, model: str, model_version: str):
    """Apareceu um quadro melhor da mesma passagem: troca a foto e a assinatura."""
    r = db.one("SELECT camera_id, company_id, photo FROM face_captures WHERE id = ?", (cid,))
    if not r:
        return
    photo, size = _store(jpeg, r["camera_id"], ts)
    db.execute("UPDATE face_captures SET last_ts = MAX(last_ts, ?), comparable = ?, score = ?, quality = ?, model = ?, "
               "model_version = ?, template = ?, photo = ?, bytes = ? WHERE id = ?",
               (ts, int(bool(quality.get("ok"))), _num(quality.get("score")), json.dumps(quality, ensure_ascii=False),
                model, model_version, _template(emb, model, r["company_id"]), photo, size, cid))
    remove_file(r["photo"])


def seen_again(cid: int, ts: float):
    db.execute("UPDATE face_captures SET seen = seen + 1, last_ts = MAX(last_ts, ?) WHERE id = ?", (ts, cid))


def identified(cid: int, person_id: int, similarity: float | None, match_id: int | None):
    """O reconhecimento encontrou uma candidata no cadastro. Não mexe no que o operador já decidiu."""
    db.execute("UPDATE face_captures SET person_id = ?, similarity = ?, match_id = COALESCE(?, match_id) "
               "WHERE id = ? AND status = ''", (person_id, _num(similarity), match_id, cid))


def _num(v) -> float | None:
    return None if v is None else float(v)


def read_photo(name: str | None) -> bytes | None:
    if not name:
        return None
    try:
        return cripto.open_image((config.FACE_CAPTURES_DIR / name).read_bytes())
    except (OSError, cripto.CryptoError):
        return None


def remove_file(name: str | None):
    from .lgpd import _unlink

    _unlink(name, config.FACE_CAPTURES_DIR)


def delete(where: str, args: tuple) -> int:
    """Apaga capturas (linhas e fotos). `where` é sempre um texto fixo do código."""
    n = 0
    while True:
        rows = db.query(f"SELECT id, photo FROM face_captures WHERE {where} ORDER BY ts LIMIT 500", args)
        if not rows:
            return n
        for r in rows:
            remove_file(r["photo"])
        db.execute(f"DELETE FROM face_captures WHERE id IN ({','.join('?' * len(rows))})", tuple(r["id"] for r in rows))
        n += len(rows)


def retention_days(company_id: int | None) -> int:
    """O menor entre o prazo das capturas e a política da empresa para eventos faciais."""
    srv = int(ajustes.get()["capture_retention_days"])
    pol = empresas.face_policy(company_id) if company_id else {}
    return min(srv, int(pol.get("retencao_eventos_dias") or srv))


def used_bytes() -> int:
    return int(db.one("SELECT COALESCE(SUM(bytes), 0) AS n FROM face_captures")["n"])


def enforce_storage() -> int:
    """Acima do limite de espaço, apaga as capturas mais antigas (até voltar a 90% do limite)."""
    limit = int(ajustes.get()["capture_storage_mb"]) * 1048576
    used, n = used_bytes(), 0
    if used <= limit:
        return 0
    for r in db.query("SELECT id, photo, bytes FROM face_captures ORDER BY ts"):
        if used <= limit * 0.9:
            break
        remove_file(r["photo"])
        db.execute("DELETE FROM face_captures WHERE id = ?", (r["id"],))
        used -= r["bytes"] or 0
        n += 1
    log.warning("Vision Face: limite de espaço das capturas atingido; %d captura(s) antiga(s) apagada(s)", n)
    return n


def retention(now: float) -> int:
    n = 0
    for r in db.query("SELECT DISTINCT company_id FROM face_captures"):
        n += delete("company_id IS ? AND ts < ?",
                    (r["company_id"], now - retention_days(r["company_id"]) * 86400))
    return n + _remove_orphans(now) + enforce_storage()


def _remove_orphans(now: float) -> int:
    """Pastas de dias já vencidos: fotos que ficaram sem registro (ex.: depois de restaurar um backup)."""
    limit = f"{datetime.fromtimestamp(now - (int(ajustes.get()['capture_retention_days']) + 1) * 86400):%Y%m%d}"
    n = 0
    for d in config.FACE_CAPTURES_DIR.iterdir():
        if not (d.is_dir() and d.name.isdigit() and len(d.name) == 8 and d.name < limit):
            continue
        for f in d.iterdir():
            remove_file(f"{d.name}/{f.name}")
            n += 1
        try:
            d.rmdir()
        except OSError:
            pass
    return n


def forget_person(pid: int, with_occurrences: bool):
    """Cadastro eliminado: apaga as capturas da pessoa ou tira delas o vínculo e a assinatura."""
    if with_occurrences:
        return delete("person_id = ?", (pid,))
    db.execute("UPDATE face_captures SET person_id = NULL, similarity = NULL, match_id = NULL, template = NULL, "
               "status = '' WHERE person_id = ?", (pid,))
    return 0


def reencrypt() -> int:
    """Troca da chave: recifra fotos e assinaturas. O que não abre com a chave antiga já estava perdido: apaga."""
    n = 0
    for r in db.query("SELECT id, model, template, photo FROM face_captures"):
        try:
            if r["template"]:
                v = cripto.open_template(r["template"], r["model"])
                db.execute("UPDATE face_captures SET template = ? WHERE id = ?",
                           (cripto.seal_template(v, r["model"]), r["id"]))
        except cripto.CryptoError:
            db.execute("UPDATE face_captures SET template = NULL WHERE id = ?", (r["id"],))
        path = config.FACE_CAPTURES_DIR / r["photo"]
        try:
            blob = cripto.seal_image(cripto.open_image(path.read_bytes()))
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(blob)
            tmp.replace(path)
            n += 1
        except (OSError, cripto.CryptoError):
            log.warning("Vision Face: foto da captura %s não pôde ser recifrada", r["id"])
    return n
