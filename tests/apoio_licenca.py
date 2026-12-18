"""Apoio aos testes da D5: licença de central (como o Gerador emite) e cotas (como a Central assina)."""
from __future__ import annotations

import time
import uuid

from app.protocolo import cadeia_licenca as cadeia


def licenca_central(chave_fornecedor, chave_central, cameras=20, cameras_ia=10, servidores=3, usuarios=30,
                    tolerancia=30, venc="2099-12-31", modulos=None, **extra) -> dict:
    pub = cadeia.chave_publica_crua(chave_central)
    dados = {"tipo": "central", "id": "LCC-" + uuid.uuid4().hex[:10].upper(), "central": cadeia.id_central(pub),
             "chave_central": cadeia.codigo_central(pub)[5:],
             "cliente": {"nome": "Cliente Fictício de Teste", "documento": ""}, "plano": "Teste",
             "modulos": modulos or {"CORE": {"vencimento": venc}, "LPR": {"vencimento": venc},
                                    "FACE": {"vencimento": venc, "max_cameras": 4}},
             "max_cameras": cameras, "max_cameras_ia": cameras_ia, "max_usuarios": usuarios, "max_empresas": 1,
             "max_servidores": servidores, "tolerancia_dias": tolerancia, "vencimento": venc,
             "emitida": "2026-12-01 10:00", "observacoes": "", **extra}
    return cadeia.assinar(dados, chave_fornecedor, cadeia.FORMATO_CENTRAL)


def cota(chave_central, lic: dict, servidor: str, instalacao: str, seq=1, cameras=8, cameras_ia=4, usuarios=30,
         valida_ate=None, modulos=None, **extra) -> dict:
    ld = lic["dados"]
    dados = {"tipo": "cota", "id": str(uuid.uuid4()), "seq": seq, "licenca": ld["id"], "central": ld["central"],
             "servidor": servidor, "instalacao": instalacao, "max_cameras": cameras, "max_cameras_ia": cameras_ia,
             "max_usuarios": usuarios, "max_empresas": 1, "vencimento": ld["vencimento"],
             "modulos": modulos or {m: {k: v for k, v in i.items() if k != "max_cameras"} | (
                 {"max_cameras": 2} if m == "FACE" else {}) for m, i in ld["modulos"].items()},
             "emitida": time.time(), "valida_ate": valida_ate or time.time() + 30 * 86400, **extra}
    return cadeia.assinar(dados, chave_central, cadeia.FORMATO_COTA)
