"""D7: configurações dos servidores definidas na Central.

Um padrão para todos os servidores e, se preciso, ajustes por instalação (a instalação substitui a chave inteira).
Cada servidor recebe a configuração que vale para ele pelo comando ``config.aplicar``; servidor fora do ar recebe
quando voltar (o comando fica guardado). A vigia da Central manda de novo a quem ainda não tem a configuração
atual (servidor novo, configuração mudada); depois de uma recusa do servidor, só um "Reenviar" manda outra vez.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid

from .banco import jsonb

log = logging.getLogger("central.configuracoes")
GLOBAL = "global"
CHAVES = ("backup", "exigir_https", "capturas_por_min")
TIPO = "config.aplicar"


class ErroConfig(ValueError):
    pass


class Configuracoes:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ o que está definido
    def _escopos(self) -> dict[str, dict]:
        return {r["escopo"]: dict(r) for r in self.banco.todos("SELECT escopo, dados, alterado, alterado_por "
                                                                   "FROM config_servidores")}

    @staticmethod
    def efetiva(escopos: dict[str, dict], instalacao: str) -> dict:
        g = (escopos.get(GLOBAL) or {}).get("dados") or {}
        i = (escopos.get(str(instalacao)) or {}).get("dados") or {}
        return {k: (i[k] if k in i else g[k]) for k in CHAVES if k in i or k in g}

    @staticmethod
    def resumo(efetiva: dict) -> str:
        if not efetiva:
            return ""
        return hashlib.sha256(json.dumps(efetiva, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]

    def _validar(self, body: dict, anterior: dict) -> dict:
        out = {}
        b = body.get("backup")
        if b is not None:
            if not isinstance(b.get("ativo"), bool):
                raise ErroConfig("Backup: informe se fica ligado")
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(b.get("hora", ""))):
                raise ErroConfig("Backup: horário inválido")
            manter = b.get("manter")
            if not isinstance(manter, int) or isinstance(manter, bool) or not 1 <= manter <= 365:
                raise ErroConfig("Backup: guarde de 1 a 365 backups")
            senha = b.get("senha")
            cifrada = ((anterior.get("backup") or {}).get("senha_cifrada") or "") if senha is None else ""
            if senha:
                if len(senha) < 12:
                    raise ErroConfig("A senha do backup dos servidores precisa de pelo menos 12 caracteres")
                cifrada = self.central.seguranca.cifrar(senha)
            out["backup"] = {"ativo": b["ativo"], "hora": b["hora"], "manter": manter, "senha_cifrada": cifrada}
        h = body.get("exigir_https")
        if h is not None:
            if not isinstance(h, bool):
                raise ErroConfig("Exigir HTTPS: valor inválido")
            out["exigir_https"] = h
        c = body.get("capturas_por_min")
        if c is not None:
            if not isinstance(c, int) or isinstance(c, bool) or not 0 <= c <= 600:
                raise ErroConfig("Capturas por minuto: de 0 (sem limite) a 600")
            out["capturas_por_min"] = c
        return out

    def salvar(self, escopo: str, body: dict, usuario: str) -> dict:
        if escopo != GLOBAL:
            try:
                escopo = str(uuid.UUID(escopo))
            except ValueError:
                raise ErroConfig("Instalação inválida") from None
            if not self.banco.um("SELECT 1 FROM instalacoes WHERE uid = %s", (escopo,)):
                raise ErroConfig("Instalação não encontrada")
        anterior = (self._escopos().get(escopo) or {}).get("dados") or {}
        dados = self._validar(body, anterior)
        if dados:
            self.banco.executar(
                "INSERT INTO config_servidores (escopo, dados, alterado, alterado_por) VALUES (%s,%s,now(),%s) "
                "ON CONFLICT (escopo) DO UPDATE SET dados = excluded.dados, alterado = now(), "
                "alterado_por = excluded.alterado_por", (escopo, jsonb(dados), usuario))
        else:
            self.banco.executar("DELETE FROM config_servidores WHERE escopo = %s", (escopo,))
        enviados = self.sincronizar(usuario=usuario)
        return {"escopo": escopo, "chaves": sorted(dados), "enviados": enviados}

    # ------------------------------------------------------------------ envio aos servidores
    def sincronizar(self, uid: str | None = None, usuario: str = "") -> int:
        """Manda a configuração atual a quem ainda não a tem (e não a recusou). Devolve quantos comandos criou."""
        with self._lock:
            escopos = self._escopos()
            sql = ("SELECT s.uid, s.instalacao_uid, a.hash_enviado, a.hash_aplicado FROM servidores s "
                   "LEFT JOIN config_aplicada a ON a.servidor_uid = s.uid WHERE NOT s.revogado")
            args: tuple = ()
            if uid:
                sql += " AND s.uid = %s"
                args = (uid,)
            n = 0
            for s in self.banco.todos(sql, args):
                ef = self.efetiva(escopos, str(s["instalacao_uid"]))
                h = self.resumo(ef)
                if not h or h in (s["hash_aplicado"], s["hash_enviado"]):
                    continue
                suid = str(s["uid"])
                self.banco.executar("UPDATE comandos SET concluido_em = now(), ok = FALSE, "
                                    "detalhe = 'substituído por uma configuração mais nova' WHERE servidor_uid = %s "
                                    "AND tipo = %s AND concluido_em IS NULL", (suid, TIPO))
                cid = self.central.criar_comando(suid, TIPO, {"hash": h, "chaves": ef},
                                                 usuario or "Central (configuração)")
                self.banco.executar(
                    "INSERT INTO config_aplicada (servidor_uid, hash_enviado, cmd, enviado, erro) "
                    "VALUES (%s,%s,%s,now(),'') ON CONFLICT (servidor_uid) DO UPDATE SET "
                    "hash_enviado = excluded.hash_enviado, cmd = excluded.cmd, enviado = now(), erro = ''",
                    (suid, h, cid))
                n += 1
            return n

    def reenviar(self, uid: str, usuario: str) -> int:
        self.banco.executar("UPDATE config_aplicada SET hash_enviado = '' WHERE servidor_uid = %s", (uid,))
        return self.sincronizar(uid, usuario)

    def para_envio(self, tipo: str, dados: dict) -> dict:
        """A senha do backup fica cifrada no banco da Central; só é aberta na hora de enviar pelo canal mTLS."""
        if tipo != TIPO:
            return dados
        b = (dados.get("chaves") or {}).get("backup")
        if not b:
            return dados
        b = dict(b)
        cifrada = b.pop("senha_cifrada", "")
        b["senha"] = (self.central.seguranca.decifrar(cifrada) or None) if cifrada else None
        return {**dados, "chaves": {**dados["chaves"], "backup": b}}

    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str, resultado: dict) -> None:
        r = self.banco.um("SELECT tipo, dados FROM comandos WHERE id = %s", (cid,))
        if not r or r["tipo"] != TIPO:
            return
        h = (r["dados"] or {}).get("hash", "")
        if ok and resultado.get("hash") == h:
            self.banco.executar("UPDATE config_aplicada SET hash_aplicado = %s, aplicado_em = now(), erro = '' "
                                "WHERE servidor_uid = %s", (h, uid))
        elif not ok:
            self.banco.executar("UPDATE config_aplicada SET erro = %s WHERE servidor_uid = %s AND cmd = %s",
                                (detalhe[:300] or "recusada pelo servidor", uid, cid))

    def vigiar(self) -> int:
        return self.sincronizar()

    # ------------------------------------------------------------------ tela
    @staticmethod
    def _publico(dados: dict) -> dict:
        out = dict(dados or {})
        if "backup" in out:
            b = dict(out["backup"])
            b["senha_definida"] = bool(b.pop("senha_cifrada", ""))
            out["backup"] = b
        return out

    def situacao(self) -> dict:
        escopos = self._escopos()
        insts = self.banco.todos("SELECT uid, nome FROM instalacoes ORDER BY nome")
        srvs = self.banco.todos(
            "SELECT s.uid, s.nome, s.versao, s.instalacao_uid, i.nome AS instalacao, a.hash_enviado, a.hash_aplicado, "
            "a.enviado, a.aplicado_em, a.erro, c.concluido_em AS cmd_concluido FROM servidores s "
            "JOIN instalacoes i ON i.uid = s.instalacao_uid LEFT JOIN config_aplicada a ON a.servidor_uid = s.uid "
            "LEFT JOIN comandos c ON c.id = a.cmd WHERE NOT s.revogado ORDER BY i.nome, s.nome")
        lista = []
        for s in srvs:
            ef = self.efetiva(escopos, str(s["instalacao_uid"]))
            h = self.resumo(ef)
            if not h:
                estado = "sem"
            elif h == s["hash_aplicado"]:
                estado = "aplicada"
            elif s["erro"] and h == s["hash_enviado"]:
                estado = "erro"
            else:
                estado = "pendente"
            lista.append({"uid": str(s["uid"]), "nome": s["nome"], "versao": s["versao"],
                          "instalacao_uid": str(s["instalacao_uid"]), "instalacao": s["instalacao"],
                          "online": self.central.online(str(s["uid"])), "estado": estado,
                          "chaves": sorted(ef), "erro": s["erro"] if estado == "erro" else "",
                          "enviado": s["enviado"].timestamp() if s["enviado"] else None,
                          "aplicado_em": s["aplicado_em"].timestamp() if s["aplicado_em"] else None})

        def esc(k):
            e = escopos.get(k)
            return {"dados": self._publico(e["dados"]), "alterado": e["alterado"].timestamp(),
                    "alterado_por": e["alterado_por"]} if e else {"dados": {}, "alterado": None, "alterado_por": ""}

        return {"global": esc(GLOBAL),
                "instalacoes": [{"uid": str(i["uid"]), "nome": i["nome"], **esc(str(i["uid"]))} for i in insts],
                "servidores": lista}
