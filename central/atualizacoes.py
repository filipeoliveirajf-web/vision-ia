"""D7: atualização dos servidores em lotes, com verificação de saúde e reversão.

O administrador envia à Central um pacote ``.vupd`` assinado pelo fornecedor (a Central confere a assinatura e
cada arquivo antes de aceitar) e escolhe os servidores, quantos por lote e se o primeiro lote é um servidor só
(piloto). Para cada servidor do lote:

1. ``atualizacao.instalar``: o servidor baixa o pacote da Central por HTTPS, confere tudo de novo, faz backup,
   aplica e reinicia;
2. quando volta conectado com a versão nova, ``atualizacao.verificar``: o próprio servidor diz se está de pé
   (versão, banco e serviços críticos);
3. lote inteiro bem: começa o próximo. Qualquer falha (recusa, sem resposta no prazo, voltou sozinho para a
   versão anterior, verificação ruim) **interrompe a implantação**: o servidor com problema recebe
   ``atualizacao.reverter`` e, com "reverter o lote" ligado, também os que já tinham atualizado nela.

Nenhum passo depende de o servidor estar no ar na hora: os comandos esperam na Central. O prazo conta a partir
de cada passo; servidor fora do ar além do prazo conta como falha.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import secrets
import threading
import uuid
from pathlib import Path

from app.protocolo import pacote_atualizacao

from . import config

log = logging.getLogger("central.atualizacoes")
MAX_PACOTE = 800 * 1024 * 1024
TIPOS = ("atualizacao.instalar", "atualizacao.verificar", "atualizacao.reverter")
EM_CURSO = ("instalando", "reiniciando", "verificando")


class ErroAtualizacao(ValueError):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


class Atualizacoes:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ pacotes
    @property
    def pasta(self) -> Path:
        p = config.DIR / "pacotes"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def arquivo(self, pid: str) -> Path:
        if not (len(pid) == 16 and all(c in "0123456789abcdef" for c in pid)):
            raise ErroAtualizacao("Pacote inválido", 404)
        return self.pasta / f"{pid}.vupd"

    def novo_envio(self) -> Path:
        """Arquivo temporário para gravar um pacote sendo enviado (na mesma pasta: no fim só muda de nome)."""
        return self.pasta / f".recebendo-{uuid.uuid4().hex}"

    def receber(self, tmp: Path, usuario: str) -> dict:
        """Confere o pacote gravado em ``tmp`` (assinatura e cada arquivo) e o guarda. Devolve o resumo."""
        try:
            total = tmp.stat().st_size
            if not total:
                raise ErroAtualizacao("Arquivo vazio")
            if total > MAX_PACOTE:
                raise ErroAtualizacao("Pacote grande demais", 413)
            try:
                pem = Path(self.central.licencas.arquivo_fornecedor).read_bytes()
            except OSError:
                raise ErroAtualizacao("Chave pública do fornecedor não encontrada nesta instalação da Central",
                                      500) from None
            try:
                info = pacote_atualizacao.conferir(tmp, pem)
            except pacote_atualizacao.ErroPacote as e:
                raise ErroAtualizacao(str(e)) from None
            h = hashlib.sha256()
            with open(tmp, "rb") as f:
                for parte in iter(lambda: f.read(1 << 20), b""):
                    h.update(parte)
            sha = h.hexdigest()
            pid = sha[:16]
            os.replace(tmp, self.arquivo(pid))
        finally:
            tmp.unlink(missing_ok=True)
        self.banco.executar(
            "INSERT INTO pacotes (id, versao, versao_minima, notas, tamanho, sha256, token, enviado_por) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
            (pid, info["versao"], info["versao_minima"], info["notas"], total, sha, secrets.token_urlsafe(24), usuario))
        return {"id": pid, "sha256": sha, "tamanho": total, **info}

    def pacote(self, pid: str) -> dict:
        r = self.banco.um("SELECT * FROM pacotes WHERE id = %s", (pid,))
        if not r:
            raise ErroAtualizacao("Pacote não encontrado", 404)
        return dict(r)

    def para_download(self, pid: str, token: str) -> Path:
        """Arquivo do pacote para um servidor baixar (token do pacote, que só vai nos comandos)."""
        r = self.pacote(pid)
        if not token or not secrets.compare_digest(token, r["token"]):
            raise ErroAtualizacao("Sem permissão", 403)
        f = self.arquivo(pid)
        if not f.exists():
            raise ErroAtualizacao("Arquivo do pacote não está mais na Central", 404)
        return f

    def apagar_pacote(self, pid: str) -> None:
        if self.banco.um("SELECT 1 FROM implantacoes WHERE pacote_id = %s AND estado = 'andamento'", (pid,)):
            raise ErroAtualizacao("Há uma implantação em andamento com este pacote", 409)
        self.arquivo(pid).unlink(missing_ok=True)
        self.banco.executar("DELETE FROM pacotes WHERE id = %s AND NOT EXISTS "
                            "(SELECT 1 FROM implantacoes WHERE pacote_id = %s)", (pid, pid))

    # ------------------------------------------------------------------ implantação
    def criar(self, pid: str, servidores: list[str] | None, por_lote: int, piloto: bool, prazo_min: int,
              reverter_lote: bool, usuario: str) -> dict:
        with self._lock:
            pac = self.pacote(pid)
            if not self.arquivo(pid).exists():
                raise ErroAtualizacao("Arquivo do pacote não está mais na Central: envie de novo", 409)
            if not 1 <= por_lote <= 100 or not 5 <= prazo_min <= 240:
                raise ErroAtualizacao("Servidores por lote de 1 a 100 e prazo de 5 a 240 minutos")
            if self.banco.um("SELECT 1 FROM implantacoes WHERE estado = 'andamento'"):
                raise ErroAtualizacao("Já há uma atualização em andamento: espere terminar ou cancele", 409)
            todos = self.banco.todos("SELECT s.uid, s.nome, s.versao FROM servidores s JOIN instalacoes i "
                                     "ON i.uid = s.instalacao_uid WHERE NOT s.revogado ORDER BY i.nome, s.nome")
            if servidores is not None:
                quer = {str(uuid.UUID(u)) for u in servidores}
                todos = [s for s in todos if str(s["uid"]) in quer]
            alvo = pacote_atualizacao.versao(pac["versao"])
            minima = pacote_atualizacao.versao(pac["versao_minima"] or "0.1")
            entram, fora = [], []
            for s in todos:
                try:
                    v = pacote_atualizacao.versao(s["versao"])
                except pacote_atualizacao.ErroPacote:
                    fora.append({"nome": s["nome"], "motivo": "versão desconhecida"})
                    continue
                if v >= alvo:
                    fora.append({"nome": s["nome"], "motivo": f"já está na {s['versao']}"})
                elif v < minima:
                    fora.append({"nome": s["nome"], "motivo": f"precisa estar na {pac['versao_minima']} ou mais nova"})
                else:
                    entram.append(s)
            if not entram:
                raise ErroAtualizacao("Nenhum servidor escolhido precisa desta atualização"
                                      + (f" ({'; '.join(f['nome'] + ': ' + f['motivo'] for f in fora[:5])})" if fora else ""))
            iid = str(self.banco.um(
                "INSERT INTO implantacoes (pacote_id, versao, prazo_min, reverter_lote, criada_por) "
                "VALUES (%s,%s,%s,%s,%s) RETURNING id", (pid, pac["versao"], prazo_min, reverter_lote, usuario))["id"])
            lote, n = 1, 0
            for i, s in enumerate(entram):
                if (piloto and i == 1) or (n and n >= por_lote):
                    lote, n = lote + 1, 0
                self.banco.executar("INSERT INTO implantacao_servidores (implantacao_id, servidor_uid, lote, versao_antes) "
                                    "VALUES (%s,%s,%s,%s)", (iid, s["uid"], lote, s["versao"]))
                n += 1
            self.vigiar()
            return {"id": iid, "servidores": len(entram), "lotes": lote, "fora": fora}

    def cancelar(self, iid: str, usuario: str) -> None:
        with self._lock:
            imp = self._impl(iid)
            if imp["estado"] != "andamento":
                raise ErroAtualizacao("A implantação não está em andamento", 409)
            self._encerrar(iid, "cancelada", f"cancelada por {usuario}")

    def reverter(self, iid: str, usuario: str) -> int:
        """Volta todos os servidores que já atualizaram nesta implantação (os que estão no meio, ao terminarem)."""
        with self._lock:
            imp = self._impl(iid)
            if imp["estado"] == "revertida":
                raise ErroAtualizacao("Já revertida", 409)
            self.banco.executar("UPDATE implantacoes SET reverter_lote = TRUE WHERE id = %s", (iid,))
            self._encerrar(iid, "revertida", f"revertida por {usuario}")
            n = 0
            for r in self._linhas(iid):
                if r["estado"] == "ok":
                    self._mandar_reverter(iid, r, imp["versao"], "reversão pedida")
                    n += 1
            return n

    def _impl(self, iid: str) -> dict:
        try:
            iid = str(uuid.UUID(str(iid)))
        except ValueError:
            raise ErroAtualizacao("Implantação não encontrada", 404) from None
        r = self.banco.um("SELECT * FROM implantacoes WHERE id = %s", (iid,))
        if not r:
            raise ErroAtualizacao("Implantação não encontrada", 404)
        return dict(r)

    def _linhas(self, iid: str) -> list[dict]:
        return self.banco.todos("SELECT * FROM implantacao_servidores WHERE implantacao_id = %s ORDER BY lote",
                                (iid,))

    def _estado(self, iid: str, uid, estado: str, detalhe: str = "", cmd: str | None = None) -> None:
        self.banco.executar("UPDATE implantacao_servidores SET estado = %s, detalhe = %s, desde = now(), "
                            "cmd = COALESCE(%s, cmd) WHERE implantacao_id = %s AND servidor_uid = %s",
                            (estado, detalhe[:300], cmd, iid, uid))

    def _cancelar_cmd(self, cmd) -> None:
        if cmd:
            self.banco.executar("UPDATE comandos SET concluido_em = now(), ok = FALSE, detalhe = 'cancelado pela "
                                "atualização em lote' WHERE id = %s AND concluido_em IS NULL", (cmd,))

    def _encerrar(self, iid: str, estado: str, motivo: str) -> None:
        self.banco.executar("UPDATE implantacoes SET estado = %s, motivo = %s, terminada = now() "
                            "WHERE id = %s AND estado = 'andamento'", (estado, motivo[:300], iid))
        for r in self._linhas(iid):
            if r["estado"] == "aguardando":
                self._estado(iid, r["servidor_uid"], "nao_iniciado", "a implantação parou antes deste lote")
        self.central.operacao("", f"atualização {estado}", "", {"implantacao": iid, "motivo": motivo})

    def _mandar(self, iid: str, r: dict, tipo: str, dados: dict, estado: str, detalhe: str = "") -> None:
        uid = str(r["servidor_uid"])
        cid = self.central.criar_comando(uid, tipo, {**dados, "implantacao": iid}, "Central (atualização em lote)")
        self._estado(iid, uid, estado, detalhe, cid)

    def _mandar_reverter(self, iid: str, r: dict, versao: str, motivo: str) -> None:
        self._mandar(iid, r, "atualizacao.reverter", {"versao": versao}, "revertendo", motivo)

    def _falhou(self, imp: dict, r: dict, motivo: str, aplicada: bool) -> None:
        """Servidor com problema: reverte (se chegou a aplicar) e interrompe a implantação."""
        iid = str(imp["id"])
        if aplicada:
            self._mandar_reverter(iid, r, imp["versao"], motivo)
        else:
            self._estado(iid, r["servidor_uid"], "falhou", motivo)
        self._interromper(imp, r, motivo)

    def _interromper(self, imp: dict, r: dict, motivo: str) -> None:
        iid = str(imp["id"])
        if imp["estado"] == "andamento":
            nome = (self.banco.um("SELECT nome FROM servidores WHERE uid = %s", (r["servidor_uid"],)) or {}).get("nome")
            self._encerrar(iid, "interrompida", f"{nome or r['servidor_uid']}: {motivo}")
            imp["estado"] = "interrompida"
            if imp["reverter_lote"]:
                for o in self._linhas(iid):
                    if o["estado"] == "ok":
                        self._mandar_reverter(iid, o, imp["versao"], "outro servidor do lote falhou")

    # ------------------------------------------------------------------ respostas e vigia
    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str, resultado: dict) -> None:
        with self._lock:
            r = self.banco.um("SELECT s.*, c.tipo FROM implantacao_servidores s JOIN comandos c ON c.id = s.cmd "
                              "WHERE s.cmd = %s AND s.servidor_uid = %s", (cid, uid))
            if not r:
                return
            r = dict(r)
            imp = self._impl(str(r["implantacao_id"]))
            iid = str(imp["id"])
            tipo = r["tipo"]
            if tipo == "atualizacao.instalar" and r["estado"] == "instalando":
                if not ok:
                    self._falhou(imp, r, f"recusou a atualização: {detalhe}", aplicada=False)
                elif resultado.get("ja_atualizado"):
                    self._mandar(iid, r, "atualizacao.verificar", {"versao": imp["versao"]}, "verificando",
                                 "já estava na versão nova")
                else:
                    self._estado(iid, uid, "reiniciando", "aplicada; esperando o servidor voltar")
            elif tipo == "atualizacao.verificar" and r["estado"] == "verificando":
                if ok:
                    self._estado(iid, uid, "ok", detalhe)
                    if imp["estado"] in ("interrompida", "revertida") and imp["reverter_lote"]:
                        self._mandar_reverter(iid, r, imp["versao"], "a implantação foi interrompida")
                else:
                    self._falhou(imp, r, f"verificação depois de atualizar: {detalhe}", aplicada=True)
            elif tipo == "atualizacao.reverter" and r["estado"] == "revertendo":
                self._estado(iid, uid, "revertido" if ok else "erro_reversao",
                             detalhe if ok else f"não reverteu: {detalhe}")
            self._avancar(imp)

    def _avancar(self, imp: dict) -> None:
        if imp["estado"] != "andamento":
            return
        iid = str(imp["id"])
        linhas = self._linhas(iid)
        lote = int(imp["lote_atual"])
        atuais = [r for r in linhas if r["lote"] == lote]
        if atuais and all(r["estado"] == "ok" for r in atuais):
            if any(r["lote"] > lote for r in linhas):
                self.banco.executar("UPDATE implantacoes SET lote_atual = lote_atual + 1 WHERE id = %s", (iid,))
                imp["lote_atual"] = lote + 1
                self.central.operacao("", "atualização: próximo lote", "", {"implantacao": iid, "lote": lote + 1})
            else:
                self.banco.executar("UPDATE implantacoes SET estado = 'concluida', terminada = now() WHERE id = %s",
                                    (iid,))
                imp["estado"] = "concluida"
                self.central.operacao("", "atualização concluída", "", {"implantacao": iid, "versao": imp["versao"]})
                return
        pac = self.pacote(imp["pacote_id"])
        for r in self._linhas(iid):
            if r["lote"] == imp["lote_atual"] and r["estado"] == "aguardando":
                self._mandar(iid, r, "atualizacao.instalar",
                             {"versao": imp["versao"], "pacote": pac["id"], "caminho": f"/api/agente/pacotes/{pac['id']}",
                              "token": pac["token"], "sha256": pac["sha256"], "tamanho": int(pac["tamanho"])},
                             "instalando", "mandado ao servidor")

    def vigiar(self, agora: dt.datetime | None = None) -> None:
        with self._lock:
            imps = self.banco.todos("SELECT DISTINCT i.* FROM implantacoes i JOIN implantacao_servidores s "
                                    "ON s.implantacao_id = i.id WHERE i.estado = 'andamento' OR s.estado = ANY(%s)",
                                    (list(EM_CURSO),))
            for imp in imps:
                imp = dict(imp)
                self._vigiar(imp, agora or dt.datetime.now(dt.timezone.utc))
                self._avancar(imp)

    def _vigiar(self, imp: dict, agora: dt.datetime) -> None:
        iid = str(imp["id"])
        prazo = dt.timedelta(minutes=int(imp["prazo_min"]))
        for r in self._linhas(iid):
            if r["estado"] not in EM_CURSO:
                continue
            s = self.banco.um("SELECT conectado, conectado_desde, versao FROM servidores WHERE uid = %s",
                              (r["servidor_uid"],))
            if not s:
                continue
            vencido = agora - r["desde"] > prazo
            if r["estado"] == "reiniciando":
                voltou = s["conectado"] and s["conectado_desde"] and s["conectado_desde"] > r["desde"]
                if voltou and s["versao"] == imp["versao"]:
                    self._mandar(iid, r, "atualizacao.verificar", {"versao": imp["versao"]}, "verificando",
                                 "voltou com a versão nova; conferindo")
                elif voltou and s["versao"] == r["versao_antes"]:
                    # o supervisor do servidor já voltou a versão anterior (a nova caiu ao subir)
                    self._estado(iid, r["servidor_uid"], "revertido",
                                 "a versão nova não subiu: o servidor voltou sozinho para a anterior")
                    self._interromper(imp, r, "a versão nova não subiu (o servidor voltou sozinho para a anterior)")
                elif vencido:
                    self._falhou(imp, r, f"não voltou em {imp['prazo_min']} min depois de atualizar", aplicada=True)
            elif vencido:
                self._cancelar_cmd(r["cmd"])
                if r["estado"] == "instalando":
                    self._falhou(imp, r, f"sem resposta em {imp['prazo_min']} min (fora do ar?)", aplicada=False)
                else:
                    self._falhou(imp, r, f"verificação sem resposta em {imp['prazo_min']} min", aplicada=True)

    # ------------------------------------------------------------------ tela
    def situacao(self) -> dict:
        pacs = [{**{k: v for k, v in dict(p).items() if k != "token"}, "enviado": p["enviado"].timestamp(),
                 "arquivo": self.arquivo(p["id"]).exists()}
                for p in self.banco.todos("SELECT * FROM pacotes ORDER BY enviado DESC LIMIT 20")]
        imps = []
        for i in self.banco.todos("SELECT * FROM implantacoes ORDER BY criada DESC LIMIT 10"):
            linhas = self.banco.todos(
                "SELECT s.*, v.nome, v.versao AS versao_agora, v.conectado, inst.nome AS instalacao "
                "FROM implantacao_servidores s JOIN servidores v ON v.uid = s.servidor_uid "
                "JOIN instalacoes inst ON inst.uid = v.instalacao_uid WHERE s.implantacao_id = %s "
                "ORDER BY s.lote, inst.nome, v.nome", (i["id"],))
            imps.append({"id": str(i["id"]), "versao": i["versao"], "pacote_id": i["pacote_id"], "estado": i["estado"],
                         "lote_atual": i["lote_atual"], "lotes": max((r["lote"] for r in linhas), default=0),
                         "prazo_min": i["prazo_min"], "reverter_lote": i["reverter_lote"],
                         "criada": i["criada"].timestamp(), "criada_por": i["criada_por"],
                         "terminada": i["terminada"].timestamp() if i["terminada"] else None, "motivo": i["motivo"],
                         "servidores": [{"uid": str(r["servidor_uid"]), "nome": r["nome"], "instalacao": r["instalacao"],
                                         "lote": r["lote"], "estado": r["estado"], "detalhe": r["detalhe"],
                                         "versao_antes": r["versao_antes"], "versao_agora": r["versao_agora"],
                                         "online": bool(r["conectado"]), "desde": r["desde"].timestamp()}
                                        for r in linhas]})
        srvs = [{"uid": str(s["uid"]), "nome": s["nome"], "versao": s["versao"], "instalacao": s["instalacao"],
                 "online": bool(s["conectado"])}
                for s in self.banco.todos("SELECT s.uid, s.nome, s.versao, s.conectado, i.nome AS instalacao "
                                          "FROM servidores s JOIN instalacoes i ON i.uid = s.instalacao_uid "
                                          "WHERE NOT s.revogado ORDER BY i.nome, s.nome")]
        return {"pacotes": pacs, "implantacoes": imps, "servidores": srvs}

