"""Banco da Central (PostgreSQL).

* Migrações numeradas e aplicadas em ordem, cada uma numa transação (``schema_versao`` guarda as aplicadas).
  Só acrescentam: nada é apagado de uma versão para outra.
* Identificadores globais (UUID) em instalações, servidores e comandos.
* Métricas dos servidores particionadas por mês (``metricas_AAAAMM``): consulta rápida por período e limpeza
  da retenção apagando a partição inteira, sem varrer a tabela.
* Conexões reaproveitadas (fila pequena), com nova tentativa quando o banco reinicia.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import logging
import queue
import threading

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

log = logging.getLogger("central.banco")

MIGRACOES: list[str] = [
    # 1 — D1: instalações, servidores, registro, métricas, alertas, operações, comandos, usuários
    """
    CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);

    CREATE TABLE IF NOT EXISTS usuarios (
        id BIGSERIAL PRIMARY KEY,
        usuario TEXT NOT NULL UNIQUE,
        nome TEXT NOT NULL DEFAULT '',
        senha TEXT NOT NULL,
        papel TEXT NOT NULL DEFAULT 'leitura' CHECK (papel IN ('admin', 'leitura')),
        ativo BOOLEAN NOT NULL DEFAULT TRUE,
        trocar_senha BOOLEAN NOT NULL DEFAULT FALSE,
        criado TIMESTAMPTZ NOT NULL DEFAULT now(),
        ultimo_login TIMESTAMPTZ
    );

    CREATE TABLE IF NOT EXISTS sessoes (
        id TEXT PRIMARY KEY,
        usuario_id BIGINT NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
        criada TIMESTAMPTZ NOT NULL DEFAULT now(),
        expira TIMESTAMPTZ NOT NULL,
        ip TEXT NOT NULL DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS instalacoes (
        uid UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        nome TEXT NOT NULL,
        cliente TEXT NOT NULL DEFAULT '',
        endereco TEXT NOT NULL DEFAULT '',
        cidade TEXT NOT NULL DEFAULT '',
        observacoes TEXT NOT NULL DEFAULT '',
        criada TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE IF NOT EXISTS servidores (
        uid UUID PRIMARY KEY,
        instalacao_uid UUID NOT NULL REFERENCES instalacoes(uid) ON DELETE RESTRICT,
        nome TEXT NOT NULL DEFAULT '',
        id_local TEXT NOT NULL DEFAULT '',
        codigo_instalacao TEXT NOT NULL DEFAULT '',
        versao TEXT NOT NULL DEFAULT '',
        funcoes TEXT[] NOT NULL DEFAULT '{}',
        cert_serial TEXT NOT NULL,
        cert_vence TIMESTAMPTZ,
        revogado BOOLEAN NOT NULL DEFAULT FALSE,
        registrado TIMESTAMPTZ NOT NULL DEFAULT now(),
        conectado BOOLEAN NOT NULL DEFAULT FALSE,
        conectado_desde TIMESTAMPTZ,
        ultimo_contato TIMESTAMPTZ,
        origem TEXT NOT NULL DEFAULT '',
        inventario JSONB,
        inventario_em TIMESTAMPTZ,
        metricas JSONB,
        limites JSONB NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS servidores_instalacao ON servidores (instalacao_uid);

    CREATE TABLE IF NOT EXISTS tokens_registro (
        id BIGSERIAL PRIMARY KEY,
        hash TEXT NOT NULL UNIQUE,
        instalacao_uid UUID NOT NULL REFERENCES instalacoes(uid) ON DELETE CASCADE,
        criado TIMESTAMPTZ NOT NULL DEFAULT now(),
        expira TIMESTAMPTZ NOT NULL,
        usado_em TIMESTAMPTZ,
        servidor_uid UUID,
        criado_por TEXT NOT NULL DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS metricas (
        servidor_uid UUID NOT NULL,
        ts TIMESTAMPTZ NOT NULL,
        cpu REAL, ram REAL, disco REAL, gpu REAL, gpu_mem REAL,
        cameras_online INTEGER, cameras_total INTEGER, fps REAL,
        rede_rx REAL, rede_tx REAL, temperatura REAL
    ) PARTITION BY RANGE (ts);
    CREATE INDEX IF NOT EXISTS metricas_servidor_ts ON metricas (servidor_uid, ts);

    CREATE TABLE IF NOT EXISTS alertas (
        id BIGSERIAL PRIMARY KEY,
        ts TIMESTAMPTZ NOT NULL DEFAULT now(),
        servidor_uid UUID REFERENCES servidores(uid) ON DELETE CASCADE,
        instalacao_uid UUID,
        tipo TEXT NOT NULL,
        nivel TEXT NOT NULL DEFAULT 'alta',
        mensagem TEXT NOT NULL,
        resolvido_em TIMESTAMPTZ,
        reconhecido_por TEXT,
        reconhecido_em TIMESTAMPTZ
    );
    CREATE INDEX IF NOT EXISTS alertas_abertos ON alertas (servidor_uid, tipo) WHERE resolvido_em IS NULL;

    CREATE TABLE IF NOT EXISTS operacoes (
        id BIGSERIAL PRIMARY KEY,
        ts TIMESTAMPTZ NOT NULL DEFAULT now(),
        usuario TEXT NOT NULL DEFAULT '',
        acao TEXT NOT NULL,
        alvo TEXT NOT NULL DEFAULT '',
        detalhes JSONB,
        ip TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS operacoes_ts ON operacoes (ts DESC);

    CREATE TABLE IF NOT EXISTS comandos (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        servidor_uid UUID NOT NULL REFERENCES servidores(uid) ON DELETE CASCADE,
        tipo TEXT NOT NULL,
        dados JSONB,
        criado TIMESTAMPTZ NOT NULL DEFAULT now(),
        criado_por TEXT NOT NULL DEFAULT '',
        enviado_em TIMESTAMPTZ,
        concluido_em TIMESTAMPTZ,
        ok BOOLEAN,
        detalhe TEXT
    );
    CREATE INDEX IF NOT EXISTS comandos_pendentes ON comandos (servidor_uid) WHERE concluido_em IS NULL;
    """,
]


class Banco:
    def __init__(self, dsn: str, tamanho: int = 8):
        if not dsn:
            raise RuntimeError("Banco da Central não configurado (VISIONIA_CENTRAL_BANCO)")
        self.dsn = dsn
        self._livres: queue.LifoQueue = queue.LifoQueue(maxsize=tamanho)
        self._lock = threading.Lock()
        self._particoes: set[str] = set()

    def _nova(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn, row_factory=dict_row, autocommit=False, connect_timeout=10)

    @contextlib.contextmanager
    def conexao(self):
        try:
            con = self._livres.get_nowait()
        except queue.Empty:
            con = self._nova()
        try:
            if con.closed:
                con = self._nova()
            yield con
            con.commit()
        except psycopg.OperationalError:
            # conexão caiu (banco reiniciado): descarta; a próxima chamada abre outra
            with contextlib.suppress(Exception):
                con.close()
            raise
        except BaseException:
            with contextlib.suppress(Exception):
                con.rollback()
            self._devolver(con)
            raise
        else:
            self._devolver(con)

    def _devolver(self, con) -> None:
        if con.closed:
            return
        try:
            self._livres.put_nowait(con)
        except queue.Full:
            con.close()

    def fechar(self) -> None:
        while True:
            try:
                self._livres.get_nowait().close()
            except queue.Empty:
                break

    # ------------------------------------------------------------------ atalhos
    def um(self, sql: str, args=()) -> dict | None:
        with self.conexao() as c:
            return c.execute(sql, args).fetchone()

    def todos(self, sql: str, args=()) -> list[dict]:
        with self.conexao() as c:
            return c.execute(sql, args).fetchall()

    def executar(self, sql: str, args=()) -> int:
        with self.conexao() as c:
            return c.execute(sql, args).rowcount

    # ------------------------------------------------------------------ migrações
    def migrar(self) -> int:
        with self.conexao() as c:
            c.execute("SELECT pg_advisory_xact_lock(4711)")  # duas Centrais subindo juntas: uma migra por vez
            c.execute("CREATE TABLE IF NOT EXISTS schema_versao (versao INTEGER PRIMARY KEY, "
                      "aplicada TIMESTAMPTZ NOT NULL DEFAULT now())")
            feitas = {r["versao"] for r in c.execute("SELECT versao FROM schema_versao").fetchall()}
            for n, sql in enumerate(MIGRACOES, start=1):
                if n in feitas:
                    continue
                log.info("aplicando a migração %d do banco da Central", n)
                c.execute(sql)
                c.execute("INSERT INTO schema_versao (versao) VALUES (%s)", (n,))
        self.garantir_particoes()
        return len(MIGRACOES)

    def versao_schema(self) -> int:
        r = self.um("SELECT COALESCE(MAX(versao), 0) AS v FROM schema_versao")
        return int(r["v"]) if r else 0

    # ------------------------------------------------------------------ partições
    @staticmethod
    def _mes(d: dt.date, mais: int = 0) -> dt.date:
        m = d.month - 1 + mais
        return dt.date(d.year + m // 12, m % 12 + 1, 1)

    def garantir_particoes(self, hoje: dt.date | None = None) -> None:
        """Cria as partições de métricas do mês atual e dos dois seguintes."""
        hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
        with self.conexao() as c:
            for i in range(3):
                ini, fim = self._mes(hoje, i), self._mes(hoje, i + 1)
                nome = f"metricas_{ini:%Y%m}"
                if nome in self._particoes:
                    continue
                c.execute(f"CREATE TABLE IF NOT EXISTS {nome} PARTITION OF metricas "
                          f"FOR VALUES FROM ('{ini.isoformat()}') TO ('{fim.isoformat()}')")
                self._particoes.add(nome)

    def limpar_metricas(self, dias: int, hoje: dt.date | None = None) -> list[str]:
        """Apaga as partições inteiramente mais antigas que a retenção."""
        hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
        limite = hoje - dt.timedelta(days=dias)
        apagadas = []
        with self.conexao() as c:
            rows = c.execute("SELECT c.relname AS nome FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                             "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'metricas'").fetchall()
            for r in rows:
                nome = r["nome"]
                try:
                    ini = dt.date(int(nome[-6:-2]), int(nome[-2:]), 1)
                except ValueError:
                    continue
                if self._mes(ini, 1) <= limite:
                    c.execute(f"DROP TABLE IF EXISTS {nome}")
                    self._particoes.discard(nome)
                    apagadas.append(nome)
        return apagadas


def jsonb(v):
    return Jsonb(v)
