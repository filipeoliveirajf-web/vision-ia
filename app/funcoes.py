"""Funções deste servidor (D3): o que ele faz numa instalação com vários servidores.

Um servidor completo (o padrão, como sempre foi) tem todas. Numa instalação maior, cada máquina pode ter só parte:

* ``video``    — câmeras: ao vivo, decodificação, analíticos e eventos (sem ela, nenhuma câmera é aberta);
* ``gravacao`` — grava as câmeras em disco (precisa de ``video``); sem ela, as câmeras ficam só ao vivo;
* ``ia``       — roda a IA neste computador (processo de IA local, placas de vídeo daqui);
* ``ia_rede``  — atende a IA de outros servidores pela rede (precisa de ``ia``; porta própria, TLS com os
  certificados da Central e só para servidores autorizados aqui).

E um endereço opcional de **IA remota**: as câmeras deste servidor usam a IA de outro servidor (com ``ia_rede``)
em vez da própria. Se a IA remota cair, o ao vivo, a gravação e os eventos continuam; só as análises daquele
momento são puladas, como já acontece quando o processo de IA local reinicia.

Onde fica: no banco (``settings``), com o valor inicial vindo da instalação (``VMS_FUNCOES``, ``VMS_IA_REMOTA``,
``VMS_IA_PORTA`` no vision-ia.env). Se a instalação mudar esse valor (reinstalação com outros componentes), ele
vale de novo. Mudanças valem ao reiniciar o servidor: quem muda pela tela recebe o botão de reiniciar.
"""
from __future__ import annotations

import os
import re
import threading

from . import db

EDITAVEIS = ("video", "gravacao", "ia", "ia_rede")
PADRAO = ("video", "gravacao", "ia")
NOMES = {"video": "Vídeo (câmeras, ao vivo e analíticos)", "gravacao": "Gravação", "ia": "IA neste computador",
         "ia_rede": "Atender a IA de outros servidores"}
PORTA_IA_PADRAO = 37510
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,253}$|^\[[0-9A-Fa-f:.]{2,45}\]$")

_lock = threading.Lock()
_em_uso: dict | None = None      # o que vale desde que o servidor subiu (mudanças só ao reiniciar)


def _setting(key: str) -> str | None:
    r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return r["value"] if r else None


def _put(key: str, value: str):
    db.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (key, value))


def _lista(texto: str) -> list[str]:
    itens = [x.strip().lower() for x in re.split(r"[,; ]+", texto or "") if x.strip()]
    return [x for x in EDITAVEIS if x in itens]


def separar_endereco(texto: str, porta_padrao: int = PORTA_IA_PADRAO) -> tuple[str, int]:
    """'10.0.0.5', '10.0.0.5:37510', 'ia01.local:4000' ou '[::1]:37510' -> (host, porta). ValueError se inválido."""
    t = (texto or "").strip()
    if not t:
        raise ValueError("endereço vazio")
    if t.startswith("["):
        fim = t.find("]")
        if fim < 0:
            raise ValueError("endereço IPv6 sem ']'")
        host, resto = t[:fim + 1], t[fim + 1:]
        porta = resto[1:] if resto.startswith(":") else ""
    elif t.count(":") == 1:
        host, porta = t.split(":")
    else:
        host, porta = t, ""
    if not _HOST.match(host):
        raise ValueError(f"endereço inválido: {host}")
    p = int(porta) if porta else porta_padrao
    if not 1 <= p <= 65535:
        raise ValueError(f"porta inválida: {porta}")
    return host.strip("[]"), p


def validar(ativas: list[str], ia_remota: str, porta: int) -> list[str]:
    """Erros da combinação (vazio = pode salvar)."""
    erros = []
    a = set(ativas)
    if not a & {"video", "ia_rede"}:
        erros.append("O servidor precisa ter vídeo ou atender a IA de outros servidores (senão não faz nada).")
    if "gravacao" in a and "video" not in a:
        erros.append("Gravação precisa da função de vídeo.")
    if "ia_rede" in a and "ia" not in a:
        erros.append("Para atender a IA de outros servidores, este computador precisa ter a função de IA.")
    if ia_remota:
        try:
            separar_endereco(ia_remota)
        except ValueError as e:
            erros.append(f"IA remota: {e}.")
        if "video" not in a:
            erros.append("IA remota só faz sentido com a função de vídeo (são as câmeras daqui que a usam).")
        if "ia_rede" in a:
            erros.append("Um servidor que usa IA remota não pode atender a IA de outros (evita cadeias e voltas).")
    if not 1024 <= int(porta) <= 65535:
        erros.append("Porta da IA pela rede deve ficar entre 1024 e 65535.")
    return erros


def _do_ambiente() -> dict:
    env = os.environ.get("VMS_FUNCOES", "")
    return {"ativas": _lista(env) if env.strip() else list(PADRAO), "ia_remota": os.environ.get("VMS_IA_REMOTA", "").strip(),
            "porta": int(os.environ.get("VMS_IA_PORTA", "") or PORTA_IA_PADRAO)}


def _semente() -> str:
    return "|".join((os.environ.get("VMS_FUNCOES", ""), os.environ.get("VMS_IA_REMOTA", ""),
                     os.environ.get("VMS_IA_PORTA", "")))


def salvas() -> dict:
    """Configuração guardada (a que vale no próximo início). Instalação nova ou alterada: a do vision-ia.env."""
    semente = _semente()
    if _setting("funcoes:ativas") is None or _setting("funcoes:semente") != semente:
        amb = _do_ambiente()
        if not validar(amb["ativas"], amb["ia_remota"], amb["porta"]):
            _gravar(amb)
        _put("funcoes:semente", semente)
    ativas = _lista(_setting("funcoes:ativas") or "")
    try:
        porta = int(_setting("funcoes:porta") or PORTA_IA_PADRAO)
    except ValueError:
        porta = PORTA_IA_PADRAO
    cfg = {"ativas": ativas, "ia_remota": (_setting("funcoes:ia_remota") or "").strip(), "porta": porta}
    if validar(cfg["ativas"], cfg["ia_remota"], cfg["porta"]):   # banco mexido à mão: volta ao servidor completo
        cfg = {"ativas": list(PADRAO), "ia_remota": "", "porta": PORTA_IA_PADRAO}
    return cfg


def _gravar(cfg: dict):
    _put("funcoes:ativas", ",".join(cfg["ativas"]))
    _put("funcoes:ia_remota", cfg["ia_remota"])
    _put("funcoes:porta", str(int(cfg["porta"])))


def salvar(ativas: list[str], ia_remota: str = "", porta: int = PORTA_IA_PADRAO) -> dict:
    ativas = _lista(",".join(ativas))
    ia_remota = (ia_remota or "").strip()
    erros = validar(ativas, ia_remota, porta)
    if erros:
        raise ValueError(" ".join(erros))
    _gravar({"ativas": ativas, "ia_remota": ia_remota, "porta": int(porta)})
    return salvas()


def carregar() -> dict:
    """Lido uma vez ao subir o servidor: é o que vale até o próximo reinício."""
    global _em_uso
    with _lock:
        _em_uso = salvas()
        return dict(_em_uso)


def atuais() -> dict:
    global _em_uso
    with _lock:
        if _em_uso is None:
            try:
                _em_uso = salvas()
            except Exception:  # noqa: BLE001 - banco ainda não aberto (testes de unidade, ferramentas)
                return {"ativas": list(PADRAO), "ia_remota": "", "porta": PORTA_IA_PADRAO}
        return dict(_em_uso)


def esquecer():
    """Só para os testes: relê a configuração no próximo uso."""
    global _em_uso
    with _lock:
        _em_uso = None


def tem(funcao: str) -> bool:
    return funcao in atuais()["ativas"]


def ia_remota() -> tuple[str, int] | None:
    """(host, porta) da IA remota que as câmeras daqui usam, ou None (IA local ou nenhuma)."""
    end = atuais()["ia_remota"]
    if not end:
        return None
    try:
        return separar_endereco(end)
    except ValueError:
        return None


def ia_das_cameras() -> str:
    """De onde vem a IA das câmeras: 'remota', 'local' ou 'nenhuma'."""
    if ia_remota() is not None:
        return "remota"
    return "local" if tem("ia") else "nenhuma"


def lista_para_central(registrado: bool) -> list[str]:
    """Funções reais deste servidor como a Central mostra (o banco local sempre existe)."""
    a = atuais()["ativas"]
    out = [f for f in ("video", "gravacao", "ia", "ia_rede") if f in a]
    if "gravacao" in a:
        out.append("armazenamento")
    if "video" in a:
        out.append("gateway")    # painel e API para o Cliente e os navegadores
    if ia_remota() is not None:
        out.append("ia_remota")
    out.append("banco")
    if registrado:
        out.append("agente")
    return out


def situacao() -> dict:
    em_uso = atuais()
    try:
        guardadas = salvas()
    except Exception:  # noqa: BLE001
        guardadas = em_uso
    return {"em_uso": em_uso, "salvas": guardadas, "reiniciar": guardadas != em_uso,
            "ia_das_cameras": ia_das_cameras(), "nomes": NOMES, "porta_padrao": PORTA_IA_PADRAO}
