"""PostgreSQL próprio da Central (instalação no Windows: pasta ``pgsql`` ao lado do programa).

Quando ``VISIONIA_CENTRAL_BANCO`` não é informado e há binários do PostgreSQL disponíveis, a Central cuida do
próprio banco:

- na primeira vez cria o agrupamento de bancos (``initdb``) na pasta de dados, com usuário ``visionia`` e senha
  gerada aqui (guardada em ``banco.senha``, só para administradores e o sistema), autenticação scram-sha-256;
- aceita conexões **só do próprio computador** (127.0.0.1) na porta 37502 (configurável), para não disputar a 5432
  com outro PostgreSQL que já exista no computador;
- sobe com ``pg_ctl`` junto com a Central e para de forma limpa quando ela para (``pg_ctl stop -m fast``).

No Windows o ``initdb`` e o ``pg_ctl`` rodam com privilégios reduzidos sozinhos, então funciona dentro do serviço
(conta SYSTEM). No Linux o PostgreSQL não roda como root: use um usuário comum ou um banco externo.
"""
from __future__ import annotations

import logging
import os
import secrets
import subprocess
import time
from pathlib import Path

log = logging.getLogger("central.postgres")

USUARIO = "visionia"
BANCO = "visionia_central"
EXE = ".exe" if os.name == "nt" else ""


class ErroPostgres(Exception):
    pass


def _sem_janela() -> dict:
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def _rodar(args: list[str], timeout: float = 180, arquivo: Path | None = None) -> subprocess.CompletedProcess:
    """Roda um programa do PostgreSQL. ``arquivo``: a saída vai para esse arquivo em vez de um pipe. Necessário no
    ``pg_ctl start``: no Windows o processo do banco herda a saída do pg_ctl e, se ela fosse um pipe, ele ficaria
    aberto enquanto o banco rodasse (a espera pelo fim da saída não terminaria)."""
    log.info("executando: %s", " ".join(Path(args[0]).name if i == 0 else a for i, a in enumerate(args)))
    if arquivo is None:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, **_sem_janela())
    else:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        with open(arquivo, "ab") as saida:
            inicio = saida.tell()
            rc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=saida, stderr=subprocess.STDOUT, timeout=timeout,
                                **_sem_janela()).returncode
        with open(arquivo, "rb") as f:
            f.seek(inicio)
            texto = f.read().decode("utf-8", errors="replace")
        r = subprocess.CompletedProcess(args, rc, texto, "")
    if r.returncode != 0:
        log.warning("%s terminou com %d: %s %s", Path(args[0]).name, r.returncode, r.stdout.strip()[-800:],
                    r.stderr.strip()[-800:])
    return r


def _restringir(path: Path) -> None:
    """Arquivo com segredo: só administradores e o sistema (Windows) ou só o dono (Linux)."""
    if os.name == "nt":
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "*S-1-5-18:F", "/grant:r", "*S-1-5-32-544:F"],
                       capture_output=True, **_sem_janela())
    else:
        os.chmod(path, 0o600)


SISTEMA = "S-1-5-18"


def _sid_atual() -> str:
    """SID de quem roda este processo (Windows). Vazio fora do Windows ou se não der para saber."""
    if os.name != "nt":
        return ""
    try:
        r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, **_sem_janela())
    except (OSError, subprocess.SubprocessError):
        return ""
    sid = r.stdout.strip().rsplit(",", 1)[-1].strip().strip('"') if r.returncode == 0 else ""
    return sid if sid.startswith("S-1-") else ""


def _acesso_do_console(pastas: list[Path], sid: str, conceder: bool) -> None:
    """No Windows o pg_ctl rodado por um administrador tira do banco o grupo Administradores (token restrito), e a
    pasta de dados é só do sistema e dos administradores: o banco não abriria ("Access is denied"). Nos comandos de
    console com o serviço parado (restaurar backup, nova senha do admin, migrar), a conta de quem roda o comando
    ganha acesso à pasta de dados e aos logs enquanto o banco roda por ele, e perde ao parar."""
    for pasta in pastas:
        if not pasta.exists():
            continue
        args = ["icacls", str(pasta), "/grant", f"*{sid}:(OI)(CI)F"] if conceder else \
            ["icacls", str(pasta), "/remove:g", f"*{sid}"]
        subprocess.run([*args, "/T", "/C", "/Q"], capture_output=True, stdin=subprocess.DEVNULL, timeout=300,
                       **_sem_janela())


def procurar_binarios(raiz: Path, configurado: str = "") -> Path | None:
    """Pasta com initdb/pg_ctl: a configurada, a ``pgsql/bin`` da instalação, ou nenhuma."""
    for cand in [configurado, str(raiz / "pgsql" / "bin")]:
        if cand and (Path(cand) / f"pg_ctl{EXE}").exists() and (Path(cand) / f"initdb{EXE}").exists():
            return Path(cand)
    return None


class PostgresLocal:
    def __init__(self, binarios: Path, dados: Path, pasta_central: Path, porta: int = 37502):
        self.bin = Path(binarios)
        self.dados = Path(dados)
        self.pasta = Path(pasta_central)
        self.porta = porta
        self.arquivo_senha = self.pasta / "banco.senha"
        self.log_pg = self.pasta / "logs" / "postgresql.log"
        self.iniciado_aqui = False
        self._sid_console = ""

    def _exe(self, nome: str) -> str:
        return str(self.bin / f"{nome}{EXE}")

    # ---------------------------------------------------------------- criação
    def _criar(self) -> None:
        if self.dados.exists() and any(self.dados.iterdir()):
            raise ErroPostgres(f"A pasta do banco {self.dados} não está vazia e não é um banco PostgreSQL")
        self.dados.mkdir(parents=True, exist_ok=True)
        senha = secrets.token_urlsafe(24)
        temp = self.pasta / f".pwfile-{secrets.token_hex(4)}"
        temp.write_text(senha + "\n", encoding="utf-8")
        _restringir(temp)
        try:
            r = _rodar([self._exe("initdb"), "-D", str(self.dados), "-U", USUARIO, "-A", "scram-sha-256",
                        f"--pwfile={temp}", "-E", "UTF8", "--no-locale"], timeout=600)
        finally:
            temp.unlink(missing_ok=True)
        if r.returncode != 0:
            raise ErroPostgres("Não foi possível criar o banco da Central (initdb): " + (r.stderr or r.stdout).strip()[-400:])
        self.arquivo_senha.write_text(senha, encoding="utf-8")
        _restringir(self.arquivo_senha)
        with open(self.dados / "postgresql.conf", "a", encoding="utf-8") as f:
            f.write("\n# Vision IA Central: só conexões do próprio computador\n"
                    "listen_addresses = '127.0.0.1'\n"
                    "unix_socket_directories = ''\n"   # só TCP (a pasta padrão do socket nem sempre é gravável)
                    f"port = {self.porta}\n"
                    "max_connections = 60\n"
                    "shared_buffers = 256MB\n"
                    "timezone = 'UTC'\n")
        log.info("banco da Central criado em %s", self.dados)

    def senha(self) -> str:
        try:
            return self.arquivo_senha.read_text(encoding="utf-8").strip()
        except OSError as e:
            raise ErroPostgres(f"Senha do banco não encontrada ({self.arquivo_senha}): {e}") from None

    # ---------------------------------------------------------------- subir e parar
    def rodando(self) -> bool:
        if not (self.dados / "PG_VERSION").exists():
            return False
        return subprocess.run([self._exe("pg_ctl"), "status", "-D", str(self.dados)], capture_output=True,
                              stdin=subprocess.DEVNULL, **_sem_janela()).returncode == 0

    def subir(self) -> str:
        """Garante o banco criado e rodando; devolve a DSN do banco da Central."""
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.log_pg.parent.mkdir(parents=True, exist_ok=True)
        if not (self.dados / "PG_VERSION").exists():
            self._criar()
        if self.rodando():
            log.info("o banco da Central já estava rodando")
        else:
            # pid antigo de uma parada brusca impede a subida quando o processo não existe mais
            pid = self.dados / "postmaster.pid"
            iniciar = [self._exe("pg_ctl"), "start", "-D", str(self.dados), "-l", str(self.log_pg), "-w", "-t", "180",
                       "-o", f"-p {self.porta}"]
            saida = self.pasta / "logs" / "pg_ctl.log"
            sid = _sid_atual()
            if sid and sid != SISTEMA:
                _acesso_do_console([self.dados, self.log_pg.parent], sid, conceder=True)
                self._sid_console = sid
            r = _rodar(iniciar, timeout=240, arquivo=saida)
            if r.returncode != 0 and pid.exists() and not self.rodando():
                log.warning("removendo postmaster.pid de uma parada anterior e tentando de novo")
                pid.unlink(missing_ok=True)
                r = _rodar(iniciar, timeout=240, arquivo=saida)
            if r.returncode != 0:
                self._devolver_acesso()
                raise ErroPostgres("O banco da Central não subiu; veja " + str(self.log_pg))
            self.iniciado_aqui = True
        self._garantir_banco()
        return self.dsn()

    def dsn(self, banco: str = BANCO) -> str:
        from urllib.parse import quote

        return f"postgresql://{USUARIO}:{quote(self.senha(), safe='')}@127.0.0.1:{self.porta}/{banco}"

    def _garantir_banco(self) -> None:
        import psycopg

        fim = time.time() + 60
        while True:
            try:
                with psycopg.connect(self.dsn("postgres"), autocommit=True, connect_timeout=5) as c:
                    if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BANCO,)).fetchone():
                        c.execute(f'CREATE DATABASE "{BANCO}" ENCODING \'UTF8\' TEMPLATE template0')
                        log.info("banco %s criado", BANCO)
                return
            except psycopg.OperationalError:
                if time.time() > fim:
                    raise
                time.sleep(1)

    def parar(self) -> None:
        if not self.rodando():
            self._devolver_acesso()
            return
        r = _rodar([self._exe("pg_ctl"), "stop", "-D", str(self.dados), "-m", "fast", "-w", "-t", "60"], timeout=90)
        if r.returncode != 0:
            _rodar([self._exe("pg_ctl"), "stop", "-D", str(self.dados), "-m", "immediate", "-w"], timeout=60)
        log.info("banco da Central parado")
        self._devolver_acesso()

    def _devolver_acesso(self) -> None:
        if self._sid_console:
            _acesso_do_console([self.dados, self.log_pg.parent], self._sid_console, conceder=False)
            self._sid_console = ""
