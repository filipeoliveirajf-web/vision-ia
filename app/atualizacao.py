"""Atualização offline assinada, com reversão (rollback).

O pacote de atualização (`.vupd`) é um arquivo zip gerado pelo fornecedor (scripts/fornecedor_gerar_atualizacao.py):

    manifest.json     versão, versão mínima, notas, SHA-256 de cada arquivo e lista de arquivos a remover
    assinatura.json   assinatura Ed25519 do manifesto (mesma chave pública da licença, com prefixo próprio)
    payload/...       os arquivos novos

Nada depende de internet. O servidor confere assinatura, versão, caminhos e SHA-256 de **todos** os arquivos antes
de tocar em qualquer coisa. Ao aplicar: faz backup do banco, guarda uma cópia dos arquivos que serão trocados,
troca os arquivos e pede reinício. Se a versão nova não conseguir subir (o supervisor do Windows vê o servidor cair
duas vezes seguidas logo depois da atualização), os arquivos anteriores voltam sozinhos.

Limites honestos: só troca arquivos do programa (app, web, docs, scripts, modelos e os dois iniciadores). Trocar o
Python embutido, o FFmpeg ou os executáveis exige o instalador completo. O banco só recebe acréscimos de
colunas/tabelas (nunca remove), então o programa anterior continua lendo o banco depois de uma reversão; o backup
feito antes da atualização fica disponível para quem quiser voltar também os dados.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from . import config, licenca
from .protocolo import pacote_atualizacao

log = logging.getLogger("vms.atualizacao")

FORMAT = pacote_atualizacao.FORMATO           # formato e conferência comuns com a Central (D7)
SIGN_PREFIX = pacote_atualizacao.PREFIXO
RESTART_CODE = 75                       # código de saída: "reinicie-me" (o supervisor não conta como falha)
ROOT = config.ROOT                      # os testes apontam para uma pasta temporária
UPD_DIR = config.DATA_DIR / "atualizacoes"
MAX_PACKAGE = 800 * 1024 * 1024
MAX_FILES = 5000
CONFIRM_AFTER = 120                     # segundos rodando bem para considerar a atualização confirmada
KEEP_SNAPSHOTS = 3

ALLOWED_DIRS = ("app/", "web/", "docs/", "scripts/", "models/")
ALLOWED_ROOT = ("vision_ia.py", "abrir_vision_ia.py")
ALLOWED_EXT = {".py", ".js", ".css", ".html", ".json", ".md", ".txt", ".png", ".ico", ".svg", ".onnx", ".yaml",
               ".yml", ".ps1", ".cmd", ".woff2"}
_lock = threading.Lock()
restart_requested = False


class UpdateError(Exception):
    pass


# ------------------------------------------------------------------ utilidades
canonical = pacote_atualizacao.canonico


def parse_version(v: str) -> tuple[int, ...]:
    if not isinstance(v, str) or not re.fullmatch(r"\d+(\.\d+){1,3}", v.strip()):
        raise UpdateError(f"Versão inválida: {v!r}")
    return tuple(int(x) for x in v.strip().split("."))


def safe_path(rel: str) -> str:
    """Caminho relativo permitido dentro da instalação, ou erro."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\x00" in rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise UpdateError(f"Caminho não permitido: {rel!r}")
    p = PurePosixPath(rel)
    if any(part in ("..", ".", "") for part in p.parts):
        raise UpdateError(f"Caminho não permitido: {rel!r}")
    s = p.as_posix()
    if s != rel:                       # "app//x.py", "./app/x.py": sempre o caminho já normalizado
        raise UpdateError(f"Caminho não permitido: {rel!r}")
    if not (s in ALLOWED_ROOT or s.startswith(ALLOWED_DIRS)):
        raise UpdateError(f"A atualização não pode alterar '{s}' (só app, web, docs, scripts, models e os iniciadores)")
    if p.suffix.lower() not in ALLOWED_EXT:
        raise UpdateError(f"Tipo de arquivo não permitido em atualização: '{s}'")
    return s


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _public_key():
    return load_pem_public_key(Path(licenca.PUBLIC_KEY_FILE).read_bytes())


def _state_path() -> Path:
    return UPD_DIR / "estado.json"


def state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict):
    UPD_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _state_path())


def history() -> list[dict]:
    try:
        return json.loads((UPD_DIR / "historico.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _log_history(entry: dict):
    UPD_DIR.mkdir(parents=True, exist_ok=True)
    h = [entry] + history()
    (UPD_DIR / "historico.json").write_text(json.dumps(h[:50], ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ conferência do pacote
def inspect(data: bytes, *, allow_older: bool = False) -> dict:
    """Confere o pacote inteiro (assinatura, versões, caminhos, SHA-256) sem alterar nada. Levanta UpdateError."""
    try:
        return _inspect(data, allow_older)
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError):
        raise UpdateError("Pacote corrompido (o arquivo está danificado ou incompleto)") from None


def _inspect(data: bytes, allow_older: bool) -> dict:
    if len(data) > MAX_PACKAGE:
        raise UpdateError("Pacote grande demais")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UpdateError("O arquivo não é um pacote de atualização (zip inválido)") from None
    with z:
        names = z.namelist()
        if "manifest.json" not in names or "assinatura.json" not in names:
            raise UpdateError("Pacote incompleto: faltam manifest.json ou assinatura.json")
        if len(names) > MAX_FILES + 2:
            raise UpdateError("Arquivos demais no pacote")
        try:
            manifest = json.loads(z.read("manifest.json"))
            sig = json.loads(z.read("assinatura.json"))
            raw_sig = base64.b64decode(sig["assinatura"], validate=True)
        except (ValueError, KeyError, TypeError):
            raise UpdateError("Manifesto ou assinatura ilegíveis") from None
        if not isinstance(manifest, dict) or manifest.get("formato") != FORMAT:
            raise UpdateError("Este arquivo não é uma atualização do Vision IA")
        try:
            _public_key().verify(raw_sig, SIGN_PREFIX + canonical(manifest))
        except InvalidSignature:
            raise UpdateError("Assinatura inválida: o pacote foi alterado ou não vem do fornecedor") from None
        if manifest.get("produto") != "Vision IA":
            raise UpdateError("Pacote de outro produto")
        new, cur = parse_version(manifest.get("versao")), parse_version(config.VERSION)
        minimum = parse_version(manifest.get("versao_minima") or "0.1")
        if cur < minimum:
            raise UpdateError(f"Esta atualização exige a versão {manifest['versao_minima']} ou mais nova "
                              f"(instalada: {config.VERSION}). Aplique antes a atualização intermediária.")
        if new <= cur and not (allow_older and new < cur):
            raise UpdateError(f"A versão {manifest['versao']} não é mais nova que a instalada ({config.VERSION})")
        files = manifest.get("arquivos")
        remove = manifest.get("remover") or []
        if not isinstance(files, dict) or not isinstance(remove, list) or not (files or remove):
            raise UpdateError("Manifesto sem arquivos")
        listed = {safe_path(p): h for p, h in files.items()}
        for r in remove:
            safe_path(r)
        payload = {n[len("payload/"):] for n in names if n.startswith("payload/") and not n.endswith("/")}
        if payload != set(listed):
            extra = sorted(payload - set(listed))[:3]
            missing = sorted(set(listed) - payload)[:3]
            raise UpdateError(f"Conteúdo diferente do manifesto (extras: {extra}, faltando: {missing})")
        total = 0
        for rel, want in listed.items():
            body = z.read(f"payload/{rel}")
            total += len(body)
            if not isinstance(want, str) or _sha(body) != want.lower():
                raise UpdateError(f"Arquivo corrompido ou adulterado: {rel}")
        return {"versao": manifest["versao"], "versao_atual": config.VERSION, "versao_minima": manifest.get("versao_minima"),
                "notas": str(manifest.get("notas") or "")[:4000], "criado": manifest.get("criado"),
                "arquivos": len(listed), "removidos": len(remove), "bytes": total,
                "mais_antiga": new < cur, "assinatura": "válida", "sha256_pacote": _sha(data)}


# ------------------------------------------------------------------ pacotes guardados
def stage(data: bytes, by: str = "", allow_older: bool = False) -> dict:
    info = inspect(data, allow_older=allow_older)
    (UPD_DIR / "pendentes").mkdir(parents=True, exist_ok=True)
    pid = f"{int(time.time())}-{info['sha256_pacote'][:10]}"
    (UPD_DIR / "pendentes" / f"{pid}.vupd").write_bytes(data)
    meta = {**info, "id": pid, "enviado_por": by, "enviado_em": time.time()}
    (UPD_DIR / "pendentes" / f"{pid}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    for old in sorted((UPD_DIR / "pendentes").glob("*.vupd"))[:-5]:      # guarda só os 5 últimos
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)
    return meta


def staged() -> list[dict]:
    out = []
    for f in sorted((UPD_DIR / "pendentes").glob("*.json"), reverse=True):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def discard(pid: str):
    if not re.fullmatch(r"[0-9]+-[0-9a-f]{10}", pid):
        raise UpdateError("Identificador inválido")
    for suf in (".vupd", ".json"):
        (UPD_DIR / "pendentes" / f"{pid}{suf}").unlink(missing_ok=True)


# ------------------------------------------------------------------ aplicar e reverter
def _write_atomic(dest: Path, body: bytes):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".vupd-novo")
    tmp.write_bytes(body)
    os.replace(tmp, dest)


def _restore(snap: Path, touched: list[str], created: list[str]):
    for rel in touched:
        src = snap / "anterior" / rel
        if src.exists():
            _write_atomic(ROOT / rel, src.read_bytes())
    for rel in created:
        (ROOT / rel).unlink(missing_ok=True)


def apply(pid: str, by: str = "", backup=None) -> dict:
    """Aplica um pacote guardado. `backup` é uma função que faz o backup do banco e devolve {'name': ...}."""
    if not re.fullmatch(r"[0-9]+-[0-9a-f]{10}", pid):
        raise UpdateError("Identificador inválido")
    pkg = UPD_DIR / "pendentes" / f"{pid}.vupd"
    if not pkg.exists():
        raise UpdateError("Pacote não encontrado (envie novamente)")
    with _lock:
        st = state()
        if st.get("status") == "aplicada" and st.get("reinicio_pendente"):
            raise UpdateError("Há uma atualização aplicada aguardando reinício")
        data = pkg.read_bytes()
        info = inspect(data, allow_older=True)         # confere de novo: o arquivo pode ter sido trocado em disco
        z = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(z.read("manifest.json"))
        files = {safe_path(p): h for p, h in manifest["arquivos"].items()}
        remove = [safe_path(r) for r in (manifest.get("remover") or [])]
        free = shutil.disk_usage(ROOT).free
        if free < info["bytes"] * 3 + 50 * 1024 * 1024:
            raise UpdateError("Pouco espaço em disco para atualizar com segurança")
        bk = None
        if backup:
            try:
                bk = backup(f"antes da atualização para {info['versao']}")["name"]
            except Exception as e:  # noqa: BLE001
                raise UpdateError(f"Não foi possível fazer o backup antes de atualizar: {e}") from None
        snap = UPD_DIR / time.strftime("%Y%m%d-%H%M%S")
        touched, created = [], []
        for rel in list(files) + remove:
            cur = ROOT / rel
            if cur.exists():
                dst = snap / "anterior" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cur, dst)
                touched.append(rel)
            elif rel in files:
                created.append(rel)
        try:
            for rel in files:
                _write_atomic(ROOT / rel, z.read(f"payload/{rel}"))
            for rel in remove:
                (ROOT / rel).unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001
            log.exception("falha ao aplicar a atualização; restaurando")
            _restore(snap, touched, created)
            raise UpdateError(f"Falha ao copiar os arquivos ({e}). Nada foi alterado.") from None
        new_state = {"status": "aplicada", "de": config.VERSION, "para": info["versao"], "aplicada_em": time.time(),
                     "por": by, "snapshot": snap.name, "arquivos_alterados": touched, "arquivos_novos": created,
                     "backup": bk, "confirmada": False, "falhas": 0, "reinicio_pendente": True}
        _save_state(new_state)
        _log_history({"ts": time.time(), "acao": "aplicada", "de": config.VERSION, "para": info["versao"], "por": by,
                      "arquivos": len(files), "backup": bk})
        _prune_snapshots()
        log.warning("atualização %s → %s aplicada por %s (%d arquivos)", config.VERSION, info["versao"], by, len(files))
        return {**info, "backup": bk, "reinicio_pendente": True}


def _prune_snapshots():
    snaps = sorted(p for p in UPD_DIR.iterdir() if p.is_dir() and p.name != "pendentes") if UPD_DIR.exists() else []
    for old in snaps[:-KEEP_SNAPSHOTS]:
        shutil.rmtree(old, ignore_errors=True)


def can_rollback() -> dict | None:
    st = state()
    if st.get("status") in ("aplicada", "confirmada") and st.get("snapshot") and (UPD_DIR / st["snapshot"] / "anterior").exists():
        return st
    return None


def rollback(by: str = "", auto: bool = False) -> dict:
    """Volta os arquivos de antes da última atualização."""
    with _lock:
        st = can_rollback()
        if not st:
            raise UpdateError("Não há atualização para reverter (ou a cópia anterior não existe mais)")
        snap = UPD_DIR / st["snapshot"]
        _restore(snap, st.get("arquivos_alterados", []), st.get("arquivos_novos", []))
        # Arquivos que a atualização removeu e que existiam voltam pelo _restore (estão em arquivos_alterados)
        st.update(status="revertida_automaticamente" if auto else "revertida", revertida_em=time.time(),
                  revertida_por=by or ("supervisor" if auto else ""), reinicio_pendente=True)
        _save_state(st)
        _log_history({"ts": time.time(), "acao": "revertida automaticamente" if auto else "revertida",
                      "de": st.get("para"), "para": st.get("de"), "por": by or "supervisor"})
        log.warning("atualização %s revertida (%s)", st.get("para"), "automática" if auto else by)
        return st


# ------------------------------------------------------------------ confirmação e reversão automática
def confirm():
    """O servidor novo ficou de pé tempo suficiente: a atualização é considerada boa."""
    st = state()
    if st.get("status") == "aplicada" and not st.get("confirmada"):
        st.update(status="confirmada", confirmada=True, confirmada_em=time.time(), reinicio_pendente=False)
        _save_state(st)
        log.info("atualização %s confirmada", st.get("para"))


def worker_started():
    """Chamado ao subir o servidor: limpa o aviso de reinício, avisa de reversão automática e agenda a confirmação."""
    st = state()
    if st.get("reinicio_pendente"):
        st["reinicio_pendente"] = False
        _save_state(st)
    if st.get("status") == "revertida_automaticamente" and not st.get("avisada"):
        st["avisada"] = True
        _save_state(st)
        try:
            from . import events

            events.record(None, "atualizacao_revertida", "Atualização revertida automaticamente",
                          {"versao_com_problema": st.get("para"), "versao_restaurada": st.get("de")})
        except Exception:  # noqa: BLE001
            log.exception("aviso de reversão")
    if st.get("status") == "aplicada" and not st.get("confirmada") and st.get("para") == config.VERSION:
        t = threading.Timer(CONFIRM_AFTER, confirm)
        t.daemon = True
        t.start()


def request_restart(delay: float = 1.5):
    """Encerra o servidor com o código de reinício (o supervisor sobe de novo, sem contar como falha)."""
    global restart_requested
    restart_requested = True

    def go():
        import signal

        try:
            signal.raise_signal(signal.SIGINT)         # desligamento limpo do uvicorn
        except Exception:  # noqa: BLE001
            os._exit(RESTART_CODE)
        time.sleep(25)
        os._exit(RESTART_CODE)                         # não saiu sozinho

    t = threading.Timer(delay, go)
    t.daemon = True
    t.start()
