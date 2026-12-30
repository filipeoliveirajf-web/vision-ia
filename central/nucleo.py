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


def _dt(ts) -> dt.datetime | None:
    try:
        ts = float(ts or 0)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    try:
        return dt.datetime.fromtimestamp(ts, dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _uuid(v: str) -> str | None:
    try:
        return str(uuid.UUID(str(v)))
    except ValueError:
        return None


def _json_seguro(s: str) -> dict:
    try:
        v = json.loads(s or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {"valor": v}


class Central:
    def __init__(self, banco: Banco, autoridade: Autoridade):
        self.banco = banco
        self.ac = autoridade
        self._sessoes: dict[str, object] = {}  # servidor_uid -> sessão do canal aberta (canal.Sessao)
        self.max_servidores = 0   # servidores conectados ao mesmo tempo (definido ao subir o canal)
        self._lock = threading.Lock()
        from .distribuicao import Distribuicao

        self.distribuicao = Distribuicao(self)
        from .licencas import Licenciamento

        self.licencas = Licenciamento(self)
        from .operadores import Operadores

        self.operadores = Operadores(self)
        from .seguranca import Seguranca

        self.seguranca = Seguranca(self)
        from .configuracoes import Configuracoes

        self.configuracoes = Configuracoes(self)
        from .atualizacoes import Atualizacoes

        self.atualizacoes = Atualizacoes(self)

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
        ips = [ip for ip in config.enderecos_locais() if ip != dados["h"]]
        if ips:
            dados["i"] = ips   # reserva para quando o nome não é encontrado (servidores até a 2.0.7 ignoram)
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
        self.licencas.servidor_saiu(uid, usuario, "servidor revogado")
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
        with self.banco.conexao() as c:
            c.execute("UPDATE servidores SET conectado = FALSE, ultimo_contato = now() WHERE uid = %s", (uid,))
            c.execute("UPDATE conexoes SET fim = now(), motivo = %s WHERE servidor_uid = %s AND fim IS NULL",
                      ((getattr(sessao, "motivo", "") or "")[:200], uid))
        return True

    # ------------------------------------------------------------------ disponibilidade
    def fechar_conexoes_abertas(self, motivo: str) -> int:
        """Na subida da Central: os períodos que ficaram abertos terminam no último contato conhecido."""
        return self.banco.executar(
            "UPDATE conexoes k SET fim = GREATEST(k.inicio, COALESCE(s.ultimo_contato, k.inicio)), motivo = %s "
            "FROM servidores s WHERE s.uid = k.servidor_uid AND k.fim IS NULL", (motivo,))

    def disponibilidade(self, uid: str, horas: float) -> dict:
        """Porcentagem do período em que o servidor esteve conectado. O período começa no mais recente entre: o
        início pedido, o registro do servidor e o começo do histórico de conexões (Central atualizada da 1.4 não tem
        histórico de antes da atualização — não é contado como fora do ar)."""
        r = self.banco.um(
            "WITH p AS (SELECT GREATEST(now() - make_interval(secs => %s), s.registrado, "
            "(SELECT MIN(inicio) FROM conexoes WHERE servidor_uid = s.uid)) AS ini, "
            "EXISTS (SELECT 1 FROM conexoes WHERE servidor_uid = s.uid) AS tem FROM servidores s WHERE s.uid = %s) "
            "SELECT p.ini, p.tem, EXTRACT(EPOCH FROM now() - p.ini) AS total, "
            "COALESCE((SELECT SUM(EXTRACT(EPOCH FROM COALESCE(k.fim, now()) - GREATEST(k.inicio, p.ini))) "
            "FROM conexoes k WHERE k.servidor_uid = %s AND COALESCE(k.fim, now()) > p.ini), 0) AS ligado FROM p",
            (horas * 3600, uid, uid))
        if not r or not r["tem"] or not r["total"] or float(r["total"]) < 1:
            return {"pct": None, "desde": None}
        pct = round(max(0.0, min(100.0, 100 * float(r["ligado"]) / float(r["total"]))), 2)
        return {"pct": pct, "desde": r["ini"].timestamp()}

    def quedas(self, uid: str, dias: int = 30, limite: int = 100) -> list[dict]:
        """Períodos sem conexão (entre uma conexão e a seguinte), mais recentes primeiro."""
        rows = self.banco.todos("SELECT inicio, fim, motivo FROM conexoes WHERE servidor_uid = %s AND "
                                "COALESCE(fim, now()) > now() - make_interval(days => %s) ORDER BY inicio",
                                (uid, dias))
        out = []
        for a, b in zip(rows, rows[1:]):
            if a["fim"] and b["inicio"] > a["fim"]:
                out.append({"inicio": a["fim"].timestamp(), "fim": b["inicio"].timestamp(),
                            "duracao_s": (b["inicio"] - a["fim"]).total_seconds(), "motivo": a["motivo"]})
        if rows and rows[-1]["fim"]:  # fora do ar agora
            out.append({"inicio": rows[-1]["fim"].timestamp(), "fim": None,
                        "duracao_s": (_agora() - rows[-1]["fim"]).total_seconds(), "motivo": rows[-1]["motivo"]})
        return list(reversed(out))[:limite]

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
        with self.banco.conexao() as c:
            c.execute("UPDATE conexoes SET fim = now(), motivo = 'nova conexão' WHERE servidor_uid = %s AND fim IS NULL",
                      (uid,))
            c.execute("INSERT INTO conexoes (servidor_uid, inicio, origem) VALUES (%s, now(), %s)", (uid, origem[:80]))
        self._resolver_alerta(uid, "indisponivel", "Servidor voltou a se comunicar")

    def inventario(self, uid: str, inv: dict) -> None:
        self.banco.executar("UPDATE servidores SET inventario = %s, inventario_em = now(), ultimo_contato = now() "
                            "WHERE uid = %s", (jsonb(inv), uid))
        self.distribuicao.inventario(uid, inv)
        try:
            self.licencas.inventario(uid, inv)
        except Exception:  # noqa: BLE001 — o inventário nunca falha por causa da licença
            log.exception("cota no inventário de %s", uid)

    def configs(self, uid: str, msg) -> None:
        self.distribuicao.configs(uid, msg)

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
            if "sync_pendentes" in m:
                antes = c.execute("SELECT sync_descartados FROM servidores WHERE uid = %s", (uid,)).fetchone()
                mais_antigo = _dt(m.get("sync_mais_antigo"))
                c.execute("UPDATE servidores SET sync_pendentes = %s, sync_mais_antigo = %s, sync_descartados = %s "
                          "WHERE uid = %s", (int(m.get("sync_pendentes") or 0), mais_antigo,
                                             int(m.get("sync_descartados") or 0), uid))
        self._alertas_de_recurso(uid, m)
        if "sync_pendentes" in m:
            self._alertas_de_sync(uid, int(m.get("sync_pendentes") or 0), _dt(m.get("sync_mais_antigo")),
                                  int(m.get("sync_descartados") or 0), int((antes or {}).get("sync_descartados") or 0))

    # ------------------------------------------------------------------ sincronização (D2)
    def sincronizar(self, uid: str, lote) -> dict:
        """Grava um lote da fila de saída de um servidor numa transação só. Repetido (reenvio depois de queda) não
        duplica: eventos e auditoria são identificados pelo uid global; um evento já gravado só muda se o atendimento,
        a prioridade, a revisão ou os dados (anonimização) mudaram. Qualquer erro do banco desfaz o lote inteiro:
        sem confirmação, o servidor manda de novo."""
        agora = _agora()
        lim_ev = agora - dt.timedelta(days=config.RETENCAO_EVENTOS_DIAS)
        lim_au = agora - dt.timedelta(days=config.RETENCAO_AUDITORIA_DIAS)
        cont = {"novos": 0, "alterados": 0, "repetidos": 0, "apagados": 0, "ignorados": 0}
        enfileirados = []
        try:
            with self.banco.conexao() as c:
                srv = c.execute("SELECT instalacao_uid, sync_descartados FROM servidores WHERE uid = %s FOR UPDATE",
                                (uid,)).fetchone()
                if not srv:
                    raise ErroRegistro("servidor desconhecido")
                inst = srv["instalacao_uid"]
                for item in lote.itens:
                    corpo = item.WhichOneof("corpo")
                    if item.enfileirado:
                        enfileirados.append(item.enfileirado)
                    if corpo == "evento":
                        cont[self._gravar_evento(c, uid, inst, item.seq, item.evento, agora, lim_ev)] += 1
                    elif corpo == "auditoria":
                        cont[self._gravar_auditoria(c, uid, inst, item.seq, item.auditoria, agora, lim_au)] += 1
                    elif corpo == "evento_apagado":
                        u = _uuid(item.evento_apagado.uid)
                        n = c.execute("DELETE FROM eventos WHERE uid = %s AND servidor_uid = %s", (u, uid)).rowcount if u else 0
                        cont["apagados" if n else "repetidos"] += 1
                    else:
                        cont["ignorados"] += 1  # tipo de item de uma versão mais nova do servidor
                atraso = max(0.0, agora.timestamp() - min(enfileirados)) if enfileirados else None
                c.execute("UPDATE servidores SET sync_seq = %s, sync_em = now(), "
                          "sync_recebidos = sync_recebidos + %s, sync_repetidos = sync_repetidos + %s, "
                          "sync_pendentes = %s, sync_mais_antigo = %s, sync_descartados = %s, "
                          "sync_atraso_s = COALESCE(%s, sync_atraso_s), ultimo_contato = now() WHERE uid = %s",
                          (int(lote.ate_seq), cont["novos"] + cont["alterados"] + cont["apagados"], cont["repetidos"],
                           int(lote.pendentes), _dt(lote.mais_antigo_ts), int(lote.descartados), atraso, uid))
        except Exception:
            self.banco.esquecer_particoes()  # partição criada numa transação desfeita não existe
            raise
        self._alertas_de_sync(uid, int(lote.pendentes), _dt(lote.mais_antigo_ts), int(lote.descartados),
                              int(srv["sync_descartados"] or 0))
        return cont

    def _gravar_evento(self, c, uid, inst, seq, e, agora, limite) -> str:
        u = _uuid(e.uid)
        if not u or not e.tipo:
            return "ignorados"
        ts = _dt(e.ts) or agora
        if ts > agora + dt.timedelta(days=1):  # relógio do servidor muito adiantado
            ts = agora
        if ts < limite:
            return "ignorados"  # mais antigo que a retenção da Central
        self.banco.garantir_particao_de(c, "eventos", ts)
        r = c.execute("""
            INSERT INTO eventos (uid, ts, servidor_uid, instalacao_uid, id_local, camera_uid, camera_nome, tipo,
                                 tipo_nome, titulo, categoria, prioridade, situacao, atendido_por, validacao, tem_foto,
                                 dados, seq_origem, foto)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (uid, ts) DO UPDATE SET camera_nome = excluded.camera_nome, titulo = excluded.titulo,
                foto = excluded.foto,
                prioridade = excluded.prioridade, situacao = excluded.situacao, atendido_por = excluded.atendido_por,
                validacao = excluded.validacao, dados = excluded.dados, seq_origem = excluded.seq_origem,
                alterado = now()
            WHERE eventos.servidor_uid = excluded.servidor_uid AND
                  (eventos.titulo, eventos.prioridade, eventos.situacao, eventos.atendido_por, eventos.validacao,
                   eventos.dados) IS DISTINCT FROM
                  (excluded.titulo, excluded.prioridade, excluded.situacao, excluded.atendido_por,
                   excluded.validacao, excluded.dados)
            RETURNING (alterado IS NULL) AS novo
        """, (u, ts, uid, inst, e.id_local, e.camera_uid[:64], e.camera_nome[:200], e.tipo[:64], e.tipo_nome[:200],
              e.titulo[:300], e.categoria[:40], e.prioridade[:20], e.situacao[:30], e.atendido_por[:120],
              e.validacao[:30], e.tem_foto, jsonb(_json_seguro(e.json_dados)), seq, e.foto[:200])).fetchone()
        if not r:
            return "repetidos"
        return "novos" if r["novo"] else "alterados"

    def _gravar_auditoria(self, c, uid, inst, seq, a, agora, limite) -> str:
        u = _uuid(a.uid)
        if not u or not a.acao:
            return "ignorados"
        ts = _dt(a.ts) or agora
        if ts > agora + dt.timedelta(days=1):
            ts = agora
        if ts < limite:
            return "ignorados"
        self.banco.garantir_particao_de(c, "auditoria", ts)
        r = c.execute("""
            INSERT INTO auditoria (uid, ts, servidor_uid, instalacao_uid, id_local, usuario, ip, acao, acao_nome, alvo,
                                   ok, detalhes, seq_origem)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (uid, ts) DO NOTHING RETURNING uid
        """, (u, ts, uid, inst, a.id_local, a.usuario[:120], a.ip[:80], a.acao[:64], a.acao_nome[:200], a.alvo[:200],
              a.ok, jsonb(_json_seguro(a.json_detalhes)), seq)).fetchone()
        return "novos" if r else "repetidos"

    def _alertas_de_sync(self, uid: str, pendentes: int, mais_antigo: dt.datetime | None, descartados: int,
                         descartados_antes: int) -> None:
        atraso = (_agora() - mais_antigo).total_seconds() if pendentes and mais_antigo else 0
        if atraso >= config.LIMITE_ATRASO_SYNC_S:
            self._alerta(uid, "sincronizacao", f"Eventos do servidor chegando com atraso: {pendentes} na fila, o mais "
                                               f"antigo há {atraso / 60:.0f} min", "media")
        elif atraso < config.LIMITE_ATRASO_SYNC_S / 2:
            self._resolver_alerta(uid, "sincronizacao")
        if descartados > descartados_antes:
            if not self._alerta(uid, "descarte", f"{descartados} item(ns) da fila de saída descartado(s) no servidor "
                                                 f"(tempo sem conexão acima do limite): esses dados não chegaram à "
                                                 f"Central", "alta"):
                self.banco.executar("UPDATE alertas SET mensagem = %s WHERE servidor_uid = %s AND tipo = 'descarte' "
                                    "AND resolvido_em IS NULL",
                                    (f"{descartados} item(ns) da fila de saída descartado(s) no servidor (tempo sem "
                                     f"conexão acima do limite): esses dados não chegaram à Central", uid))

    # ------------------------------------------------------------------ alertas
    def _alerta(self, uid: str | None, tipo: str, mensagem: str, nivel: str = "alta",
                instalacao: str | None = None) -> bool:
        """Abre um alerta (se ainda não houver um aberto do mesmo tipo para o servidor)."""
        with self.banco.conexao() as c:
            aberto = c.execute("SELECT id FROM alertas WHERE servidor_uid IS NOT DISTINCT FROM %s AND tipo = %s "
                               "AND resolvido_em IS NULL", (uid, tipo)).fetchone()
            if aberto:
                return False
            inst = c.execute("SELECT instalacao_uid FROM servidores WHERE uid = %s", (uid,)).fetchone() if uid else None
            c.execute("INSERT INTO alertas (servidor_uid, instalacao_uid, tipo, nivel, mensagem) VALUES (%s,%s,%s,%s,%s)",
                      (uid, inst["instalacao_uid"] if inst else instalacao, tipo, nivel, mensagem))
        return True

    def _resolver_alerta(self, uid: str, tipo: str, motivo: str = "") -> int:
        return self.banco.executar("UPDATE alertas SET resolvido_em = now() WHERE servidor_uid IS NOT DISTINCT FROM %s "
                                   "AND tipo = %s "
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
            self.banco.executar("UPDATE conexoes k SET fim = GREATEST(k.inicio, COALESCE(s.ultimo_contato, k.inicio)), "
                                "motivo = 'sem comunicação' FROM servidores s WHERE s.uid = k.servidor_uid AND "
                                "k.servidor_uid = %s AND k.fim IS NULL", (uid,))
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

    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str, resultado: dict | None = None) -> None:
        n = self.banco.executar("UPDATE comandos SET concluido_em = now(), ok = %s, detalhe = %s, resultado = %s "
                                "WHERE id = %s AND servidor_uid = %s AND concluido_em IS NULL",
                                (ok, detalhe[:500], jsonb(resultado) if resultado else None, cid, uid))
        self.operadores.comando_concluido(cid)   # busca do operador esperando esta resposta
        if n:   # o servidor pode responder duas vezes (comando reenviado): só a primeira resposta conta
            self.distribuicao.comando_concluido(uid, cid, ok, detalhe, resultado or {})
            try:
                self.licencas.comando_concluido(uid, cid, ok, detalhe, resultado or {})
            except Exception:  # noqa: BLE001
                log.exception("resposta do comando de licença %s", cid)
            try:
                self.configuracoes.comando_concluido(uid, cid, ok, detalhe, resultado or {})
            except Exception:  # noqa: BLE001
                log.exception("resposta do comando de configuração %s", cid)
            try:
                self.atualizacoes.comando_concluido(uid, cid, ok, detalhe, resultado or {})
            except Exception:  # noqa: BLE001
                log.exception("resposta do comando de atualização %s", cid)

    # ------------------------------------------------------------------ manutenção
    def manutencao(self) -> None:
        self.banco.garantir_particoes()
        for tabela, dias, texto in (("metricas", config.RETENCAO_METRICAS_DIAS, "métricas antigas apagadas"),
                                    ("eventos", config.RETENCAO_EVENTOS_DIAS, "eventos antigos apagados"),
                                    ("auditoria", config.RETENCAO_AUDITORIA_DIAS, "auditoria antiga apagada")):
            apagadas = self.banco.limpar_particoes(tabela, dias)
            if apagadas:
                self.operacao("", texto, ", ".join(apagadas))
        self.banco.executar("DELETE FROM conexoes WHERE fim < now() - make_interval(days => %s)",
                            (config.RETENCAO_METRICAS_DIAS,))
        self.banco.executar("DELETE FROM sessoes WHERE expira < now()")
        self.banco.executar("DELETE FROM tokens_registro WHERE expira < now() - interval '30 days'")


def iniciar_lacos(central: Central, parar: threading.Event) -> list[threading.Thread]:
    def vigia():
        while not parar.wait(15):
            try:
                central.vigiar()
            except Exception:  # noqa: BLE001
                log.exception("vigia dos servidores")
            try:
                central.distribuicao.vigiar()
            except Exception:  # noqa: BLE001
                log.exception("vigia da distribuição")
            try:
                central.licencas.vigiar()
            except Exception:  # noqa: BLE001
                log.exception("vigia das licenças")
            try:
                central.seguranca.vigiar()   # backup automático no horário (em outra thread)
            except Exception:  # noqa: BLE001
                log.exception("agenda do backup")
            try:
                central.configuracoes.vigiar()   # configuração dos servidores a quem ainda não tem
            except Exception:  # noqa: BLE001
                log.exception("configuração dos servidores")
            try:
                central.atualizacoes.vigiar()    # atualização em lote: prazos, servidores que voltaram, próximo lote
            except Exception:  # noqa: BLE001
                log.exception("atualização em lote")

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
