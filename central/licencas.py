"""D5 — License Manager da Central de Infraestrutura.

A Central tem uma chave Ed25519 própria de licenciamento (``licenca_central.pem`` na pasta de certificados, nunca
sai da Central). O código dela (``VIC1-…``) vai ao fornecedor, que emite a **licença de central** com o total
contratado para todos os servidores e essa chave dentro. Com ela a Central assina a **cota** de cada servidor:

* os limites somados (câmeras, câmeras com IA e os limites de módulo, como câmeras com reconhecimento facial) são
  divididos entre os servidores — a soma das cotas nunca passa da licença;
* usuários e empresas valem para cada servidor (o da licença);
* cada cota tem um prazo para funcionar sem falar com a Central (``tolerancia_dias`` da licença). A Central renova
  as cotas dos servidores conectados todo dia; um servidor fora da Central por mais que o prazo bloqueia os
  cadastros (gravação e ao vivo continuam), como uma licença vencida.

Saldo conservador: um servidor pode estar fora do ar com uma cota antiga maior que a atribuída agora. Por isso o
saldo conta, para cada servidor, o maior entre o atribuído e as cotas já emitidas que ele ainda pode ter (até ele
confirmar uma mais nova ou elas vencerem). Uma transferência reduz a origem na hora e, se o destino não couber
ainda, o aumento fica pendente e é aplicado sozinho quando a origem confirma a redução (ou a cota antiga vence).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
import uuid
from datetime import date

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.protocolo import cadeia_licenca as cadeia

from . import config
from .banco import jsonb

log = logging.getLogger("central.licencas")

TIPOS_COMANDO = ("licenca.cota", "licenca.remover")
ROTULO = {"max_cameras": "câmeras", "max_cameras_ia": "câmeras com IA", "max_usuarios": "usuários",
          "max_empresas": "empresas", "max_cameras_modulo": "câmeras", "max_cadastros": "cadastros"}
NOME_MODULO = {"CORE": "Gravação e ao vivo", "FACE": "Reconhecimento facial", "LPR": "Leitura de placas",
               "FLOW": "Contagem de fluxo", "HEATMAP": "Mapa de calor"}
AVISO_VENCIMENTO_DIAS = 30
AVISO_PRAZO_S = 3 * 86400


class ErroLicenca(Exception):
    def __init__(self, mensagem: str, status: int = 400):
        super().__init__(mensagem)
        self.status = status


def rotulo(chave: str) -> str:
    if "." in chave:
        m, k = chave.split(".", 1)
        return f"{'câmeras' if k == 'max_cameras' else ROTULO.get(k, k)} de {NOME_MODULO.get(m, m)}"
    return ROTULO.get(chave, chave)


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def valores(lim: dict | None) -> dict[str, int]:
    """Limites somados de uma cota (ou licença): {'max_cameras': n, 'max_cameras_ia': n, 'FACE.max_cameras': n…}.
    Módulo fora da cota conta 0."""
    lim = lim or {}
    v = {k: int(lim.get(k) or 0) for k in cadeia.SOMADOS}
    for m, info in (lim.get("modulos") or {}).items():
        for k in cadeia.SOMADOS_MODULO:
            v[f"{m}.{k}"] = int((info or {}).get(k) or 0)
    return v


def _int(v, o_que: str) -> int:
    if v in (None, ""):
        return 0
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ErroLicenca(f"{o_que}: valor inválido") from None
    if n < 0:
        raise ErroLicenca(f"{o_que}: valor inválido")
    return n


def normalizar(lim: dict, lic: dict) -> dict:
    """Confere os limites pedidos para um servidor contra a licença de central (sem olhar o saldo).

    Onde a licença tem limite, o servidor precisa de um valor de 1 ao total (0 seria "sem limite"). Sem ``modulos``,
    a cota leva todos os módulos da licença."""
    if not isinstance(lim, dict):
        raise ErroLicenca("Limites inválidos")
    out: dict = {}
    for k in cadeia.SOMADOS:
        total, v = int(lic.get(k) or 0), _int(lim.get(k), _cap(rotulo(k)))
        if total and not 1 <= v <= total:
            raise ErroLicenca(f"{_cap(rotulo(k))}: de 1 a {total} (a licença de central tem limite)")
        out[k] = v
    lmods = lic.get("modulos") or {}
    pedidos = lim.get("modulos")
    if pedidos is None:
        pedidos = {m: {} for m in lmods}
    elif isinstance(pedidos, list):
        pedidos = {m: {} for m in pedidos}
    if not isinstance(pedidos, dict):
        raise ErroLicenca("Módulos inválidos")
    mods = {}
    for m, info in pedidos.items():
        if m not in lmods:
            raise ErroLicenca(f"Módulo {m} fora da licença de central")
        info = info if isinstance(info, dict) else {}
        d = {}
        for k in cadeia.SOMADOS_MODULO:
            total, v = int((lmods[m] or {}).get(k) or 0), _int(info.get(k), _cap(rotulo(f"{m}.{k}")))
            if total and not 1 <= v <= total:
                raise ErroLicenca(f"{_cap(rotulo(f'{m}.{k}'))}: de 1 a {total} (ou tire o módulo desta cota)")
            if v:
                d[k] = v
        mods[m] = d
    if "CORE" not in mods:
        raise ErroLicenca("A cota precisa do módulo CORE (gravação e ao vivo)")
    out["modulos"] = mods
    return out


def totais(lic: dict | None) -> dict[str, int]:
    return valores(lic) if lic else {}


def _ts(v) -> float | None:
    return v.timestamp() if isinstance(v, dt.datetime) else None


def _data(s) -> date | None:
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None
    except (TypeError, ValueError):
        return None


class Licenciamento:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self._lock = threading.RLock()
        self._chave: Ed25519PrivateKey | None = None
        self.arquivo_chave = central.ac.pasta / "licenca_central.pem"
        self.arquivo_fornecedor = config.CHAVE_FORNECEDOR
        self._proximo_aviso = 0.0

    # ------------------------------------------------------------------ chave e código da Central
    def chave(self) -> Ed25519PrivateKey:
        with self._lock:
            if self._chave is None:
                if self.arquivo_chave.exists():
                    k = serialization.load_pem_private_key(self.arquivo_chave.read_bytes(), None)
                    if not isinstance(k, Ed25519PrivateKey):
                        raise ErroLicenca("Chave de licenciamento da Central inválida", 500)
                else:
                    k = Ed25519PrivateKey.generate()
                    tmp = self.arquivo_chave.with_suffix(".tmp")
                    tmp.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
                    try:
                        os.chmod(tmp, 0o600)
                    except OSError:
                        pass
                    tmp.replace(self.arquivo_chave)
                    log.warning("chave de licenciamento da Central criada em %s", self.arquivo_chave)
                self._chave = k
            return self._chave

    def codigo(self) -> dict:
        pub = cadeia.chave_publica_crua(self.chave())
        return {"codigo": cadeia.codigo_central(pub), "id": cadeia.id_central(pub)}

    # ------------------------------------------------------------------ licença de central
    def _verificar(self, doc: dict) -> dict:
        try:
            pem = self.arquivo_fornecedor.read_bytes()
        except OSError:
            raise ErroLicenca("Chave pública do fornecedor não encontrada nesta instalação da Central", 500) from None
        try:
            dados = cadeia.verificar_licenca_central(doc, pem)
        except cadeia.ErroCadeia as e:
            raise ErroLicenca(str(e)) from None
        meu = self.codigo()
        if dados["chave_central"] != meu["codigo"][5:]:
            raise ErroLicenca(f"Esta licença é de outra Central ({dados['central']}); esta é {meu['id']}. "
                              "Envie ao fornecedor o código desta Central.")
        return dados

    def ativa(self) -> tuple[dict, dict] | None:
        """(arquivo, dados) da licença de central em uso, conferida de novo (o banco não é confiável sozinho)."""
        r = self.banco.um("SELECT doc FROM licencas_central WHERE ativa")
        if not r:
            return None
        return r["doc"], self._verificar(r["doc"])

    def _exigir(self) -> tuple[dict, dict]:
        a = self.ativa()
        if not a:
            raise ErroLicenca("Nenhuma licença de central instalada", 409)
        return a

    def instalar(self, texto: str, usuario: str, ip: str = "") -> dict:
        try:
            doc = json.loads(texto)
        except (TypeError, ValueError):
            raise ErroLicenca("Arquivo de licença ilegível") from None
        dados = self._verificar(doc)
        with self._lock:
            atual = self.banco.um("SELECT id, doc FROM licencas_central WHERE ativa")
            if atual and atual["id"] == dados["id"] and atual["doc"] == doc:
                return {"id": dados["id"], "repetida": True, "reemitidas": 0}
            # Expansão ou redução: o que já está atribuído precisa caber na licença nova
            atribuidas = self.banco.todos("SELECT servidor_uid, servidor_nome, limites FROM cotas "
                                          "WHERE limites IS NOT NULL ORDER BY servidor_nome")
            soma: dict[str, int] = {}
            novas = {}
            for r in atribuidas:
                try:
                    novas[str(r["servidor_uid"])] = normalizar(r["limites"], dados)
                except ErroLicenca as e:
                    raise ErroLicenca(f"A cota de {r['servidor_nome'] or r['servidor_uid']} não cabe na licença nova: "
                                      f"{e}. Ajuste a cota antes de instalar.", 409) from None
                for k, v in valores(novas[str(r["servidor_uid"])]).items():
                    soma[k] = soma.get(k, 0) + v
            for k, total in totais(dados).items():
                if total and soma.get(k, 0) > total:
                    raise ErroLicenca(f"As cotas atribuídas somam {soma[k]} {rotulo(k)} e a licença nova permite "
                                      f"{total}. Reduza as cotas antes de instalar.", 409)
            maxs = int(dados.get("max_servidores") or 0)
            if maxs and len(atribuidas) > maxs:
                raise ErroLicenca(f"{len(atribuidas)} servidores com cota e a licença nova permite {maxs}", 409)
            with self.banco.conexao() as c:
                c.execute("UPDATE licencas_central SET ativa = FALSE WHERE ativa")
                c.execute("INSERT INTO licencas_central (id, doc, ativa, instalada, instalada_por) "
                          "VALUES (%s, %s, TRUE, now(), %s) ON CONFLICT (id) DO UPDATE SET doc = excluded.doc, "
                          "ativa = TRUE, instalada = now(), instalada_por = excluded.instalada_por",
                          (dados["id"], jsonb(doc), usuario))
                for uid, lim in novas.items():
                    c.execute("UPDATE cotas SET limites = %s WHERE servidor_uid = %s", (jsonb(lim), uid))
            acao = "licença de central renovada" if atual and atual["id"] == dados["id"] else (
                "licença de central trocada" if atual else "licença de central instalada")
            self.central.operacao(usuario, acao, dados["id"], {
                "central": dados["central"], "cliente": (dados.get("cliente") or {}).get("nome"),
                "max_cameras": dados.get("max_cameras"), "max_servidores": dados.get("max_servidores"),
                "vencimento": dados.get("vencimento"), "anterior": atual["id"] if atual else None}, ip)
            n = 0
            for uid in novas:
                if self.emitir(uid, usuario):
                    n += 1
            self._avisos(forcar=True)
            return {"id": dados["id"], "reemitidas": n}

    # ------------------------------------------------------------------ saldo
    def comprometido(self) -> dict[str, dict[str, int]]:
        """Por servidor: o maior entre o atribuído e cada cota emitida que ele ainda pode ter."""
        out: dict[str, dict[str, int]] = {}
        for r in self.banco.todos("SELECT servidor_uid, limites FROM cotas WHERE limites IS NOT NULL"):
            out[str(r["servidor_uid"])] = valores(r["limites"])
        for r in self.banco.todos("SELECT servidor_uid, limites FROM cotas_emitidas WHERE valida_ate > now()"):
            cur = out.setdefault(str(r["servidor_uid"]), {})
            for k, v in valores(r["limites"]).items():
                cur[k] = max(cur.get(k, 0), v)
        return out

    def _conferir_saldo(self, uid: str, lim: dict, lic: dict) -> None:
        comp = self.comprometido()
        comp.pop(uid, None)
        maxs = int(lic.get("max_servidores") or 0)
        if maxs and len(comp) + 1 > maxs:
            raise ErroLicenca(f"A licença de central permite {maxs} servidor(es) com cota e todos já estão em uso "
                              "(um servidor removido continua contando até a última cota dele vencer)", 409)
        atribuido = {}
        for r in self.banco.todos("SELECT servidor_uid, limites FROM cotas WHERE limites IS NOT NULL"):
            if str(r["servidor_uid"]) != uid:
                for k, v in valores(r["limites"]).items():
                    atribuido[k] = atribuido.get(k, 0) + v
        pedido = valores(lim)
        for k, total in totais(lic).items():
            if not total:
                continue
            usado = sum(c.get(k, 0) for c in comp.values())
            if usado + pedido.get(k, 0) > total:
                nota = (f" (inclui {usado - atribuido.get(k, 0)} de cotas antigas que os servidores ainda não "
                        "confirmaram ter trocado)") if usado > atribuido.get(k, 0) else ""
                raise ErroLicenca(f"Sem saldo de {rotulo(k)} na licença de central: {usado} em uso nos outros "
                                  f"servidores{nota} + {pedido.get(k, 0)} pedido(s) passa de {total}", 409)

    # ------------------------------------------------------------------ cotas
    def _servidor(self, uid: str) -> dict:
        r = self.banco.um("SELECT uid, nome, revogado, codigo_instalacao FROM servidores WHERE uid = %s", (uid,))
        if not r or r["revogado"]:
            raise ErroLicenca("Servidor não encontrado (ou revogado)", 404)
        return r

    def _cota(self, uid: str) -> dict | None:
        return self.banco.um("SELECT * FROM cotas WHERE servidor_uid = %s", (uid,))

    def definir(self, uid: str, limites: dict, usuario: str, ip: str = "") -> dict:
        with self._lock:
            _, lic = self._exigir()
            srv = self._servidor(uid)
            lim = normalizar(limites, lic)
            self._conferir_saldo(uid, lim, lic)
            self.banco.executar(
                "INSERT INTO cotas (servidor_uid, servidor_nome, limites, atualizado, atualizado_por) "
                "VALUES (%s,%s,%s,now(),%s) ON CONFLICT (servidor_uid) DO UPDATE SET limites = excluded.limites, "
                "servidor_nome = excluded.servidor_nome, pendente = '{}', atualizado = now(), "
                "atualizado_por = excluded.atualizado_por", (uid, srv["nome"], jsonb(lim), usuario))
            self.central.operacao(usuario, "cota definida", srv["nome"] or uid, {"servidor": uid, **lim}, ip)
            return self.emitir(uid, usuario) or {}

    def remover(self, uid: str, usuario: str, ip: str = "", motivo: str = "") -> dict:
        """Tira a cota do servidor: ele volta à licença própria (ou à avaliação). O saldo continua reservado até
        ele confirmar a remoção (ou a última cota vencer)."""
        with self._lock:
            r = self._cota(uid)
            if not r or r["limites"] is None:
                raise ErroLicenca("Este servidor não tem cota", 404)
            srv = self.banco.um("SELECT nome, revogado FROM servidores WHERE uid = %s", (uid,))
            self.banco.executar("UPDATE cotas SET limites = NULL, pendente = '{}', atualizado = now(), "
                                "atualizado_por = %s WHERE servidor_uid = %s", (usuario, uid))
            self._substituir_comandos(uid)
            cid = None
            if srv and not srv["revogado"]:
                cid = self.central.criar_comando(uid, "licenca.remover", {"seq": r["seq"]}, usuario)
                self.banco.executar("UPDATE cotas SET cmd = %s WHERE servidor_uid = %s", (cid, uid))
            self.central.operacao(usuario, "cota removida", r["servidor_nome"] or uid,
                                  {"servidor": uid, "motivo": motivo} if motivo else {"servidor": uid}, ip)
            self.central._resolver_alerta(uid, "licenca_cota")
            self.central._resolver_alerta(uid, "licenca_prazo")
            return {"cmd": cid}

    def servidor_saiu(self, uid: str, usuario: str, motivo: str) -> None:
        """Servidor revogado ou removido da Central: a cota deixa de ser atribuída (não há como avisá-lo); a última
        emitida continua reservada no saldo até vencer."""
        try:
            r = self._cota(uid)
            if r and r["limites"] is not None:
                self.remover(uid, usuario, motivo=motivo)
        except Exception:  # noqa: BLE001 — nunca impede revogar/remover o servidor
            log.exception("cota do servidor %s", uid)

    def _substituir_comandos(self, uid: str) -> None:
        self.banco.executar("UPDATE comandos SET concluido_em = now(), ok = FALSE, "
                            "detalhe = 'substituído por um pedido de licença mais novo' WHERE servidor_uid = %s "
                            "AND tipo = ANY(%s) AND concluido_em IS NULL", (uid, list(TIPOS_COMANDO)))

    def emitir(self, uid: str, usuario: str = "") -> dict | None:
        """Assina uma cota nova (seq + 1, prazo renovado) e manda ao servidor. Devolve None se não há o que
        emitir (servidor sem cota, revogado ou que ainda não informou o código da instalação)."""
        with self._lock:
            doc_lic, lic = self._exigir()
            r = self._cota(uid)
            srv = self.banco.um("SELECT nome, revogado, codigo_instalacao FROM servidores WHERE uid = %s", (uid,))
            if not r or r["limites"] is None or not srv or srv["revogado"]:
                return None
            if not srv["codigo_instalacao"]:
                self.banco.executar("UPDATE cotas SET erro = %s WHERE servidor_uid = %s",
                                    ("o servidor ainda não se apresentou à Central (código da instalação)", uid))
                return None
            lim = r["limites"]
            seq = int(r["seq"]) + 1
            agora = time.time()
            valida = agora + int(lic.get("tolerancia_dias") or cadeia.TOLERANCIA_PADRAO) * 86400
            mods = {}
            for m, info in (lim.get("modulos") or {}).items():
                lm = lic["modulos"].get(m) or {}
                d = {"vencimento": lm.get("vencimento") or lic["vencimento"]}
                if lm.get("recursos"):
                    d["recursos"] = lm["recursos"]
                d.update(info or {})
                mods[m] = d
            dados = {"tipo": "cota", "id": str(uuid.uuid4()), "seq": seq, "licenca": lic["id"],
                     "central": lic["central"], "servidor": uid, "instalacao": srv["codigo_instalacao"],
                     **{k: int(lim.get(k) or 0) for k in cadeia.SOMADOS},
                     **{k: int(lic.get(k) or 0) for k in cadeia.POR_SERVIDOR},
                     "cliente": lic.get("cliente"), "plano": lic.get("plano"),
                     "vencimento": lic["vencimento"], "modulos": mods, "emitida": agora, "valida_ate": valida}
            doc = cadeia.assinar(dados, self.chave(), cadeia.FORMATO_COTA)
            cadeia.verificar_cota(doc, lic)   # a Central nunca manda o que o servidor recusaria
            ts_valida = dt.datetime.fromtimestamp(valida, dt.timezone.utc)
            with self.banco.conexao() as c:
                c.execute("INSERT INTO cotas_emitidas (servidor_uid, seq, licenca_id, limites, valida_ate) "
                          "VALUES (%s,%s,%s,%s,%s)", (uid, seq, lic["id"], jsonb(lim), ts_valida))
                c.execute("UPDATE cotas SET seq = %s, emitida = now(), valida_ate = %s, licenca_id = %s, erro = '', "
                          "servidor_nome = %s WHERE servidor_uid = %s", (seq, ts_valida, lic["id"], srv["nome"], uid))
            self._substituir_comandos(uid)
            cid = self.central.criar_comando(uid, "licenca.cota", {"licenca_central": doc_lic, "cota": doc},
                                             usuario or "Central (renovação)")
            self.banco.executar("UPDATE cotas SET cmd = %s WHERE servidor_uid = %s", (cid, uid))
            return {"seq": seq, "valida_ate": valida, "cmd": cid, "online": self.central.online(uid)}

    # ------------------------------------------------------------------ transferência
    def transferir(self, origem: str, destino: str, chave: str, n: int, usuario: str, ip: str = "") -> dict:
        with self._lock:
            _, lic = self._exigir()
            if origem == destino:
                raise ErroLicenca("Origem e destino são o mesmo servidor")
            tot = totais(lic)
            if chave not in tot:
                raise ErroLicenca("Limite desconhecido")
            if not tot[chave]:
                raise ErroLicenca(f"A licença de central não limita {rotulo(chave)}: não há o que transferir")
            if not isinstance(n, int) or n < 1:
                raise ErroLicenca("Quantidade inválida")
            so, sd = self._servidor(origem), self._servidor(destino)
            ro, rd = self._cota(origem), self._cota(destino)
            if not ro or ro["limites"] is None:
                raise ErroLicenca(f"{so['nome']} não tem cota", 409)
            if not rd or rd["limites"] is None:
                raise ErroLicenca(f"{sd['nome']} não tem cota: defina a cota dele primeiro", 409)
            lo, ld = json.loads(json.dumps(ro["limites"])), json.loads(json.dumps(rd["limites"]))
            if "." in chave:
                m, k = chave.split(".", 1)
                atual = int((lo["modulos"].get(m) or {}).get(k) or 0)
                if atual < n:
                    raise ErroLicenca(f"{so['nome']} tem só {atual} {rotulo(chave)}", 409)
                if atual == n:   # sem nada daquele limite, o módulo sai da cota da origem
                    lo["modulos"].pop(m, None)
                else:
                    lo["modulos"][m][k] = atual - n
                ld["modulos"].setdefault(m, {})
                ld["modulos"][m][k] = int(ld["modulos"][m].get(k) or 0) + n
            else:
                atual = int(lo.get(chave) or 0)
                if atual - n < 1:
                    raise ErroLicenca(f"{so['nome']} ficaria sem {rotulo(chave)} (tem {atual}; fica pelo menos 1)", 409)
                lo[chave] = atual - n
                ld[chave] = int(ld.get(chave) or 0) + n
            lo, ld = normalizar(lo, lic), normalizar(ld, lic)
            self.banco.executar("UPDATE cotas SET limites = %s, atualizado = now(), atualizado_por = %s "
                                "WHERE servidor_uid = %s", (jsonb(lo), usuario, origem))
            self.emitir(origem, usuario)
            detalhes = {"origem": origem, "destino": destino, "limite": chave, "quantidade": n}
            try:
                self._conferir_saldo(destino, ld, lic)
            except ErroLicenca:
                pend = {"limites": ld, "origem": origem, "origem_nome": so["nome"], "chave": chave, "n": n,
                        "desde": time.time(), "por": usuario}
                self.banco.executar("UPDATE cotas SET pendente = %s WHERE servidor_uid = %s", (jsonb(pend), destino))
                self.central.operacao(usuario, "cota transferida (aguardando a origem)",
                                      f"{so['nome']} → {sd['nome']}", detalhes, ip)
                return {"estado": "aguardando", "mensagem":
                        f"{so['nome']} já recebeu a redução. O aumento em {sd['nome']} vale assim que {so['nome']} "
                        "confirmar a cota nova (se estiver fora do ar, quando a cota antiga dele vencer)."}
            self.banco.executar("UPDATE cotas SET limites = %s, pendente = '{}', atualizado = now(), "
                                "atualizado_por = %s WHERE servidor_uid = %s", (jsonb(ld), usuario, destino))
            self.emitir(destino, usuario)
            self.central.operacao(usuario, "cota transferida", f"{so['nome']} → {sd['nome']}", detalhes, ip)
            return {"estado": "concluida", "mensagem": f"{n} {rotulo(chave)} de {so['nome']} para {sd['nome']}"}

    def processar_pendentes(self) -> int:
        """Aumentos pendentes que agora cabem no saldo (a origem confirmou ou a cota antiga dela venceu)."""
        feitos = 0
        with self._lock:
            pend = self.banco.todos("SELECT servidor_uid, servidor_nome, pendente FROM cotas WHERE limites IS NOT "
                                    "NULL AND pendente <> '{}'::jsonb")
            if not pend:
                return 0
            a = self.ativa()
            if not a:
                return 0
            lic = a[1]
            for r in pend:
                uid, p = str(r["servidor_uid"]), r["pendente"]
                try:
                    lim = normalizar(p["limites"], lic)
                    self._conferir_saldo(uid, lim, lic)
                except (ErroLicenca, KeyError, TypeError):
                    continue
                self.banco.executar("UPDATE cotas SET limites = %s, pendente = '{}', atualizado = now() "
                                    "WHERE servidor_uid = %s", (jsonb(lim), uid))
                self.emitir(uid, p.get("por") or "")
                self.central.operacao(p.get("por") or "", "cota transferida",
                                      f"{p.get('origem_nome') or p.get('origem')} → {r['servidor_nome']}",
                                      {"origem": p.get("origem"), "destino": uid, "limite": p.get("chave"),
                                       "quantidade": p.get("n"), "aplicada_depois": True})
                feitos += 1
        return feitos

    # ------------------------------------------------------------------ o que chega dos servidores
    def _confirmar(self, uid: str, seq: int) -> None:
        with self.banco.conexao() as c:
            n = c.execute("UPDATE cotas SET confirmada_seq = %s, confirmada_em = now(), erro = '' "
                          "WHERE servidor_uid = %s AND confirmada_seq <= %s", (seq, uid, seq)).rowcount
            if n:   # o servidor nunca volta para uma cota mais antiga que esta: as anteriores saem do saldo
                c.execute("DELETE FROM cotas_emitidas WHERE servidor_uid = %s AND seq < %s", (uid, seq))

    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str, resultado: dict) -> None:
        cmd = self.banco.um("SELECT tipo, dados FROM comandos WHERE id = %s", (cid,))
        if not cmd or cmd["tipo"] not in TIPOS_COMANDO:
            return
        nome = (self.banco.um("SELECT nome FROM servidores WHERE uid = %s", (uid,)) or {}).get("nome") or uid
        if not ok:
            if "substituído" in (detalhe or ""):
                return
            self.banco.executar("UPDATE cotas SET erro = %s WHERE servidor_uid = %s", (detalhe[:300], uid))
            self.central._alerta(uid, "licenca_cota", f"Servidor {nome} recusou a cota da Central: {detalhe}", "alta")
            return
        if cmd["tipo"] == "licenca.remover":
            ate = (cmd["dados"] or {}).get("seq")
            if isinstance(ate, int):
                with self.banco.conexao() as c:
                    c.execute("DELETE FROM cotas_emitidas WHERE servidor_uid = %s AND seq <= %s", (uid, ate))
                    c.execute("UPDATE cotas SET confirmada_seq = GREATEST(confirmada_seq, %s), confirmada_em = now() "
                              "WHERE servidor_uid = %s", (ate, uid))
        elif isinstance(resultado.get("seq"), int):
            self._confirmar(uid, resultado["seq"])
            self.central._resolver_alerta(uid, "licenca_cota")
            self.central._resolver_alerta(uid, "licenca_prazo")
        self.processar_pendentes()

    def inventario(self, uid: str, inv: dict) -> None:
        """O inventário diz qual cota o servidor tem: confirma mesmo se a resposta ao comando se perdeu."""
        lic = (inv.get("extra") or {}).get("licenca") or {}
        seq = lic.get("cota_seq")
        if not isinstance(seq, int) or not lic.get("central"):
            return
        try:
            if lic["central"] != self.codigo()["id"]:
                return
        except Exception:  # noqa: BLE001
            return
        r = self._cota(uid)
        if r and seq > int(r["confirmada_seq"] or 0):
            self._confirmar(uid, seq)
            self.central._resolver_alerta(uid, "licenca_prazo")
            self.processar_pendentes()

    # ------------------------------------------------------------------ renovação e avisos (laço da vigia)
    def vigiar(self) -> dict:
        out = {"renovadas": 0, "pendentes": 0}
        if not self.banco.um("SELECT 1 AS x FROM licencas_central WHERE ativa"):
            return out
        try:
            lic = self._exigir()[1]
        except ErroLicenca as e:
            self.central._alerta(None, "licenca_central", f"Licença de central com problema: {e}", "alta")
            return out
        self.central._resolver_alerta(None, "licenca_central")
        limite = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=config.RENOVAR_COTAS_H)
        for r in self.banco.todos(
                "SELECT c.servidor_uid FROM cotas c JOIN servidores s ON s.uid = c.servidor_uid "
                "WHERE c.limites IS NOT NULL AND NOT s.revogado AND s.codigo_instalacao <> '' AND "
                "(c.emitida IS NULL OR c.emitida < %s OR c.licenca_id IS DISTINCT FROM %s)", (limite, lic["id"])):
            uid = str(r["servidor_uid"])
            # Servidor fora do ar: a cota nova fica na fila (só a mais nova; a anterior é substituída)
            if self.emitir(uid, "Central (renovação)"):
                out["renovadas"] += 1
        out["pendentes"] = self.processar_pendentes()
        self.banco.executar("DELETE FROM cotas_emitidas WHERE valida_ate < now() - interval '1 day'")
        self._avisos()
        return out

    def _avisos(self, forcar: bool = False) -> None:
        if not forcar and time.time() < self._proximo_aviso:
            return
        self._proximo_aviso = time.time() + 600
        a = self.ativa()
        if not a:
            return
        lic = a[1]
        venc = _data(lic.get("vencimento"))
        if venc:
            dias = (venc - date.today()).days
            if dias <= AVISO_VENCIMENTO_DIAS:
                texto = (f"Licença de central {lic['id']} vencida desde {venc:%d/%m/%Y}" if dias < 0 else
                         f"Licença de central {lic['id']} vence em {dias} dia(s) ({venc:%d/%m/%Y}): fale com o "
                         "fornecedor para renovar")
                if not self.central._alerta(None, "licenca_vencimento", texto, "alta" if dias <= 7 else "media"):
                    self.banco.executar("UPDATE alertas SET mensagem = %s WHERE servidor_uid IS NULL AND tipo = "
                                        "'licenca_vencimento' AND resolvido_em IS NULL", (texto,))
            else:
                self.central._resolver_alerta(None, "licenca_vencimento")
        # Servidores com a cota confirmada perto do prazo (sem falar com a Central há dias)
        for r in self.banco.todos(
                "SELECT c.servidor_uid, c.servidor_nome, e.valida_ate FROM cotas c JOIN cotas_emitidas e "
                "ON e.servidor_uid = c.servidor_uid AND e.seq = c.confirmada_seq WHERE c.limites IS NOT NULL"):
            uid, restante = str(r["servidor_uid"]), r["valida_ate"].timestamp() - time.time()
            if restante < AVISO_PRAZO_S:
                self.central._alerta(uid, "licenca_prazo", (
                    f"Servidor {r['servidor_nome'] or uid} sem renovar a cota: "
                    + ("prazo esgotado, cadastros bloqueados nele" if restante <= 0 else
                       f"o prazo sem a Central acaba em {max(1, round(restante / 3600))} hora(s)")
                    + ". Reconecte-o à Central."), "alta")
            else:
                self.central._resolver_alerta(uid, "licenca_prazo")

    # ------------------------------------------------------------------ situação (tela)
    def situacao(self) -> dict:
        cod = self.codigo()
        out: dict = {**cod, "licenca": None, "erro": "", "totais": {}, "atribuido": {}, "comprometido": {},
                     "rotulos": {}, "servidores": []}
        r = self.banco.um("SELECT id, doc, instalada, instalada_por FROM licencas_central WHERE ativa")
        lic = None
        if r:
            try:
                lic = self._verificar(r["doc"])
            except ErroLicenca as e:
                out["erro"] = str(e)
            out["instalada"], out["instalada_por"] = _ts(r["instalada"]), r["instalada_por"]
        if lic:
            venc = _data(lic.get("vencimento"))
            out["licenca"] = {**{k: lic.get(k) for k in (
                "id", "central", "cliente", "plano", "modulos", "max_cameras", "max_cameras_ia", "max_usuarios",
                "max_empresas", "max_servidores", "tolerancia_dias", "vencimento", "emitida", "observacoes")},
                "dias_restantes": (venc - date.today()).days if venc else None}
            out["totais"] = totais(lic)
        comp = self.comprometido()
        cotas = {str(c["servidor_uid"]): c for c in self.banco.todos("SELECT * FROM cotas")}
        srvs = self.banco.todos(
            "SELECT s.uid, s.nome, s.conectado, s.revogado, s.codigo_instalacao, i.nome AS instalacao, "
            "s.inventario->'extra'->'licenca' AS licenca_servidor FROM servidores s "
            "LEFT JOIN instalacoes i ON i.uid = s.instalacao_uid ORDER BY i.nome, s.nome")
        vistos = set()
        for s in srvs:
            uid = str(s["uid"])
            vistos.add(uid)
            if s["revogado"] and uid not in comp:
                continue
            out["servidores"].append(self._linha(uid, s["nome"], s["instalacao"], bool(s["conectado"]),
                                                 bool(s["revogado"]), s["licenca_servidor"], cotas.get(uid),
                                                 comp.get(uid)))
        for uid, c in cotas.items():   # removidos da Central que ainda seguram saldo
            if uid not in vistos and uid in comp:
                out["servidores"].append(self._linha(uid, c["servidor_nome"], "", False, True, None, c, comp[uid]))
        for s in out["servidores"]:
            for k, v in valores(s["limites"]).items():
                out["atribuido"][k] = out["atribuido"].get(k, 0) + v
        for v in comp.values():
            for k, n in v.items():
                out["comprometido"][k] = out["comprometido"].get(k, 0) + n
        out["rotulos"] = {k: rotulo(k) for k in set(out["totais"]) | set(out["comprometido"])}
        return out

    @staticmethod
    def _linha(uid, nome, instalacao, online, removido, lic_srv, c, comp) -> dict:
        c = c or {}
        return {"uid": uid, "nome": nome or uid[:8], "instalacao": instalacao or "", "online": online,
                "removido": removido, "limites": c.get("limites"), "seq": c.get("seq") or 0,
                "confirmada_seq": c.get("confirmada_seq") or 0, "confirmada_em": _ts(c.get("confirmada_em")),
                "emitida": _ts(c.get("emitida")), "valida_ate": _ts(c.get("valida_ate")), "erro": c.get("erro") or "",
                "pendente": c.get("pendente") or None, "comprometido": comp or {},
                "licenca_servidor": lic_srv or None}
