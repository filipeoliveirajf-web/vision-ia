"""Copia os arquivos de licença das bibliotecas incluídas no instalador."""
import shutil
import sys
from pathlib import Path

site, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
count = 0
for dist in sorted(site.glob("*.dist-info")):
    name = dist.name.rsplit("-", 1)[0]
    files = [p for p in dist.rglob("*") if p.is_file() and any(k in p.name.upper() for k in ("LICEN", "COPYING", "NOTICE"))]
    for f in files:
        dest = out / name / f.relative_to(dist)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        count += 1
print(f"{count} arquivos de licença copiados para {out}")
