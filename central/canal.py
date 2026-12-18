"""Canal gRPC dos servidores (mTLS obrigatório).

Cada servidor mantém uma conexão bidirecional aberta: manda Olá, inventário e métricas; a Central confirma cada
mensagem gravada (número de sequência) e manda comandos pelo mesmo canal. A identidade vem do certificado do
cliente (CN = identificador global do servidor), conferido a cada conexão contra o banco (número de série atual
e não revogado).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import queue
import threading
import time
from concurrent import futures

import grpc
from google.protobuf.json_format import MessageToDict

from app.protocolo import agente_pb2 as pb
from app.protocolo import agente_pb2_grpc as rpc

from .ac import dados_do_certificado
from .config import VERSAO
from .nucleo import Central

log = logging.getLogger("central.canal")

_FIM = object()
RECURSOS = ["sincronizacao", "distribuicao"]  # anunciados ao servidor na abertura do canal


class Sessao:
    def __init__(self, uid: str, nome: str):
        self.uid = uid
        self.nome = nome
        self.saida: queue.Queue = queue.Queue()
        self.motivo = ""
        self.indisponivel = False  # encerrada porque o banco da Central falhou (o servidor tenta de novo)
        self.encerrada = threading.Event()

    def enviar(self, msg: pb.MensagemCentral) -> None:
        self.saida.put(msg)

    def comandos_novos(self) -> None:
        self.saida.put("comandos")

    def encerrar(self, motivo: str) -> None:
        if not self.encerrada.is_set():
            self.motivo = motivo
            self.encerrada.set()
            self.saida.put(_FIM)


def _json_seguro(s: str) -> dict:
    try:
        v = json.loads(s or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _metricas_dict(m: pb.Metricas) -> dict:
    d = MessageToDict(m, preserving_proto_field_name=True, always_print_fields_with_no_presence=True)
    return d


class Servico(rpc.AgenteServicer):
    def __init__(self, central: Central):
        self.central = central

    def Canal(self, request_iterator, context):
        auth = context.auth_context()
        cn = (auth.get("x509_common_name") or [b""])[0].decode()
        pem = (auth.get("x509_pem_cert") or [b""])[0]
        try:
            serial = dados_do_certificado(pem)["serial"] if pem else ""
        except ValueError:
            serial = ""
        try:
            srv = self.central.certificado_valido(cn, serial) if cn and serial else None
        except Exception:  # noqa: BLE001 — banco da Central fora: o servidor guarda tudo e tenta de novo
            log.exception("conferência do certificado de %s", cn)
            context.abort(grpc.StatusCode.UNAVAILABLE, "banco da Central indisponível")
        if not srv:
            log.warning("conexão recusada (certificado não reconhecido ou revogado): %s", cn or context.peer())
            context.abort(grpc.StatusCode.PERMISSION_DENIED, "certificado não reconhecido ou revogado")
        uid = str(srv["uid"])
        sessao = Sessao(uid, srv["nome"])
        self.central.abrir_sessao(uid, sessao)
        self._perto_do_limite()
        origem = context.peer()
        context.add_callback(lambda: sessao.encerrar("conexão encerrada"))
        leitor = threading.Thread(target=self._ler, args=(request_iterator, sessao, origem), daemon=True,
                                  name=f"canal-{uid[:8]}")
        leitor.start()
        try:
            chave = self.central.operadores.chave_publica_b64()
        except Exception:  # noqa: BLE001 — sem a chave, só o vídeo direto dos operadores fica indisponível
            log.exception("chave das credenciais de vídeo")
            chave = ""
        yield pb.MensagemCentral(boas_vindas=pb.BoasVindas(versao=VERSAO, recursos=RECURSOS, chave_credenciais=chave))
        self._enviar_pendentes(sessao)
        try:
            while True:
                item = sessao.saida.get()
                if item is _FIM:
                    break
                if item == "comandos":
                    self._enviar_pendentes(sessao)
                    continue
                yield item
        finally:
            sessao.encerrar(sessao.motivo or "fim")
            try:
                if self.central.fechar_sessao(uid, sessao):
                    self.central.operacao("", "servidor desconectado", sessao.nome or uid,
                                          {"servidor": uid, "motivo": sessao.motivo})
            except Exception:  # noqa: BLE001
                log.exception("fim da sessão de %s", uid)
        if sessao.indisponivel:
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(sessao.motivo)

    _aviso_limite = 0.0

    def _perto_do_limite(self) -> None:
        """Avisa no log (no máximo uma vez por hora) quando os servidores conectados passam de 90% do limite."""
        limite = getattr(self.central, "max_servidores", 0)
        n = len(self.central._sessoes)
        if limite and n >= 0.9 * limite and time.time() - Servico._aviso_limite > 3600:
            Servico._aviso_limite = time.time()
            log.warning("%d servidores conectados, perto do limite de %d (VISIONIA_CENTRAL_MAX_SERVIDORES); "
                        "acima dele as conexões novas são recusadas", n, limite)

    def _enviar_pendentes(self, sessao: Sessao) -> None:
        try:
            for c in self.central.comandos_pendentes(sessao.uid):
                dados = self.central.distribuicao.para_envio(c["tipo"], c["dados"] or {})
                dados = self.central.configuracoes.para_envio(c["tipo"], dados)
                sessao.enviar(pb.MensagemCentral(comando=pb.Comando(id=str(c["id"]), tipo=c["tipo"],
                                                                     json=json.dumps(dados))))
                self.central.comando_enviado(str(c["id"]))
        except Exception:  # noqa: BLE001
            log.exception("comandos pendentes de %s", sessao.uid)

    def _ler(self, request_iterator, sessao: Sessao, origem: str) -> None:
        uid = sessao.uid
        try:
            for msg in request_iterator:
                if sessao.encerrada.is_set():
                    break
                corpo = msg.WhichOneof("corpo")
                try:
                    if corpo == "ola":
                        sessao.nome = msg.ola.nome or sessao.nome
                        self.central.ola(uid, msg.ola, origem)
                        self.central.operacao("", "servidor conectado", sessao.nome or uid,
                                              {"servidor": uid, "versao": msg.ola.versao, "origem": origem})
                    elif corpo == "inventario":
                        inv = MessageToDict(msg.inventario, preserving_proto_field_name=True)
                        extra = inv.pop("json_extra", "")
                        if extra:
                            try:
                                inv["extra"] = json.loads(extra)
                            except ValueError:
                                pass
                        self.central.inventario(uid, inv)
                    elif corpo == "metricas":
                        ts = dt.datetime.fromtimestamp(msg.ts, dt.timezone.utc) if msg.ts else None
                        # relógio do servidor muito diferente: vale a hora da Central
                        if ts and abs((ts - dt.datetime.now(dt.timezone.utc)).total_seconds()) > 300:
                            ts = None
                        self.central.metricas(uid, _metricas_dict(msg.metricas), ts)
                    elif corpo == "resultado":
                        r = msg.resultado
                        self.central.comando_concluido(uid, r.comando_id, r.ok, r.detalhe, _json_seguro(r.json))
                    elif corpo == "configs":
                        self.central.configs(uid, msg.configs)
                    elif corpo == "lote":
                        self.central.sincronizar(uid, msg.lote)
                except Exception as e:  # noqa: BLE001 — sem confirmação: o servidor reenvia depois
                    log.exception("mensagem %s de %s", corpo, uid)
                    if corpo == "lote":
                        # a confirmação vale para tudo até ela: com um lote sem gravar, nada depois dele pode ser
                        # confirmado. Encerra o canal; o servidor reconecta e reenvia a partir do lote que falhou.
                        sessao.indisponivel = True
                        sessao.encerrar(f"banco da Central indisponível ({e.__class__.__name__})")
                        break
                    continue
                sessao.enviar(pb.MensagemCentral(confirmacao=pb.Confirmacao(seq=msg.seq)))
        except grpc.RpcError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("canal de %s", uid)
        finally:
            sessao.encerrar(sessao.motivo or "servidor fechou a conexão")


def iniciar(central: Central, ouvir: str, porta: int, max_servidores: int | None = None) -> tuple[grpc.Server, int]:
    """Sobe o servidor gRPC com mTLS. Cada servidor conectado ocupa uma thread enquanto o canal está aberto: passando
    de ``max_servidores`` conectados ao mesmo tempo, a conexão nova é recusada (RESOURCE_EXHAUSTED) e o servidor
    mostra o motivo e tenta de novo."""
    from . import config

    limite = max_servidores or config.MAX_SERVIDORES
    central.max_servidores = limite
    servidor = grpc.server(
        futures.ThreadPoolExecutor(max_workers=limite + 8, thread_name_prefix="grpc"),
        maximum_concurrent_rpcs=limite,
        options=[("grpc.keepalive_time_ms", 30000), ("grpc.keepalive_timeout_ms", 10000),
                 ("grpc.http2.min_ping_interval_without_data_ms", 10000),
                 ("grpc.keepalive_permit_without_calls", 1), ("grpc.max_receive_message_length", 8 * 1024 * 1024)])
    rpc.add_AgenteServicer_to_server(Servico(central), servidor)
    creds = grpc.ssl_server_credentials([(central.ac.key_file.read_bytes(), central.ac.cert_file.read_bytes())],
                                        root_certificates=central.ac.ac_pem, require_client_auth=True)
    p = servidor.add_secure_port(f"{ouvir}:{porta}", creds)
    if not p:
        raise RuntimeError(f"não foi possível abrir a porta {porta} do canal dos servidores")
    servidor.start()
    return servidor, p
