"""Proteção dos dados biométricos em repouso (AES-256-GCM com chaves versionadas e rotação).

- Assinaturas faciais (templates) e fotos de referência são cifradas com a chave facial atual.
- As chaves faciais ficam em data/face_keys.json, cada uma cifrada pela chave mestra da instalação
  (data/secret.key, via HKDF). Sem a chave mestra, o banco e as fotos não revelam nada.
- Rotação: cria uma chave nova, recifra todos os templates e fotos e só então apaga as antigas.
- O dado autenticado (AAD) inclui o nome do modelo: um template não pode ser trocado de modelo sem ser
  percebido.

Formato do template cifrado: b"VFT" + versão da chave (2 bytes) + nonce (12) + texto cifrado + tag.
Formato da foto cifrada:     b"VFI" + versão da chave (2 bytes) + nonce (12) + texto cifrado + tag.
"""
from __future__ import annotations

import base64
import json
import secrets
import threading
import time

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .. import config, seguranca

KEYS_FILE = config.DATA_DIR / "face_keys.json"
_lock = threading.RLock()
_keys: dict[int, AESGCM] | None = None
_current = 0
_kek = AESGCM(seguranca._derive(b"vision-face-kek"))


class CryptoError(Exception):
    pass


def _load():
    global _keys, _current
    with _lock:
        if _keys is not None:
            return
        data = {"current": 0, "keys": {}}
        if KEYS_FILE.exists():
            data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
        keys = {}
        for ver, wrapped in data.get("keys", {}).items():
            raw = base64.b64decode(wrapped)
            keys[int(ver)] = AESGCM(_kek.decrypt(raw[:12], raw[12:], b"face-key-" + ver.encode()))
        _keys, _current = keys, int(data.get("current") or 0)
        if not _keys:
            _new_key_locked()


def keys_open_with(master: bytes, keys_file) -> tuple[int, int]:
    """Quantas chaves faciais do arquivo abrem com esta chave mestra (teste de restauração do backup)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _A

    kek = _A(seguranca._derive(b"vision-face-kek", master))
    data = json.loads(keys_file.read_text(encoding="utf-8"))
    ok = 0
    for ver, wrapped in data.get("keys", {}).items():
        raw = base64.b64decode(wrapped)
        try:
            kek.decrypt(raw[:12], raw[12:], b"face-key-" + ver.encode())
            ok += 1
        except Exception:  # noqa: BLE001
            pass
    return ok, len(data.get("keys", {}))


def _save_locked(raw_keys: dict[int, bytes] | None = None):
    data = json.loads(KEYS_FILE.read_text(encoding="utf-8")) if KEYS_FILE.exists() else {"keys": {}}
    if raw_keys:
        for ver, raw in raw_keys.items():
            nonce = secrets.token_bytes(12)
            data["keys"][str(ver)] = base64.b64encode(
                nonce + _kek.encrypt(nonce, raw, b"face-key-" + str(ver).encode())).decode()
    data["keys"] = {v: k for v, k in data["keys"].items() if int(v) in (_keys or {})}
    data["current"] = _current
    data["updated"] = time.time()
    tmp = KEYS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(KEYS_FILE)
    try:
        KEYS_FILE.chmod(0o600)
    except OSError:
        pass


def _new_key_locked() -> int:
    global _current
    assert _keys is not None
    ver = max(_keys, default=0) + 1
    raw = secrets.token_bytes(32)
    _keys[ver] = AESGCM(raw)
    _current = ver
    _save_locked({ver: raw})
    return ver


def current_version() -> int:
    _load()
    return _current


def _seal(tag: bytes, data: bytes, aad: bytes) -> bytes:
    _load()
    with _lock:
        ver, key = _current, _keys[_current]  # type: ignore[index]
    nonce = secrets.token_bytes(12)
    return tag + ver.to_bytes(2, "big") + nonce + key.encrypt(nonce, data, aad)


def _open(tag: bytes, blob: bytes, aad: bytes) -> bytes:
    _load()
    if not blob.startswith(tag):
        raise CryptoError("dado biométrico sem cifragem reconhecida")
    ver = int.from_bytes(blob[3:5], "big")
    key = (_keys or {}).get(ver)
    if key is None:
        raise CryptoError(f"chave facial versão {ver} indisponível")
    try:
        return key.decrypt(blob[5:17], blob[17:], aad)
    except Exception as e:  # noqa: BLE001
        raise CryptoError("dado biométrico corrompido ou chave incorreta") from e


def seal_template(vec: np.ndarray, model: str) -> bytes:
    return _seal(b"VFT", np.asarray(vec, np.float32).tobytes(), b"vf-template|" + model.encode())


def open_template(blob: bytes, model: str) -> np.ndarray:
    if not blob.startswith(b"VFT"):
        # Base anterior à 1.2 (sem cifragem): lida uma vez e recifrada pela migração
        return np.frombuffer(blob, np.float32).copy()
    return np.frombuffer(_open(b"VFT", blob, b"vf-template|" + model.encode()), np.float32).copy()


def seal_image(jpeg: bytes) -> bytes:
    return _seal(b"VFI", jpeg, b"vf-image")


def open_image(blob: bytes) -> bytes:
    if blob[:2] == b"\xff\xd8":  # JPG antigo, ainda sem cifragem
        return blob
    return _open(b"VFI", blob, b"vf-image")


def key_versions() -> list[int]:
    _load()
    return sorted(_keys or {})


def rotate(reencrypt) -> dict:
    """Gera uma chave nova; `reencrypt()` recifra tudo com ela; depois as chaves antigas são apagadas."""
    _load()
    with _lock:
        old = set(_keys or {})
        ver = _new_key_locked()
    counts = reencrypt()
    with _lock:
        for v in old:
            _keys.pop(v, None)  # type: ignore[union-attr]
        _save_locked()
    return {"version": ver, **counts}


def reset_cache():
    """Para testes e restauração de backup: relê as chaves do disco."""
    global _keys, _current, _kek
    with _lock:
        _keys, _current = None, 0
        _kek = AESGCM(seguranca._derive(b"vision-face-kek"))
