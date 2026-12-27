"""D4 — distribuição de câmeras e tarefas de IA entre os servidores de uma instalação.

* **Catálogo**: cada câmera (identificador global) com o servidor em que roda agora, a carga que pede à IA e as
  tarefas de IA (detecção, placas, faces) com estado e erro — tudo do inventário que os servidores mandam.
* **Limites**: por servidor, o máximo de câmeras (definido aqui) e a capacidade da IA **medida** no próprio
  servidor (ao vivo ou pela medição de capacidade). Nunca uma capacidade presumida: sem medição, o servidor não
  recebe câmera com analíticos automaticamente. A **reserva** (padrão 20%) fica livre para picos.
* **Modos** por instalação: *manual* (só quem opera transfere), *assistido* (a Central sugere e alguém aprova) e
  *automático* (a Central transfere sozinha). Câmeras *fixas* nunca saem do servidor por decisão automática.
* **Transferência**: a Central manda ``camera.importar`` ao destino (configuração guardada aqui, cifrada) e, com
  o destino confirmando, ``camera.liberar`` à origem (que desliga a câmera e mantém as gravações). Se a origem
  estiver fora do ar, o comando espera por ela: ao voltar, a primeira coisa que recebe é desligar a câmera.
* **Quando redistribuir**: servidor sem comunicação além da tolerância; IA do servidor parada (placa de vídeo
  falhou sem volta, IA remota fora); IA no limite depois de perder a placa de vídeo (só processador).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from .banco import jsonb

log = logging.getLogger("central.distribuicao")

MODOS = ("manual", "assistido", "automatico")
PRIORIDADE = {"alta": 0, "normal": 1, "baixa": 2}
IA_OK = ("ok", "so_processador")
IA_PARADA = ("falhou", "remota_indisponivel", "parado")
IA_ROTULO = {"ok": "funcionando", "so_processador": "só no processador", "falhou": "falhou",
             "remota_indisponivel": "IA remota fora do ar", "parado": "parada", "desligada": "sem IA"}
# D5: situações da licença do servidor que aceitam câmera nova (as outras bloqueiam cadastros lá)
LICENCA_OK = ("ativa", "carencia", "avaliacao")
LICENCA_ROTULO = {"vencida": "licença vencida", "invalida": "licença inválida", "avaliacao_encerrada":
                  "avaliação encerrada", "cota_vencida": "sem renovação da Central", "cota_invalida":
                  "cota da Central inválida"}
ESPERA_IMPORTAR = dt.timedelta(minutes=10)   # destino sem responder: a transferência falha (e é refeita depois)
NAO_REPETIR = dt.timedelta(minutes=30)       # destino que recusou a câmera não é tentado de novo por um tempo


def _n(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


class ErroDistribuicao(Exception):
    def __init__(self, msg: str, status: int = 409):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ cifra das configurações (chave fora do banco)
class Cofre:
    """As configurações das câmeras têm usuário e senha: ficam no banco cifradas com uma chave guardada na pasta
    da Central (ao lado da autoridade certificadora), não no banco."""

    def __init__(self, pasta: Path):
        from cryptography.fernet import Fernet

        arq = Path(pasta) / "cameras.chave"
        if not arq.exists():
            tmp = arq.with_suffix(".tmp")
            tmp.write_bytes(Fernet.generate_key())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            tmp.replace(arq)
        self._f = Fernet(arq.read_bytes().strip())

    def cifrar(self, texto: str) -> bytes:
        return self._f.encrypt(texto.encode())

    def abrir(self, blob: bytes) -> str:
        return self._f.decrypt(bytes(blob)).decode()


# ------------------------------------------------------------------ planejamento (função pura, testável)
@dataclass
class Servidor:
    uid: str
    nome: str = ""
    online: bool = True
    video: bool = True
    ia_estado: str = "ok"            # do processo de IA do servidor
    max_cameras: int | None = None   # limite definido na Central (None = sem limite definido)
    capacidade: float = 0.0          # análises/s medidas (0 = não medida)
    cameras: int = 0
    carga: float = 0.0
    # D5: licença efetiva do servidor (a dele ou a cota da Central), do inventário. 0 = sem limite ou não informada
    licenca_cameras: int = 0
    licenca_status: str = ""
    ocupadas_licenca: int = 0        # câmeras que contam na licença dele (ligadas ou não, menos as transferidas)

    def ia_aceita(self) -> bool:
        return self.ia_estado in IA_OK and self.capacidade > 0


@dataclass
class Camera:
    uid: str
    nome: str = ""
    servidor: str | None = None
    carga: float = 0.0               # 0 = sem analíticos
    prioridade: str = "normal"
    fixa: bool = False


@dataclass
class Plano:
    movimentos: list[tuple[Camera, Servidor]] = field(default_factory=list)
    sem_lugar: list[tuple[Camera, str]] = field(default_factory=list)


def motivo_recusa(srv: Servidor, cam: Camera, reserva: float) -> str | None:
    """Por que este servidor não pode receber a câmera agora (None = pode)."""
    if not srv.online:
        return "servidor fora do ar"
    if not srv.video:
        return "servidor sem a função de vídeo"
    if srv.max_cameras is None:
        return "limite de câmeras do servidor não definido na Central"
    if srv.cameras + 1 > srv.max_cameras:
        return f"servidor cheio ({srv.cameras} de {srv.max_cameras} câmeras)"
    if srv.licenca_status and srv.licenca_status not in LICENCA_OK:
        return f"licença do servidor não permite novas câmeras ({LICENCA_ROTULO.get(srv.licenca_status, srv.licenca_status)})"
    if srv.licenca_cameras and srv.ocupadas_licenca + 1 > srv.licenca_cameras:
        return f"licença do servidor cheia ({srv.ocupadas_licenca} de {srv.licenca_cameras} câmeras)"
    if cam.carga > 0:
        if srv.ia_estado not in IA_OK:
            return f"IA do servidor indisponível ({IA_ROTULO.get(srv.ia_estado, srv.ia_estado)})"
        if srv.capacidade <= 0:
            return "capacidade da IA do servidor ainda não medida"
        teto = srv.capacidade * (1 - reserva)
        if srv.carga + cam.carga > teto:
            return (f"IA do servidor sem folga ({_n(srv.carga + cam.carga)} de {_n(teto)} análises/s, "
                    f"com {round(reserva * 100)}% de reserva)")
    return None


def _ocupacao(srv: Servidor, cam: Camera) -> float:
    cams = (srv.cameras + 1) / srv.max_cameras if srv.max_cameras else 0.0
    ia = (srv.carga + cam.carga) / srv.capacidade if cam.carga > 0 and srv.capacidade > 0 else 0.0
    return max(cams, ia)


def planejar(cameras: list[Camera], servidores: list[Servidor], reserva: float,
             evitar: dict[str, set[str]] | None = None) -> Plano:
    """Lugar para cada câmera sem passar de nenhum limite. As mais importantes primeiro; cada uma vai para o
    servidor que fica menos ocupado com ela. O que não cabe fica em ``sem_lugar`` com o motivo."""
    evitar = evitar or {}
    plano = Plano()
    estado = {s.uid: Servidor(**s.__dict__) for s in servidores}   # cópia: o plano vai somando o que coloca
    for cam in sorted(cameras, key=lambda c: (PRIORIDADE.get(c.prioridade, 1), -c.carga, c.nome)):
        opcoes, motivos = [], []
        for s in estado.values():
            if s.uid == cam.servidor or s.uid in evitar.get(cam.uid, set()):
                continue
            m = motivo_recusa(s, cam, reserva)
            if m is None:
                opcoes.append(s)
            else:
                motivos.append(f"{s.nome or s.uid[:8]}: {m}")
        if not opcoes:
            plano.sem_lugar.append((cam, "; ".join(motivos) or "nenhum outro servidor na instalação"))
            continue
        alvo = min(opcoes, key=lambda s: (_ocupacao(s, cam), s.nome))
        alvo.cameras += 1
        alvo.ocupadas_licenca += 1
        alvo.carga += cam.carga
        plano.movimentos.append((cam, alvo))
    return plano


def excesso_de_ia(cameras: list[Camera], srv: Servidor, reserva: float) -> list[Camera]:
    """IA acima do teto (ex.: perdeu a placa de vídeo e voltou só no processador): as câmeras com analíticos de
    menor prioridade que precisam sair para o servidor voltar ao teto."""
    teto = srv.capacidade * (1 - reserva)
    if srv.capacidade <= 0 or srv.carga <= teto:
        return []
    sobra, saem = srv.carga, []
    for c in sorted([c for c in cameras if c.carga > 0 and not c.fixa],
                    key=lambda c: (-PRIORIDADE.get(c.prioridade, 1), c.carga)):
        if sobra <= teto:
            break
        saem.append(c)
        sobra -= c.carga
    return saem


# ------------------------------------------------------------------ Central: catálogo, limites e transferências
class Distribuicao:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self.cofre = Cofre(central.ac.pasta)

    # ---------------- catálogo (inventário e configurações que os servidores mandam)
    def inventario(self, uid: str, inv: dict) -> None:
        srv = self.banco.um("SELECT instalacao_uid FROM servidores WHERE uid = %s", (uid,))
        if not srv:
            return
        inst = srv["instalacao_uid"]
        vistas = []
        with self.banco.conexao() as c:
            for cam in inv.get("cameras") or []:
                cuid = cam.get("uid")
                if not cuid:
                    continue
                transferida = bool(cam.get("transferida_para"))
                tarefas = cam.get("tarefas") or []
                prio = next((t.get("prioridade") for t in tarefas if t.get("analitico") == "deteccao"), "normal")
                campos = (cam.get("nome") or "", cam.get("setor") or "", bool(cam.get("ativa")),
                          bool(cam.get("online")), bool(cam.get("sem_imagem")), bool(cam.get("grava")),
                          bool(cam.get("ia")), float(cam.get("carga") or 0), prio or "normal", jsonb(tarefas))
                if transferida:
                    # Desligada aqui porque foi para outro servidor: só atualiza se ninguém mais a tem
                    c.execute("INSERT INTO cameras (uid, instalacao_uid, servidor_origem, nome, setor, ativa) "
                              "VALUES (%s,%s,%s,%s,%s,FALSE) ON CONFLICT (uid) DO NOTHING",
                              (cuid, inst, uid, campos[0], campos[1]))
                    continue
                vistas.append(cuid)
                c.execute(
                    "INSERT INTO cameras (uid, servidor_uid, instalacao_uid, servidor_origem, nome, setor, ativa, "
                    "online, sem_imagem, grava, ia, carga, prioridade, tarefas, visto_em) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now()) "
                    "ON CONFLICT (uid) DO UPDATE SET servidor_uid = excluded.servidor_uid, "
                    "instalacao_uid = excluded.instalacao_uid, nome = excluded.nome, setor = excluded.setor, "
                    "ativa = excluded.ativa, online = excluded.online, sem_imagem = excluded.sem_imagem, "
                    "grava = excluded.grava, ia = excluded.ia, carga = excluded.carga, "
                    "prioridade = excluded.prioridade, tarefas = excluded.tarefas, visto_em = now() "
                    # Depois de uma transferência, quem manda é o destino: a cópia antiga na origem (ainda não
                    # desligada, ou religada à mão) não toma a câmera de volta no catálogo ("importando" com a câmera
                    # já no destino: o instante entre a troca de dono e o pedido de desligar na origem)
                    "WHERE cameras.servidor_uid IS NULL OR cameras.servidor_uid = excluded.servidor_uid OR NOT EXISTS "
                    "(SELECT 1 FROM transferencias t WHERE t.camera_uid = cameras.uid AND t.destino_uid = "
                    "cameras.servidor_uid AND t.estado IN ('importando', 'liberando', 'concluida'))",
                    (cuid, uid, inst, uid, *campos))
            # Câmeras que este servidor tinha e não tem mais (apagadas lá): saem do catálogo, menos as que estão
            # indo para outro servidor agora
            c.execute("DELETE FROM cameras WHERE servidor_uid = %s AND NOT (uid = ANY(%s::uuid[])) AND uid NOT IN "
                      "(SELECT camera_uid FROM transferencias WHERE estado = 'importando')", (uid, vistas))
        self._duplicadas(uid, vistas)

    def _duplicadas(self, uid: str, vistas: list[str]) -> None:
        """A mesma câmera ligada em dois servidores (alguém religou à mão a que foi transferida): alerta."""
        if not vistas:
            self.central._resolver_alerta(uid, "camera_duplicada")
            return
        r = self.banco.todos("SELECT k.camera_uid, k.camera_nome FROM transferencias k WHERE k.origem_uid = %s "
                             "AND k.estado = 'concluida' AND k.camera_uid = ANY(%s::uuid[]) AND NOT EXISTS ("
                             "SELECT 1 FROM transferencias k2 WHERE k2.camera_uid = k.camera_uid AND k2.criada > "
                             "k.criada)", (uid, vistas))
        if r:
            nomes = ", ".join(sorted({x["camera_nome"] for x in r}))[:300]
            self.central._alerta(uid, "camera_duplicada", f"Câmera ativa em dois servidores: {nomes} (foi "
                                 "transferida daqui e religada à mão)", "media")
        else:
            self.central._resolver_alerta(uid, "camera_duplicada")

    def configs(self, uid: str, msg) -> None:
        """Configurações completas das câmeras deste servidor (cifradas aqui)."""
        for cc in msg.cameras:
            try:
                cfg = json.loads(cc.json)
            except ValueError:
                continue
            nome = str(cfg.get("name") or "")[:120]
            self.banco.executar(
                "INSERT INTO cameras (uid, servidor_uid, instalacao_uid, servidor_origem, nome, config_cifrada, "
                "config_hash, config_em) SELECT %s, s.uid, s.instalacao_uid, s.uid, %s, %s, %s, now() "
                "FROM servidores s WHERE s.uid = %s "
                "ON CONFLICT (uid) DO UPDATE SET config_cifrada = excluded.config_cifrada, "
                "config_hash = excluded.config_hash, config_em = now() "
                "WHERE cameras.servidor_uid = excluded.servidor_uid OR cameras.servidor_uid IS NULL",
                (cc.uid, nome, self.cofre.cifrar(cc.json), cc.hash[:80], uid))

    def para_envio(self, tipo: str, dados: dict) -> dict:
        """O comando de importar guarda a configuração cifrada no banco; só é aberta na hora de enviar (pelo canal
        mTLS) ao servidor de destino."""
        if tipo == "camera.importar" and "config_cifrada" in dados:
            dados = dict(dados)
            dados["config"] = json.loads(self.cofre.abrir(dados.pop("config_cifrada").encode()))
        return dados

    def config_da_camera(self, cuid: str) -> dict | None:
        r = self.banco.um("SELECT config_cifrada FROM cameras WHERE uid = %s", (cuid,))
        if not r or not r["config_cifrada"]:
            return None
        return json.loads(self.cofre.abrir(r["config_cifrada"]))

    # ---------------- situação dos servidores (o que o planejamento usa)
    def config_instalacao(self, inst: str) -> dict:
        r = self.banco.um("SELECT modo, reserva, tolerancia_min, atualizado, atualizado_por FROM distribuicao "
                          "WHERE instalacao_uid = %s", (inst,))
        return dict(r) if r else {"modo": "manual", "reserva": 0.2, "tolerancia_min": 5, "atualizado": None,
                                  "atualizado_por": ""}

    def servidores(self, inst: str) -> list[dict]:
        """Servidores da instalação com limites, ocupação e capacidade da IA (com as transferências a caminho)."""
        rows = self.banco.todos(
            "SELECT s.uid, s.nome, s.conectado, s.ultimo_contato, s.funcoes, s.limites, s.metricas, s.revogado, "
            "s.ia_problema_desde, "
            "(SELECT count(*) FROM cameras k WHERE k.servidor_uid = s.uid AND k.ativa) AS cameras, "
            "(SELECT count(*) FROM cameras k WHERE k.servidor_uid = s.uid) AS na_licenca, "
            "s.inventario->'extra'->'licenca' AS licenca, "
            "(SELECT COALESCE(sum(k.carga), 0) FROM cameras k WHERE k.servidor_uid = s.uid AND k.ativa) AS carga, "
            "(SELECT count(*) FROM transferencias t WHERE t.destino_uid = s.uid AND t.estado = 'importando') "
            "AS chegando, "
            "(SELECT COALESCE(sum(k.carga), 0) FROM transferencias t JOIN cameras k ON k.uid = t.camera_uid "
            "WHERE t.destino_uid = s.uid AND t.estado = 'importando' AND k.servidor_uid IS DISTINCT FROM s.uid) "
            "AS carga_chegando "
            "FROM servidores s WHERE s.instalacao_uid = %s AND NOT s.revogado ORDER BY s.nome", (inst,))
        out = []
        for r in rows:
            m = r["metricas"] or {}
            lim = r["limites"] or {}
            out.append({
                "uid": str(r["uid"]), "nome": r["nome"], "online": bool(r["conectado"]),
                "ultimo_contato": r["ultimo_contato"].timestamp() if r["ultimo_contato"] else None,
                "video": "video" in (r["funcoes"] or []), "funcoes": list(r["funcoes"] or []),
                "ia_estado": m.get("ia_estado") or "", "ia_origem": m.get("ia_origem") or "",
                "capacidade": float(m.get("capacidade_ia") or 0),
                "capacidade_origem": m.get("capacidade_origem") or "",
                "demanda": float(m.get("demanda_ia") or 0),
                "max_cameras": lim.get("max_cameras"),
                "cameras": int(r["cameras"]) + int(r["chegando"]),
                "carga": round(float(r["carga"]) + float(r["carga_chegando"]), 2),
                "ia_problema_desde": r["ia_problema_desde"].timestamp() if r["ia_problema_desde"] else None,
                "licenca_cameras": int((r["licenca"] or {}).get("max_cameras") or 0),
                "licenca_status": str((r["licenca"] or {}).get("status") or ""),
                "ocupadas_licenca": int(r["na_licenca"]) + int(r["chegando"]),
            })
        return out

    @staticmethod
    def _srv(d: dict) -> Servidor:
        return Servidor(uid=d["uid"], nome=d["nome"], online=d["online"], video=d["video"],
                        ia_estado=d["ia_estado"] or "ok", max_cameras=d["max_cameras"], capacidade=d["capacidade"],
                        cameras=d["cameras"], carga=d["carga"], licenca_cameras=d["licenca_cameras"],
                        licenca_status=d["licenca_status"], ocupadas_licenca=d["ocupadas_licenca"])

    def _camera(self, cuid: str) -> dict:
        r = self.banco.um("SELECT k.*, s.nome AS servidor_nome FROM cameras k LEFT JOIN servidores s "
                          "ON s.uid = k.servidor_uid WHERE k.uid = %s", (cuid,))
        if not r:
            raise ErroDistribuicao("câmera não encontrada no catálogo", 404)
        return r

    @staticmethod
    def _cam(r: dict) -> Camera:
        return Camera(uid=str(r["uid"]), nome=r["nome"], servidor=str(r["servidor_uid"]) if r["servidor_uid"] else None,
                      carga=float(r["carga"] or 0) if r["ia"] else 0.0, prioridade=r["prioridade"], fixa=r["fixa"])

    # ---------------- limites e modo
    def definir_limites(self, uid: str, max_cameras: int | None, usuario: str) -> None:
        if max_cameras is not None and not 0 <= max_cameras <= 10000:
            raise ErroDistribuicao("limite de câmeras inválido (0 a 10.000)", 400)
        n = self.banco.executar("UPDATE servidores SET limites = limites || %s WHERE uid = %s",
                                (jsonb({"max_cameras": max_cameras}), uid))
        if not n:
            raise ErroDistribuicao("servidor não encontrado", 404)
        self.central.operacao(usuario, "limite de câmeras alterado", uid, {"max_cameras": max_cameras})

    def definir_modo(self, inst: str, modo: str, reserva: float, tolerancia_min: int, usuario: str) -> dict:
        if modo not in MODOS:
            raise ErroDistribuicao("modo inválido (manual, assistido ou automatico)", 400)
        if not 0 <= reserva <= 0.8:
            raise ErroDistribuicao("reserva inválida (0% a 80%)", 400)
        if not 1 <= tolerancia_min <= 1440:
            raise ErroDistribuicao("tolerância inválida (1 a 1440 minutos)", 400)
        if not self.banco.um("SELECT 1 FROM instalacoes WHERE uid = %s", (inst,)):
            raise ErroDistribuicao("instalação não encontrada", 404)
        self.banco.executar(
            "INSERT INTO distribuicao (instalacao_uid, modo, reserva, tolerancia_min, atualizado, atualizado_por) "
            "VALUES (%s,%s,%s,%s, now(), %s) ON CONFLICT (instalacao_uid) DO UPDATE SET modo = excluded.modo, "
            "reserva = excluded.reserva, tolerancia_min = excluded.tolerancia_min, atualizado = now(), "
            "atualizado_por = excluded.atualizado_por", (inst, modo, reserva, tolerancia_min, usuario))
        if modo == "manual":
            self.banco.executar("UPDATE sugestoes SET estado = 'vencida', decidida = now() WHERE instalacao_uid = %s "
                                "AND estado = 'aberta'", (inst,))
        self.central.operacao(usuario, "distribuição alterada", inst,
                              {"modo": modo, "reserva": reserva, "tolerancia_min": tolerancia_min})
        return self.config_instalacao(inst)

    def fixar(self, cuid: str, fixa: bool, usuario: str) -> None:
        self._camera(cuid)
        self.banco.executar("UPDATE cameras SET fixa = %s WHERE uid = %s", (fixa, cuid))
        if fixa:
            self.banco.executar("UPDATE sugestoes SET estado = 'vencida', decidida = now() WHERE camera_uid = %s "
                                "AND estado = 'aberta'", (cuid,))
        self.central.operacao(usuario, "câmera fixada" if fixa else "câmera liberada para redistribuir", cuid)

    # ---------------- transferência
    def destinos(self, cuid: str) -> list[dict]:
        """Para a tela: cada servidor da instalação e se pode receber esta câmera agora (com o motivo)."""
        r = self._camera(cuid)
        inst = str(r["instalacao_uid"])
        reserva = float(self.config_instalacao(inst)["reserva"])
        cam = self._cam(r)
        out = []
        for d in self.servidores(inst):
            if d["uid"] == cam.servidor:
                continue
            out.append({"uid": d["uid"], "nome": d["nome"], "recusa": motivo_recusa(self._srv(d), cam, reserva)})
        return out

    def transferir(self, cuid: str, destino: str, motivo: str, usuario: str) -> dict:
        r = self._camera(cuid)
        if not r["config_cifrada"]:
            raise ErroDistribuicao("a Central ainda não recebeu a configuração desta câmera (servidor com versão "
                                   "anterior à 1.7 ou ainda não conectado)")
        inst = str(r["instalacao_uid"])
        if str(r["servidor_uid"] or "") == destino:
            raise ErroDistribuicao("a câmera já está neste servidor")
        alvo = next((d for d in self.servidores(inst) if d["uid"] == destino), None)
        if alvo is None:
            raise ErroDistribuicao("o destino não é um servidor desta instalação", 400)
        recusa = motivo_recusa(self._srv(alvo), self._cam(r), float(self.config_instalacao(inst)["reserva"]))
        if recusa:
            raise ErroDistribuicao(f"{alvo['nome'] or destino} não pode receber a câmera: {recusa}")
        if self.banco.um("SELECT 1 FROM transferencias WHERE camera_uid = %s AND estado = 'importando'", (cuid,)):
            raise ErroDistribuicao("já há uma transferência desta câmera em andamento")
        origem_nome = r["servidor_nome"] or ""
        t = self.banco.um(
            "INSERT INTO transferencias (camera_uid, camera_nome, instalacao_uid, origem_uid, destino_uid, motivo, "
            "criada_por) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (cuid, r["nome"], inst, r["servidor_uid"], destino, motivo[:300], usuario))
        tid = str(t["id"])
        cid = self.central.criar_comando(destino, "camera.importar",
                                         {"config_cifrada": bytes(r["config_cifrada"]).decode(), "origem": origem_nome,
                                          "transferencia": tid}, usuario)
        self.banco.executar("UPDATE transferencias SET cmd_importar = %s WHERE id = %s", (cid, tid))
        self.central.operacao(usuario, "transferência de câmera", r["nome"],
                              {"camera": cuid, "origem": origem_nome, "destino": alvo["nome"], "motivo": motivo})
        return self.transferencia(tid)

    def transferencia(self, tid: str) -> dict:
        r = self.banco.um("SELECT t.*, o.nome AS origem_nome, d.nome AS destino_nome FROM transferencias t "
                          "LEFT JOIN servidores o ON o.uid = t.origem_uid LEFT JOIN servidores d ON d.uid = t.destino_uid "
                          "WHERE t.id = %s", (tid,))
        return _serial(r) if r else {}

    def comando_concluido(self, uid: str, cid: str, ok: bool, detalhe: str, resultado: dict) -> None:
        """Resultado de camera.importar / camera.liberar: avança a transferência."""
        t = self.banco.um("SELECT * FROM transferencias WHERE cmd_importar = %s OR cmd_liberar = %s", (cid, cid))
        if not t:
            return
        tid = str(t["id"])
        if str(t["cmd_importar"]) == cid and t["estado"] == "importando":
            if not ok:
                self.banco.executar("UPDATE transferencias SET estado = 'falhou', detalhe = %s, atualizada = now() "
                                    "WHERE id = %s", (f"o destino recusou: {detalhe}"[:500], tid))
                self.central._alerta(str(t["destino_uid"]), f"transferencia:{t['camera_uid']}",
                                     f"Transferência da câmera {t['camera_nome']} recusada pelo destino: {detalhe}"[:500],
                                     "media")
                return
            self.banco.executar("UPDATE cameras SET servidor_uid = %s, ativa = TRUE WHERE uid = %s",
                                (t["destino_uid"], t["camera_uid"]))
            destino = self.banco.um("SELECT nome FROM servidores WHERE uid = %s", (t["destino_uid"],))
            if t["origem_uid"]:
                lib = self.central.criar_comando(
                    str(t["origem_uid"]), "camera.liberar",
                    {"uid": str(t["camera_uid"]), "destino": (destino or {}).get("nome") or str(t["destino_uid"]),
                     "transferencia": tid}, t["criada_por"])
                self.banco.executar("UPDATE transferencias SET estado = 'liberando', cmd_liberar = %s, "
                                    "detalhe = %s, atualizada = now() WHERE id = %s",
                                    (lib, "rodando no destino; desligando na origem", tid))
            else:
                self.banco.executar("UPDATE transferencias SET estado = 'concluida', detalhe = %s, atualizada = now() "
                                    "WHERE id = %s", ("rodando no destino", tid))
            self.central._resolver_alerta(str(t["destino_uid"]), f"transferencia:{t['camera_uid']}")
        elif t["cmd_liberar"] and str(t["cmd_liberar"]) == cid:
            self.banco.executar("UPDATE transferencias SET estado = 'concluida', detalhe = %s, atualizada = now() "
                                "WHERE id = %s", ("concluída" if ok else f"rodando no destino; a origem respondeu: "
                                                                         f"{detalhe}"[:500], tid))

    # ---------------- sugestões (modo assistido)
    def aplicar_sugestao(self, sid: str, usuario: str) -> dict:
        s = self.banco.um("SELECT * FROM sugestoes WHERE id = %s AND estado = 'aberta'", (sid,))
        if not s:
            raise ErroDistribuicao("sugestão não encontrada ou já decidida", 404)
        t = self.transferir(str(s["camera_uid"]), str(s["destino_uid"]), f"sugestão aprovada: {s['motivo']}", usuario)
        self.banco.executar("UPDATE sugestoes SET estado = 'aplicada', decidida = now(), decidida_por = %s "
                            "WHERE id = %s", (usuario, sid))
        return t

    def descartar_sugestao(self, sid: str, usuario: str) -> None:
        n = self.banco.executar("UPDATE sugestoes SET estado = 'descartada', decidida = now(), decidida_por = %s "
                                "WHERE id = %s AND estado = 'aberta'", (usuario, sid))
        if not n:
            raise ErroDistribuicao("sugestão não encontrada ou já decidida", 404)

    # ---------------- vigia: quedas, IA parada, IA acima do teto
    def vigiar(self) -> dict:
        resumo = {"transferencias": 0, "sugestoes": 0, "sem_lugar": 0, "vencidas": 0}
        self.banco.executar(
            "UPDATE transferencias SET estado = 'falhou', detalhe = 'o destino não respondeu a tempo', "
            "atualizada = now() WHERE estado = 'importando' AND criada < %s", (_agora() - ESPERA_IMPORTAR,))
        self._marcar_problemas_de_ia()
        for inst in self.banco.todos("SELECT i.uid, COALESCE(d.modo, 'manual') AS modo, COALESCE(d.reserva, 0.2) "
                                     "AS reserva, COALESCE(d.tolerancia_min, 5) AS tolerancia_min FROM instalacoes i "
                                     "LEFT JOIN distribuicao d ON d.instalacao_uid = i.uid"):
            if inst["modo"] == "manual":
                continue
            r = self._vigiar_instalacao(str(inst["uid"]), inst["modo"], float(inst["reserva"]),
                                        int(inst["tolerancia_min"]))
            for k in resumo:
                resumo[k] += r.get(k, 0)
        return resumo

    def _marcar_problemas_de_ia(self) -> None:
        self.banco.executar(
            "UPDATE servidores SET ia_problema_desde = COALESCE(ia_problema_desde, now()) WHERE conectado AND "
            "metricas->>'ia_estado' = ANY(%s) AND 'video' = ANY(funcoes)", (list(IA_PARADA),))
        self.banco.executar(
            "UPDATE servidores SET ia_problema_desde = NULL WHERE ia_problema_desde IS NOT NULL AND "
            "(NOT conectado OR NOT (COALESCE(metricas->>'ia_estado', '') = ANY(%s)))", (list(IA_PARADA),))

    def _vigiar_instalacao(self, inst: str, modo: str, reserva: float, tolerancia_min: int) -> dict:
        agora = _agora()
        limite = agora - dt.timedelta(minutes=tolerancia_min)
        servidores = self.servidores(inst)
        precisa: dict[str, tuple[dict, str]] = {}   # câmera -> (linha, motivo)
        for d in servidores:
            cams = self.banco.todos("SELECT * FROM cameras WHERE servidor_uid = %s AND ativa AND NOT fixa AND "
                                    "config_cifrada IS NOT NULL", (d["uid"],))
            if not cams:
                continue
            fora = not d["online"] and (d["ultimo_contato"] is None or d["ultimo_contato"] < limite.timestamp())
            if fora:
                for c in cams:
                    precisa[str(c["uid"])] = (c, f"servidor {d['nome']} fora do ar há mais de {tolerancia_min} min")
                continue
            if not d["online"]:
                continue
            if d["ia_problema_desde"] and d["ia_problema_desde"] < limite.timestamp():
                for c in cams:
                    if c["ia"] and c["carga"]:
                        precisa[str(c["uid"])] = (c, f"IA do servidor {d['nome']} parada "
                                                     f"({IA_ROTULO.get(d['ia_estado'], d['ia_estado'])})")
                continue
            for c in excesso_de_ia([self._cam(c) for c in cams], self._srv(d), reserva):
                linha = next(x for x in cams if str(x["uid"]) == c.uid)
                precisa[c.uid] = (linha, (f"IA do servidor {d['nome']} acima do limite "
                                         f"({IA_ROTULO.get(d['ia_estado'], d['ia_estado'])}: {_n(d['carga'])} de "
                                         f"{_n(d['capacidade'])} análises/s)"))
        # Sugestões que deixaram de fazer sentido (o servidor voltou) vencem
        vencidas = self.banco.executar(
            "UPDATE sugestoes SET estado = 'vencida', decidida = now() WHERE instalacao_uid = %s AND estado = 'aberta' "
            "AND NOT (camera_uid = ANY(%s::uuid[]))", (inst, list(precisa)))
        resumo = {"vencidas": vencidas}
        if not precisa:
            return resumo
        ocupadas = {str(x["camera_uid"]) for x in self.banco.todos(
            "SELECT camera_uid FROM transferencias WHERE estado = 'importando' AND instalacao_uid = %s", (inst,))}
        evitar: dict[str, set[str]] = {}
        for x in self.banco.todos("SELECT camera_uid, destino_uid FROM transferencias WHERE estado = 'falhou' AND "
                                  "instalacao_uid = %s AND atualizada > %s", (inst, agora - NAO_REPETIR)):
            evitar.setdefault(str(x["camera_uid"]), set()).add(str(x["destino_uid"]))
        candidatas = [self._cam(linha) for cuid, (linha, _) in precisa.items() if cuid not in ocupadas]
        plano = planejar(candidatas, [self._srv(d) for d in servidores], reserva, evitar)
        n_t = n_s = 0
        for cam, alvo in plano.movimentos:
            motivo = precisa[cam.uid][1]
            if modo == "automatico":
                try:
                    self.transferir(cam.uid, alvo.uid, f"automática: {motivo}", "Central (automático)")
                    n_t += 1
                except ErroDistribuicao as e:
                    log.warning("redistribuição de %s: %s", cam.nome, e)
            else:
                n_s += self.banco.executar(
                    "INSERT INTO sugestoes (instalacao_uid, camera_uid, origem_uid, destino_uid, motivo) "
                    "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (camera_uid) WHERE estado = 'aberta' DO UPDATE SET "
                    "destino_uid = excluded.destino_uid, motivo = excluded.motivo",
                    (inst, cam.uid, cam.servidor, alvo.uid, motivo))
        if plano.sem_lugar:
            nomes = ", ".join(c.nome for c, _ in plano.sem_lugar[:10])
            mais = f" e mais {len(plano.sem_lugar) - 10}" if len(plano.sem_lugar) > 10 else ""
            self.central._alerta(None, f"sem_lugar:{inst}",
                                 f"{len(plano.sem_lugar)} câmera(s) sem servidor com folga para receber: {nomes}{mais}. "
                                 f"Motivo: {plano.sem_lugar[0][1]}"[:900], "alta", instalacao=inst)
        else:
            self.central._resolver_alerta(None, f"sem_lugar:{inst}")
        resumo.update(transferencias=n_t, sugestoes=n_s, sem_lugar=len(plano.sem_lugar))
        return resumo

    # ---------------- consultas para as telas
    def catalogo(self, inst: str = "", servidor: str = "", q: str = "", limite: int = 2000) -> list[dict]:
        sql = ("SELECT k.uid, k.nome, k.setor, k.ativa, k.online, k.sem_imagem, k.grava, k.ia, k.carga, k.prioridade, "
               "k.fixa, k.tarefas, k.visto_em, k.config_cifrada IS NOT NULL AS tem_config, k.servidor_uid, "
               "k.instalacao_uid, s.nome AS servidor_nome, s.conectado AS servidor_online, i.nome AS instalacao, "
               "(SELECT row_to_json(t) FROM (SELECT estado, detalhe, extract(epoch FROM criada) AS criada FROM transferencias x WHERE "
               "x.camera_uid = k.uid ORDER BY criada DESC LIMIT 1) t) AS ultima_transferencia "
               "FROM cameras k LEFT JOIN servidores s ON s.uid = k.servidor_uid "
               "LEFT JOIN instalacoes i ON i.uid = k.instalacao_uid WHERE TRUE")
        args: list = []
        if inst:
            sql += " AND k.instalacao_uid = %s"
            args.append(inst)
        if servidor:
            sql += " AND k.servidor_uid = %s"
            args.append(servidor)
        if q:
            sql += " AND (k.nome ILIKE %s OR k.setor ILIKE %s)"
            args += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY i.nome, k.nome LIMIT %s"
        args.append(limite)
        return [_serial(r) for r in self.banco.todos(sql, args)]

    def tarefas(self, inst: str = "", servidor: str = "", estado: str = "") -> list[dict]:
        out = []
        for c in self.catalogo(inst, servidor):
            if not c["ativa"]:
                continue
            for t in c["tarefas"] or []:
                if estado and t.get("estado") != estado:
                    continue
                out.append({"camera_uid": c["uid"], "camera": c["nome"], "servidor_uid": c["servidor_uid"],
                            "servidor": c["servidor_nome"], "instalacao": c["instalacao"],
                            "servidor_online": c["servidor_online"], **t})
        return out

    def painel(self, inst: str) -> dict:
        cfg = self.config_instalacao(inst)
        return {
            "config": _serial(cfg), "servidores": self.servidores(inst),
            "sugestoes": [_serial(r) for r in self.banco.todos(
                "SELECT g.*, k.nome AS camera, o.nome AS origem, d.nome AS destino FROM sugestoes g "
                "LEFT JOIN cameras k ON k.uid = g.camera_uid LEFT JOIN servidores o ON o.uid = g.origem_uid "
                "LEFT JOIN servidores d ON d.uid = g.destino_uid WHERE g.instalacao_uid = %s AND g.estado = 'aberta' "
                "ORDER BY g.criada", (inst,))],
            "transferencias": [_serial(r) for r in self.banco.todos(
                "SELECT t.*, o.nome AS origem_nome, d.nome AS destino_nome FROM transferencias t "
                "LEFT JOIN servidores o ON o.uid = t.origem_uid LEFT JOIN servidores d ON d.uid = t.destino_uid "
                "WHERE t.instalacao_uid = %s ORDER BY t.criada DESC LIMIT 100", (inst,))],
        }


def _agora() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _serial(r: dict) -> dict:
    out = {}
    for k, v in dict(r).items():
        if k == "config_cifrada":
            continue
        if isinstance(v, dt.datetime):
            v = v.timestamp()
        elif isinstance(v, (bytes, memoryview)):
            v = base64.b64encode(bytes(v)).decode()
        elif v is not None and not isinstance(v, (str, int, float, bool, list, dict)):
            v = str(v)
        out[k] = v
    return out
