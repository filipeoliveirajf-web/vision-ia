"""Banco da Central (PostgreSQL).

* Migrações numeradas e aplicadas em ordem, cada uma numa transação (``schema_versao`` guarda as aplicadas).
  Só acrescentam: nada é apagado de uma versão para outra.
* Identificadores globais (UUID) em instalações, servidores e comandos.
* Métricas, eventos e auditoria dos servidores particionados por mês (``metricas_AAAAMM``, ``eventos_AAAAMM``...):
  consulta rápida por período e limpeza da retenção apagando a partição inteira, sem varrer a tabela.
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
    # 2 — D2: eventos e auditoria dos servidores (sem duplicar), situação da fila de cada servidor, disponibilidade
    """
    CREATE TABLE IF NOT EXISTS eventos (
        uid UUID NOT NULL,
        ts TIMESTAMPTZ NOT NULL,
        servidor_uid UUID NOT NULL,
        instalacao_uid UUID,
        id_local BIGINT NOT NULL,
        camera_uid TEXT NOT NULL DEFAULT '',
        camera_nome TEXT NOT NULL DEFAULT '',
        tipo TEXT NOT NULL,
        tipo_nome TEXT NOT NULL DEFAULT '',
        titulo TEXT NOT NULL DEFAULT '',
        categoria TEXT NOT NULL DEFAULT '',
        prioridade TEXT NOT NULL DEFAULT '',
        situacao TEXT NOT NULL DEFAULT '',
        atendido_por TEXT NOT NULL DEFAULT '',
        validacao TEXT NOT NULL DEFAULT '',
        tem_foto BOOLEAN NOT NULL DEFAULT FALSE,
        dados JSONB,
        seq_origem BIGINT NOT NULL,
        recebido TIMESTAMPTZ NOT NULL DEFAULT now(),
        alterado TIMESTAMPTZ,
        PRIMARY KEY (uid, ts)
    ) PARTITION BY RANGE (ts);
    CREATE INDEX IF NOT EXISTS eventos_ts ON eventos (ts DESC);
    CREATE INDEX IF NOT EXISTS eventos_servidor_ts ON eventos (servidor_uid, ts DESC);
    CREATE INDEX IF NOT EXISTS eventos_prioridade ON eventos (prioridade, ts DESC);

    CREATE TABLE IF NOT EXISTS auditoria (
        uid UUID NOT NULL,
        ts TIMESTAMPTZ NOT NULL,
        servidor_uid UUID NOT NULL,
        instalacao_uid UUID,
        id_local BIGINT NOT NULL,
        usuario TEXT NOT NULL DEFAULT '',
        ip TEXT NOT NULL DEFAULT '',
        acao TEXT NOT NULL,
        acao_nome TEXT NOT NULL DEFAULT '',
        alvo TEXT NOT NULL DEFAULT '',
        ok BOOLEAN NOT NULL DEFAULT TRUE,
        detalhes JSONB,
        seq_origem BIGINT NOT NULL,
        recebido TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (uid, ts)
    ) PARTITION BY RANGE (ts);
    CREATE INDEX IF NOT EXISTS auditoria_ts ON auditoria (ts DESC);
    CREATE INDEX IF NOT EXISTS auditoria_servidor_ts ON auditoria (servidor_uid, ts DESC);

    -- períodos em que cada servidor esteve conectado (fim vazio: conectado agora)
    CREATE TABLE IF NOT EXISTS conexoes (
        id BIGSERIAL PRIMARY KEY,
        servidor_uid UUID NOT NULL REFERENCES servidores(uid) ON DELETE CASCADE,
        inicio TIMESTAMPTZ NOT NULL,
        fim TIMESTAMPTZ,
        motivo TEXT NOT NULL DEFAULT '',
        origem TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS conexoes_servidor ON conexoes (servidor_uid, inicio DESC);
    CREATE UNIQUE INDEX IF NOT EXISTS conexoes_aberta ON conexoes (servidor_uid) WHERE fim IS NULL;

    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_seq BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_em TIMESTAMPTZ;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_recebidos BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_repetidos BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_pendentes BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_mais_antigo TIMESTAMPTZ;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_descartados BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS sync_atraso_s REAL;
    """,
    # 3 — D4: catálogo de câmeras, distribuição entre servidores, transferências e tarefas de IA
    """
    CREATE TABLE IF NOT EXISTS cameras (
        uid UUID PRIMARY KEY,                       -- identificador global (o mesmo em qualquer servidor)
        servidor_uid UUID REFERENCES servidores(uid) ON DELETE SET NULL,   -- onde roda agora
        instalacao_uid UUID REFERENCES instalacoes(uid) ON DELETE CASCADE,
        servidor_origem UUID,                       -- primeiro servidor em que foi vista (para devolver)
        nome TEXT NOT NULL DEFAULT '',
        setor TEXT NOT NULL DEFAULT '',
        ativa BOOLEAN NOT NULL DEFAULT TRUE,
        online BOOLEAN NOT NULL DEFAULT FALSE,
        sem_imagem BOOLEAN NOT NULL DEFAULT FALSE,
        grava BOOLEAN NOT NULL DEFAULT FALSE,
        ia BOOLEAN NOT NULL DEFAULT FALSE,
        carga DOUBLE PRECISION NOT NULL DEFAULT 0,  -- análises/s de detector que a câmera pede
        prioridade TEXT NOT NULL DEFAULT 'normal',
        tarefas JSONB NOT NULL DEFAULT '[]',
        fixa BOOLEAN NOT NULL DEFAULT FALSE,        -- nunca mover automaticamente
        config_cifrada BYTEA,                       -- configuração completa (com senha), cifrada com a chave da Central
        config_hash TEXT NOT NULL DEFAULT '',
        config_em TIMESTAMPTZ,
        visto_em TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS cameras_servidor ON cameras (servidor_uid);
    CREATE INDEX IF NOT EXISTS cameras_instalacao ON cameras (instalacao_uid);

    CREATE TABLE IF NOT EXISTS distribuicao (
        instalacao_uid UUID PRIMARY KEY REFERENCES instalacoes(uid) ON DELETE CASCADE,
        modo TEXT NOT NULL DEFAULT 'manual',        -- manual / assistido / automatico
        reserva DOUBLE PRECISION NOT NULL DEFAULT 0.2,
        tolerancia_min INTEGER NOT NULL DEFAULT 5,
        atualizado TIMESTAMPTZ NOT NULL DEFAULT now(),
        atualizado_por TEXT NOT NULL DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS transferencias (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        camera_uid UUID NOT NULL,
        camera_nome TEXT NOT NULL DEFAULT '',
        instalacao_uid UUID,
        origem_uid UUID,
        destino_uid UUID NOT NULL,
        motivo TEXT NOT NULL DEFAULT '',
        estado TEXT NOT NULL DEFAULT 'importando',  -- importando / liberando / concluida / falhou
        detalhe TEXT NOT NULL DEFAULT '',
        cmd_importar UUID,
        cmd_liberar UUID,
        criada TIMESTAMPTZ NOT NULL DEFAULT now(),
        atualizada TIMESTAMPTZ NOT NULL DEFAULT now(),
        criada_por TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS transferencias_camera ON transferencias (camera_uid, criada DESC);
    CREATE UNIQUE INDEX IF NOT EXISTS transferencias_aberta ON transferencias (camera_uid)
        WHERE estado = 'importando';

    CREATE TABLE IF NOT EXISTS sugestoes (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        instalacao_uid UUID,
        camera_uid UUID NOT NULL,
        origem_uid UUID,
        destino_uid UUID NOT NULL,
        motivo TEXT NOT NULL DEFAULT '',
        estado TEXT NOT NULL DEFAULT 'aberta',      -- aberta / aplicada / descartada / vencida
        criada TIMESTAMPTZ NOT NULL DEFAULT now(),
        decidida TIMESTAMPTZ,
        decidida_por TEXT NOT NULL DEFAULT ''
    );
    CREATE UNIQUE INDEX IF NOT EXISTS sugestoes_aberta ON sugestoes (camera_uid) WHERE estado = 'aberta';

    ALTER TABLE comandos ADD COLUMN IF NOT EXISTS resultado JSONB;
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS ia_problema_desde TIMESTAMPTZ;
    """,
    # 4 — D5: License Manager (licença de central e cotas assinadas por servidor)
    """
    CREATE TABLE IF NOT EXISTS licencas_central (
        id TEXT PRIMARY KEY,                        -- LCC-... (emitida pelo fornecedor)
        doc JSONB NOT NULL,                         -- arquivo inteiro, com a assinatura do fornecedor
        ativa BOOLEAN NOT NULL DEFAULT FALSE,
        instalada TIMESTAMPTZ NOT NULL DEFAULT now(),
        instalada_por TEXT NOT NULL DEFAULT ''
    );
    CREATE UNIQUE INDEX IF NOT EXISTS licencas_central_ativa ON licencas_central (ativa) WHERE ativa;

    -- Sem chave estrangeira de propósito: um servidor removido da Central pode continuar com a última cota até o
    -- prazo dela, e esse saldo continua reservado até vencer
    CREATE TABLE IF NOT EXISTS cotas (
        servidor_uid UUID PRIMARY KEY,
        servidor_nome TEXT NOT NULL DEFAULT '',
        limites JSONB,                              -- o que a Central atribuiu (NULL = sem cota)
        seq INTEGER NOT NULL DEFAULT 0,             -- última cota emitida
        emitida TIMESTAMPTZ,
        valida_ate TIMESTAMPTZ,
        licenca_id TEXT,
        cmd UUID,                                   -- comando que leva a última cota (ou a remoção)
        confirmada_seq INTEGER NOT NULL DEFAULT 0,  -- última que o servidor confirmou ter
        confirmada_em TIMESTAMPTZ,
        pendente JSONB NOT NULL DEFAULT '{}',       -- aumento esperando o saldo voltar (transferência)
        erro TEXT NOT NULL DEFAULT '',
        atualizado TIMESTAMPTZ NOT NULL DEFAULT now(),
        atualizado_por TEXT NOT NULL DEFAULT ''
    );

    -- Cotas emitidas que o servidor ainda pode ter (até confirmar uma mais nova ou vencerem): o saldo da licença
    -- conta a maior delas, para um servidor fora do ar com uma cota antiga maior nunca passar do total
    CREATE TABLE IF NOT EXISTS cotas_emitidas (
        servidor_uid UUID NOT NULL,
        seq INTEGER NOT NULL,
        licenca_id TEXT NOT NULL,
        limites JSONB NOT NULL,
        valida_ate TIMESTAMPTZ NOT NULL,
        emitida TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (servidor_uid, seq)
    );
    """,
    # 5 — D6: operador multi-servidor (operadores presos a instalações, endereço do vídeo direto, foto do evento)
    """
    ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_papel_check;
    ALTER TABLE usuarios ADD CONSTRAINT usuarios_papel_check CHECK (papel IN ('admin', 'leitura', 'operador'));
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS instalacoes UUID[];   -- operador: instalações que vê (NULL = todas)
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS permissoes TEXT[] NOT NULL DEFAULT '{}';  -- gravacoes, eventos, ...
    -- como as estações dos operadores chegam ao servidor para o vídeo direto (vazio = endereço do inventário)
    ALTER TABLE servidores ADD COLUMN IF NOT EXISTS endereco_operadores TEXT NOT NULL DEFAULT '';
    ALTER TABLE eventos ADD COLUMN IF NOT EXISTS foto TEXT NOT NULL DEFAULT '';
    """,
    # 6 — D7: verificação em duas etapas dos usuários da Central (segredo cifrado, último passo usado, recuperação)
    """
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS mfa_segredo TEXT;
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS mfa_ativo BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS mfa_passo BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS mfa_recuperacao TEXT[] NOT NULL DEFAULT '{}';
    """,
    # 7 — D7: configurações dos servidores definidas na Central (padrão e por instalação) e o que cada um aplicou
    """
    CREATE TABLE IF NOT EXISTS config_servidores (
        escopo TEXT PRIMARY KEY,                    -- 'global' ou o uid da instalação
        dados JSONB NOT NULL DEFAULT '{}',          -- só as chaves gerenciadas neste nível
        alterado TIMESTAMPTZ NOT NULL DEFAULT now(),
        alterado_por TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS config_aplicada (
        servidor_uid UUID PRIMARY KEY REFERENCES servidores(uid) ON DELETE CASCADE,
        hash_enviado TEXT NOT NULL DEFAULT '',      -- resumo da última configuração mandada
        cmd UUID,
        enviado TIMESTAMPTZ,
        hash_aplicado TEXT NOT NULL DEFAULT '',     -- resumo que o servidor confirmou ter aplicado
        aplicado_em TIMESTAMPTZ,
        erro TEXT NOT NULL DEFAULT ''
    );
    """,
    # 8 — D7: atualização dos servidores em lotes, com verificação de saúde e reversão
    """
    CREATE TABLE IF NOT EXISTS pacotes (
        id TEXT PRIMARY KEY,                        -- 16 primeiros caracteres do SHA-256 do arquivo
        versao TEXT NOT NULL,
        versao_minima TEXT NOT NULL DEFAULT '',
        notas TEXT NOT NULL DEFAULT '',
        tamanho BIGINT NOT NULL,
        sha256 TEXT NOT NULL,
        token TEXT NOT NULL,                        -- os servidores baixam com ele
        enviado TIMESTAMPTZ NOT NULL DEFAULT now(),
        enviado_por TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS implantacoes (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        pacote_id TEXT NOT NULL REFERENCES pacotes(id),
        versao TEXT NOT NULL,
        estado TEXT NOT NULL DEFAULT 'andamento',   -- andamento / concluida / interrompida / revertida / cancelada
        lote_atual INTEGER NOT NULL DEFAULT 1,
        prazo_min INTEGER NOT NULL DEFAULT 15,
        reverter_lote BOOLEAN NOT NULL DEFAULT TRUE,
        criada TIMESTAMPTZ NOT NULL DEFAULT now(),
        criada_por TEXT NOT NULL DEFAULT '',
        terminada TIMESTAMPTZ,
        motivo TEXT NOT NULL DEFAULT ''
    );
    CREATE UNIQUE INDEX IF NOT EXISTS implantacao_em_andamento ON implantacoes ((TRUE)) WHERE estado = 'andamento';
    CREATE TABLE IF NOT EXISTS implantacao_servidores (
        implantacao_id UUID NOT NULL REFERENCES implantacoes(id) ON DELETE CASCADE,
        servidor_uid UUID NOT NULL REFERENCES servidores(uid) ON DELETE CASCADE,
        lote INTEGER NOT NULL,
        estado TEXT NOT NULL DEFAULT 'aguardando',
        versao_antes TEXT NOT NULL DEFAULT '',
        cmd UUID,
        desde TIMESTAMPTZ NOT NULL DEFAULT now(),
        detalhe TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (implantacao_id, servidor_uid)
    );
    """,
    # 9 — D7: perfil com que cada usuário da Central abre o painel dos servidores ('' = sem acesso)
    """
    ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS perfil_servidores TEXT NOT NULL DEFAULT '';
    UPDATE usuarios SET perfil_servidores = 'superadmin' WHERE papel = 'admin' AND perfil_servidores = '';
    """,
]

# Tabelas particionadas por mês (retenção em config: RETENCAO_*_DIAS)
PARTICIONADAS = ("metricas", "eventos", "auditoria")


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
        """Cria as partições do mês atual e dos dois seguintes em cada tabela particionada."""
        hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
        with self.conexao() as c:
            for tabela in PARTICIONADAS:
                for i in range(3):
                    self._criar_particao(c, tabela, self._mes(hoje, i))

    def _criar_particao(self, c, tabela: str, ini: dt.date) -> str:
        nome = f"{tabela}_{ini:%Y%m}"
        if nome not in self._particoes:
            fim = self._mes(ini, 1)
            c.execute(f"CREATE TABLE IF NOT EXISTS {nome} PARTITION OF {tabela} "
                      f"FOR VALUES FROM ('{ini.isoformat()}') TO ('{fim.isoformat()}')")
            self._particoes.add(nome)
        return nome

    def esquecer_particoes(self) -> None:
        self._particoes.clear()

    def garantir_particao_de(self, c, tabela: str, ts: dt.datetime) -> None:
        """Partição do mês de ``ts`` (servidor que volta depois de semanas fora manda eventos de meses passados)."""
        self._criar_particao(c, tabela, dt.date(ts.year, ts.month, 1))

    def limpar_metricas(self, dias: int, hoje: dt.date | None = None) -> list[str]:
        return self.limpar_particoes("metricas", dias, hoje)

    def limpar_particoes(self, tabela: str, dias: int, hoje: dt.date | None = None) -> list[str]:
        """Apaga as partições inteiramente mais antigas que a retenção."""
        assert tabela in PARTICIONADAS
        hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
        limite = hoje - dt.timedelta(days=dias)
        apagadas = []
        with self.conexao() as c:
            rows = c.execute("SELECT c.relname AS nome FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                             "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = %s", (tabela,)).fetchall()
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
