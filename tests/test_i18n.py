"""Idiomas da interface (português, inglês e espanhol): dicionários bem formados e telas principais traduzidas."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("en", "es")


def _dicionario(lang: str) -> tuple[dict[str, str], dict[str, str]]:
    txt = (ROOT / "web" / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
    corpo = txt[txt.index("I18N.add(") + len("I18N.add("):]
    dec = json.JSONDecoder()
    textos, fim = dec.raw_decode(corpo)
    resto = corpo[fim:].lstrip().lstrip(",").lstrip()
    modelos, _ = dec.raw_decode(resto)
    return textos, modelos


def _titulos_dos_modulos() -> list[str]:
    js = (ROOT / "web" / "shell.js").read_text(encoding="utf-8")
    bloco = js[js.index("const MODULES = {"):js.index("const ALIASES")]
    return re.findall(r'title: "([^"]+)"', bloco)


@pytest.mark.parametrize("lang", LANGS)
def test_dicionario_bem_formado(lang):
    textos, modelos = _dicionario(lang)
    assert len(textos) > 2000 and len(modelos) > 300
    for k, v in textos.items():
        assert v.strip() and v != k, k
        assert "{0}" not in k, f"texto com marcador fora dos modelos: {k}"
    for k, v in modelos.items():
        assert re.search(r"\{\d+\}", k), k
        # a tradução nunca usa um valor que o texto original não tem
        assert set(re.findall(r"\{\d+\}", v)) <= set(re.findall(r"\{\d+\}", k)), (k, v)


@pytest.mark.parametrize("lang", LANGS)
def test_menu_entrada_e_operador_traduzidos(lang):
    textos, _ = _dicionario(lang)
    obrigatorios = set(_titulos_dos_modulos()) | {
        "Usuário", "Senha", "Entrar", "Esqueci minha senha", "Manter conectado neste computador",
        "Monitoramento", "Inteligência", "Câmeras", "Administração", "Suporte", "Fluxo e circulação",
        "Usuários e auditoria", "Minha conta", "Sair",
        # reconhecimento facial: abas e avisos principais
        "Visão geral", "Revisão", "Histórico", "Pessoas", "Coleções", "Verificação e busca",
        "Toda correspondência passa por revisão humana; o sistema não toma nenhuma medida automática.",
    }
    # palavras iguais nos dois idiomas não precisam estar no dicionário
    iguais = {"LGPD", "Cancelar", "Central"}
    if lang == "es":   # escritas igual em espanhol
        iguais |= {"Clientes", "Eventos", "Mapa de calor", "Marcadores", "Placas", "Servidor"}
    faltam = sorted(t for t in obrigatorios - iguais if t not in textos)
    assert not faltam, faltam


def test_paginas_carregam_os_idiomas():
    for pagina in ("web/index.html", "central/web/index.html", "web/central-entrar.html"):
        html = (ROOT / pagina).read_text(encoding="utf-8")
        assert '<script src="/static/i18n.js"></script>' in html, pagina
        assert html.index("/static/i18n.js") < html.index("</head>"), pagina   # antes das telas
    assert "data-lang-select" in (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "data-lang-select" in (ROOT / "central/web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/i18n.js").read_text(encoding="utf-8")
    assert all(f'{l}: "' in js for l in ("pt", "en", "es"))
    # datas e números seguem o idioma escolhido, não mais "pt-BR" fixo
    for f in list((ROOT / "web").glob("*.js")) + [ROOT / "central/web/central.js"]:
        if f.name == "i18n.js":
            continue
        assert not re.search(r"""toLocale\w*\(\s*["']pt-BR""", f.read_text(encoding="utf-8")), f.name


def test_perguntas_usam_as_janelas_do_programa():
    """As caixas do navegador mostram o endereço do servidor no alto ("127.0.0.1:37080 diz")."""
    for f in list((ROOT / "web").glob("*.js")) + [ROOT / "central/web/central.js"]:
        codigo = re.sub(r"//.*", "", f.read_text(encoding="utf-8"))
        assert not re.search(r"(?<![\w.])(window\.)?(confirm|prompt|alert)\(", codigo), f.name
    for pagina, tela in (("web/index.html", "/static/app.js"), ("central/web/index.html", "/central/central.js")):
        html = (ROOT / pagina).read_text(encoding="utf-8")
        assert 0 < html.index("/static/dialogo.js") < html.index(tela), pagina
    assert "web/dialogo.js" in (ROOT / "installer/build_central.sh").read_text(encoding="utf-8")


def test_instalador_da_central_leva_os_idiomas():
    assert "web/i18n.js web/i18n" in (ROOT / "installer/build_central.sh").read_text(encoding="utf-8")
