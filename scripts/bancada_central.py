"""Bancada de carga da Central (D8): 32, 64, 128, 256, 512 e 1.024 câmeras em servidores simulados.

Responde: até quantas câmeras (e servidores) esta Central aguenta, neste computador, recebendo o que os servidores
mandam de verdade? Nenhum número de capacidade da Central deve ser anunciado sem esta medição.

O que roda
  - a Central de verdade (``python -m central``), num processo próprio, com pasta e PostgreSQL próprios (temporários)
    ou o banco indicado em ``--banco``;
  - servidores simulados que falam o protocolo real: registro pelo código (HTTPS, CSR, certificado da AC da Central),
    canal gRPC com mTLS, inventário com as câmeras, métricas a cada 15 s (como o agente), eventos da fila de saída em
    lotes com janela de confirmação (como o agente) e resposta aos comandos (configuração da Central);
  - um "administrador" que fica abrindo as telas da Central enquanto isso.

Os servidores simulados rodam neste mesmo computador e disputam o processador com a Central: o relatório mostra o
quanto cada um usou. Numa instalação real eles estão em outros computadores; o resultado aqui é, portanto,
conservador.

Cada etapa (quantidade de câmeras) acrescenta servidores aos que já estão conectados e mede, depois do aquecimento:
  - processador e memória da Central e do PostgreSQL; tamanho do banco;
  - eventos: enviados × gravados, atraso entre o evento acontecer no servidor e ficar gravado na Central
    (mediana, p95 e máximo);
  - tempo das telas (painel, servidores, câmeras, mapa, eventos, sincronização, alertas): mediana, p95 e máximo;
  - rajada: cada câmera gera vários eventos de uma vez; tempo até todos estarem gravados;
  - configuração enviada pela Central a todos os servidores: tempo até todos confirmarem;
  - na última etapa, reconexão em massa (todos os servidores caem e voltam juntos): tempo até todos voltarem.

Uma etapa fica **dentro do limite** quando todos os servidores estão conectados, nenhum evento se perdeu, o p95 do
atraso dos eventos fica abaixo de ``--limite-atraso`` (5 s), o p95 das telas abaixo de ``--limite-api-ms`` (1.000 ms),
a rajada e a configuração terminam no prazo e o processador da Central fica abaixo de ``--limite-cpu`` (80% de um
núcleo por processo não diz nada: é a porcentagem do computador inteiro).

Exemplos:
  python scripts/bancada_central.py
  python scripts/bancada_central.py --etapas 32,64,128 --medicao 30 --nome rapido
  python scripts/bancada_central.py --cameras-por-servidor 8 --nome servidores-pequenos
  python scripts/bancada_central.py --banco postgresql://usuario:senha@host:5432/banco_vazio --nome pg-dedicado

Saída: ``docs/desempenho/bancada_central_<data>[_nome].md`` e ``.json`` (ou a pasta de ``--saida``).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import random
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import psutil  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from maquina import maquina as _maquina  # noqa: E402

SENHA_ADMIN = "Bancada" + uuid.uuid4().hex[:12] + "9"
TELAS = ["/api/painel", "/api/servidores", "/api/cameras", "/api/mapa", "/api/eventos?horas=1&limite=200",
         "/api/sincronizacao", "/api/alertas"]
TIPOS = [("intrusao", "Intrusão em área", "alta"), ("linha", "Cruzamento de linha", "media"),
         ("placa", "Placa lida", "baixa"), ("permanencia", "Permanência em área", "media")]


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pct(valores: list[float], p: float) -> float:
    if not valores:
        return 0.0
    v = sorted(valores)
    k = (len(v) - 1) * p
    i = int(k)
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * (k - i)


# ---------------------------------------------------------------------- computador
def maquina() -> dict:
    disco = psutil.disk_usage(tempfile.gettempdir())
    return {**_maquina(), "disco_temp_gb": round(disco.total / 2**30)}


# ---------------------------------------------------------------------- PostgreSQL próprio da bancada
class PostgresBancada:
    """Cluster temporário só para a bancada (apagado no fim). Como root (Linux), roda como o usuário postgres."""

    def __init__(self, pg_bin: str = ""):
        self.bin = self._achar(pg_bin)
        if not self.bin:
            raise SystemExit("PostgreSQL (initdb) não encontrado: use --pg-bin com a pasta bin do PostgreSQL "
                             "(na Central instalada: C:\\Program Files\\Vision IA Central\\pgsql\\bin) ou --banco")
        self.base = Path(tempfile.mkdtemp(prefix="bancada-pg-"))
        self.dados = self.base / "dados"
        self.porta = porta_livre()
        self.como: list[str] = []
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.como = ["runuser", "-u", "postgres", "--"]
            shutil.chown(self.base, "postgres")

    @staticmethod
    def _achar(pg_bin: str) -> Path | None:
        import glob

        exe = ".exe" if os.name == "nt" else ""
        cands = [pg_bin, os.environ.get("VISIONIA_PG_BIN", ""), str(ROOT / "pgsql" / "bin")]
        cands += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
        for c in cands:
            if c and (Path(c) / f"initdb{exe}").exists():
                return Path(c)
        w = shutil.which("initdb")
        return Path(w).parent if w else None

    def _exe(self, nome: str) -> str:
        return str(self.bin / (nome + (".exe" if os.name == "nt" else "")))

    def subir(self) -> str:
        subprocess.run(self.como + [self._exe("initdb"), "-D", str(self.dados), "-A", "trust", "-U", "visionia",
                                    "-E", "UTF8", "--no-locale"], check=True, capture_output=True)
        with open(self.dados / "postgresql.conf", "a", encoding="utf-8") as f:
            # os mesmos ajustes que a Central faz no banco próprio dela
            f.write(f"\nlisten_addresses = '127.0.0.1'\nport = {self.porta}\nmax_connections = 200\n"
                    "shared_buffers = 256MB\ntimezone = 'UTC'\nunix_socket_directories = ''\n")
        subprocess.run(self.como + [self._exe("pg_ctl"), "-D", str(self.dados), "-l", str(self.base / "pg.log"),
                                    "-w", "start"], check=True, capture_output=True)
        subprocess.run([self._exe("createdb"), "-h", "127.0.0.1", "-p", str(self.porta), "-U", "visionia",
                        "visionia_central"], check=True, capture_output=True)
        return f"postgresql://visionia@127.0.0.1:{self.porta}/visionia_central"

    def versao(self) -> str:
        r = subprocess.run([self._exe("postgres"), "--version"], capture_output=True, text=True)
        return r.stdout.strip()

    def processo(self) -> psutil.Process | None:
        try:
            return psutil.Process(int((self.dados / "postmaster.pid").read_text().split()[0]))
        except (OSError, ValueError, psutil.Error):
            return None

    def parar(self) -> None:
        subprocess.run(self.como + [self._exe("pg_ctl"), "-D", str(self.dados), "-m", "fast", "-w", "stop"],
                       capture_output=True)
        shutil.rmtree(self.base, ignore_errors=True)


# ---------------------------------------------------------------------- Central
class CentralBancada:
    def __init__(self, dsn: str, pasta: Path):
        self.dsn = dsn
        self.pasta = pasta
        self.web = porta_livre()
        self.grpc = porta_livre()
        self.base = f"https://127.0.0.1:{self.web}"
        self.proc: subprocess.Popen | None = None
        self.http: httpx.Client | None = None

    def subir(self) -> None:
        env = {**os.environ, "VISIONIA_CENTRAL_DIR": str(self.pasta), "VISIONIA_CENTRAL_BANCO": self.dsn,
               "VISIONIA_CENTRAL_PORTA": str(self.web), "VISIONIA_CENTRAL_PORTA_GRPC": str(self.grpc),
               "VISIONIA_CENTRAL_ENDERECO": "127.0.0.1", "VISIONIA_CENTRAL_OUVIR": "127.0.0.1",
               "VISIONIA_CENTRAL_SENHA_ADMIN": SENHA_ADMIN, "PYTHONUNBUFFERED": "1"}
        self.saida = open(self.pasta / "central-bancada.log", "ab")  # noqa: SIM115
        self.proc = subprocess.Popen([sys.executable, "-m", "central"], cwd=str(ROOT), env=env, stdout=self.saida,
                                     stderr=subprocess.STDOUT)
        # a AC da Central é criada na primeira subida; o teste fala HTTPS só com ela (conferida pelo arquivo)
        fim = time.time() + 120
        while time.time() < fim:
            if self.proc.poll() is not None:
                raise SystemExit(f"a Central saiu (código {self.proc.returncode}); veja {self.pasta}/logs")
            try:
                ac = self.pasta / "certificados" / "ac.pem"
                if ac.exists():
                    self.http = httpx.Client(base_url=self.base, verify=self._contexto(), timeout=60)
                    if self.http.get("/api/saude").json().get("ok"):
                        return
            except (httpx.HTTPError, OSError, ValueError):
                pass
            time.sleep(1)
        raise SystemExit("a Central não respondeu em 2 minutos")

    def _contexto(self):
        import ssl

        ctx = ssl.create_default_context(cafile=str(self.pasta / "certificados" / "ac.pem"))
        ctx.check_hostname = False   # o certificado da página vale para o endereço público; aqui é 127.0.0.1
        return ctx

    def entrar(self) -> None:
        """Login do admin com a verificação em duas etapas (cadastrada no primeiro acesso, como uma pessoa faz)."""
        from app.protocolo import totp

        r = self.http.post("/api/login", json={"usuario": "admin", "senha": SENHA_ADMIN, "codigo": ""})
        r.raise_for_status()
        if r.json().get("cadastrar_mfa"):
            seg = self.http.post("/api/eu/mfa/inicio").json()["segredo"]
            self.http.post("/api/eu/mfa/ativar", json={"codigo": totp.codigo(seg)}).raise_for_status()

    def api(self, metodo: str, caminho: str, **kw):
        r = self.http.request(metodo, caminho, **kw)
        r.raise_for_status()
        return r.json()

    def parar(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(60)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.http:
            self.http.close()


# ---------------------------------------------------------------------- servidor simulado
class ServidorSimulado:
    """Fala com a Central como o agente do servidor Vision IA (app/agente.py): mesmas mensagens, mesmo ritmo de
    métricas, mesma janela de lotes da fila de saída. Câmeras e eventos são simulados."""

    JANELA = 4          # lotes sem confirmação (app/agente.py JANELA_LOTES)
    MAX_LOTE = 200

    def __init__(self, n: int, codigo: str, cameras: int, bancada: CentralBancada, intervalo: float):
        self.n = n
        self.nome = f"bancada-{n:04d}"
        self.uid = str(uuid.uuid4())
        self.bancada = bancada
        self.intervalo = intervalo
        self.cameras = [(str(uuid.uuid4()), f"{self.nome} câm {i + 1:02d}", i + 1) for i in range(cameras)]
        self._registrar(codigo)
        self.fila: list = []              # (seq, ItemSincronizacao) ainda não confirmados
        self.seq_fila = 0
        self.enviado_ate = 0
        self.trava = threading.Lock()
        self.em_voo: dict[int, int] = {}
        self.enviados = 0
        self.confirmados_ate = 0
        self.conectado = threading.Event()
        self.parar = threading.Event()
        self.thread: threading.Thread | None = None
        self.erro = ""
        self.comandos = 0
        self.id_local = 0

    def _registrar(self, codigo: str) -> None:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        corpo = codigo[6:]
        d = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
        chave = ec.generate_private_key(ec.SECP256R1())
        csr = (x509.CertificateSigningRequestBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, self.uid)])).sign(chave, hashes.SHA256()))
        r = self.bancada.http.post("/api/agente/registrar", json={
            "token": d["t"], "csr_pem": csr.public_bytes(serialization.Encoding.PEM).decode(),
            "servidor_uid": self.uid, "nome": self.nome, "versao": "bancada", "id_local": self.nome,
            "codigo_instalacao": f"BANCADA-{self.n:04d}"})
        r.raise_for_status()
        resp = r.json()
        self.chave = chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption())
        self.cert = resp["certificado_pem"].encode()
        self.ac = resp["ac_pem"].encode()
        self.porta_grpc = int(resp.get("porta_grpc") or self.bancada.grpc)

    # ---- fila de saída
    def gerar_eventos(self, quantos_por_camera: int = 1, cameras: list | None = None) -> int:
        from app.protocolo import agente_pb2 as pb

        n = 0
        agora = time.time()
        with self.trava:
            for cuid, cnome, _ in (cameras or self.cameras):
                for _ in range(quantos_por_camera):
                    tipo, nome, prio = random.choice(TIPOS)
                    self.seq_fila += 1
                    self.id_local += 1
                    ev = pb.Evento(uid=str(uuid.uuid4()), id_local=self.id_local, ts=agora, camera_uid=cuid,
                                   camera_nome=cnome, tipo=tipo, tipo_nome=nome, titulo=f"{nome} — {cnome}",
                                   categoria="seguranca", prioridade=prio, situacao="aberto",
                                   json_dados=json.dumps({"bancada": True, "confianca": round(random.uniform(.5, .99), 2)}))
                    self.fila.append((self.seq_fila, pb.ItemSincronizacao(seq=self.seq_fila, enfileirado=agora,
                                                                          evento=ev)))
                    n += 1
        return n

    def _proximo_lote(self):
        from app.protocolo import agente_pb2 as pb

        with self.trava:
            if len(self.em_voo) >= self.JANELA:
                return None
            itens = [it for s, it in self.fila if s > self.enviado_ate][: self.MAX_LOTE]
            if not itens:
                return None
            ate = itens[-1].seq
            pend = sum(1 for s, _ in self.fila if s > ate)
            antigo = self.fila[0][1].enfileirado if self.fila else 0
            self.enviado_ate = ate
            return pb.LoteSincronizacao(itens=itens, ate_seq=ate, pendentes=pend, mais_antigo_ts=antigo), ate

    def _confirmado(self, seq_msg: int) -> None:
        with self.trava:
            prontos = [k for k in self.em_voo if k <= seq_msg]
            ate = max((self.em_voo.pop(k) for k in prontos), default=0)
            if ate:
                self.fila = [(s, it) for s, it in self.fila if s > ate]
                self.confirmados_ate = max(self.confirmados_ate, ate)

    def pendentes(self) -> int:
        with self.trava:
            return len(self.fila)

    # ---- mensagens
    def _inventario(self):
        from app.protocolo import agente_pb2 as pb

        return pb.Inventario(sistema="Bancada (servidor simulado)", processador="simulado", nucleos=8, threads=16,
                             ram_total_gb=32, aceleracao_ia="", servicos_ativos=["video", "gravacao", "agente"],
                             cameras=[pb.Camera(uid=u, nome=nm, ativa=True, online=True, grava=True, ia=False,
                                                setor="Bancada", id_local=i) for u, nm, i in self.cameras])

    def _metricas(self):
        from app.protocolo import agente_pb2 as pb

        with self.trava:
            pend = len(self.fila)
            antigo = self.fila[0][1].enfileirado if self.fila else 0
        return pb.Metricas(cpu=random.uniform(20, 45), ram=random.uniform(30, 50), ram_usada_gb=12, disco=55,
                           disco_livre_gb=2000, cameras_total=len(self.cameras), cameras_online=len(self.cameras),
                           fps=15.0 * len(self.cameras), temperatura=-1, api_ms=random.uniform(2, 9),
                           ativo_ha_s=time.time() % 86400, sync_pendentes=pend, sync_mais_antigo=antigo,
                           capacidade_ia=0, demanda_ia=0, ia_estado="desligada", ia_origem="nenhuma")

    def iniciar(self) -> None:
        self.parar.clear()
        self.thread = threading.Thread(target=self._laco, daemon=True, name=self.nome)
        self.thread.start()

    def derrubar(self) -> None:
        self.parar.set()
        c = getattr(self, "_chamada", None)
        if c is not None:
            c.cancel()
        if self.thread:
            self.thread.join(15)

    def _laco(self) -> None:
        while not self.parar.is_set():
            try:
                self._canal()
            except Exception as e:  # noqa: BLE001
                self.erro = str(e)[:200]
            self.conectado.clear()
            self.parar.wait(2 + random.uniform(0, 1))

    def _canal(self) -> None:
        import grpc

        from app.protocolo import agente_pb2 as pb
        from app.protocolo import agente_pb2_grpc as rpc

        creds = grpc.ssl_channel_credentials(root_certificates=self.ac, private_key=self.chave,
                                             certificate_chain=self.cert)
        canal = grpc.secure_channel(f"127.0.0.1:{self.porta_grpc}", creds, options=[
            ("grpc.ssl_target_name_override", "visionia-central"), ("grpc.keepalive_time_ms", 30000)])
        saida: queue.Queue = queue.Queue()
        seq = [0]
        trava_seq = threading.Lock()
        fim = object()
        with self.trava:   # conexão nova: reenvia o que não foi confirmado (a Central descarta o repetido)
            self.em_voo.clear()
            self.enviado_ate = self.confirmados_ate

        def mandar(**corpo) -> int:
            with trava_seq:
                seq[0] += 1
                saida.put(pb.MensagemAgente(seq=seq[0], ts=time.time(), **corpo))
                return seq[0]

        def mensagens():
            while True:
                m = saida.get()
                if m is fim:
                    return
                yield m

        parar_envio = threading.Event()
        acordar = threading.Event()

        def produtor():
            mandar(inventario=self._inventario())
            while not parar_envio.is_set():
                mandar(metricas=self._metricas())
                parar_envio.wait(self.intervalo + random.uniform(-1, 1))

        def sincronizador():
            while not parar_envio.is_set():
                lote = self._proximo_lote()
                if lote:
                    msg, ate = lote
                    with self.trava:
                        self.em_voo[mandar(lote=msg)] = ate
                    self.enviados += len(msg.itens)
                    continue
                acordar.wait(0.25)
                acordar.clear()

        mandar(ola=pb.Ola(servidor_uid=self.uid, nome=self.nome, versao="bancada",
                          funcoes=["video", "gravacao", "agente"], id_local=self.nome,
                          codigo_instalacao=f"BANCADA-{self.n:04d}", fuso="+0000"))
        threads = [threading.Thread(target=produtor, daemon=True), threading.Thread(target=sincronizador, daemon=True)]
        try:
            self._chamada = rpc.AgenteStub(canal).Canal(mensagens())
            for t in threads:
                t.start()
            for resp in self._chamada:
                if self.parar.is_set():
                    break
                corpo = resp.WhichOneof("corpo")
                if corpo == "confirmacao":
                    self.conectado.set()
                    self.erro = ""
                    self._confirmado(resp.confirmacao.seq)
                    acordar.set()
                elif corpo == "comando":
                    self.comandos += 1
                    c = resp.comando
                    try:
                        dados = json.loads(c.json or "{}")
                    except ValueError:
                        dados = {}
                    if c.tipo == "config.aplicar":
                        ok, det, res = True, "configuração aplicada", {"hash": dados.get("hash", "")}
                    elif c.tipo == "inventario":
                        mandar(inventario=self._inventario())
                        ok, det, res = True, "inventário enviado", {}
                    elif c.tipo.startswith("credenciais."):
                        ok, det, res = True, "ok", {}
                    else:
                        ok, det, res = False, f"comando não simulado na bancada ({c.tipo})", {}
                    mandar(resultado=pb.ResultadoComando(comando_id=c.id, ok=ok, detalhe=det, json=json.dumps(res)))
        finally:
            parar_envio.set()
            acordar.set()
            saida.put(fim)
            try:
                self._chamada.cancel()
            except Exception:  # noqa: BLE001
                pass
            self._chamada = None
            canal.close()


# ---------------------------------------------------------------------- medição
class Amostrador:
    """Processador e memória da Central, do PostgreSQL e da própria bancada, a cada segundo."""

    def __init__(self, central: psutil.Process, pg: psutil.Process | None):
        self.alvos = {"central": central, "postgres": pg, "bancada": psutil.Process()}
        self.amostras: dict[str, list] = {k: [] for k in self.alvos}
        self.sistema: list[float] = []
        self.parar = threading.Event()
        self.t = threading.Thread(target=self._laco, daemon=True)

    @staticmethod
    def _arvore(p: psutil.Process) -> list[psutil.Process]:
        try:
            return [p, *p.children(recursive=True)]
        except psutil.Error:
            return [p]

    def _laco(self) -> None:
        cache: dict[int, psutil.Process] = {}
        psutil.cpu_percent(None)
        while not self.parar.wait(1.0):
            self.sistema.append(psutil.cpu_percent(None))
            for nome, p in self.alvos.items():
                if p is None:
                    continue
                cpu, rss = 0.0, 0
                procs = self._arvore(p) if nome == "postgres" else [p]
                for q in procs:
                    q = cache.setdefault(q.pid, q)
                    try:
                        cpu += q.cpu_percent(None)
                        rss += q.memory_info().rss
                    except psutil.Error:
                        pass
                self.amostras[nome].append((cpu / psutil.cpu_count(), rss / 2**20))

    def iniciar(self) -> None:
        self.t.start()

    def fatia(self) -> dict:
        return {k: len(v) for k, v in self.amostras.items()} | {"sistema": len(self.sistema)}

    def resumo(self, desde: dict) -> dict:
        out = {}
        for k, v in self.amostras.items():
            a = v[desde.get(k, 0):]
            if a:
                cpus = [x[0] for x in a]
                out[k] = {"cpu_pct": round(statistics.mean(cpus), 1), "cpu_pico_pct": round(max(cpus), 1),
                          "ram_mb": round(max(x[1] for x in a))}
        s = self.sistema[desde.get("sistema", 0):]
        out["sistema"] = {"cpu_pct": round(statistics.mean(s), 1) if s else 0, "cpu_pico_pct": round(max(s), 1) if s else 0}
        return out


def consultar(dsn: str, sql: str, args=()):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute(sql, args).fetchall()


def total_eventos(dsn: str) -> int:
    return consultar(dsn, "SELECT count(*) FROM eventos")[0][0]


def atraso_eventos(dsn: str, desde: float, ate: float) -> dict:
    r = consultar(dsn, """
        SELECT count(*),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM recebido - ts)),
               percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM recebido - ts)),
               max(extract(epoch FROM recebido - ts))
        FROM eventos WHERE ts >= to_timestamp(%s) AND ts < to_timestamp(%s)""", (desde, ate))[0]
    return {"gravados": r[0], "mediana_s": round(float(r[1] or 0), 2), "p95_s": round(float(r[2] or 0), 2),
            "max_s": round(float(r[3] or 0), 2)}


def esperar(cond, prazo: float, passo: float = 0.5) -> float | None:
    """Segundos até ``cond()`` ficar verdadeira; None se não ficou no prazo."""
    t0 = time.time()
    while time.time() - t0 < prazo:
        try:
            if cond():
                return round(time.time() - t0, 2)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(passo)
    return None


def online(c: CentralBancada) -> int:
    return sum(1 for s in c.api("GET", "/api/servidores") if s.get("online") and str(s.get("nome", "")).startswith("bancada-"))


# ---------------------------------------------------------------------- bancada
def rodar(a) -> dict:
    etapas = sorted({int(x) for x in a.etapas.split(",") if x.strip()})
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    pasta = Path(tempfile.mkdtemp(prefix="bancada-central-"))
    pg = None
    if a.banco:
        dsn = a.banco
        log("usando o banco informado (precisa estar vazio: a Central cria as tabelas)")
    else:
        pg = PostgresBancada(a.pg_bin)
        dsn = pg.subir()
        log(f"PostgreSQL próprio da bancada na porta {pg.porta} ({pg.versao()})")
    central = CentralBancada(dsn, pasta)
    servidores: list[ServidorSimulado] = []
    resultados: list[dict] = []
    dados = {"data": datetime.now().strftime("%Y-%m-%d %H:%M"), "nome": a.nome, "maquina": maquina(),
             "postgres": pg.versao() if pg else "informado em --banco",
             "parametros": {"etapas": etapas, "cameras_por_servidor": a.cameras_por_servidor,
                            "servidores_por_instalacao": a.servidores_por_instalacao,
                            "eventos_por_camera_min": a.eventos_por_camera_min, "intervalo_metricas_s": a.intervalo_metricas,
                            "aquecimento_s": a.aquecimento, "medicao_s": a.medicao, "rajada_por_camera": a.rajada,
                            "limite_atraso_s": a.limite_atraso, "limite_api_ms": a.limite_api_ms, "limite_cpu": a.limite_cpu},
             "resultados": resultados}
    try:
        central.subir()
        central.entrar()
        log(f"Central no ar em {central.base} (pasta {pasta})")
        amostra = Amostrador(psutil.Process(central.proc.pid), pg.processo() if pg else None)
        amostra.iniciar()
        dados["versao_central"] = central.api("GET", "/api/saude").get("versao", "")
        instalacoes: list[str] = []
        gerar = threading.Event()
        enviados_total = [0]

        def gerador():
            """Eventos contínuos: cada câmera, em média, ``eventos_por_camera_min`` por minuto."""
            while not gerar.is_set():
                t0 = time.time()
                for s in list(servidores):  # noqa: PERF101 (cópia: a lista cresce em outra thread)
                    for cam in s.cameras:
                        if random.random() < a.eventos_por_camera_min / 60:
                            enviados_total[0] += s.gerar_eventos(1, [cam])
                gerar.wait(max(0.0, 1 - (time.time() - t0)))

        tg = threading.Thread(target=gerador, daemon=True)
        tg.start()
        for i, alvo in enumerate(etapas):
            # novos servidores até completar as câmeras da etapa
            precisa = -(-alvo // a.cameras_por_servidor) - len(servidores)
            t0 = time.time()
            for _ in range(max(0, precisa)):
                n = len(servidores) + 1
                if (n - 1) % a.servidores_por_instalacao == 0:
                    instalacoes.append(central.api("POST", "/api/instalacoes", json={"nome": f"Bancada {len(instalacoes) + 1:03d}"})["uid"])
                cod = central.api("POST", f"/api/instalacoes/{instalacoes[-1]}/codigo", json={"horas": 1})["codigo"]
                s = ServidorSimulado(n, cod, a.cameras_por_servidor, central, a.intervalo_metricas)
                servidores.append(s)
                s.iniciar()
            cams = sum(len(s.cameras) for s in servidores)
            conectou = esperar(lambda: online(central) == len(servidores), a.prazo_conexao, 1)
            log(f"etapa {alvo} câmeras: {len(servidores)} servidores, {online(central)} conectados "
                f"(registro e conexão em {round(time.time() - t0, 1)} s)")
            gerar.wait(a.aquecimento)
            # ---- medição contínua
            marca = amostra.fatia()
            ini = time.time()
            env0 = enviados_total[0]
            tempos: dict[str, list[float]] = {t: [] for t in TELAS}
            falhas_tela = 0
            while time.time() - ini < a.medicao:
                for t in TELAS:
                    t1 = time.perf_counter()
                    try:
                        central.api("GET", t)
                        tempos[t].append((time.perf_counter() - t1) * 1000)
                    except httpx.HTTPError:
                        falhas_tela += 1
                gerar.wait(1.0)
            fim_med = time.time()
            env_med = enviados_total[0] - env0
            # a fila esvazia (o que foi gerado durante a medição chega à Central)
            drenou = esperar(lambda: all(s.pendentes() == 0 for s in servidores), 60, 0.5)
            atraso = atraso_eventos(dsn, ini, fim_med)
            uso = amostra.resumo(marca)
            todas = [x for v in tempos.values() for x in v]
            telas = {t.split("?")[0]: {"mediana_ms": round(pct(v, .5)), "p95_ms": round(pct(v, .95)),
                                       "max_ms": round(max(v)) if v else 0} for t, v in tempos.items()}
            # ---- rajada: cada câmera gera vários eventos de uma vez
            antes = total_eventos(dsn)
            n_rajada = sum(s.gerar_eventos(a.rajada) for s in servidores)
            ritmo_antes = enviados_total[0]
            rajada_s = esperar(lambda antes=antes, ritmo=ritmo_antes, n=n_rajada:
                               total_eventos(dsn) - antes - (enviados_total[0] - ritmo) >= n, a.prazo_rajada, 0.5)
            # ---- configuração da Central para todos os servidores
            t1 = time.time()
            central.api("PUT", "/api/config-servidores/global", json={"capturas_por_min": 10 + i})

            def aplicada():
                sit = central.api("GET", "/api/config-servidores")["servidores"]
                return all(x["estado"] == "aplicada" for x in sit if x["nome"].startswith("bancada-"))

            config_s = esperar(aplicada, a.prazo_config, 1)
            if config_s is not None:
                config_s = round(time.time() - t1, 2)
            con = online(central)
            r = {"cameras": cams, "servidores": len(servidores), "conectados": con,
                 "conexao_s": conectou, "uso": uso,
                 "banco_mb": round(consultar(dsn, "SELECT pg_database_size(current_database())")[0][0] / 2**20, 1),
                 "eventos": {"enviados_medicao": env_med, "por_s": round(env_med / max(1, fim_med - ini), 1),
                             "fila_esvaziou_s": drenou, **atraso},
                 "telas": telas, "telas_p95_ms": round(pct(todas, .95)), "telas_falhas": falhas_tela,
                 "rajada": {"eventos": n_rajada, "gravados_em_s": rajada_s},
                 "config_todos_s": config_s,
                 "erros_servidores": sorted({s.erro for s in servidores if s.erro})[:5]}
            ok, motivo = avaliar(r, a)
            r["dentro_do_limite"], r["motivo"] = ok, motivo
            resultados.append(r)
            log(f"  {cams} câmeras: Central {uso.get('central', {}).get('cpu_pct')}% do computador, "
                f"PostgreSQL {uso.get('postgres', {}).get('cpu_pct')}%, eventos p95 {atraso['p95_s']} s, "
                f"telas p95 {r['telas_p95_ms']} ms, rajada {rajada_s} s, configuração {config_s} s -> "
                f"{'OK' if ok else 'ACIMA: ' + motivo}")
            if not ok and not a.testar_tudo:
                break
        # ---- reconexão em massa (todos caem e voltam juntos)
        if resultados and not a.sem_reconexao:
            log(f"reconexão em massa: {len(servidores)} servidores caem e voltam juntos")
            for s in servidores:
                s.derrubar()
            esperar(lambda: online(central) == 0, 60, 1)
            for s in servidores:          # o que acontece enquanto estão fora fica na fila deles
                enviados_total[0] += s.gerar_eventos(1)
            t1 = time.time()
            for s in servidores:
                s.iniciar()
            volta = esperar(lambda: online(central) == len(servidores), a.prazo_conexao, 0.5)
            fila = esperar(lambda: all(s.pendentes() == 0 for s in servidores), 120, 0.5)
            dados["reconexao"] = {"servidores": len(servidores), "todos_conectados_s": volta,
                                  "filas_vazias_s": round(time.time() - t1, 1) if fila is not None else None}
            log(f"  todos de volta em {volta} s; filas esvaziadas em {dados['reconexao']['filas_vazias_s']} s")
        gerar.set()
        time.sleep(1.5)   # a última volta do gerador termina
        esperar(lambda: all(s.pendentes() == 0 for s in servidores), 60, 0.5)
        enviados = sum(s.enviados for s in servidores)
        dados["totais"] = {"eventos_gerados": enviados_total[0] + sum(r["rajada"]["eventos"] for r in resultados),
                           "eventos_gravados": total_eventos(dsn), "mensagens_lote_itens": enviados,
                           "comandos_recebidos": sum(s.comandos for s in servidores)}
        amostra.parar.set()
    finally:
        for s in servidores:
            s.parar.set()
        for s in servidores:
            s.derrubar()
        central.parar()
        if pg:
            pg.parar()
        shutil.rmtree(pasta, ignore_errors=True)
    ok = [r["cameras"] for r in resultados if r["dentro_do_limite"]]
    dados["maior_dentro_do_limite"] = max(ok) if ok else 0
    sufixo = f"_{a.nome}" if a.nome else ""
    nome = f"bancada_central_{datetime.now():%Y%m%d_%H%M}{sufixo}"
    (saida / f"{nome}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    (saida / f"{nome}.md").write_text(relatorio_md(dados), encoding="utf-8")
    log(f"relatório: {saida / nome}.md")
    return dados


def avaliar(r: dict, a) -> tuple[bool, str]:
    if r["conectados"] < r["servidores"]:
        return False, f"só {r['conectados']} de {r['servidores']} servidores conectados"
    if r["eventos"]["fila_esvaziou_s"] is None:
        return False, "a fila de eventos dos servidores não esvaziou em 60 s"
    if r["eventos"]["gravados"] < r["eventos"]["enviados_medicao"]:
        return False, f"eventos gravados ({r['eventos']['gravados']}) menos que os enviados ({r['eventos']['enviados_medicao']})"
    if r["eventos"]["p95_s"] > a.limite_atraso:
        return False, f"atraso dos eventos p95 {r['eventos']['p95_s']} s (limite {a.limite_atraso} s)"
    if r["telas_p95_ms"] > a.limite_api_ms or r["telas_falhas"]:
        return False, f"telas p95 {r['telas_p95_ms']} ms, {r['telas_falhas']} falhas (limite {a.limite_api_ms} ms)"
    if r["rajada"]["gravados_em_s"] is None:
        return False, f"rajada não gravada em {a.prazo_rajada} s"
    if r["config_todos_s"] is None:
        return False, f"configuração não confirmada por todos em {a.prazo_config} s"
    cpu = r["uso"].get("central", {}).get("cpu_pct", 0) + r["uso"].get("postgres", {}).get("cpu_pct", 0)
    if cpu > a.limite_cpu:
        return False, f"Central + PostgreSQL usando {cpu:.0f}% do processador (limite {a.limite_cpu}%)"
    return True, ""


def relatorio_md(d: dict) -> str:
    m = d["maquina"]
    p = d["parametros"]
    L = [f"# Bancada de carga da Central — {d['data']}" + (f" ({d['nome']})" if d.get("nome") else ""), "",
         f"**Computador:** {m['processador']} · {m['nucleos_fisicos']} núcleos físicos / {m['nucleos_logicos']} lógicos · "
         f"{m['ram_gb']} GB · {m['sistema']} · Python {m['python']} · {d.get('postgres', '')} · Central {d.get('versao_central', '')}", "",
         f"**Carga por câmera:** {p['eventos_por_camera_min']} eventos/min em média · métricas de cada servidor a cada "
         f"{p['intervalo_metricas_s']:.0f} s · {p['cameras_por_servidor']} câmeras por servidor, "
         f"{p['servidores_por_instalacao']} servidores por instalação · rajada de {p['rajada_por_camera']} eventos por câmera · "
         f"medição de {p['medicao_s']} s depois de {p['aquecimento_s']} s de aquecimento.", "",
         "Os servidores simulados rodam no mesmo computador da Central (coluna *Bancada*): numa instalação real eles "
         "ficam em outros computadores, então estes números são conservadores. Processador em % do computador inteiro.", "",
         "| Câmeras | Servidores | Central (proc. / pico / MB) | PostgreSQL (proc. / MB) | Bancada (proc.) | Banco | "
         "Eventos/s | Atraso eventos (mediana / p95 / máx.) | Telas p95 | Rajada | Configuração a todos | Resultado |",
         "|---:|---:|---|---|---:|---:|---:|---|---:|---|---:|---|"]
    for r in d["resultados"]:
        u = r["uso"]
        c, pg, b = u.get("central", {}), u.get("postgres", {}), u.get("bancada", {})
        e = r["eventos"]
        L.append(f"| {r['cameras']} | {r['conectados']}/{r['servidores']} | {c.get('cpu_pct', '')}% / {c.get('cpu_pico_pct', '')}% / "
                 f"{c.get('ram_mb', '')} | {pg.get('cpu_pct', '')}% / {pg.get('ram_mb', '')} | {b.get('cpu_pct', '')}% | "
                 f"{r['banco_mb']} MB | {e['por_s']} | {e['mediana_s']} / {e['p95_s']} / {e['max_s']} s | {r['telas_p95_ms']} ms | "
                 f"{r['rajada']['eventos']} em {r['rajada']['gravados_em_s']} s | {r['config_todos_s']} s | "
                 f"{'dentro do limite' if r['dentro_do_limite'] else 'acima: ' + r['motivo']} |")
    L += ["", f"**Maior etapa dentro do limite:** {d.get('maior_dentro_do_limite', 0)} câmeras."]
    if d.get("reconexao"):
        rc = d["reconexao"]
        L += ["", f"**Reconexão em massa:** {rc['servidores']} servidores caíram e voltaram juntos; todos conectados em "
              f"{rc['todos_conectados_s']} s e filas de eventos vazias em {rc['filas_vazias_s']} s."]
    if d.get("totais"):
        t = d["totais"]
        L += ["", f"**Totais:** {t['eventos_gerados']} eventos gerados, {t['eventos_gravados']} gravados na Central "
              f"(reenvios depois de quedas não duplicam), {t['comandos_recebidos']} comandos respondidos."]
    if d["resultados"]:
        L += ["", "Tempo das telas na última etapa medida (mediana / p95 / máximo, ms):", ""]
        for t, v in d["resultados"][-1]["telas"].items():
            L.append(f"- `{t}`: {v['mediana_ms']} / {v['p95_ms']} / {v['max_ms']}")
    L += ["", f"Limites: atraso p95 ≤ {p['limite_atraso_s']} s, telas p95 ≤ {p['limite_api_ms']} ms, Central + "
          f"PostgreSQL ≤ {p['limite_cpu']}% do processador, todos os servidores conectados, nenhum evento perdido, "
          "rajada e configuração confirmadas no prazo.", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--etapas", default="32,64,128,256,512,1024")
    ap.add_argument("--cameras-por-servidor", type=int, default=16)
    ap.add_argument("--servidores-por-instalacao", type=int, default=4)
    ap.add_argument("--eventos-por-camera-min", type=float, default=2.0)
    ap.add_argument("--intervalo-metricas", type=float, default=15.0)
    ap.add_argument("--aquecimento", type=float, default=20)
    ap.add_argument("--medicao", type=float, default=60)
    ap.add_argument("--rajada", type=int, default=5, help="eventos por câmera de uma vez (0: sem rajada)")
    ap.add_argument("--limite-atraso", type=float, default=5.0)
    ap.add_argument("--limite-api-ms", type=float, default=1000)
    ap.add_argument("--limite-cpu", type=float, default=80)
    ap.add_argument("--prazo-conexao", type=float, default=180)
    ap.add_argument("--prazo-rajada", type=float, default=60)
    ap.add_argument("--prazo-config", type=float, default=60)
    ap.add_argument("--testar-tudo", action="store_true", help="não para na primeira etapa acima do limite")
    ap.add_argument("--sem-reconexao", action="store_true")
    ap.add_argument("--banco", default="", help="PostgreSQL vazio para a Central (padrão: um temporário)")
    ap.add_argument("--pg-bin", default="")
    ap.add_argument("--saida", default=str(ROOT / "docs" / "desempenho"))
    ap.add_argument("--nome", default="")
    a = ap.parse_args(argv)
    rodar(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
