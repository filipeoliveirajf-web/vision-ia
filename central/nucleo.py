"""Regras da Central: códigos de registro, registro de servidores, métricas, alertas, comandos e operações.

Usado pela API web (``web.py``) e pelo canal gRPC dos servidores (``canal.py``).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import secrets
import threading
import time
import uuid

from . import config
from .ac import Autoridade, dados_do_certificado
from .banco import Banco, jsonb

log = logging.getLogger("central")

PREFIXO_CODIGO = "VIAC1-"
VALIDADE_CODIGO_H = 24


def _agora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ErroRegistro(Exception):
    pass


class Central:
    def __init__(self, banco: Banco, autoridade: Autoridade):
        self.banco = banco
        self.ac = autoridade
        self._sessoes: dict[str, object] = {}  # servidor_uid -> sessão do canal aberta (canal.Sessao)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ configuração
    def config(self, chave: str, padrao: str = "") -> str:
        r = self.banco.um("SELECT valor FROM config WHERE chave = %s", (chave,))
        return r["valor"] if r else padrao

    def set_config(self, chave: str, valor: str) -> None:
        self.banco.executar("INSERT INTO config (chave, valor) VALUES (%s, %s) "
                            "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor", (chave, valor))

    def nome(self) -> str:
        return self.config("nome", "Central Vision IA")

    def endereco_publico(self) -> str:
        return self.config("endereco_publico", config.ENDERECO_PADRAO)

    # ------------------------------------------------------------------ operações (histórico)
    def operacao(self, usuario: str, acao: str, alvo: str = "", detalhes: dict | None = None, ip: str = "") -> None:
        try:
            self.banco.executar("INSERT INTO operacoes (usuario, acao, alvo, detalhes, ip) VALUES (%s,%s,%s,%s,%s)",
                                (usuario or "", acao, alvo or "", jsonb(detalhes or {}), ip or ""))
        except Exception:  # noqa: BLE001 — o histórico nunca derruba a operação
            log.exception("histórico de operações")

    # ------------------------------------------------------------------ códigos de registro
    def criar_codigo(self, instalacao_uid: str, usuario: str, horas: int = VALIDADE_CODIGO_H) -> dict:
        inst = self.banco.um("SELECT uid, nome FROM instalacoes WHERE uid = %s", (instalacao_uid,))
        if not inst:
            raise ErroRegistro("Instalação não encontrada")
        token = secrets.token_urlsafe(32)
        expira = _agora() + dt.timedelta(hours=max(1, min(horas, 24 * 30)))
        self.banco.executar("INSERT INTO tokens_registro (hash, instalacao_uid, expira, criado_por) "
                            "VALUES (%s, %s, %s, %s)", (_hash(token), instalacao_uid, expira, usuario))
        dados = {"h": self.endereco_publico(), "w": config.PORTA_WEB, "g": config.PORTA_GRPC,
                 "t": token, "f": self.ac.ac_impressao}
        codigo = PREFIXO_CODIGO + base64.urlsafe_b64encode(json.dumps(dados, separators=(",", ":")).encode()).decode().rstrip("=")
        self.operacao(usuario, "código de registro criado", str(inst["nome"]), {"expira": expira.isoformat()})
        return {"codigo": codigo, "expira": expira.timestamp(), "instalacao": inst["nome"]}

    # ------------------------------------------------------------------ registro do servidor
    def registrar(self, pedido: dict, ip: str = "") -> dict:
        token = str(pedido.get("token") or "")
        uid = str(pedido.get("servidor_uid") or "")
        try:
            uid = str(uuid.UUID(uid))
        except ValueError:
            raise ErroRegistro("Identificador do servidor inválido")
        csr = str(pedido.get("csr_pem") or "").encode()
        with self.banco.conexao() as c:
            # uso único: só um pedido consegue marcar o token como usado
            tok = c.execute("UPDATE tokens_registro SET usado_em = now(), servidor_uid = %s "
                            "WHERE hash = %s AND usado_em IS NULL AND expira > now() RETURNING instalacao_uid",
                            (uid, _hash(token))).fetchone()
            if not tok:
                raise ErroRegistro("Código de registro inválido, vencido ou já usado")
            try:
                cert_pem, serial = self.ac.assinar_servidor(csr, uid)
            except ValueError as e:
                raise ErroRegistro(str(e)) from None
            vence = dt.datetime.fromtimestamp(dados_do_certificado(cert_pem)["vence"], dt.timezone.utc)
            existia = c.execute("SELECT uid FROM servidores WHERE uid = %s", (uid,)).fetchone()
            c.execute("""
                INSERT INTO servidores (uid, instalacao_uid, nome, id_local, codigo_instalacao, versao, cert_serial,
                                        cert_vence, origem)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (uid) DO UPDATE SET instalacao_uid = excluded.instalacao_uid, nome = excluded.nome,
                    id_local = excluded.id_local, codigo_instalacao = excluded.codigo_instalacao,
                    versao = excluded.versao, cert_serial = excluded.cert_serial, cert_vence = excluded.cert_vence,
                    revogado = FALSE, origem = excluded.origem
            """, (uid, tok["instalacao_uid"], str(pedido.get("nome") or "")[:120], str(pedido.get("id_local") or "")[:40],
                  str(pedido.get("codigo_instalacao") or "")[:40], str(pedido.get("versao") or "")[:20], serial, vence, ip))
            inst = c.execute("SELECT uid, nome FROM instalacoes WHERE uid = %s", (tok["instalacao_uid"],)).fetchone()
        self.operacao("", "servidor registrado novamente" if existia else "servidor registrado",
                      str(pedido.get("nome") or uid), {"servidor": uid, "instalacao": inst["nome"], "origem": ip}, ip)
        sess = self._sessoes.get(uid)
        if sess is not None:  # certificado anterior deixa de valer: derruba o canal antigo
            sess.encerrar("certificado substituído")
        return {"certificado_pem": cert_pem.decode(), "ac_pem": self.ac.ac_pem.decode(),
                "instalacao_uid": str(inst["uid"]), "instalacao_nome": inst["nome"], "central_nome": self.nome(),
                "porta_grpc": config.PORTA_GRPC}

    def certificado_valido(self, uid: str, serial: str) -> dict | None:
        """O servidor existe, o certificado é o último emitido e não foi revogado?"""
        r = self.banco.um("SELECT uid, nome, instalacao_uid, cert_serial, revogado FROM servidores WHERE uid = %s",
                          (uid,))
        if not r or r["revogado"] or r["cert_serial"] != serial:
            return None
        return r

    def revogar(self, uid: str, usuario: str, ip: str = "") -> bool:
        r = self.banco.um("UPDATE servidores SET revogado = TRUE, conectado = FALSE WHERE uid = %s RETURNING nome",
                          (uid,))
        if not r:
            return False
        sess = self._sessoes.get(uid)
        if sess is not None:
            sess.encerrar("certificado revogado")
        self.operacao(usuario, "servidor revogado", r["nome"], {"servidor": uid}, ip)
        return True

    # ------------------------------------------------------------------ sessões do canal
    def abrir_sessao(self, uid: str, sessao) -> None:
        with self._lock:
            antiga = self._sessoes.get(uid)
            self._sessoes[uid] = sessao
        if antiga is not None and antiga is not sessao:
            antiga.encerrar("nova conexão do mesmo servidor")

    def fechar_sessao(self, uid: str, sessao) -> bool:
        """Devolve True se era a sessão atual (e o servidor ficou desconectado)."""
        with self._lock:
            if self._sessoes.get(uid) is not sessao:
                return False
            del self._sessoes[uid]
        self.banco.executar("UPDATE servidores SET conectado = FALSE, ultimo_contato = now() WHERE uid = %s", (uid,))
        return True

    def online(self, uid: str) -> bool:
        return uid in self._sessoes

    # ------------------------------------------------------------------ o que chega dos servidores
    def ola(self, uid: str, msg, origem: str) -> None:
        self.banco.executar(
            "UPDATE servidores SET nome = COALESCE(NULLIF(%s, ''), nome), versao = %s, funcoes = %s, id_local = %s, "
            "codigo_instalacao = %s, conectado = TRUE, conectado_desde = now(), ultimo_contato = now(), origem = %s "
            "WHERE uid = %s",
            (msg.nome[:120], msg.versao[:20], list(msg.funcoes)[:10], msg.id_local[:40], msg.codigo_instalacao[:40],
             origem[:80], uid))
        self._resolver_alerta(uid, "indisponivel", "Servidor voltou a se comunicar")

    def inventario(self, uid: str, inv: dict) -> None:
        self.banco.executar("UPDATE servidores SET inventario = %s, inventario_em = now(), ultimo_contato = now() "
                            "WHERE uid = %s", (jsonb(inv), uid))

    def metricas(self, uid: str, m: dict, ts: dt.datetime | None = None) -> None:
        ts = ts or _agora()
        # o servidor manda -1 quando não consegue medir: no banco vira vazio (não entra em médias nem gráficos)
        m = {k: (None if isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0 else v) for k, v in m.items()}
        gpus = m.get("gpus") or []
        uso_gpu = [g["uso"] for g in gpus if g.get("uso", -1) >= 0]
        mem_gpu = [100 * g["memoria_usada_mb"] / g["memoria_total_mb"] for g in gpus if g.get("memoria_total_mb")]
        temp = m.get("temperatura")
        with self.banco.conexao() as c:
            c.execute("INSERT INTO metricas (servidor_uid, ts, cpu, ram, disco, gpu, gpu_mem, cameras_online, "
                      "cameras_total, fps, rede_rx, rede_tx, temperatura) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (uid, ts, m.get("cpu"), m.get("ram"), m.get("disco"), max(uso_gpu) if uso_gpu else None,
                       max(mem_gpu) if mem_gpu else None, m.get("cameras_online"), m.get("cameras_total"), m.get("fps"),
                       m.get("rede_rx_mbps"), m.get("rede_tx_mbps"), temp if temp is not None and temp >= 0 else None))
            c.execute("UPDATE servidores SET metricas = %s, ultimo_contato = now(), conectado = TRUE WHERE uid = %s",
                      (jsonb({**m, "ts": ts.timestamp()}), uid))
        self._alertas_de_recurso(uid, m)

    # ------------------------------------------------------------------ alertas
    def _alerta(self, uid: str | None, tipo: str, mensagem: str, nivel: str = "alta") -> bool:
        """Abre um alerta (se ainda não houver um aberto do mesmo tipo para o servidor)."""
        with self.banco.conexao() as c:
            aberto = c.execute("SELECT id FROM alertas WHERE servidor_uid IS NOT DISTINCT FROM %s AND tipo = %s "
                               "AND resolvido_em IS NULL", (uid, tipo)).fetchone()
            if aberto:
                return False
            inst = c.execute("SELECT instalacao_uid FROM servidores WHERE uid = %s", (uid,)).fetchone() if uid else None
            c.execute("INSERT INTO alertas (servidor_uid, instalacao_uid, tipo, nivel, mensagem) VALUES (%s,%s,%s,%s,%s)",
                      (uid, inst["instalacao_uid"] if inst else None, tipo, nivel, mensagem))
        return True

    def _resolver_alerta(self, uid: str, tipo: str, motivo: str = "") -> int:
        return self.banco.executar("UPDATE alertas SET resolvido_em = now() WHERE servidor_uid = %s AND tipo = %s "
                                   "AND resolvido_em IS NULL", (uid, tipo))

    def _alertas_de_recurso(self, uid: str, m: dict) -> None:
        regras = (("disco", m.get("disco"), 92, "Disco das gravações acima de 92%"),
                  ("ram", m.get("ram"), 95, "Memória RAM acima de 95%"))
        for tipo, valor, limite, texto in regras:
            if valor is None:
                continue
            if valor >= limite:
                self._alerta(uid, tipo, f"{texto} ({valor:.0f}%)", "media")
            elif valor < limite - 5:
                self._resolver_alerta(uid, tipo)
        falhas = int(m.get("servicos_com_falha") or 0)
        if falhas:
            self._alerta(uid, "servicos", f"{falhas} serviço(s) interno(s) com falha no servidor", "alta")
        else:
            self._resolver_alerta(uid, "servicos")
        tot, on = m.get("cameras_total") or 0, m.get("cameras_online") or 0
        if tot and on < tot:
            self._alerta(uid, "cameras", f"{tot - on} de {tot} câmera(s) sem sinal", "media")
        elif tot:
            self._resolver_alerta(uid, "cameras")

    def vigiar(self) -> int:
        """Servidores sem notícia além do limite: marcados fora do ar e alerta aberto. Devolve quantos."""
        limite = _agora() - dt.timedelta(seconds=config.LIMITE_SILENCIO_S)
        mudos = self.banco.todos("SELECT uid, nome FROM servidores WHERE NOT revogado AND "
                                 "(ultimo_contato IS NULL OR ultimo_contato < %s)", (limite,))
        n = 0
        for s in mudos:
            uid = str(s["uid"])
            if uid in self._sessoes:
                continue
            self.banco.executar("UPDATE servidores SET conectado = FALSE WHERE uid = %s AND conectado", (uid,))
            if self._alerta(uid, "indisponivel", f"Servidor {s['nome'] or uid} sem comunicação com a Central"):
                self.operacao("", "servidor indisponível", s["nome"] or uid, {"servidor": uid})
                n += 1
        return n

    # ------------------------------------------------------------------ comandos
    def criar_comando(self, uid: str, tipo: str, dados: dict | None, usuario: str) -> str:
        r = self.banco.um("INSERT INTO comandos (servidor_uid, tipo, dados, criado_por) VALUES (%s,%s,%s,%s) "
                          "RETURNING id", (uid, tipo, jsonb(dados or {}), usuario))
        cid = str(r["id"])
        sess = self._sessoes.get(uid)
        if sess is not None:
            sess.comandos_novos()
        return cid

    def comandos_pendentes(self, uid: str) -> list[dict]:
        return self.banco.todos("SELECT id, tipo, dados FROM comandos WHERE servidor_uid = %s AND concluido_em IS NULL "
                                "AND (enviado_em IS NULL OR enviado_em < now() - interval '2 minutes') ORDER BY criado",
                                (uid,))

    def comando_enviado(self, cid: str) -> None:
        self.banco.executar("UPDATE comandos SET enviado_em = now() WHERE id = %s", (cid,))

    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str) -> None:
        self.banco.executar("UPDATE comandos SET concluido_em = now(), ok = %s, detalhe = %s "
                            "WHERE id = %s AND servidor_uid = %s", (ok, detalhe[:500], cid, uid))

    # ------------------------------------------------------------------ manutenção
    def manutencao(self) -> None:
        self.banco.garantir_particoes()
        apagadas = self.banco.limpar_metricas(config.RETENCAO_METRICAS_DIAS)
        if apagadas:
            self.operacao("", "métricas antigas apagadas", ", ".join(apagadas))
        self.banco.executar("DELETE FROM sessoes WHERE expira < now()")
        self.banco.executar("DELETE FROM tokens_registro WHERE expira < now() - interval '30 days'")


def iniciar_lacos(central: Central, parar: threading.Event) -> list[threading.Thread]:
    def vigia():
        while not parar.wait(15):
            try:
                central.vigiar()
            except Exception:  # noqa: BLE001
                log.exception("vigia dos servidores")

    def manut():
        proxima = 0.0
        while not parar.wait(30):
            if time.time() < proxima:
                continue
            proxima = time.time() + 3600
            try:
                central.manutencao()
            except Exception:  # noqa: BLE001
                log.exception("manutenção da Central")

    ts = [threading.Thread(target=vigia, name="central-vigia", daemon=True),
          threading.Thread(target=manut, name="central-manutencao", daemon=True)]
    for t in ts:
        t.start()
    return ts
