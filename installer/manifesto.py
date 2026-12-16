"""Gera o MANIFESTO.txt e o arquivos.sha256 de uma pasta montada (o que vai dentro do instalador).

    python installer/manifesto.py PASTA "Vision IA Servidor" VERSAO [chave=valor ...]

MANIFESTO.txt: versão, commit, data, componentes (Python, FFmpeg, ...), bibliotecas Python com a versão exata e
modelos de IA com o hash. arquivos.sha256: o hash de cada arquivo da pasta (formato do sha256sum), para conferir
uma instalação no suporte (`sha256sum -c` ou o script de conferência do Windows).
Só usa a biblioteca padrão.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from email.parser import Parser
from pathlib import Path

SKIP = {"MANIFESTO.txt", "arquivos.sha256"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def commit() -> str:
    sha = os.environ.get("GITHUB_SHA", "")
    if not sha:
        try:
            sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                                   capture_output=True, text=True).stdout.strip()
            sha += " (com alterações locais)" if dirty else ""
        except (OSError, subprocess.CalledProcessError):
            sha = "desconhecido"
    return sha


def packages(stage: Path) -> list[str]:
    out = []
    for meta in sorted(stage.glob("**/site-packages/*.dist-info/METADATA")):
        m = Parser().parsestr(meta.read_text(encoding="utf-8", errors="replace"), headersonly=True)
        out.append(f"{m['Name']}=={m['Version']}")
    return sorted(out, key=str.lower)


def main() -> int:
    stage, product, version = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    extra = [a.split("=", 1) for a in sys.argv[4:] if "=" in a]
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(int(os.environ.get("SOURCE_DATE_EPOCH", time.time()))))
    files = sorted(p for p in stage.rglob("*") if p.is_file() and p.name not in SKIP)
    hashes = {p: sha256(p) for p in files}
    lines = [f"{product} {version}", "", f"Commit: {commit()}", f"Montado em: {when}", "",
             "Componentes:"]
    lines += [f"  {k}: {v}" for k, v in extra]
    pk = packages(stage)
    if pk:
        lines += ["", f"Bibliotecas Python ({len(pk)}):"] + [f"  {x}" for x in pk]
    models = [p for p in files if p.relative_to(stage).parts[0] == "models"]
    if models:
        lines += ["", "Modelos de IA (SHA-256):"] + [f"  {hashes[p]}  {p.name}" for p in models]
    exes = [p for p in files if p.suffix.lower() == ".exe" and "Lib" not in p.relative_to(stage).parts]
    if exes:
        lines += ["", "Programas (SHA-256):"] + [f"  {hashes[p]}  {p.relative_to(stage).as_posix()}" for p in exes]
    total = sum(p.stat().st_size for p in files)
    lines += ["", f"Arquivos: {len(files)} ({total / 2**20:.0f} MB); o hash de cada um está em arquivos.sha256.", ""]
    (stage / "MANIFESTO.txt").write_text("﻿" + "\r\n".join(lines), encoding="utf-8")
    (stage / "arquivos.sha256").write_text(
        "".join(f"{hashes[p]} *{p.relative_to(stage).as_posix()}\n" for p in files), encoding="utf-8")
    print(f"manifesto: {len(files)} arquivos, {len(pk)} bibliotecas, {len(models)} modelos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
