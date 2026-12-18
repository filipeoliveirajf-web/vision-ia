"""API e interface da Central de Infraestrutura (FastAPI, HTTPS).

Usuários próprios da Central (administrador e leitura), sessão por cookie seguro, limite de tentativas de login
e histórico de todas as alterações (operações).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import logging
import secrets
import threading
import time
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config
from .distribuicao import ErroDistribuicao
from .licencas import ErroLicenca
from .nucleo import Central, ErroRegistro
from .operadores import PERMISSOES, ErroOperador, endereco_valido

log = logging.getLogger("central.web")
COOKIE = "vc_sessao"
SESSAO_H = 12
WEB = config.ROOT / "central" / "web"
ESTILO = config.ROOT / "web"


# ---------------------------------------------------------------------- senhas
def hash_senha(senha: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 14, r=8, p=1)
    return f"scrypt${sal.hex()}${h.hex()}"


def confere_senha(senha: str, guardada: str) -> bool:
    try:
        _, sal, h = guardada.split("$")
        calc = hashlib.scrypt(senha.encode(), salt=bytes.fromhex(sal), n=2 ** 14, r=8, p=1)
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:
        return False


def problema_senha(senha: str, usuario: str = "") -> str | None:
    if len(senha) < 10:
        return "A senha precisa de pelo menos 10 caracteres"
    if not any(c.isalpha() for c in senha) or not any(c.isdigit() for c in senha):
        return "A senha precisa ter letras e números"
    if usuario and usuario.lower() in senha.lower():
        return "A senha não pode conter o nome do usuário"
    return None


class Limitador:
    """Tentativas por origem numa janela de tempo (login e registro)."""

    def __init__(self, maximo: int, janela_s: float):
        self.maximo, self.janela = maximo, janela_s
        self._t: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def permitido(self, chave: str) -> bool:
        agora = time.time()
        with self._lock:
            lista = [t for t in self._t.get(chave, []) if agora - t < self.janela]
            self._t[chave] = lista
            return len(lista) < self.maximo

    def falhou(self, chave: str) -> None:
        with self._lock:
            self._t.setdefault(chave, []).append(time.time())

    def limpar(self, chave: str) -> None:
        with self._lock:
            self._t.pop(chave, None)


# ---------------------------------------------------------------------- modelos
class LoginIn(BaseModel):
    usuario: str
    senha: str
    codigo: str = Field("", max_length=20)   # D7: código do aplicativo autenticador ou de recuperação


class TrocaSenhaIn(BaseModel):
    atual: str
    nova: str


class InstalacaoIn(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    cliente: str = Field("", max_length=120)
    endereco: str = Field("", max_length=200)
    cidade: str = Field("", max_length=80)
    observacoes: str = Field("", max_length=1000)


class CodigoIn(BaseModel):
    horas: int = 24


class ServidorIn(BaseModel):
    instalacao_uid: str | None = None


class ComandoIn(BaseModel):
    tipo: str


class LimitesIn(BaseModel):
    max_cameras: int | None = Field(None, ge=0, le=10000)


class DistribuicaoIn(BaseModel):
    modo: str = Field(pattern="^(manual|assistido|automatico)$")
    reserva: float = Field(0.2, ge=0, le=0.8)
    tolerancia_min: int = Field(5, ge=1, le=1440)


class TransferirIn(BaseModel):
    destino: str = Field(max_length=40)
    motivo: str = Field("", max_length=300)


class LicencaIn(BaseModel):
    texto: str = Field(max_length=200_000)


class CotaIn(BaseModel):
    max_cameras: int = Field(0, ge=0, le=100_000)
    max_cameras_ia: int = Field(0, ge=0, le=100_000)
    modulos: dict[str, dict[str, int]] | None = None


class TransferirCotaIn(BaseModel):
    origem: str = Field(max_length=40)
    destino: str = Field(max_length=40)
    limite: str = Field(max_length=40)
    quantidade: int = Field(ge=1, le=100_000)


class FixarIn(BaseModel):
    fixa: bool


class RitmoIn(BaseModel):
    analitico: str = Field(pattern="^(deteccao|placas|faces)$")
    ritmo: float | None = Field(None, ge=0, le=30)
    prioridade: str | None = Field(None, pattern="^(alta|normal|baixa)$")


class UsuarioIn(BaseModel):
    usuario: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    nome: str = Field("", max_length=80)
    senha: str
    papel: str = Field("leitura", pattern="^(admin|leitura|operador)$")
    instalacoes: list[uuid.UUID] | None = None      # operador: instalações que vê (None = todas)
    permissoes: list[str] = Field(default_factory=list, max_length=10)
    perfil_servidores: str | None = None            # None: o padrão do papel (administrador: superadministrador)


class UsuarioAlt(BaseModel):
    nome: str | None = None
    senha: str | None = None
    papel: str | None = Field(None, pattern="^(admin|leitura|operador)$")
    ativo: bool | None = None
    instalacoes: list[uuid.UUID] | None = None
    todas_instalacoes: bool | None = None           # True: volta a ver todas (instalacoes=None não muda nada)
    permissoes: list[str] | None = Field(None, max_length=10)
    perfil_servidores: str | None = None


# D7: perfil com que o usuário abre o painel de cada servidor (os perfis prontos do servidor)
PERFIS_SERVIDOR = {"": "Sem acesso", "superadmin": "Superadministrador", "admin_empresa": "Administrador da empresa",
                   "supervisor": "Supervisor de segurança", "analista": "Analista", "auditor": "Auditor",
                   "leitura": "Somente leitura"}


def _perfil(papel: str, perfil: str | None) -> str:
    if papel == "operador":
        return ""                                   # operadores usam a operação da Central, não o painel
    if perfil is None:
        return "superadmin" if papel == "admin" else ""
    if perfil not in PERFIS_SERVIDOR:
        raise HTTPException(400, "Perfil nos servidores desconhecido")
    return perfil


class EnderecoOperadoresIn(BaseModel):
    endereco: str = Field("", max_length=200)


class BuscaPlacasIn(BaseModel):
    placa: str = Field(max_length=20)
    desde: str = Field("", max_length=10)
    ate: str = Field("", max_length=10)


class BuscaFacesIn(BaseModel):
    foto: str = Field(max_length=6_000_000)          # JPEG/PNG em base64 (até 4 MB)
    motivo: str = Field(max_length=300)
    desde: str = Field("", max_length=10)
    ate: str = Field("", max_length=10)


class CodigoMfaIn(BaseModel):
    codigo: str = Field(max_length=20)


class PoliticaIn(BaseModel):
    mfa_operadores: bool


class BackupConfigIn(BaseModel):
    ativo: bool = True
    hora: str = Field("02:30", max_length=5)
    manter: int = Field(14, ge=1, le=365)
    pasta: str = Field("", max_length=260)
    senha: str | None = Field(None, max_length=200)     # None: mantém a atual


class TesteBackupIn(BaseModel):
    senha: str | None = Field(None, max_length=200)     # None: a senha guardada


class BackupServidoresIn(BaseModel):
    ativo: bool
    hora: str
    manter: int
    senha: str | None = Field(None, max_length=200)     # None: mantém a guardada; "": cada servidor usa a dele


class ImplantacaoIn(BaseModel):
    pacote: str
    servidores: list[uuid.UUID] | None = None          # None: todos que precisam
    por_lote: int = 1
    piloto: bool = True
    prazo_min: int = 15
    reverter_lote: bool = True


class ConfigServidoresIn(BaseModel):
    """Configuração dos servidores (D7). Campo vazio (null): não é gerenciado neste nível."""
    backup: BackupServidoresIn | None = None
    exigir_https: bool | None = None
    capturas_por_min: int | None = None


class ConfigIn(BaseModel):
    nome: str | None = Field(None, max_length=80)
    endereco_publico: str | None = Field(None, max_length=200)


class RegistroIn(BaseModel):
    token: str = Field(max_length=200)
    csr_pem: str = Field(max_length=8000)
    servidor_uid: str = Field(max_length=40)
    nome: str = Field("", max_length=120)
    versao: str = Field("", max_length=20)
    id_local: str = Field("", max_length=40)
    codigo_instalacao: str = Field("", max_length=40)


SITUACOES_FECHADAS = ("resolvido", "falso_positivo", "encerrado")  # as mesmas do servidor (app/events.py)
COMANDOS = {"inventario": "Enviar o inventário de hardware e câmeras de novo"}


def _ts(v):
    return v.timestamp() if isinstance(v, dt.datetime) else v


def _linha(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {k: (_ts(v) if isinstance(v, dt.datetime) else str(v) if isinstance(v, uuid.UUID) else v) for k, v in r.items()}


def criar_app(central: Central) -> FastAPI:
    app = FastAPI(title="Vision IA — Central de Infraestrutura", version=config.VERSAO, docs_url="/api/docs",
                  redoc_url=None, openapi_url="/api/openapi.json")
    app.state.central = central
    limite_login = Limitador(8, 300)
    limite_registro = Limitador(20, 600)
    banco = central.banco

    def ip_de(request: Request) -> str:
        return request.client.host if request.client else ""

    # ------------------------------------------------------------------ sessão
    def sessao_base(request: Request) -> dict:
        """Qualquer sessão válida, inclusive a de quem ainda precisa cadastrar a verificação em duas etapas
        (serve só para trocar a senha e fazer o cadastro)."""
        sid = request.cookies.get(COOKIE)
        if not sid:
            raise HTTPException(401, "Entre com usuário e senha")
        u = banco.um("SELECT u.id, u.usuario, u.nome, u.papel, u.trocar_senha, u.mfa_ativo, u.perfil_servidores "
                     "FROM sessoes s "
                     "JOIN usuarios u ON u.id = s.usuario_id WHERE s.id = %s AND s.expira > now() AND u.ativo",
                     (hashlib.sha256(sid.encode()).hexdigest(),))
        if not u:
            raise HTTPException(401, "Sessão encerrada: entre de novo")
        u["mfa_pendente"] = central.seguranca.exige(u["papel"]) and not u["mfa_ativo"]
        return u

    def sessao_atual(u=Depends(sessao_base)) -> dict:
        if u["mfa_pendente"]:
            raise HTTPException(403, "Ative a verificação em duas etapas para continuar")
        return u

    def usuario_atual(u=Depends(sessao_atual)) -> dict:
        """Telas de infraestrutura (administração e somente leitura). Operadores só usam a operação (D6)."""
        if u["papel"] == "operador":
            raise HTTPException(403, "Operadores usam só a tela de operação (câmeras e buscas)")
        return u

    def operador(u=Depends(sessao_atual)) -> dict:
        if u["papel"] not in ("operador", "admin"):
            raise HTTPException(403, "Só operadores e administradores usam a operação")
        if u["trocar_senha"]:
            raise HTTPException(403, "Troque a senha para continuar")
        return u

    def admin(u=Depends(usuario_atual)) -> dict:
        if u["papel"] != "admin":
            raise HTTPException(403, "Só administradores da Central")
        return u

    @app.middleware("http")
    async def cabecalhos(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    # ------------------------------------------------------------------ público
    @app.get("/api/central/info")
    def info():
        # tls_sha256: impressão digital do certificado desta página, que o Vision IA Cliente mostra para o operador
        # confirmar uma vez e depois fixa (só aceita este certificado)
        return {"produto": "central", "nome": central.nome(), "versao": config.VERSAO,
                "ac_impressao": central.ac.ac_impressao, "porta_grpc": config.PORTA_GRPC,
                "https_port": config.PORTA_WEB, "tls_sha256": _impressao_web()}

    def _impressao_web() -> str:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes

        try:
            cert = x509.load_pem_x509_certificate(central.ac.cert_file.read_bytes())
        except (OSError, ValueError):
            return ""
        return cert.fingerprint(hashes.SHA256()).hex().upper()

    @app.get("/api/agente/ac.pem")
    def ac_pem():
        return PlainTextResponse(central.ac.ac_pem.decode(), media_type="application/x-pem-file")

    @app.post("/api/agente/registrar")
    def registrar(body: RegistroIn, request: Request):
        ip = ip_de(request)
        if not limite_registro.permitido(ip):
            raise HTTPException(429, "Tentativas demais: aguarde alguns minutos")
        try:
            return central.registrar(body.model_dump(), ip)
        except ErroRegistro as e:
            limite_registro.falhou(ip)
            central.operacao("", "registro recusado", body.nome or body.servidor_uid, {"motivo": str(e)}, ip)
            raise HTTPException(400, str(e)) from None

    @app.get("/api/saude")
    def saude():
        try:
            banco.um("SELECT 1")
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        return {"ok": ok, "versao": config.VERSAO, "schema": banco.versao_schema() if ok else None}

    # ------------------------------------------------------------------ login
    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response):
        ip = ip_de(request)
        chave = f"{ip}|{body.usuario.lower()}"
        if not limite_login.permitido(chave):
            raise HTTPException(429, "Tentativas demais: aguarde 5 minutos")
        u = banco.um("SELECT id, usuario, senha, ativo, papel, mfa_ativo FROM usuarios WHERE lower(usuario) = lower(%s)",
                     (body.usuario,))
        if not u or not u["ativo"] or not confere_senha(body.senha, u["senha"]):
            limite_login.falhou(chave)
            central.operacao(body.usuario[:40], "login recusado", "", None, ip)
            raise HTTPException(401, "Usuário ou senha incorretos")
        if u["mfa_ativo"]:
            if not body.codigo.strip():
                return {"ok": False, "mfa_codigo": True}   # senha certa: falta o código do celular
            tipo = central.seguranca.conferir(u["id"], body.codigo)
            if not tipo:
                limite_login.falhou(chave)
                central.operacao(u["usuario"], "login recusado", "", {"motivo": "código de verificação"}, ip)
                raise HTTPException(401, "Código de verificação incorreto ou já usado")
            if tipo == "recuperacao":
                central.operacao(u["usuario"], "login com código de recuperação", "",
                                 {"restantes": central.seguranca.restantes(u["id"])}, ip)
        limite_login.limpar(chave)
        sid = secrets.token_urlsafe(32)
        banco.executar("INSERT INTO sessoes (id, usuario_id, expira, ip) VALUES (%s, %s, now() + %s * interval '1 hour', %s)",
                       (hashlib.sha256(sid.encode()).hexdigest(), u["id"], SESSAO_H, ip))
        banco.executar("UPDATE usuarios SET ultimo_login = now() WHERE id = %s", (u["id"],))
        response.set_cookie(COOKIE, sid, max_age=SESSAO_H * 3600, httponly=True, secure=True, samesite="strict")
        central.operacao(u["usuario"], "login", "", None, ip)
        return {"ok": True, "cadastrar_mfa": central.seguranca.exige(u["papel"]) and not u["mfa_ativo"]}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        sid = request.cookies.get(COOKIE)
        if sid:
            banco.executar("DELETE FROM sessoes WHERE id = %s", (hashlib.sha256(sid.encode()).hexdigest(),))
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/eu")
    def eu(u=Depends(sessao_base)):
        extra = {}
        if u["papel"] in ("operador", "admin") and not u["mfa_pendente"]:
            _, perms = central.operadores.escopo(u)
            extra["permissoes"] = sorted(perms)
        if u["mfa_ativo"]:
            extra["mfa_recuperacao_restantes"] = central.seguranca.restantes(u["id"])
        return {**u, **extra, "central": central.nome(), "versao": config.VERSAO}

    @app.post("/api/eu/mfa/inicio")
    def mfa_inicio(u=Depends(sessao_base)):
        """Novo segredo para o aplicativo autenticador. Quem já tem a verificação ativa precisa que um
        administrador a zere antes (um ladrão de sessão não troca o celular de ninguém)."""
        if u["mfa_ativo"]:
            raise HTTPException(409, "A verificação em duas etapas já está ativa")
        return central.seguranca.iniciar_cadastro(u["id"], u["usuario"])

    @app.post("/api/eu/mfa/ativar")
    def mfa_ativar(body: CodigoMfaIn, request: Request, u=Depends(sessao_base)):
        if not limite_login.permitido(f"mfa|{u['id']}"):
            raise HTTPException(429, "Tentativas demais: aguarde 5 minutos")
        try:
            codigos = central.seguranca.ativar(u["id"], body.codigo)
        except ValueError as e:
            limite_login.falhou(f"mfa|{u['id']}")
            raise HTTPException(400, str(e)) from None
        central.operacao(u["usuario"], "verificação em duas etapas ativada", u["usuario"], None, ip_de(request))
        return {"ok": True, "codigos_recuperacao": codigos}

    @app.post("/api/eu/senha")
    def trocar_senha(body: TrocaSenhaIn, request: Request, u=Depends(sessao_base)):
        atual = banco.um("SELECT senha FROM usuarios WHERE id = %s", (u["id"],))
        if not atual or not confere_senha(body.atual, atual["senha"]):
            raise HTTPException(400, "Senha atual incorreta")
        p = problema_senha(body.nova, u["usuario"])
        if p:
            raise HTTPException(400, p)
        banco.executar("UPDATE usuarios SET senha = %s, trocar_senha = FALSE WHERE id = %s", (hash_senha(body.nova), u["id"]))
        sid = hashlib.sha256((request.cookies.get(COOKIE) or "").encode()).hexdigest()
        banco.executar("DELETE FROM sessoes WHERE usuario_id = %s AND id <> %s", (u["id"], sid))
        central.operacao(u["usuario"], "senha trocada", u["usuario"], None, ip_de(request))
        return {"ok": True}

    # ------------------------------------------------------------------ painel global
    @app.get("/api/painel")
    def painel(_=Depends(usuario_atual)):
        s = banco.um("""
            SELECT count(*) FILTER (WHERE NOT revogado) AS servidores,
                   count(*) FILTER (WHERE conectado AND NOT revogado) AS online,
                   count(*) FILTER (WHERE revogado) AS revogados,
                   COALESCE(sum((metricas->>'cameras_total')::int) FILTER (WHERE NOT revogado), 0) AS cameras,
                   COALESCE(sum((metricas->>'cameras_online')::int) FILTER (WHERE conectado AND NOT revogado), 0) AS cameras_online,
                   avg((metricas->>'cpu')::float) FILTER (WHERE conectado) AS cpu,
                   avg((metricas->>'ram')::float) FILTER (WHERE conectado) AS ram
            FROM servidores""")
        inst = banco.um("SELECT count(*) AS n FROM instalacoes")["n"]
        alertas = banco.todos("SELECT a.id, a.ts, a.tipo, a.nivel, a.mensagem, s.nome AS servidor, i.nome AS instalacao "
                              "FROM alertas a LEFT JOIN servidores s ON s.uid = a.servidor_uid "
                              "LEFT JOIN instalacoes i ON i.uid = a.instalacao_uid "
                              "WHERE a.resolvido_em IS NULL ORDER BY a.ts DESC LIMIT 20")
        por_inst = banco.todos("""
            SELECT i.uid, i.nome, i.cliente, i.cidade, count(s.uid) FILTER (WHERE NOT s.revogado) AS servidores,
                   count(s.uid) FILTER (WHERE s.conectado AND NOT s.revogado) AS online,
                   COALESCE(sum((s.metricas->>'cameras_total')::int) FILTER (WHERE NOT s.revogado), 0) AS cameras,
                   COALESCE(sum((s.metricas->>'cameras_online')::int) FILTER (WHERE s.conectado AND NOT s.revogado), 0) AS cameras_online
            FROM instalacoes i LEFT JOIN servidores s ON s.instalacao_uid = i.uid
            GROUP BY i.uid ORDER BY i.nome""")
        return {"instalacoes": inst, **_linha(s), "alertas": [_linha(a) for a in alertas],
                "por_instalacao": [_linha(r) for r in por_inst]}

    # ------------------------------------------------------------------ instalações
    @app.get("/api/instalacoes")
    def instalacoes(_=Depends(usuario_atual)):
        rows = banco.todos("""
            SELECT i.*, count(s.uid) FILTER (WHERE NOT s.revogado) AS servidores,
                   count(s.uid) FILTER (WHERE s.conectado AND NOT s.revogado) AS online
            FROM instalacoes i LEFT JOIN servidores s ON s.instalacao_uid = i.uid GROUP BY i.uid ORDER BY i.nome""")
        return [_linha(r) for r in rows]

    @app.post("/api/instalacoes")
    def criar_instalacao(body: InstalacaoIn, request: Request, u=Depends(admin)):
        r = banco.um("INSERT INTO instalacoes (nome, cliente, endereco, cidade, observacoes) VALUES (%s,%s,%s,%s,%s) "
                     "RETURNING *", (body.nome.strip(), body.cliente.strip(), body.endereco.strip(), body.cidade.strip(),
                                     body.observacoes))
        central.operacao(u["usuario"], "instalação criada", body.nome, body.model_dump(), ip_de(request))
        return _linha(r)

    @app.put("/api/instalacoes/{uid}")
    def alterar_instalacao(uid: uuid.UUID, body: InstalacaoIn, request: Request, u=Depends(admin)):
        r = banco.um("UPDATE instalacoes SET nome=%s, cliente=%s, endereco=%s, cidade=%s, observacoes=%s WHERE uid=%s "
                     "RETURNING *", (body.nome.strip(), body.cliente.strip(), body.endereco.strip(), body.cidade.strip(),
                                     body.observacoes, uid))
        if not r:
            raise HTTPException(404, "Instalação não encontrada")
        central.operacao(u["usuario"], "instalação alterada", body.nome, body.model_dump(), ip_de(request))
        return _linha(r)

    @app.delete("/api/instalacoes/{uid}")
    def apagar_instalacao(uid: uuid.UUID, request: Request, u=Depends(admin)):
        n = banco.um("SELECT count(*) AS n FROM servidores WHERE instalacao_uid = %s", (uid,))["n"]
        if n:
            raise HTTPException(409, "A instalação tem servidores: mova ou remova os servidores antes")
        r = banco.um("DELETE FROM instalacoes WHERE uid = %s RETURNING nome", (uid,))
        if not r:
            raise HTTPException(404, "Instalação não encontrada")
        central.operacao(u["usuario"], "instalação removida", r["nome"], None, ip_de(request))
        return {"ok": True}

    @app.post("/api/instalacoes/{uid}/codigo")
    def codigo(uid: uuid.UUID, body: CodigoIn, u=Depends(admin)):
        try:
            return central.criar_codigo(str(uid), u["usuario"], body.horas)
        except ErroRegistro as e:
            raise HTTPException(404, str(e)) from None

    # ------------------------------------------------------------------ servidores
    CAMPOS_SRV = ("s.uid, s.instalacao_uid, i.nome AS instalacao, s.nome, s.id_local, s.codigo_instalacao, s.versao, "
                  "s.funcoes, s.revogado, s.registrado, s.conectado, s.conectado_desde, s.ultimo_contato, s.origem, "
                  "s.metricas, s.cert_vence, s.inventario_em, s.sync_seq, s.sync_em, s.sync_pendentes, s.sync_mais_antigo, "
                  "s.sync_descartados, s.sync_recebidos, s.sync_repetidos, s.sync_atraso_s, s.endereco_operadores")

    @app.get("/api/servidores")
    def servidores(instalacao: uuid.UUID | None = None, _=Depends(usuario_atual)):
        sql = f"SELECT {CAMPOS_SRV} FROM servidores s JOIN instalacoes i ON i.uid = s.instalacao_uid"
        args: tuple = ()
        if instalacao:
            sql += " WHERE s.instalacao_uid = %s"
            args = (instalacao,)
        rows = banco.todos(sql + " ORDER BY i.nome, s.nome", args)
        out = []
        for r in rows:
            d = _linha(r)
            d["online"] = central.online(d["uid"])
            out.append(d)
        return out

    @app.get("/api/servidores/{uid}")
    def servidor(uid: uuid.UUID, _=Depends(usuario_atual)):
        r = banco.um(f"SELECT {CAMPOS_SRV}, s.inventario FROM servidores s JOIN instalacoes i ON i.uid = s.instalacao_uid "
                     "WHERE s.uid = %s", (uid,))
        if not r:
            raise HTTPException(404, "Servidor não encontrado")
        d = _linha(r)
        d["online"] = central.online(d["uid"])
        url, sha, motivo = central.operadores.endereco(r)
        d["acesso_operadores"] = {"url": url, "sha256": sha, "motivo": motivo}
        d["comandos"] = [_linha(c) for c in banco.todos(
            "SELECT id, tipo, criado, criado_por, enviado_em, concluido_em, ok, detalhe FROM comandos "
            "WHERE servidor_uid = %s ORDER BY criado DESC LIMIT 20", (uid,))]
        d["alertas"] = [_linha(a) for a in banco.todos(
            "SELECT id, ts, tipo, nivel, mensagem, resolvido_em FROM alertas WHERE servidor_uid = %s "
            "ORDER BY ts DESC LIMIT 30", (uid,))]
        return d

    @app.get("/api/servidores/{uid}/metricas")
    def metricas(uid: uuid.UUID, horas: float = 24, _=Depends(usuario_atual)):
        horas = max(0.25, min(horas, 24 * 90))
        passo = max(15, int(horas * 3600 / 400))  # no máximo ~400 pontos por série
        rows = banco.todos("""
            SELECT to_timestamp(floor(extract(epoch FROM ts) / %s) * %s) AS t,
                   avg(cpu) AS cpu, avg(ram) AS ram, avg(disco) AS disco, avg(gpu) AS gpu, avg(gpu_mem) AS gpu_mem,
                   avg(cameras_online) AS cameras_online, max(cameras_total) AS cameras_total,
                   avg(rede_rx) AS rede_rx, avg(rede_tx) AS rede_tx
            FROM metricas WHERE servidor_uid = %s AND ts > now() - %s * interval '1 hour'
            GROUP BY 1 ORDER BY 1""", (passo, passo, uid, horas))
        return {"passo_s": passo, "pontos": [_linha(r) for r in rows]}

    @app.put("/api/servidores/{uid}")
    def mover_servidor(uid: uuid.UUID, body: ServidorIn, request: Request, u=Depends(admin)):
        if not body.instalacao_uid:
            raise HTTPException(400, "Informe a instalação")
        inst = banco.um("SELECT nome FROM instalacoes WHERE uid = %s", (body.instalacao_uid,))
        if not inst:
            raise HTTPException(404, "Instalação não encontrada")
        r = banco.um("UPDATE servidores SET instalacao_uid = %s WHERE uid = %s RETURNING nome", (body.instalacao_uid, uid))
        if not r:
            raise HTTPException(404, "Servidor não encontrado")
        central.operacao(u["usuario"], "servidor movido de instalação", r["nome"], {"para": inst["nome"]}, ip_de(request))
        return {"ok": True}

    @app.put("/api/servidores/{uid}/endereco-operadores")
    def endereco_operadores(uid: uuid.UUID, body: EnderecoOperadoresIn, request: Request, u=Depends(admin)):
        """Como as estações dos operadores chegam a este servidor (vídeo direto). Vazio: endereço do inventário."""
        end = body.endereco.strip()
        if end and not endereco_valido(end):
            raise HTTPException(400, "Endereço inválido: use nome ou IP, com a porta HTTPS se não for a anunciada "
                                     "(ex.: 10.0.0.5:37443)")
        r = banco.um("UPDATE servidores SET endereco_operadores = %s WHERE uid = %s RETURNING nome, inventario, origem, "
                     "endereco_operadores", (end, uid))
        if not r:
            raise HTTPException(404, "Servidor não encontrado")
        central.operacao(u["usuario"], "endereço para operadores alterado", r["nome"], {"endereco": end},
                         ip_de(request))
        url, sha, motivo = central.operadores.endereco(r)
        return {"url": url, "sha256": sha, "motivo": motivo}

    @app.post("/api/servidores/{uid}/revogar")
    def revogar(uid: uuid.UUID, request: Request, u=Depends(admin)):
        if not central.revogar(str(uid), u["usuario"], ip_de(request)):
            raise HTTPException(404, "Servidor não encontrado")
        return {"ok": True}

    @app.delete("/api/servidores/{uid}")
    def remover(uid: uuid.UUID, request: Request, u=Depends(admin)):
        r = banco.um("SELECT nome, revogado FROM servidores WHERE uid = %s", (uid,))
        if not r:
            raise HTTPException(404, "Servidor não encontrado")
        if not r["revogado"]:
            raise HTTPException(409, "Revogue o certificado do servidor antes de removê-lo")
        banco.executar("DELETE FROM metricas WHERE servidor_uid = %s", (uid,))
        banco.executar("DELETE FROM servidores WHERE uid = %s", (uid,))
        central.operacao(u["usuario"], "servidor removido", r["nome"], {"servidor": str(uid)}, ip_de(request))
        return {"ok": True}

    @app.post("/api/servidores/{uid}/comandos")
    def comando(uid: uuid.UUID, body: ComandoIn, request: Request, u=Depends(admin)):
        if body.tipo not in COMANDOS:
            raise HTTPException(400, "Comando desconhecido")
        r = banco.um("SELECT nome, revogado FROM servidores WHERE uid = %s", (uid,))
        if not r or r["revogado"]:
            raise HTTPException(404, "Servidor não encontrado")
        cid = central.criar_comando(str(uid), body.tipo, {}, u["usuario"])
        central.operacao(u["usuario"], "comando enviado", r["nome"], {"comando": body.tipo, "id": cid}, ip_de(request))
        return {"id": cid, "online": central.online(str(uid))}

    @app.get("/api/recursos")
    def recursos(_=Depends(usuario_atual)):
        rows = banco.todos("SELECT s.uid, s.nome, i.nome AS instalacao, s.conectado, s.ultimo_contato, s.metricas, "
                           "s.inventario->'gpus' AS gpus, s.inventario->>'processador' AS processador, "
                           "s.inventario->>'ram_total_gb' AS ram_total_gb FROM servidores s "
                           "JOIN instalacoes i ON i.uid = s.instalacao_uid WHERE NOT s.revogado ORDER BY i.nome, s.nome")
        return [_linha(r) | {"online": central.online(str(r["uid"]))} for r in rows]

    # ------------------------------------------------------------------ D4: distribuição de câmeras e tarefas de IA
    dist = central.distribuicao

    def _erro_dist(e: ErroDistribuicao):
        raise HTTPException(e.status, str(e)) from None

    @app.get("/api/mapa")
    def mapa(_=Depends(usuario_atual)):
        """Mapa de infraestrutura: instalações, servidores (funções, limites, IA) e câmeras por servidor."""
        out = []
        for i in banco.todos("SELECT uid, nome, cidade FROM instalacoes ORDER BY nome"):
            inst = str(i["uid"])
            srvs = dist.servidores(inst)
            cams = dist.catalogo(inst)
            for s in srvs:
                s["online"] = central.online(s["uid"])
                s["cameras_lista"] = [{"uid": c["uid"], "nome": c["nome"], "online": c["online"], "ia": c["ia"],
                                       "sem_imagem": c["sem_imagem"], "carga": c["carga"]}
                                      for c in cams if c["servidor_uid"] == s["uid"] and c["ativa"]]
            out.append({"uid": inst, "nome": i["nome"], "cidade": i["cidade"],
                        "distribuicao": _linha(dist.config_instalacao(inst)), "servidores": srvs,
                        "sem_servidor": sum(1 for c in cams if not c["servidor_uid"])})
        return out

    @app.get("/api/cameras")
    def cameras(instalacao: uuid.UUID | None = None, servidor: uuid.UUID | None = None, q: str = "",
                _=Depends(usuario_atual)):
        return dist.catalogo(str(instalacao or ""), str(servidor or ""), q[:80])

    @app.get("/api/cameras/{cuid}/destinos")
    def destinos(cuid: uuid.UUID, _=Depends(usuario_atual)):
        try:
            return dist.destinos(str(cuid))
        except ErroDistribuicao as e:
            _erro_dist(e)

    @app.post("/api/cameras/{cuid}/transferir")
    def transferir(cuid: uuid.UUID, body: TransferirIn, u=Depends(admin)):
        try:
            return dist.transferir(str(cuid), body.destino, body.motivo or "manual", u["usuario"])
        except ErroDistribuicao as e:
            _erro_dist(e)

    @app.post("/api/cameras/{cuid}/fixar")
    def fixar(cuid: uuid.UUID, body: FixarIn, u=Depends(admin)):
        try:
            dist.fixar(str(cuid), body.fixa, u["usuario"])
        except ErroDistribuicao as e:
            _erro_dist(e)
        return {"ok": True}

    @app.post("/api/cameras/{cuid}/ritmo")
    def ritmo(cuid: uuid.UUID, body: RitmoIn, request: Request, u=Depends(admin)):
        r = banco.um("SELECT k.nome, k.servidor_uid, s.revogado FROM cameras k LEFT JOIN servidores s "
                     "ON s.uid = k.servidor_uid WHERE k.uid = %s", (cuid,))
        if not r or not r["servidor_uid"] or r["revogado"]:
            raise HTTPException(404, "Câmera não encontrada ou sem servidor")
        if body.ritmo is None and body.prioridade is None:
            raise HTTPException(400, "Informe o ritmo ou a prioridade")
        dados = {"uid": str(cuid), "analitico": body.analitico}
        if body.ritmo is not None:
            dados["ritmo"] = body.ritmo
        if body.prioridade is not None:
            dados["prioridade"] = body.prioridade
        cid = central.criar_comando(str(r["servidor_uid"]), "camera.ritmo", dados, u["usuario"])
        central.operacao(u["usuario"], "ritmo de analítico alterado", r["nome"], dados, ip_de(request))
        return {"id": cid, "online": central.online(str(r["servidor_uid"]))}

    @app.get("/api/comandos/{cid}")
    def comando_situacao(cid: uuid.UUID, _=Depends(usuario_atual)):
        r = banco.um("SELECT id, tipo, criado, enviado_em, concluido_em, ok, detalhe FROM comandos WHERE id = %s",
                     (cid,))
        if not r:
            raise HTTPException(404, "Comando não encontrado")
        return _linha(r)

    @app.get("/api/tarefas")
    def tarefas(instalacao: uuid.UUID | None = None, servidor: uuid.UUID | None = None, estado: str = "",
                _=Depends(usuario_atual)):
        return dist.tarefas(str(instalacao or ""), str(servidor or ""), estado[:20])

    @app.get("/api/distribuicao/{inst}")
    def distribuicao(inst: uuid.UUID, _=Depends(usuario_atual)):
        if not banco.um("SELECT 1 FROM instalacoes WHERE uid = %s", (inst,)):
            raise HTTPException(404, "Instalação não encontrada")
        d = dist.painel(str(inst))
        for s in d["servidores"]:
            s["online"] = central.online(s["uid"])
        return d

    @app.put("/api/distribuicao/{inst}")
    def distribuicao_alterar(inst: uuid.UUID, body: DistribuicaoIn, u=Depends(admin)):
        try:
            return _linha(dist.definir_modo(str(inst), body.modo, body.reserva, body.tolerancia_min, u["usuario"]))
        except ErroDistribuicao as e:
            _erro_dist(e)

    @app.put("/api/servidores/{uid}/limites")
    def limites(uid: uuid.UUID, body: LimitesIn, u=Depends(admin)):
        try:
            dist.definir_limites(str(uid), body.max_cameras, u["usuario"])
        except ErroDistribuicao as e:
            _erro_dist(e)
        return {"ok": True}

    @app.post("/api/sugestoes/{sid}/aplicar")
    def sugestao_aplicar(sid: uuid.UUID, u=Depends(admin)):
        try:
            return dist.aplicar_sugestao(str(sid), u["usuario"])
        except ErroDistribuicao as e:
            _erro_dist(e)

    @app.post("/api/sugestoes/{sid}/descartar")
    def sugestao_descartar(sid: uuid.UUID, u=Depends(admin)):
        try:
            dist.descartar_sugestao(str(sid), u["usuario"])
        except ErroDistribuicao as e:
            _erro_dist(e)
        return {"ok": True}

    # ------------------------------------------------------------------ D5: License Manager
    lics = central.licencas

    def _uid_txt(v: str) -> str:
        try:
            return str(uuid.UUID(v))
        except ValueError:
            raise HTTPException(400, "Servidor inválido") from None

    @app.get("/api/licenca")
    def licenca_situacao(_=Depends(usuario_atual)):
        return lics.situacao()

    @app.post("/api/licenca")
    def licenca_instalar(body: LicencaIn, request: Request, u=Depends(admin)):
        try:
            return lics.instalar(body.texto, u["usuario"], ip_de(request))
        except ErroLicenca as e:
            raise HTTPException(e.status, str(e)) from None

    @app.put("/api/licenca/cotas/{uid}")
    def licenca_cota(uid: uuid.UUID, body: CotaIn, request: Request, u=Depends(admin)):
        try:
            return lics.definir(str(uid), body.model_dump(), u["usuario"], ip_de(request))
        except ErroLicenca as e:
            raise HTTPException(e.status, str(e)) from None

    @app.delete("/api/licenca/cotas/{uid}")
    def licenca_cota_remover(uid: uuid.UUID, request: Request, u=Depends(admin)):
        try:
            return lics.remover(str(uid), u["usuario"], ip_de(request))
        except ErroLicenca as e:
            raise HTTPException(e.status, str(e)) from None

    @app.post("/api/licenca/cotas/{uid}/reenviar")
    def licenca_cota_reenviar(uid: uuid.UUID, u=Depends(admin)):
        try:
            r = lics.emitir(str(uid), u["usuario"])
        except ErroLicenca as e:
            raise HTTPException(e.status, str(e)) from None
        if not r:
            raise HTTPException(409, "Este servidor não tem cota (ou ainda não se apresentou à Central)")
        return r

    @app.post("/api/licenca/transferir")
    def licenca_transferir(body: TransferirCotaIn, request: Request, u=Depends(admin)):
        try:
            return lics.transferir(_uid_txt(body.origem), _uid_txt(body.destino), body.limite, body.quantidade,
                                   u["usuario"], ip_de(request))
        except ErroLicenca as e:
            raise HTTPException(e.status, str(e)) from None

    # ------------------------------------------------------------------ alertas e operações
    @app.get("/api/alertas")
    def alertas(abertos: bool = True, limite: int = 200, _=Depends(usuario_atual)):
        sql = ("SELECT a.*, s.nome AS servidor, i.nome AS instalacao FROM alertas a "
               "LEFT JOIN servidores s ON s.uid = a.servidor_uid LEFT JOIN instalacoes i ON i.uid = a.instalacao_uid")
        if abertos:
            sql += " WHERE a.resolvido_em IS NULL"
        return [_linha(r) for r in banco.todos(sql + " ORDER BY a.ts DESC LIMIT %s", (max(1, min(limite, 1000)),))]

    @app.post("/api/alertas/{aid}/reconhecer")
    def reconhecer(aid: int, request: Request, u=Depends(usuario_atual)):
        # descarte de dados não tem como "voltar ao normal": visto, ele se encerra (um descarte novo abre outro)
        r = banco.um("UPDATE alertas SET reconhecido_por = %s, reconhecido_em = now(), "
                     "resolvido_em = CASE WHEN tipo = 'descarte' THEN now() ELSE resolvido_em END "
                     "WHERE id = %s RETURNING mensagem", (u["usuario"], aid))
        if not r:
            raise HTTPException(404, "Alerta não encontrado")
        central.operacao(u["usuario"], "alerta reconhecido", r["mensagem"], None, ip_de(request))
        return {"ok": True}

    # ------------------------------------------------------------------ D2: eventos, auditoria, sincronização
    def _filtro_periodo(where: list, args: list, horas: float, antes: float | None, antes_uid, servidor, instalacao,
                        q: str, campos_busca: tuple, tabela: str) -> None:
        horas = max(0.25, min(horas, 24 * 400))
        where.append(f"{tabela}.ts > now() - make_interval(secs => %s)")
        args.append(horas * 3600)
        if antes:  # página seguinte: depois do último item mostrado (hora e uid, para não pular empates)
            if antes_uid:
                where.append(f"({tabela}.ts, {tabela}.uid) < (to_timestamp(%s), %s)")
                args.extend([antes, antes_uid])
            else:
                where.append(f"{tabela}.ts < to_timestamp(%s)")
                args.append(antes)
        if servidor:
            where.append(f"{tabela}.servidor_uid = %s")
            args.append(servidor)
        if instalacao:
            where.append(f"{tabela}.instalacao_uid = %s")
            args.append(instalacao)
        if q:
            where.append("(" + " OR ".join(f"{tabela}.{c} ILIKE %s" for c in campos_busca) + ")")
            args.extend([f"%{q}%"] * len(campos_busca))

    @app.get("/api/eventos")
    def eventos(horas: float = 24, servidor: uuid.UUID | None = None, instalacao: uuid.UUID | None = None,
                prioridade: str = "", abertos: bool = False, tipo: str = "", q: str = "", limite: int = 200,
                antes: float | None = None, antes_uid: uuid.UUID | None = None, _=Depends(usuario_atual)):
        where, args = [], []
        _filtro_periodo(where, args, horas, antes, antes_uid, servidor, instalacao, q.strip()[:100],
                        ("titulo", "camera_nome", "tipo_nome"), "e")
        if prioridade:
            where.append("e.prioridade = ANY(%s)")
            args.append([p for p in prioridade.split(",") if p][:5])
        if abertos:
            where.append("e.situacao <> ALL(%s)")
            args.append(list(SITUACOES_FECHADAS))
        if tipo:
            where.append("e.tipo = %s")
            args.append(tipo[:64])
        args.append(max(1, min(limite, 1000)))
        rows = banco.todos(
            "SELECT e.uid, e.ts, e.servidor_uid, s.nome AS servidor, i.nome AS instalacao, e.id_local, e.camera_uid, "
            "e.camera_nome, e.tipo, e.tipo_nome, e.titulo, e.categoria, e.prioridade, e.situacao, e.atendido_por, "
            "e.validacao, e.tem_foto, e.dados, e.recebido, e.alterado FROM eventos e "
            "LEFT JOIN servidores s ON s.uid = e.servidor_uid LEFT JOIN instalacoes i ON i.uid = e.instalacao_uid "
            f"WHERE {' AND '.join(where)} ORDER BY e.ts DESC, e.uid DESC LIMIT %s", tuple(args))
        return [_linha(r) for r in rows]

    @app.get("/api/auditoria")
    def auditoria(horas: float = 24 * 7, servidor: uuid.UUID | None = None, instalacao: uuid.UUID | None = None,
                  usuario: str = "", q: str = "", limite: int = 300, antes: float | None = None,
                  antes_uid: uuid.UUID | None = None, _=Depends(usuario_atual)):
        where, args = [], []
        _filtro_periodo(where, args, horas, antes, antes_uid, servidor, instalacao, q.strip()[:100],
                        ("acao_nome", "alvo", "usuario", "ip"), "a")
        if usuario:
            where.append("a.usuario = %s")
            args.append(usuario[:120])
        args.append(max(1, min(limite, 2000)))
        rows = banco.todos(
            "SELECT a.uid, a.ts, a.servidor_uid, s.nome AS servidor, i.nome AS instalacao, a.usuario, a.ip, a.acao, "
            "a.acao_nome, a.alvo, a.ok, a.detalhes FROM auditoria a "
            "LEFT JOIN servidores s ON s.uid = a.servidor_uid LEFT JOIN instalacoes i ON i.uid = a.instalacao_uid "
            f"WHERE {' AND '.join(where)} ORDER BY a.ts DESC, a.uid DESC LIMIT %s", tuple(args))
        return [_linha(r) for r in rows]

    @app.get("/api/sincronizacao")
    def sincronizacao(_=Depends(usuario_atual)):
        rows = banco.todos(
            "SELECT s.uid, s.nome, s.versao, i.nome AS instalacao, s.revogado, s.conectado, s.ultimo_contato, "
            "s.sync_seq, s.sync_em, s.sync_recebidos, s.sync_repetidos, s.sync_pendentes, s.sync_mais_antigo, "
            "s.sync_descartados, s.sync_atraso_s, "
            "(SELECT count(*) FROM eventos e WHERE e.servidor_uid = s.uid AND e.recebido > now() - interval '24 hours') "
            "AS eventos_24h, "
            "(SELECT count(*) FROM auditoria a WHERE a.servidor_uid = s.uid AND a.recebido > now() - interval '24 hours') "
            "AS auditoria_24h "
            "FROM servidores s JOIN instalacoes i ON i.uid = s.instalacao_uid WHERE NOT s.revogado "
            "ORDER BY i.nome, s.nome")
        out = []
        for r in rows:
            d = _linha(r)
            d["online"] = central.online(d["uid"])
            d["disponibilidade_24h"] = central.disponibilidade(d["uid"], 24)
            d["disponibilidade_7d"] = central.disponibilidade(d["uid"], 24 * 7)
            out.append(d)
        tot = banco.um("SELECT (SELECT count(*) FROM eventos WHERE recebido > now() - interval '24 hours') AS eventos_24h, "
                       "(SELECT count(*) FROM auditoria WHERE recebido > now() - interval '24 hours') AS auditoria_24h")
        return {"servidores": out, **_linha(tot), "limite_atraso_s": config.LIMITE_ATRASO_SYNC_S}

    @app.get("/api/servidores/{uid}/disponibilidade")
    def disponibilidade(uid: uuid.UUID, _=Depends(usuario_atual)):
        if not banco.um("SELECT 1 AS x FROM servidores WHERE uid = %s", (uid,)):
            raise HTTPException(404, "Servidor não encontrado")
        u = str(uid)
        return {"h24": central.disponibilidade(u, 24), "d7": central.disponibilidade(u, 24 * 7),
                "d30": central.disponibilidade(u, 24 * 30), "quedas": central.quedas(u, 30)}

    @app.get("/api/operacoes")
    def operacoes(limite: int = 300, _=Depends(usuario_atual)):
        return [_linha(r) for r in banco.todos("SELECT * FROM operacoes ORDER BY ts DESC, id DESC LIMIT %s",
                                               (max(1, min(limite, 2000)),))]

    # ------------------------------------------------------------------ usuários da Central
    def _permissoes(lista: list[str] | None) -> list[str]:
        ruins = [p for p in lista or [] if p not in PERMISSOES]
        if ruins:
            raise HTTPException(400, f"Permissão desconhecida: {', '.join(ruins)}")
        return sorted(set(lista or []))

    def _instalacoes(lista: list[uuid.UUID] | None) -> list[str] | None:
        if lista is None:
            return None
        ids = sorted({str(i) for i in lista})
        if ids:
            achadas = {str(r["uid"]) for r in banco.todos("SELECT uid FROM instalacoes WHERE uid = ANY(%s::uuid[])",
                                                          (ids,))}
            if set(ids) - achadas:
                raise HTTPException(404, "Instalação não encontrada")
        return ids

    @app.get("/api/usuarios")
    def usuarios(_=Depends(admin)):
        return [_linha(r) | {"instalacoes": [str(i) for i in r["instalacoes"]] if r["instalacoes"] is not None
                             else None}
                for r in banco.todos("SELECT id, usuario, nome, papel, ativo, criado, ultimo_login, instalacoes, "
                                     "permissoes, mfa_ativo, perfil_servidores FROM usuarios ORDER BY usuario")]

    @app.get("/api/usuarios/permissoes")
    def usuarios_permissoes(_=Depends(admin)):
        return PERMISSOES

    @app.get("/api/usuarios/perfis-servidor")
    def usuarios_perfis_servidor(_=Depends(admin)):
        return PERFIS_SERVIDOR

    @app.post("/api/usuarios")
    def criar_usuario(body: UsuarioIn, request: Request, u=Depends(admin)):
        p = problema_senha(body.senha, body.usuario)
        if p:
            raise HTTPException(400, p)
        if banco.um("SELECT 1 AS x FROM usuarios WHERE lower(usuario) = lower(%s)", (body.usuario,)):
            raise HTTPException(409, "Já existe um usuário com esse nome")
        inst = _instalacoes(body.instalacoes) if body.papel == "operador" else None
        perms = _permissoes(body.permissoes) if body.papel == "operador" else []
        perfil = _perfil(body.papel, body.perfil_servidores)
        r = banco.um("INSERT INTO usuarios (usuario, nome, senha, papel, instalacoes, permissoes, perfil_servidores) "
                     "VALUES (%s,%s,%s,%s,%s::uuid[],%s,%s) RETURNING id",
                     (body.usuario, body.nome, hash_senha(body.senha), body.papel, inst, perms, perfil))
        central.operacao(u["usuario"], "usuário criado", body.usuario,
                         {"papel": body.papel, "instalacoes": inst, "permissoes": perms, "perfil_servidores": perfil},
                         ip_de(request))
        return {"id": r["id"]}

    @app.put("/api/usuarios/{uid}")
    def alterar_usuario(uid: int, body: UsuarioAlt, request: Request, u=Depends(admin)):
        alvo = banco.um("SELECT id, usuario, papel, ativo, perfil_servidores FROM usuarios WHERE id = %s", (uid,))
        if not alvo:
            raise HTTPException(404, "Usuário não encontrado")
        tira_admin = (body.papel == "leitura" or body.ativo is False) and alvo["papel"] == "admin"
        if tira_admin and banco.um("SELECT count(*) AS n FROM usuarios WHERE papel='admin' AND ativo")["n"] <= 1:
            raise HTTPException(409, "A Central precisa de pelo menos um administrador ativo")
        if body.senha is not None:
            p = problema_senha(body.senha, alvo["usuario"])
            if p:
                raise HTTPException(400, p)
            banco.executar("UPDATE usuarios SET senha = %s WHERE id = %s", (hash_senha(body.senha), uid))
            banco.executar("DELETE FROM sessoes WHERE usuario_id = %s", (uid,))
        if body.nome is not None:
            banco.executar("UPDATE usuarios SET nome = %s WHERE id = %s", (body.nome[:80], uid))
        if body.papel is not None:
            banco.executar("UPDATE usuarios SET papel = %s WHERE id = %s", (body.papel, uid))
        if body.ativo is not None:
            banco.executar("UPDATE usuarios SET ativo = %s WHERE id = %s", (body.ativo, uid))
            if not body.ativo:
                banco.executar("DELETE FROM sessoes WHERE usuario_id = %s", (uid,))
        if body.todas_instalacoes:
            banco.executar("UPDATE usuarios SET instalacoes = NULL WHERE id = %s", (uid,))
        elif body.instalacoes is not None:
            banco.executar("UPDATE usuarios SET instalacoes = %s::uuid[] WHERE id = %s",
                           (_instalacoes(body.instalacoes), uid))
        if body.permissoes is not None:
            banco.executar("UPDATE usuarios SET permissoes = %s WHERE id = %s", (_permissoes(body.permissoes), uid))
        novo_papel = body.papel or alvo["papel"]
        perfil = alvo["perfil_servidores"]
        if body.perfil_servidores is not None or novo_papel == "operador":
            perfil = _perfil(novo_papel, body.perfil_servidores if body.perfil_servidores is not None else perfil)
            banco.executar("UPDATE usuarios SET perfil_servidores = %s WHERE id = %s", (perfil, uid))
        detalhes = {k: (v if not isinstance(v, list) else [str(x) for x in v])
                    for k, v in body.model_dump().items() if v is not None and k != "senha"}
        # Operador desativado, com outra senha, outro papel ou menos acesso: o vídeo já aberto nos servidores para
        # na próxima conferência (até 30 s; servidor fora do ar recebe a revogação quando voltar)
        # D7: o mesmo vale para quem abre o painel dos servidores (o usuário local dele é desativado lá)
        if (alvo["papel"] in ("operador", "admin") or alvo["perfil_servidores"]) and (
                body.ativo is False or body.senha is not None or (body.papel and body.papel != alvo["papel"])
                or body.instalacoes is not None or body.permissoes is not None
                or perfil != alvo["perfil_servidores"]):
            detalhes["credenciais_revogadas"] = central.operadores.revogar(alvo["usuario"], u["usuario"])
        central.operacao(u["usuario"], "usuário alterado", alvo["usuario"],
                         detalhes | ({"senha": "trocada"} if body.senha else {}), ip_de(request))
        return {"ok": True}

    @app.post("/api/usuarios/{uid}/mfa/zerar")
    def zerar_mfa(uid: int, request: Request, u=Depends(admin)):
        """Perdeu o celular: a pessoa cadastra a verificação de novo no próximo acesso (as sessões dela caem)."""
        alvo = banco.um("SELECT usuario FROM usuarios WHERE id = %s", (uid,))
        if not alvo:
            raise HTTPException(404, "Usuário não encontrado")
        central.seguranca.zerar(uid)
        central.operacao(u["usuario"], "verificação em duas etapas zerada", alvo["usuario"], None, ip_de(request))
        return {"ok": True}

    # ------------------------------------------------------------------ segurança (D7)
    @app.get("/api/seguranca")
    def seguranca_ver(_=Depends(admin)):
        sem = banco.todos("SELECT usuario, papel FROM usuarios WHERE ativo AND NOT mfa_ativo ORDER BY usuario")
        return {"politica": central.seguranca.politica(),
                "sem_mfa": [r for r in sem if central.seguranca.exige(r["papel"])],
                "backup": central.seguranca.situacao_backup()}

    @app.put("/api/seguranca/politica")
    def seguranca_politica(body: PoliticaIn, request: Request, u=Depends(admin)):
        p = central.seguranca.salvar_politica(body.mfa_operadores)
        central.operacao(u["usuario"], "política de segurança alterada", "", p, ip_de(request))
        return p

    @app.put("/api/seguranca/backup")
    def seguranca_backup_config(body: BackupConfigIn, request: Request, u=Depends(admin)):
        try:
            r = central.seguranca.salvar_config_backup(body.ativo, body.hora, body.manter, body.pasta, body.senha)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        central.operacao(u["usuario"], "backup da Central configurado", "",
                         {"ativo": body.ativo, "hora": body.hora, "manter": body.manter, "pasta": body.pasta,
                          "senha": "trocada" if body.senha is not None else "mantida"}, ip_de(request))
        return r

    @app.post("/api/seguranca/backup")
    def seguranca_backup_agora(u=Depends(admin)):
        from .seguranca import ErroBackup

        try:
            return central.seguranca.fazer_backup(f"manual por {u['usuario']}")
        except ErroBackup as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/seguranca/backup/{nome}/testar")
    def seguranca_backup_testar(nome: str, body: TesteBackupIn, _=Depends(admin)):
        from .seguranca import ErroBackup

        try:
            return central.seguranca.testar(nome, body.senha or None)
        except FileNotFoundError:
            raise HTTPException(404, "Backup não encontrado") from None
        except (ValueError, ErroBackup) as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/seguranca/backup/{nome}")
    def seguranca_backup_baixar(nome: str, request: Request, u=Depends(admin)):
        """O arquivo já é cifrado: pode ir para um disco externo ou outro local sem expor nada."""
        try:
            arq = central.seguranca.arquivo(nome)
        except (ValueError, FileNotFoundError):
            raise HTTPException(404, "Backup não encontrado") from None
        central.operacao(u["usuario"], "backup da Central baixado", nome, None, ip_de(request))
        return FileResponse(arq, filename=nome, media_type="application/octet-stream")

    # ------------------------------------------------------------------ configuração dos servidores (D7)
    @app.get("/api/config-servidores")
    def config_servidores(_=Depends(admin)):
        return central.configuracoes.situacao()

    @app.put("/api/config-servidores/{escopo}")
    def config_servidores_salvar(escopo: str, body: ConfigServidoresIn, request: Request, u=Depends(admin)):
        from .configuracoes import ErroConfig

        try:
            r = central.configuracoes.salvar(escopo, body.model_dump(), u["usuario"])
        except ErroConfig as e:
            raise HTTPException(400, str(e)) from None
        alvo = "todos os servidores" if r["escopo"] == "global" else (banco.um(
            "SELECT nome FROM instalacoes WHERE uid = %s", (r["escopo"],)) or {}).get("nome", r["escopo"])
        det = body.model_dump()
        if det.get("backup"):
            det["backup"]["senha"] = None if det["backup"]["senha"] is None else bool(det["backup"]["senha"])
        central.operacao(u["usuario"], "configuração dos servidores alterada", alvo,
                         {**det, "enviada_a": r["enviados"]}, ip_de(request))
        return r

    @app.post("/api/config-servidores/{uid}/reenviar")
    def config_servidores_reenviar(uid: uuid.UUID, request: Request, u=Depends(admin)):
        r = banco.um("SELECT nome, revogado FROM servidores WHERE uid = %s", (uid,))
        if not r or r["revogado"]:
            raise HTTPException(404, "Servidor não encontrado")
        n = central.configuracoes.reenviar(str(uid), u["usuario"])
        central.operacao(u["usuario"], "configuração reenviada", r["nome"], None, ip_de(request))
        return {"enviados": n, "online": central.online(str(uid))}

    # ------------------------------------------------------------------ painel do servidor pela Central (D7)
    @app.post("/api/servidores/{uid}/painel")
    def abrir_painel(uid: uuid.UUID, request: Request, u=Depends(usuario_atual)):
        """Credencial curta e de uso único para abrir o painel do servidor com o perfil do usuário."""
        if not u["perfil_servidores"]:
            raise HTTPException(403, "Seu usuário não tem acesso ao painel dos servidores (peça a um administrador)")
        srv = banco.um("SELECT uid, nome, revogado, inventario, origem, endereco_operadores FROM servidores "
                       "WHERE uid = %s", (uid,))
        if not srv or srv["revogado"]:
            raise HTTPException(404, "Servidor não encontrado")
        base, sha, motivo = central.operadores.endereco(dict(srv))
        if not base:
            raise HTTPException(409, f"Não há como chegar ao painel deste servidor: {motivo}")
        agora = time.time()
        token = central.operadores.assinar({"v": 1, "tipo": "painel", "srv": str(uid), "usr": u["usuario"],
                                            "nome": u["nome"] or u["usuario"], "perfil": u["perfil_servidores"],
                                            "iat": int(agora), "exp": int(agora) + 120, "jti": str(uuid.uuid4())})
        central.operacao(u["usuario"], "painel do servidor aberto", srv["nome"],
                         {"servidor": str(uid), "perfil": u["perfil_servidores"]}, ip_de(request))
        return {"url": f"{base}/static/central-entrar.html#{token}", "sha256": sha, "perfil": u["perfil_servidores"],
                "perfil_nome": PERFIS_SERVIDOR.get(u["perfil_servidores"], u["perfil_servidores"]),
                "online": central.online(str(uid))}

    # ------------------------------------------------------------------ atualização em lote (D7)
    from .atualizacoes import ErroAtualizacao

    def _erro_atu(e: ErroAtualizacao):
        raise HTTPException(e.status, str(e)) from None

    @app.get("/api/agente/pacotes/{pid}")
    def pacote_para_servidor(pid: str, request: Request):
        """Download do pacote pelos servidores (o token só vai nos comandos de atualização, pelo canal mTLS)."""
        try:
            arq = central.atualizacoes.para_download(pid, request.headers.get("x-pacote-token", ""))
        except ErroAtualizacao as e:
            _erro_atu(e)
        return FileResponse(arq, media_type="application/octet-stream")

    @app.get("/api/atualizacoes")
    def atualizacoes(_=Depends(admin)):
        return central.atualizacoes.situacao()

    @app.post("/api/atualizacoes/pacotes")
    async def atualizacoes_enviar(request: Request, u=Depends(admin)):
        import anyio
        from starlette.concurrency import run_in_threadpool

        from .atualizacoes import MAX_PACOTE

        tmp = central.atualizacoes.novo_envio()
        total = 0
        try:
            async with await anyio.open_file(tmp, "wb") as f:
                async for parte in request.stream():
                    total += len(parte)
                    if total > MAX_PACOTE:
                        raise HTTPException(413, "Pacote grande demais")
                    await f.write(parte)
            r = await run_in_threadpool(central.atualizacoes.receber, tmp, u["usuario"])
        except ErroAtualizacao as e:
            _erro_atu(e)
        finally:
            tmp.unlink(missing_ok=True)
        central.operacao(u["usuario"], "pacote de atualização recebido", r["versao"],
                         {"pacote": r["id"], "tamanho": r["tamanho"]}, ip_de(request))
        return r

    @app.delete("/api/atualizacoes/pacotes/{pid}")
    def atualizacoes_apagar(pid: str, request: Request, u=Depends(admin)):
        try:
            central.atualizacoes.apagar_pacote(pid)
        except ErroAtualizacao as e:
            _erro_atu(e)
        central.operacao(u["usuario"], "pacote de atualização apagado", pid, None, ip_de(request))
        return {"ok": True}

    @app.post("/api/atualizacoes/implantacoes")
    def atualizacoes_implantar(body: ImplantacaoIn, request: Request, u=Depends(admin)):
        try:
            r = central.atualizacoes.criar(body.pacote, None if body.servidores is None else [str(x) for x in body.servidores],
                                           body.por_lote, body.piloto, body.prazo_min, body.reverter_lote, u["usuario"])
        except ErroAtualizacao as e:
            _erro_atu(e)
        central.operacao(u["usuario"], "atualização em lote iniciada", body.pacote,
                         {**body.model_dump(mode="json"), "implantacao": r["id"], "servidores_n": r["servidores"]},
                         ip_de(request))
        return r

    @app.post("/api/atualizacoes/implantacoes/{iid}/{acao}")
    def atualizacoes_acao(iid: str, acao: str, request: Request, u=Depends(admin)):
        if acao not in ("cancelar", "reverter"):
            raise HTTPException(404, "Ação desconhecida")
        try:
            if acao == "cancelar":
                central.atualizacoes.cancelar(iid, u["usuario"])
                n = 0
            else:
                n = central.atualizacoes.reverter(iid, u["usuario"])
        except ErroAtualizacao as e:
            _erro_atu(e)
        central.operacao(u["usuario"], f"atualização em lote: {acao}", iid, {"servidores": n}, ip_de(request))
        return {"ok": True, "servidores": n}

    # ------------------------------------------------------------------ operação (D6: operador multi-servidor)
    def _erro_op(e: ErroOperador):
        raise HTTPException(e.status, str(e)) from None

    @app.get("/api/operador/cameras")
    def operador_cameras(u=Depends(operador)):
        try:
            return central.operadores.cameras(u)
        except ErroOperador as e:
            _erro_op(e)

    @app.post("/api/operador/acesso")
    def operador_acesso(request: Request, u=Depends(operador)):
        """Credenciais de vídeo direto (uma por servidor). POST: nunca fica em cache nem em histórico."""
        try:
            return central.operadores.acesso(u, ip_de(request))
        except ErroOperador as e:
            _erro_op(e)

    @app.get("/api/operador/eventos")
    def operador_eventos(horas: float = 24, q: str = "", tipo: str = "", instalacao: uuid.UUID | None = None,
                         limite: int = 200, antes: float | None = None, u=Depends(operador)):
        try:
            return central.operadores.eventos(u, horas, q, tipo, str(instalacao) if instalacao else "", limite, antes)
        except ErroOperador as e:
            _erro_op(e)

    @app.post("/api/operador/busca/placas")
    def operador_busca_placas(body: BuscaPlacasIn, request: Request, u=Depends(operador)):
        try:
            return central.operadores.buscar_placas(u, body.placa, body.desde, body.ate, ip_de(request))
        except ErroOperador as e:
            _erro_op(e)

    @app.post("/api/operador/busca/faces")
    def operador_busca_faces(body: BuscaFacesIn, request: Request, u=Depends(operador)):
        try:
            return central.operadores.buscar_faces(u, body.foto, body.motivo, body.desde, body.ate, ip_de(request))
        except ErroOperador as e:
            _erro_op(e)

    # ------------------------------------------------------------------ configurações
    @app.get("/api/config")
    def ver_config(_=Depends(usuario_atual)):
        return {"nome": central.nome(), "endereco_publico": central.endereco_publico(), "porta_web": config.PORTA_WEB,
                "porta_grpc": config.PORTA_GRPC, "ac_impressao": central.ac.ac_impressao,
                "retencao_metricas_dias": config.RETENCAO_METRICAS_DIAS, "limite_silencio_s": config.LIMITE_SILENCIO_S,
                "schema": banco.versao_schema(), "versao": config.VERSAO, "tls_sha256": _impressao_web()}

    @app.put("/api/config")
    def alterar_config(body: ConfigIn, request: Request, u=Depends(admin)):
        if body.nome is not None:
            central.set_config("nome", body.nome.strip() or "Central Vision IA")
        if body.endereco_publico is not None:
            end = body.endereco_publico.strip()
            if not end or any(c in end for c in " /\\?#@"):
                raise HTTPException(400, "Endereço inválido: use só o nome ou o IP do computador da Central")
            central.set_config("endereco_publico", end)
            central.ac.garantir([end])  # certificado da Central passa a valer para o novo nome
        central.operacao(u["usuario"], "configuração alterada", "", body.model_dump(exclude_none=True), ip_de(request))
        return ver_config(u)

    # ------------------------------------------------------------------ interface
    app.mount("/static", StaticFiles(directory=str(ESTILO)), name="estilo")
    app.mount("/central", StaticFiles(directory=str(WEB)), name="central")

    @app.get("/")
    def raiz():
        return FileResponse(WEB / "index.html")

    return app


def garantir_admin(central: Central) -> str | None:
    """Cria o primeiro administrador. Devolve a senha gerada (quando não veio da configuração)."""
    if central.banco.um("SELECT 1 AS x FROM usuarios LIMIT 1"):
        return None
    senha = config.SENHA_ADMIN or secrets.token_urlsafe(12)
    central.banco.executar("INSERT INTO usuarios (usuario, nome, senha, papel, trocar_senha, perfil_servidores) VALUES "
                           "('admin', 'Administrador', %s, 'admin', %s, 'superadmin')",
                           (hash_senha(senha), not config.SENHA_ADMIN))
    central.operacao("", "administrador inicial criado", "admin")
    return None if config.SENHA_ADMIN else senha
