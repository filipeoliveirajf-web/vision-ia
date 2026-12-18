"""Relatório de capacidade por hardware (D8): junta as medições de ``docs/desempenho`` em ``CAPACIDADE.md``.

Só entra o que foi medido: cada número da tabela vem de um relatório desta pasta (com o link), no computador em que
foi medido. Uma quantidade que nenhuma etapa testada passou do limite aparece como "≥ N" (a capacidade real pode
ser maior; não foi medida). Nada é extrapolado de um computador para outro.

Fontes:
  - ``teste_carga_*.json`` (scripts/teste_carga.py): cada servidor Vision IA, por cenário (gravação, ao vivo,
    analíticos...), com câmeras simuladas ou reais;
  - ``bancada_central_*.json`` (scripts/bancada_central.py): a Central, com servidores simulados.

Uso:
  python scripts/relatorio_capacidade.py            # reescreve docs/desempenho/CAPACIDADE.md
  python scripts/relatorio_capacidade.py --pasta outra/pasta --saida outra/pasta/CAPACIDADE.md
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CENARIOS = {"gravacao": "Só gravação", "ao_vivo_jpeg": "Gravação + mosaico em JPEG", "ao_vivo_direto":
            "Gravação + mosaico em vídeo direto", "analiticos": "Gravação + analíticos", "completo":
            "Gravação + analíticos + mosaico"}
GENERICOS = {"x86_64", "amd64", "AMD64", "i386", "arm64", "aarch64", ""}


def hardware(m: dict) -> tuple[str, bool]:
    """Nome do computador para agrupar as medições, e se o processador foi identificado pelo modelo."""
    proc = str(m.get("processador", "")).strip()
    identificado = proc not in GENERICOS and not proc.startswith(("Intel64 Family", "AMD64 Family"))
    nome = proc if identificado else f"processador não identificado ({proc or '?'})"
    nome += f" · {m.get('nucleos_fisicos', '?')} núcleos físicos / {m.get('nucleos_logicos', '?')} lógicos · {m.get('ram_gb', '?')} GB"
    gpu = m.get("gpu")
    nome += f" · placa de vídeo: {', '.join(gpu)}" if gpu else " · sem placa de vídeo"
    return nome, identificado


def capacidade(resultados: list[dict], chave: str | None = None, valor: str | None = None) -> tuple[int, int, bool]:
    """(maior quantidade dentro do limite, maior quantidade testada, alguma etapa testada passou do limite)."""
    rs = [r for r in resultados if chave is None or r.get(chave) == valor]
    ok = [r["cameras"] for r in rs if r.get("dentro_do_limite")]
    testadas = [r["cameras"] for r in rs]
    acima = any(not r.get("dentro_do_limite") for r in rs)
    return (max(ok) if ok else 0), (max(testadas) if testadas else 0), acima


def fmt_cap(cap: int, acima: bool) -> str:
    if cap == 0:
        return "0 (nem a menor etapa ficou dentro do limite)" if acima else "—"
    return f"{cap}" if acima else f"≥ {cap} (nenhuma etapa testada passou do limite)"


def carregar(pasta: Path) -> tuple[list, list]:
    servidores, centrais = [], []
    for f in sorted(pasta.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not d.get("resultados") or "maquina" not in d:
            continue
        d["_arquivo"] = f.with_suffix(".md").name if f.with_suffix(".md").exists() else f.name
        if f.name.startswith("bancada_central_"):
            centrais.append(d)
        elif f.name.startswith("teste_carga_"):
            servidores.append(d)
    return servidores, centrais


def montar(pasta: Path) -> str:
    servidores, centrais = carregar(pasta)
    grupos: dict[str, dict] = {}
    for d in servidores + centrais:
        nome, ident = hardware(d["maquina"])
        g = grupos.setdefault(nome, {"identificado": ident, "servidor": [], "central": []})
        g["central" if d in centrais else "servidor"].append(d)
    L = ["# Capacidade medida por hardware", "",
         "Gerado por `scripts/relatorio_capacidade.py` a partir dos relatórios desta pasta. **Só entram números "
         "medidos**, no computador em que foram medidos, com o link do relatório de origem. \"≥ N\" quer dizer que "
         "nenhuma etapa testada passou do limite: a capacidade real pode ser maior e não foi medida. Nada aqui vale "
         "para outro computador, outras câmeras ou outra placa de vídeo: para dimensionar uma instalação, rode a "
         "bancada no hardware dela (veja [README.md](README.md)).", ""]
    if not grupos:
        L.append("Nenhuma medição registrada ainda.")
        return "\n".join(L) + "\n"
    for nome, g in grupos.items():
        L += [f"## {nome}", ""]
        if not g["identificado"]:
            L += ["Medições antigas, de antes da identificação do modelo do processador nos relatórios.", ""]
        if g["servidor"]:
            L += ["### Servidor Vision IA (por cenário)", "",
                  "| Data | Origem do vídeo | Aceleração | Cenário | Câmeras dentro do limite | Maior etapa testada | Relatório |",
                  "|---|---|---|---|---|---:|---|"]
            for d in sorted(g["servidor"], key=lambda x: x["data"]):
                cens = list(dict.fromkeys(r["cenario"] for r in d["resultados"]))
                for c in cens:
                    cap, testada, acima = capacidade(d["resultados"], "cenario", c)
                    L.append(f"| {d['data']} | {str(d.get('origem', '')).split(' (')[0]} | {'processador' if d.get('aceleracao') in (None, '', 'none') else d['aceleracao']} | "
                             f"{CENARIOS.get(c, c)} | {fmt_cap(cap, acima)} | {testada} | [{d['_arquivo']}]({d['_arquivo']}) |")
            L.append("")
        if g["central"]:
            L += ["### Central de Infraestrutura (servidores simulados)", "",
                  "| Data | Câmeras por servidor | Eventos por câmera/min | Câmeras dentro do limite | Servidores | "
                  "Central + PostgreSQL (processador) | Atraso dos eventos p95 | Telas p95 | Reconexão de todos | Relatório |",
                  "|---|---:|---:|---|---:|---:|---:|---:|---:|---|"]
            for d in sorted(g["central"], key=lambda x: x["data"]):
                p = d["parametros"]
                cap, _, acima = capacidade(d["resultados"])
                r = max((x for x in d["resultados"] if x.get("dentro_do_limite")), key=lambda x: x["cameras"], default=None)
                if r:
                    u = r["uso"]
                    cpu = round(u.get("central", {}).get("cpu_pct", 0) + u.get("postgres", {}).get("cpu_pct", 0), 1)
                    det = (f"{r['servidores']} | {cpu}% | {r['eventos']['p95_s']} s | {r['telas_p95_ms']} ms")
                else:
                    det = "— | — | — | —"
                rc = (d.get("reconexao") or {}).get("todos_conectados_s")
                L.append(f"| {d['data']} | {p['cameras_por_servidor']} | {p['eventos_por_camera_min']} | {fmt_cap(cap, acima)} | "
                         f"{det} | {'—' if rc is None else str(rc) + ' s'} | [{d['_arquivo']}]({d['_arquivo']}) |")
            L.append("")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Relatório de capacidade por hardware a partir de docs/desempenho")
    ap.add_argument("--pasta", default=str(ROOT / "docs" / "desempenho"))
    ap.add_argument("--saida", default="")
    a = ap.parse_args(argv)
    pasta = Path(a.pasta)
    saida = Path(a.saida) if a.saida else pasta / "CAPACIDADE.md"
    saida.write_text(montar(pasta), encoding="utf-8")
    print(f"relatório: {saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
