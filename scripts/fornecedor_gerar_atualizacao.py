#!/usr/bin/env python3
"""FERRAMENTA DO FORNECEDOR: gera um pacote de atualização offline assinado (.vupd).

Não vai no instalador do cliente. A chave privada é a mesma das licenças (nunca vai para o repositório).

    python scripts/fornecedor_gerar_atualizacao.py --chave /pasta/chave_privada.pem --saida VisionIA-1.3.1.vupd \\
        [--versao 1.3.1] [--minima 1.3.0] [--notas "o que mudou"] [--remover app/antigo.py] [--com-modelos]

Sem --versao usa a de app/config.py. O pacote leva os arquivos do programa (app, web, docs, scripts e os dois
iniciadores) com o SHA-256 de cada um. Para mudar o Python embutido, o FFmpeg ou executáveis, gere o instalador completo.
Sem --minima usa config.RUNTIME_DESDE: o pacote não troca o Python nem as bibliotecas, então instalações mais
antigas que o runtime atual (ex.: 1.2.x, com Python 3.12) precisam do instalador completo. Uma --minima menor que
RUNTIME_DESDE é recusada (a não ser com --aceitar-runtime-antigo, para quem conferiu que o código ainda roda lá).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import atualizacao, config  # noqa: E402

EXCLUDE_NAMES = {"licenca_publica.pem", "LICENCIAMENTO_FORNECEDOR.md", "MONTAGEM_E_PUBLICACAO.md", "licencas.py", "fornecedor_gerar_atualizacao.py", "ci_conferir_licenca.py"}


def collect(with_models: bool) -> list[str]:
    out = []
    for top in ("app", "web", "docs", "scripts"):
        for f in sorted((ROOT / top).rglob("*")):
            if (not f.is_file() or "__pycache__" in f.parts or f.name in EXCLUDE_NAMES or f.suffix in (".pyc", ".log")
                    or f.relative_to(ROOT).parts[:2] == ("docs", "historico")):   # histórico de construção: só no repositório
                continue
            out.append(f.relative_to(ROOT).as_posix())
    for name in atualizacao.ALLOWED_ROOT:
        if (ROOT / name).exists():
            out.append(name)
    if with_models:
        out += [f.relative_to(ROOT).as_posix() for f in sorted((ROOT / "models").glob("*")) if f.suffix in (".onnx", ".yaml")]
    ok = []
    for rel in out:
        try:
            ok.append(atualizacao.safe_path(rel))
        except atualizacao.UpdateError:
            print(f"  ignorado (não permitido em atualização): {rel}")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chave", required=True, help="chave_privada.pem do fornecedor")
    ap.add_argument("--saida", required=True)
    ap.add_argument("--versao", default=config.VERSION)
    ap.add_argument("--minima", default=config.RUNTIME_DESDE,
                    help=f"versão mínima instalada para aceitar este pacote (padrão {config.RUNTIME_DESDE}: o runtime atual)")
    ap.add_argument("--aceitar-runtime-antigo", action="store_true",
                    help="permite --minima abaixo de RUNTIME_DESDE (o código precisa rodar no Python/bibliotecas antigos)")
    ap.add_argument("--notas", default="")
    ap.add_argument("--remover", action="append", default=[], help="arquivo a remover (pode repetir)")
    ap.add_argument("--com-modelos", action="store_true")
    a = ap.parse_args()
    atualizacao.parse_version(a.versao)
    if atualizacao.parse_version(a.minima) < atualizacao.parse_version(config.RUNTIME_DESDE) and not a.aceitar_runtime_antigo:
        sys.exit(f"--minima {a.minima} é anterior ao runtime atual ({config.RUNTIME_DESDE}: Python e bibliotecas novos). "
                 "Essas instalações precisam do instalador completo. Use --aceitar-runtime-antigo só se tiver conferido.")
    key = serialization.load_pem_private_key(Path(a.chave).read_bytes(), password=None)
    files = collect(a.com_modelos)
    manifest = {"formato": atualizacao.FORMAT, "produto": "Vision IA", "versao": a.versao, "versao_minima": a.minima,
                "criado": time.strftime("%Y-%m-%dT%H:%M:%S"), "notas": a.notas,
                "arquivos": {rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() for rel in files},
                "remover": [atualizacao.safe_path(r) for r in a.remover]}
    sig = base64.b64encode(key.sign(atualizacao.SIGN_PREFIX + atualizacao.canonical(manifest))).decode()
    with zipfile.ZipFile(a.saida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("assinatura.json", json.dumps({"algoritmo": "ed25519", "assinatura": sig}))
        for rel in files:
            z.write(ROOT / rel, f"payload/{rel}")
    size = Path(a.saida).stat().st_size
    print(f"Pacote {a.saida}: versão {a.versao}, {len(files)} arquivo(s), {size // 1024} KB")
    print("SHA-256 do pacote:", hashlib.sha256(Path(a.saida).read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
