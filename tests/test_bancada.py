"""D8: bancada de carga e relatório de capacidade por hardware.

* relatório de capacidade: agrupa por computador, só números medidos, "≥ N" quando nenhuma etapa passou do limite,
  "0" quando nem a menor ficou dentro, link para o relatório de origem;
* bancada da Central de verdade (processo próprio, PostgreSQL próprio) com 66 servidores simulados pelo protocolo
  real: passa do antigo limite de 60 conexões, nenhum evento se perde, a configuração chega a todos e todos voltam
  depois da queda em massa.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _script(nome: str):
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(f"bancada_{nome}", ROOT / "scripts" / f"{nome}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MAQ = {"sistema": "Windows 11", "processador": "AMD Ryzen 7 5700G", "nucleos_logicos": 16, "nucleos_fisicos": 8,
       "ram_gb": 31.9, "python": "3.13.1", "gpu": ["NVIDIA GeForce RTX 3060"]}


def test_relatorio_de_capacidade_por_hardware(tmp_path):
    rel = _script("relatorio_capacidade")
    carga = {"data": "2026-12-20 10:00", "maquina": MAQ, "aceleracao": "cuda", "origem": "reais (cameras.txt)",
             "resultados": [
                 {"cameras": 32, "cenario": "gravacao", "dentro_do_limite": True},
                 {"cameras": 64, "cenario": "gravacao", "dentro_do_limite": True},
                 {"cameras": 32, "cenario": "analiticos", "dentro_do_limite": True},
                 {"cameras": 64, "cenario": "analiticos", "dentro_do_limite": False, "motivo": "processador"},
                 {"cameras": 32, "cenario": "completo", "dentro_do_limite": False}]}
    (tmp_path / "teste_carga_20261220_1000_loja.json").write_text(json.dumps(carga))
    (tmp_path / "teste_carga_20261220_1000_loja.md").write_text("# x")
    central = {"data": "2026-12-20 11:00", "maquina": {**MAQ, "processador": "x86_64", "gpu": None},
               "parametros": {"cameras_por_servidor": 16, "eventos_por_camera_min": 2.0},
               "reconexao": {"todos_conectados_s": 1.5},
               "resultados": [{"cameras": 256, "servidores": 16, "dentro_do_limite": True,
                               "uso": {"central": {"cpu_pct": 3.0}, "postgres": {"cpu_pct": 1.5}},
                               "eventos": {"p95_s": 0.3}, "telas_p95_ms": 40}]}
    (tmp_path / "bancada_central_20261220_1100.json").write_text(json.dumps(central))
    (tmp_path / "teste_estabilidade_x.json").write_text(json.dumps({"maquina": MAQ}))   # outro tipo: fora da tabela
    (tmp_path / "quebrado.json").write_text("{")
    assert rel.main(["--pasta", str(tmp_path)]) == 0
    md = (tmp_path / "CAPACIDADE.md").read_text(encoding="utf-8")
    assert "## AMD Ryzen 7 5700G · 8 núcleos físicos / 16 lógicos · 31.9 GB · placa de vídeo: NVIDIA GeForce RTX 3060" in md
    linhas = md.splitlines()
    grav = next(x for x in linhas if "Só gravação" in x)
    assert "≥ 64 (nenhuma etapa testada passou do limite)" in grav and "| cuda |" in grav and "| reais |" in grav
    assert "[teste_carga_20261220_1000_loja.md](teste_carga_20261220_1000_loja.md)" in grav
    assert "| 32 | 64 |" in next(x for x in linhas if "Gravação + analíticos |" in x)
    assert "0 (nem a menor etapa ficou dentro do limite)" in next(x for x in linhas if "analíticos + mosaico" in x)
    # a Central medida noutro computador (processador não identificado, sem placa) fica num grupo à parte
    assert "## processador não identificado (x86_64)" in md and "Medições antigas" in md
    cen = next(x for x in linhas if "bancada_central_20261220_1100" in x)
    assert "≥ 256" in cen and "| 16 | 4.5% | 0.3 s | 40 ms | 1.5 s |" in cen
    assert "estabilidade" not in md
    # pasta vazia: diz que não há medição, sem inventar
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    assert "Nenhuma medição registrada ainda." in rel.montar(vazia)


def test_bancada_da_central_passa_de_60_servidores(tmp_path):
    banc = _script("bancada_central")
    if not banc.PostgresBancada._achar(""):
        if os.environ.get("VISIONIA_EXIGIR_PG") == "1":
            pytest.fail("PostgreSQL (initdb) não encontrado")
        pytest.skip("PostgreSQL não instalado neste computador")
    d = banc.rodar(banc.argparse.Namespace(
        etapas="66", cameras_por_servidor=1, servidores_por_instalacao=8, eventos_por_camera_min=30.0,
        intervalo_metricas=5.0, aquecimento=2, medicao=6, rajada=3, limite_atraso=5.0, limite_api_ms=3000,
        limite_cpu=400, prazo_conexao=90, prazo_rajada=60, prazo_config=60, testar_tudo=False, sem_reconexao=False,
        banco="", pg_bin="", saida=str(tmp_path), nome="teste"))
    r = d["resultados"][0]
    assert (r["servidores"], r["conectados"]) == (66, 66), r          # antes da D8: só 60 conectavam
    assert r["dentro_do_limite"], r["motivo"]
    assert r["eventos"]["gravados"] == r["eventos"]["enviados_medicao"] > 0
    assert r["rajada"]["eventos"] == 66 * 3 and r["rajada"]["gravados_em_s"] is not None
    assert r["config_todos_s"] is not None
    assert d["reconexao"]["todos_conectados_s"] is not None and d["reconexao"]["filas_vazias_s"] is not None
    # reenvio depois da queda em massa não duplica: gravados == gerados
    assert d["totais"]["eventos_gravados"] == d["totais"]["eventos_gerados"]
    assert d["maior_dentro_do_limite"] == 66
    md = next(tmp_path.glob("bancada_central_*_teste.md")).read_text(encoding="utf-8")
    assert "| 66 | 66/66 |" in md and "Maior etapa dentro do limite:** 66 câmeras" in md
    assert json.loads(next(tmp_path.glob("bancada_central_*_teste.json")).read_text())["maquina"]["processador"]
