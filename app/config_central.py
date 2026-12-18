"""D7: configurações que a Central de Infraestrutura define para todos os servidores (ou para uma instalação).

A Central manda o comando ``config.aplicar`` com a configuração inteira que vale para este servidor e um resumo
(hash). O comando espera na Central enquanto o servidor estiver fora do ar e chega quando ele volta; repetir o
mesmo resumo não faz nada. Só as chaves enviadas mudam: o que a Central não gerencia continua como está aqui.

Chaves aceitas:

* ``backup``: ``ativo``, ``hora`` (HH:MM), ``manter`` (1 a 365) e, opcional, ``senha`` (a pasta de destino é
  de cada servidor e não muda);
* ``exigir_https``: recusa HTTP vindo da rede (quando a porta HTTPS está ativa);
* ``capturas_por_min``: fotos por minuto, por câmera e origem (0 = sem limite).
"""
from __future__ import annotations

import logging
import re
import time

from . import auditoria, config

log = logging.getLogger("vms.config_central")
ESTADO = "central:config"
QUEM = {"username": "Central de Infraestrutura"}
CHAVES = ("backup", "exigir_https", "capturas_por_min")


class ErroConfig(ValueError):
    pass


def estado() -> dict:
    from . import manutencao

    return manutencao._get(ESTADO, {}) or {}


def gerenciadas() -> list[str]:
    """Chaves que a Central gerencia neste servidor (a interface local avisa que a Central pode mudá-las)."""
    return list(estado().get("chaves") or [])


def _validar(chaves: dict) -> dict:
    if not isinstance(chaves, dict):
        raise ErroConfig("configuração inválida")
    out = {}
    for k, v in chaves.items():
        if k not in CHAVES:
            raise ErroConfig(f"configuração desconhecida nesta versão ({config.VERSION}): {k}")
        if k == "backup":
            if not isinstance(v, dict) or not isinstance(v.get("ativo"), bool):
                raise ErroConfig("backup: configuração inválida")
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v.get("hora", ""))):
                raise ErroConfig("backup: horário inválido")
            manter = v.get("manter")
            if not isinstance(manter, int) or isinstance(manter, bool) or not 1 <= manter <= 365:
                raise ErroConfig("backup: quantidade de backups guardados inválida")
            senha = v.get("senha")
            if senha is not None and (not isinstance(senha, str) or len(senha) < 8):
                raise ErroConfig("backup: senha inválida (mínimo 8 caracteres)")
            out[k] = {"ativo": v["ativo"], "hora": v["hora"], "manter": manter, "senha": senha}
        elif k == "exigir_https":
            if not isinstance(v, bool):
                raise ErroConfig("exigir HTTPS: valor inválido")
            out[k] = v
        elif k == "capturas_por_min":
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 600:
                raise ErroConfig("capturas por minuto: valor inválido (0 a 600)")
            out[k] = v
    return out


def aplicar(dados: dict) -> tuple[bool, str, dict]:
    """Comando ``config.aplicar`` da Central -> (ok, detalhe, resultado)."""
    from . import desempenho, manutencao, seguranca, tls

    resumo = str(dados.get("hash") or "")[:80]
    try:
        if not resumo:
            raise ErroConfig("configuração sem resumo")
        atual = estado()
        if atual.get("hash") == resumo:
            return True, "configuração já aplicada", {"hash": resumo, "repetida": True}
        chaves = _validar(dados.get("chaves") or {})
        antes = {}
        if "backup" in chaves:
            b = chaves["backup"]
            cfg = manutencao.backup_settings()
            antes["backup"] = {k: cfg.get(k) for k in ("ativo", "hora", "manter")}
            novo = {**cfg, "ativo": b["ativo"], "hora": b["hora"], "manter": b["manter"]}
            if b["senha"]:
                novo["senha_cifrada"] = seguranca.encrypt(b["senha"])
            manutencao._set(manutencao.BACKUP_KEY, novo)
        if "exigir_https" in chaves:
            antes["exigir_https"] = tls.required()
            tls.set_required(chaves["exigir_https"])
        if "capturas_por_min" in chaves:
            antes["capturas_por_min"] = desempenho.get()["capture_per_min"]
            desempenho.update(capture_per_min=chaves["capturas_por_min"])
        manutencao._set(ESTADO, {"hash": resumo, "chaves": sorted(chaves), "aplicado_em": time.time()})
        sem_senha = {k: ({kk: vv for kk, vv in v.items() if kk != "senha"} | {"senha": bool(v.get("senha"))}
                         if k == "backup" else v) for k, v in chaves.items()}
        auditoria.log_action(QUEM, "configuracao_central", "servidor",
                             {"hash": resumo, "aplicado": sem_senha, "antes": antes})
        return True, "configuração aplicada", {"hash": resumo, "chaves": sorted(chaves)}
    except ErroConfig as e:
        return False, str(e), {"hash": resumo}
    except Exception as e:  # noqa: BLE001 — a resposta chega à Central em vez de derrubar o canal
        log.exception("configuração da Central")
        return False, f"erro neste servidor: {e.__class__.__name__}", {"hash": resumo}
