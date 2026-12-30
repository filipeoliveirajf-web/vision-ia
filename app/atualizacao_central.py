"""D7: atualização mandada pela Central de Infraestrutura (em lotes, com verificação de saúde e reversão).

Comandos recebidos pelo canal da Central:

* ``atualizacao.instalar``: baixa o pacote da Central por HTTPS (conferindo o certificado pela autoridade da
  Central guardada no registro), confere o SHA-256 e, como no envio manual, a assinatura do fornecedor e cada
  arquivo; faz o backup, aplica e reinicia;
* ``atualizacao.verificar``: depois de reiniciar, diz se a versão nova está de pé (versão, banco e serviços
  críticos);
* ``atualizacao.reverter``: volta os arquivos de antes da atualização e reinicia.

O supervisor local continua valendo: se a versão nova cair duas vezes seguidas, ela é revertida sozinha (e a
Central percebe, porque o servidor volta com a versão anterior).
"""
from __future__ import annotations

import hashlib
import logging
import re
import urllib.error
import urllib.request

from . import atualizacao, auditoria, config

log = logging.getLogger("vms.atualizacao_central")
QUEM = {"username": "Central de Infraestrutura"}
ESPERA_REINICIO = 3.0     # segundos entre responder à Central e reiniciar (a resposta precisa sair antes)


class ErroAtualizacao(Exception):
    pass


def _reiniciar() -> None:
    atualizacao.request_restart(ESPERA_REINICIO)


def _baixar(dados: dict) -> bytes:
    from . import agente

    e = agente.estado() or {}
    if not e.get("host") or not e.get("porta_web") or not agente.AC.exists():
        raise ErroAtualizacao("servidor sem os dados do registro na Central")
    caminho = str(dados.get("caminho") or "")
    if not re.fullmatch(r"/api/agente/pacotes/[0-9a-f]{16}", caminho):
        raise ErroAtualizacao("endereço do pacote inválido")
    tamanho = int(dados.get("tamanho") or 0)
    if not 0 < tamanho <= atualizacao.MAX_PACKAGE:
        raise ErroAtualizacao("tamanho do pacote inválido")
    req = urllib.request.Request(agente._url(agente.host_central(e, int(e["porta_web"])), int(e["porta_web"]), caminho),
                                 headers={"X-Pacote-Token": str(dados.get("token") or "")})
    h = hashlib.sha256()
    partes = []
    try:
        with urllib.request.urlopen(req, context=agente._contexto_confiavel(agente.AC.read_bytes()), timeout=60) as r:
            lido = 0
            for parte in iter(lambda: r.read(1 << 20), b""):
                lido += len(parte)
                if lido > tamanho:
                    raise ErroAtualizacao("pacote maior que o anunciado")
                h.update(parte)
                partes.append(parte)
    except urllib.error.HTTPError as ex:
        raise ErroAtualizacao(f"a Central recusou o download do pacote ({ex.code})") from None
    except OSError as ex:
        raise ErroAtualizacao(f"não foi possível baixar o pacote da Central ({ex})") from None
    if h.hexdigest() != str(dados.get("sha256") or "").lower():
        raise ErroAtualizacao("pacote baixado diferente do anunciado (SHA-256)")
    return b"".join(partes)


def instalar(dados: dict) -> tuple[bool, str, dict]:
    from . import api_operacao

    alvo = str(dados.get("versao") or "")
    if alvo == config.VERSION:
        return True, f"já está na versão {alvo}", {"de": config.VERSION, "para": alvo, "ja_atualizado": True}
    try:
        st = atualizacao.state()
        if st.get("status") == "aplicada" and st.get("reinicio_pendente"):
            raise ErroAtualizacao("há uma atualização aplicada aguardando reinício")
        data = _baixar(dados)
        meta = atualizacao.stage(data, by="Central de Infraestrutura")
        if meta["versao"] != alvo:
            atualizacao.discard(meta["id"])
            raise ErroAtualizacao(f"o pacote é da versão {meta['versao']}, não da {alvo}")
        de = config.VERSION
        info = atualizacao.apply(meta["id"], by="Central de Infraestrutura",
                                 backup=lambda nota: api_operacao.make_backup(nota))
    except (ErroAtualizacao, atualizacao.UpdateError) as e:
        auditoria.log_action(QUEM, "atualizacao_central", alvo, {"erro": str(e)}, ok=False)
        return False, str(e), {"para": alvo}
    except Exception as e:  # noqa: BLE001 — a resposta chega à Central em vez de derrubar o canal
        log.exception("atualização pela Central")
        return False, f"erro neste servidor: {e.__class__.__name__}", {"para": alvo}
    auditoria.log_action(QUEM, "atualizacao_central", alvo, {"de": de, "para": alvo, "backup": info.get("backup")})
    _reiniciar()
    return True, f"atualizado de {de} para {alvo}; reiniciando", {"de": de, "para": alvo, "backup": info.get("backup"),
                                                                   "reiniciando": True}


def verificar(dados: dict) -> tuple[bool, str, dict]:
    from . import db, servicos

    alvo = str(dados.get("versao") or "")
    res = {"versao": config.VERSION, "estado": atualizacao.state().get("status")}
    if config.VERSION != alvo:
        return False, f"está na versão {config.VERSION}, não na {alvo}", res
    problemas = []
    try:
        db.one("SELECT 1 AS ok")
    except Exception as e:  # noqa: BLE001
        problemas.append(f"banco de dados: {e.__class__.__name__}")
    for s in servicos.status():
        if s.get("critical") and s.get("state") == "falhou":
            problemas.append(s.get("label") or s.get("name"))
    res["problemas"] = problemas
    if problemas:
        return False, "versão nova com problema: " + ", ".join(problemas), res
    return True, f"versão {alvo} funcionando", res


def reverter(dados: dict) -> tuple[bool, str, dict]:
    ruim = str(dados.get("versao") or "")
    if config.VERSION != ruim:
        return True, f"já está na versão {config.VERSION}", {"versao": config.VERSION, "ja_revertido": True}
    try:
        st = atualizacao.rollback(by="Central de Infraestrutura")
    except atualizacao.UpdateError as e:
        return False, str(e), {"versao": config.VERSION}
    auditoria.log_action(QUEM, "atualizacao_revertida_central", ruim, {"de": ruim, "para": st.get("de")})
    _reiniciar()
    return True, f"revertido para {st.get('de')}; reiniciando", {"de": ruim, "para": st.get("de"), "reiniciando": True}


def executar(tipo: str, dados: dict) -> tuple[bool, str, dict]:
    if tipo == "atualizacao.instalar":
        return instalar(dados)
    if tipo == "atualizacao.verificar":
        return verificar(dados)
    if tipo == "atualizacao.reverter":
        return reverter(dados)
    return False, f"comando desconhecido nesta versão ({config.VERSION})", {}
