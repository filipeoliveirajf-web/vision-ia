"""Capturas de rosto: a foto de cada passagem nas câmeras com reconhecimento facial (como o registro de placas).

Uma linha por pessoa e câmera, com o melhor quadro (a foto é trocada quando aparece uma melhor): quem volta à mesma
câmera dentro de "capture_merge_min" minutos continua na mesma captura (no mínimo uma por dia). Guarda também quem não
está no cadastro. Rosto sem qualidade para comparar não é salvo, a não ser com "capture_low_quality" ligado: aí fica a
melhor foto disponível, marcada como tal.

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
# Semelhança acima do limiar do modelo para dizer que duas capturas são da mesma pessoa. Juntar errado perde a foto de
# alguém, então na dúvida ficam as duas. Medido com o SFace em pares de fotos públicas: com qualidade, nenhum par de
# pessoas diferentes passou de 0,34; em rostos de 30 px borrados, nenhum passou de 0,51 (limiar do modelo: 0,42).
SAME_MARGIN = 0.05
SAME_MARGIN_LOW = 0.10  # uma das duas fotos não tem qualidade para comparar
PHOTO_MUCH_BETTER = 2.0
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


def photo_score(m: dict, inside: float, min_px: int) -> float:
    """Nota 0..1 da foto para uma pessoa olhar: de frente, inteira na imagem, nítida e grande, nesta ordem.
    (A nota de qualidade serve para comparar assinaturas e favorece o rosto maior, mesmo de lado e cortado.)
    `m`: medidas da qualidade; `inside`: fração da cabeça que ficou dentro da imagem."""
    front = max(0.0, 1 - abs(m["yaw"]) / 70) * max(0.0, 1 - abs(m["pitch"]) / 70)
    sharp = min(m["sharpness"] / (ajustes.get()["quality"]["min_sharpness"] * 4), 1.0) ** 0.5
    size = min(m["face_px"] / (min_px * 2.5), 1.0) ** 0.5
    light = min(1.0, m["brightness"] / 80) * (1 - min(1.0, m["clipped"]))
    return float(front * inside ** 2 * sharp * size * light * (1 - m["occlusion"]) * m["det_score"])


def inside_frame(box: np.ndarray, shape: tuple) -> float:
    x1, y1, x2, y2 = [float(v) for v in box]
    pad = 0.35 * max(x2 - x1, y2 - y1)
    w = min(shape[1], x2 + pad) - max(0.0, x1 - pad)
    h = min(shape[0], y2 + pad) - max(0.0, y1 - pad)
    return max(0.0, w) * max(0.0, h) / max(1.0, (x2 - x1 + 2 * pad) * (y2 - y1 + 2 * pad))


def better_photo(ok: bool, score: float, than_ok: bool, than_score: float) -> bool:
    """A foto que serve para comparar vem antes, a não ser que a outra seja muito melhor de ver (o dobro da nota):
    nesse caso fica a foto melhor com a assinatura da que serve para comparar."""
    if bool(ok) == bool(than_ok):
        return score > than_score
    return score * PHOTO_MUCH_BETTER >= than_score if ok else score > than_score * PHOTO_MUCH_BETTER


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
           match_id: int | None = None, photo_ts: float | None = None) -> int:
    """`emb` e a foto podem vir de quadros diferentes da mesma passagem (a melhor assinatura e a melhor foto)."""
    global _since_check
    photo, size = _store(jpeg, camera_id, ts)
    try:
        cid = db.execute(
            "INSERT INTO face_captures (ts, last_ts, camera_id, company_id, person_id, match_id, similarity, comparable, "
            "score, quality, model, model_version, template, photo, bytes, photo_ts) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, ts, camera_id, company_id, person_id, match_id, _num(similarity), int(bool(quality.get("ok")) or emb is not None),
             _num(quality.get("score")), json.dumps(quality, ensure_ascii=False), model, model_version,
             _template(emb, model, company_id), photo, size, photo_ts or ts))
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


def improve(cid: int, ts: float, jpeg: bytes | None, quality: dict | None, emb: np.ndarray | None, model: str,
            model_version: str, comparable: bool = False):
    """Apareceu um quadro melhor da mesma pessoa: troca a foto (jpeg), a assinatura (comparable) ou as duas.
    A captura que o operador já conferiu não muda."""
    r = db.one("SELECT camera_id, company_id, photo FROM face_captures WHERE id = ? AND status = ''", (cid,))
    if not r:
        return
    sets, args = "last_ts = MAX(last_ts, ?)", [ts]
    if comparable:
        sets += ", comparable = 1, model = ?, model_version = ?, template = ?"
        args += [model, model_version, _template(emb, model, r["company_id"])]
    if jpeg is not None:
        photo, size = _store(jpeg, r["camera_id"], ts)
        sets += ", photo = ?, bytes = ?, photo_ts = ?, score = ?, quality = ?"
        args += [photo, size, ts, _num(quality.get("score")), json.dumps(quality, ensure_ascii=False)]
    db.execute(f"UPDATE face_captures SET {sets} WHERE id = ?", (*args, cid))
    if jpeg is not None:
        remove_file(r["photo"])


def seen_again(cid: int, ts: float):
    db.execute("UPDATE face_captures SET seen = seen + 1, last_ts = MAX(last_ts, ?) WHERE id = ?", (ts, cid))


def last_seen(cid: int, ts: float):
    db.execute("UPDATE face_captures SET last_ts = MAX(last_ts, ?) WHERE id = ?", (ts, cid))


def status(cid: int) -> str | None:
    """Decisão do operador sobre a captura; None = foi apagada."""
    r = db.one("SELECT status FROM face_captures WHERE id = ?", (cid,))
    return r["status"] if r else None


def merge(keep: int, drop: int) -> int | None:
    """Duas capturas da mesma pessoa viram uma, com a melhor foto. Devolve a que ficou; None = não juntou."""
    a, b = (db.one("SELECT * FROM face_captures WHERE id = ?", (i,)) for i in (keep, drop))
    if not a or not b or a["id"] == b["id"]:
        return None
    if b["status"] and not a["status"]:
        a, b = b, a
    # decisões do operador e sugestões de pessoas diferentes nunca são misturadas
    if b["status"] or (a["camera_id"], a["company_id"]) != (b["camera_id"], b["company_id"]) or \
            (a["person_id"] and b["person_id"] and (a["person_id"] != b["person_id"] or a["status"] == "descartado")):
        return None
    best = sign = a
    if not a["status"]:
        sa, sb = a["score"] or 0, b["score"] or 0
        if better_photo(b["comparable"], sb, a["comparable"], sa):
            best = b
        if (b["comparable"], bool(b["template"]), sb) > (a["comparable"], bool(a["template"]), sa):
            sign = b
    who = a if a["person_id"] or a["status"] else b
    with db.transaction() as c:
        c.execute("DELETE FROM face_captures WHERE id = ?", (b["id"],))
        c.execute("UPDATE face_captures SET ts = ?, last_ts = ?, seen = ?, person_id = ?, similarity = ?, match_id = ?, "
                  "comparable = ?, score = ?, quality = ?, model = ?, model_version = ?, template = ?, photo = ?, "
                  "bytes = ?, photo_ts = ? WHERE id = ?",
                  (min(a["ts"], b["ts"]), max(a["last_ts"], b["last_ts"]), a["seen"] + b["seen"], who["person_id"],
                   who["similarity"], who["match_id"], sign["comparable"], best["score"], best["quality"], sign["model"],
                   sign["model_version"], sign["template"], best["photo"], best["bytes"],
                   best["photo_ts"] or best["ts"], a["id"]))
    remove_file((b if best is a else a)["photo"])
    return a["id"]


# ---------------------------------------------------------------- juntar as repetidas que já estavam guardadas
_job_lock = threading.Lock()
job: dict = {"running": False, "total": 0, "done": 0, "removed": 0, "error": ""}


def start_merge(where: str, args: tuple, on_end=None) -> bool:
    """Junta em segundo plano as capturas repetidas (mesma pessoa, câmera e período). `where` é texto fixo do código."""
    with _job_lock:
        if job["running"]:
            return False
        job.update(running=True, total=0, done=0, removed=0, error="")

    def run():
        try:
            _merge_repeated(where, args)
        except Exception as e:  # noqa: BLE001 - a tela mostra o motivo
            log.exception("Vision Face: junção das capturas repetidas")
            job["error"] = str(e)[:300] or type(e).__name__
        finally:
            job["running"] = False
            if on_end:
                on_end(dict(job))
    threading.Thread(target=run, name="face-juntar", daemon=True).start()
    return True


def _row_embedding(r: dict, service) -> np.ndarray | None:
    if r["template"] and r["model"] == service.model:
        try:
            return cripto.open_template(r["template"], r["model"])
        except cripto.CryptoError:
            pass
    data = read_photo(r["photo"])
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
    found = service.analyze(img, embed=False, only_best=True) if img is not None else []
    return service.embed(found[0].aligned) if found else None


def _rescore(r: dict):
    """Capturas da 2.0.3 e 2.0.4 têm a nota antiga: recalcula para escolher a melhor foto na mesma régua."""
    if r["photo_ts"] or not (data := read_photo(r["photo"])):
        return
    try:
        h, w = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR).shape[:2]
        # o recorte é quase quadrado; mais estreito ou baixo que isso = a cabeça estava na borda da imagem
        q = json.loads(r["quality"] or "{}")
        q["score"] = round(photo_score(q, min(1.0, 1.15 * min(w, h) / max(w, h)),
                                       int(ajustes.get()["quality"]["min_face_px"])), 3)
    except (KeyError, ValueError, AttributeError):
        return
    db.execute("UPDATE face_captures SET score = ?, quality = ?, photo_ts = ts WHERE id = ?",
               (q["score"], json.dumps(q, ensure_ascii=False), r["id"]))


def _merge_repeated(where: str, args: tuple):
    from .pipeline import pipeline
    from .servico import service

    service.ensure()
    thr, window = ajustes.threshold(service.model), int(ajustes.get()["capture_merge_min"]) * 60
    live = pipeline.live_captures()      # estas o reconhecimento ainda está atualizando
    ids = [r["id"] for r in db.query(f"SELECT id FROM face_captures WHERE {where} ORDER BY camera_id, company_id, ts, id",
                                     args) if r["id"] not in live]
    job["total"] = len(ids)
    groups: list[dict] = []
    place = None
    for cid in ids:
        job["done"] += 1
        r = db.one("SELECT * FROM face_captures WHERE id = ?", (cid,))
        if not r:
            continue
        if place != (r["camera_id"], r["company_id"]):
            place, groups = (r["camera_id"], r["company_id"]), []
        day = f"{datetime.fromtimestamp(r['ts']):%Y%m%d}"
        groups = [g for g in groups if r["ts"] - g["last"] <= window and g["day"] == day]
        _rescore(r)
        emb = _row_embedding(r, service)
        if emb is None:
            continue
        best, best_sim = None, 0.0
        for g in groups:
            if r["ts"] in g["starts"]:   # gravadas no mesmo quadro: são duas pessoas
                continue
            for e, ok in g["embs"]:
                sim = float(e @ emb) - (SAME_MARGIN if ok and r["comparable"] else SAME_MARGIN_LOW)
                if sim >= thr and sim > best_sim:
                    best, best_sim = g, sim
        kept = merge(best["id"], cid) if best else None
        if kept:
            job["removed"] += 1
            best.update(id=kept, last=max(best["last"], r["last_ts"]))
            best["starts"].add(r["ts"])
            best["embs"] = [*best["embs"], (emb, bool(r["comparable"]))][-8:]
        else:
            groups.append({"id": cid, "last": r["last_ts"], "day": day, "starts": {r["ts"]},
                           "embs": [(emb, bool(r["comparable"]))]})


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


# as que o operador já conferiu ficam
LOW_QUALITY = "comparable = 0 AND status = ''"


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
    from .pipeline import pipeline

    pipeline.forget_captures({r["id"] for r in db.query("SELECT id FROM face_captures WHERE person_id = ?", (pid,))})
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
