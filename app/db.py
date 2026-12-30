"""Banco de dados SQLite (arquivo único, sem servidor)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_local = threading.local()
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operador',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cameras (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    main_url TEXT NOT NULL,
    sub_url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    record INTEGER NOT NULL DEFAULT 1,
    analytics TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    snapshot TEXT,
    acknowledged INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_cam ON events(camera_id, ts);
CREATE TABLE IF NOT EXISTS counts (
    camera_id INTEGER NOT NULL,
    rule_id TEXT NOT NULL,
    bucket INTEGER NOT NULL,          -- início do minuto (epoch)
    label TEXT NOT NULL,
    direction TEXT NOT NULL,          -- 'entrada' / 'saida'
    value INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (camera_id, rule_id, bucket, label, direction)
);
CREATE TABLE IF NOT EXISTS persons (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    list TEXT NOT NULL DEFAULT 'conhecido',   -- conhecido (liberado) / suspeito / bloqueado / vip
    notes TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS face_embeddings (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    embedding BLOB NOT NULL,
    photo TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plates (
    id INTEGER PRIMARY KEY,
    plate TEXT UNIQUE NOT NULL,
    list TEXT NOT NULL DEFAULT 'permitida',  -- permitida / bloqueada / monitorada
    owner TEXT,
    notes TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY,
    camera_id INTEGER NOT NULL,
    path TEXT UNIQUE NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL,
    size INTEGER
);
CREATE INDEX IF NOT EXISTS idx_rec_cam ON recordings(camera_id, start_ts);
CREATE TABLE IF NOT EXISTS recorders (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    brand TEXT NOT NULL,
    host TEXT NOT NULL,
    http_port INTEGER NOT NULL DEFAULT 80,
    rtsp_port INTEGER NOT NULL DEFAULT 554,
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    model TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS layouts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS views (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- 1.3.2: mosaico em uso em cada janela de monitoramento, por usuário (janela 1 = a principal)
CREATE TABLE IF NOT EXISTS user_mosaics (
    user_id INTEGER NOT NULL,
    window INTEGER NOT NULL,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (user_id, window)
);
-- ===== plataforma (0.12): empresas, acesso, auditoria, licenças, saúde, atendimento =====
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    document TEXT,
    contact TEXT,
    modules TEXT,                      -- JSON: módulos contratados (NULL = todos os da licença)
    max_cameras INTEGER,
    retention_days INTEGER,            -- retenção de eventos/evidências (NULL = padrão do servidor)
    face_policy TEXT NOT NULL DEFAULT '{}',   -- finalidade, base legal, retenção, perfis (LGPD)
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS capture_stats (
    hour INTEGER NOT NULL,
    origin TEXT NOT NULL,
    camera_id INTEGER NOT NULL DEFAULT 0,
    saved INTEGER NOT NULL DEFAULT 0,
    dropped INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, origin, camera_id)
);
CREATE TABLE IF NOT EXISTS company_history (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    username TEXT,
    action TEXT NOT NULL,
    text TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_company_history ON company_history(company_id, ts);
CREATE TABLE IF NOT EXISTS units (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    address TEXT,
    created_at REAL NOT NULL,
    UNIQUE (company_id, name)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    expires REAL NOT NULL,
    ip TEXT,
    agent TEXT,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    user_id INTEGER,
    username TEXT,
    company_id INTEGER,
    ip TEXT,
    action TEXT NOT NULL,
    target TEXT,
    details TEXT NOT NULL DEFAULT '{}',
    ok INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE INDEX IF NOT EXISTS idx_audit_company ON audit(company_id, ts);
CREATE TABLE IF NOT EXISTS license_history (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    text TEXT NOT NULL,
    username TEXT,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS camera_health (
    id INTEGER PRIMARY KEY,
    camera_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    online INTEGER NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_health_cam ON camera_health(camera_id, ts);
CREATE TABLE IF NOT EXISTS event_notes (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    username TEXT,
    action TEXT NOT NULL,     -- comentario / status / encaminhado / validacao / correcao
    text TEXT
);
CREATE INDEX IF NOT EXISTS idx_notes_event ON event_notes(event_id);
CREATE TABLE IF NOT EXISTS lpr_rules (
    id INTEGER PRIMARY KEY,
    company_id INTEGER,
    name TEXT NOT NULL,
    lists TEXT NOT NULL DEFAULT '["bloqueada"]',   -- bloqueada / monitorada / permitida / nao_cadastrada
    cameras TEXT,                                  -- JSON de ids (NULL = todas)
    sector TEXT,
    direction TEXT NOT NULL DEFAULT 'ambos',       -- entrada / saida / ambos
    priority TEXT NOT NULL DEFAULT 'alta',
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plate_corrections (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    read_ts REAL,
    original TEXT NOT NULL,
    corrected TEXT NOT NULL,
    username TEXT,
    event_id INTEGER
);
CREATE TABLE IF NOT EXISTS plate_passages (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    company_id INTEGER,
    plate TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'ambos',      -- entrada / saida / ambos
    list TEXT,
    owner TEXT,
    entry_ts REAL,                                 -- na saída: horário da entrada correspondente
    stay_s REAL                                    -- tempo de permanência (saída - entrada)
);
CREATE INDEX IF NOT EXISTS idx_passages_ts ON plate_passages(ts);
CREATE INDEX IF NOT EXISTS idx_passages_plate ON plate_passages(plate, ts);
CREATE TABLE IF NOT EXISTS atividade_ia (
    camera_id INTEGER NOT NULL,
    bucket INTEGER NOT NULL,             -- início do bloco de 10 s (epoch)
    motion INTEGER NOT NULL DEFAULT 0,
    people INTEGER NOT NULL DEFAULT 0,   -- maior número de pessoas no bloco
    vehicles INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (camera_id, bucket)
);
CREATE TABLE IF NOT EXISTS perfis (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    perms TEXT NOT NULL DEFAULT '[]',     -- lista JSON de permissões
    base TEXT,                            -- perfil de onde foi copiado (informativo)
    created_at REAL NOT NULL,
    created_by TEXT,
    updated_at REAL,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS vehicle_sightings (
    id INTEGER PRIMARY KEY,
    camera_id INTEGER,
    track_id INTEGER,
    company_id INTEGER,
    ts_first REAL NOT NULL,
    ts_last REAL NOT NULL,
    plate TEXT,
    plate_conf REAL,
    category TEXT,
    category_conf REAL,
    color TEXT,
    color_conf REAL,
    low_light INTEGER NOT NULL DEFAULT 0,
    make TEXT, make_conf REAL,
    model TEXT, model_conf REAL,
    generation TEXT, generation_conf REAL,
    tier TEXT,                           -- alta / media / baixa (marca e modelo)
    model_version TEXT,                  -- modelo VMMR usado (id@versão) ou NULL se não havia
    vmmr_raw TEXT,                       -- melhores classes e pontuações do modelo (uso do administrador)
    quality REAL,
    analyses INTEGER NOT NULL DEFAULT 1,
    crop_path TEXT,
    image_path TEXT,
    embedding BLOB,
    emb_model TEXT,
    sources TEXT NOT NULL DEFAULT '{}',  -- origem de cada informação
    registry TEXT,                       -- dados cadastrais (local ou consulta externa) com origem
    match_status TEXT,                   -- compativel / divergente / inconclusivo / sem_cadastro
    match_detail TEXT,
    review TEXT NOT NULL DEFAULT 'pendente',   -- pendente / confirmado / corrigido / descartado
    review_by TEXT, review_ts REAL, correction TEXT
);
CREATE INDEX IF NOT EXISTS idx_vs_ts ON vehicle_sightings(ts_last);
CREATE INDEX IF NOT EXISTS idx_vs_plate ON vehicle_sightings(plate);
CREATE INDEX IF NOT EXISTS idx_vs_cam ON vehicle_sightings(camera_id, ts_last);
CREATE INDEX IF NOT EXISTS idx_vs_make ON vehicle_sightings(make, model);
CREATE INDEX IF NOT EXISTS idx_vs_color ON vehicle_sightings(color);
CREATE INDEX IF NOT EXISTS idx_vs_match ON vehicle_sightings(match_status);
CREATE TABLE IF NOT EXISTS vehicle_failures (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    stage TEXT NOT NULL,                 -- vmmr / cor / reid / consulta / gravacao
    error TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vf_ts ON vehicle_failures(ts);
CREATE TABLE IF NOT EXISTS vehicle_registry_cache (
    plate TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,                    -- quando foi exportado
    user_id INTEGER,
    username TEXT,
    company_id INTEGER,
    kind TEXT NOT NULL,                  -- mp4 / jpg / zip
    source TEXT NOT NULL DEFAULT 'local',
    camera_ids TEXT NOT NULL,            -- JSON
    camera_names TEXT NOT NULL,          -- JSON (nomes na hora da exportação)
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    stamped INTEGER NOT NULL DEFAULT 0,  -- com data, hora e câmera gravadas na imagem
    h264 INTEGER NOT NULL DEFAULT 0,
    filename TEXT,
    size INTEGER,
    sha256 TEXT,
    ip TEXT
);
CREATE INDEX IF NOT EXISTS idx_exports_ts ON exports(ts);
CREATE TABLE IF NOT EXISTS markers (
    id TEXT PRIMARY KEY,                 -- identificador único (uuid)
    camera_id INTEGER NOT NULL,
    camera_name TEXT NOT NULL,           -- nome na hora do registro (continua valendo se a câmera for renomeada)
    company_id INTEGER,
    ts REAL NOT NULL,                    -- instante exato da gravação (epoch, segundos)
    source TEXT NOT NULL DEFAULT 'local',  -- local (Vision IA) / dvr (gravador)
    recording_path TEXT,                 -- trecho gravado que cobria o instante
    user_id INTEGER,
    username TEXT NOT NULL,
    operator_name TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'ocorrencia',
    keep INTEGER NOT NULL DEFAULT 1,     -- 1 = a gravação não é apagada pela limpeza automática
    created_at REAL NOT NULL,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_markers_cam ON markers(camera_id, ts);
CREATE INDEX IF NOT EXISTS idx_markers_ts ON markers(ts);
CREATE INDEX IF NOT EXISTS idx_markers_company ON markers(company_id, ts);
CREATE TABLE IF NOT EXISTS system_metrics (
    ts INTEGER PRIMARY KEY,
    data TEXT NOT NULL
);
-- ===== Vision Face 1.2: coleções, correspondências, histórico, titulares, modelos próprios =====
CREATE TABLE IF NOT EXISTS face_collections (
    id INTEGER PRIMARY KEY,
    company_id INTEGER,
    name TEXT NOT NULL,
    purpose TEXT NOT NULL,                 -- finalidade documentada da coleção
    legal_basis TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'media',  -- prioridade do alerta de correspondência
    alert INTEGER NOT NULL DEFAULT 1,
    cameras TEXT NOT NULL DEFAULT '[]',    -- câmeras que buscam nesta coleção ([] = todas da empresa)
    retention_days INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS face_collection_members (
    collection_id INTEGER NOT NULL REFERENCES face_collections(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    PRIMARY KEY (collection_id, person_id)
);
CREATE TABLE IF NOT EXISTS face_matches (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    camera_id INTEGER,
    company_id INTEGER,
    event_id INTEGER,
    person_id INTEGER,                     -- NULL = rosto sem correspondência (alerta de desconhecido)
    collection_id INTEGER,
    kind TEXT NOT NULL,                    -- correspondencia / desconhecido
    similarity REAL,
    threshold REAL,
    quality TEXT,                          -- JSON com cada critério de qualidade
    candidates TEXT,                       -- JSON: outras candidatas (pessoa, similaridade)
    model TEXT NOT NULL,
    model_version TEXT,
    detector TEXT,
    template BLOB,                         -- assinatura cifrada (busca forense); apagada na retenção
    snapshot TEXT,
    status TEXT NOT NULL DEFAULT 'pendente',  -- pendente/em_analise/confirmado/nao_correspondente/inconclusivo/encerrado
    operator TEXT,
    reviewed_ts REAL,
    review_notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_fmatch_ts ON face_matches(ts);
CREATE INDEX IF NOT EXISTS idx_fmatch_cam ON face_matches(camera_id, ts);
CREATE INDEX IF NOT EXISTS idx_fmatch_person ON face_matches(person_id, ts);
CREATE INDEX IF NOT EXISTS idx_fmatch_status ON face_matches(status, ts);
-- 2.0.3: a foto de cada passagem nas câmeras com reconhecimento facial (app/face/capturas.py)
CREATE TABLE IF NOT EXISTS face_captures (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,                      -- primeira vez vista nesta passagem
    last_ts REAL NOT NULL,
    seen INTEGER NOT NULL DEFAULT 1,       -- vezes que voltou a aparecer em seguida
    camera_id INTEGER,
    company_id INTEGER,
    person_id INTEGER,                     -- candidata do cadastro (ou escolhida pelo operador)
    match_id INTEGER,                      -- correspondência gerada na mesma passagem
    similarity REAL,
    comparable INTEGER NOT NULL DEFAULT 1, -- 0 = qualidade insuficiente para comparar
    score REAL,
    quality TEXT,
    model TEXT NOT NULL,
    model_version TEXT,
    template BLOB,                         -- assinatura cifrada
    photo TEXT NOT NULL,                   -- arquivo cifrado em face_capturas/
    bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT '',       -- '' / confirmado / descartado (decisão do operador)
    operator TEXT,
    reviewed_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_fcap_ts ON face_captures(ts);
CREATE INDEX IF NOT EXISTS idx_fcap_cam ON face_captures(camera_id, ts);
CREATE INDEX IF NOT EXISTS idx_fcap_person ON face_captures(person_id, ts);
CREATE TABLE IF NOT EXISTS face_person_history (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    company_id INTEGER,
    ts REAL NOT NULL,
    username TEXT,
    action TEXT NOT NULL,
    details TEXT
);
CREATE INDEX IF NOT EXISTS idx_fphist_person ON face_person_history(person_id, ts);
CREATE TABLE IF NOT EXISTS face_requests (
    id INTEGER PRIMARY KEY,
    company_id INTEGER,
    person_id INTEGER,
    titular TEXT NOT NULL,
    kind TEXT NOT NULL,                    -- acesso/correcao/eliminacao/portabilidade/revogacao/informacao/oposicao
    description TEXT,
    status TEXT NOT NULL DEFAULT 'aberta', -- aberta/em_andamento/atendida/indeferida
    response TEXT,
    created_by TEXT,
    created_at REAL NOT NULL,
    due_at REAL,
    closed_by TEXT,
    closed_at REAL
);
CREATE TABLE IF NOT EXISTS face_models (
    file TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    family TEXT NOT NULL,
    name TEXT,
    version TEXT,
    sha256 TEXT NOT NULL,
    license TEXT NOT NULL,
    commercial INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL,
    dim INTEGER,
    pre TEXT,
    threshold REAL,
    notes TEXT,
    registered_by TEXT,
    registered_at REAL,
    active INTEGER NOT NULL DEFAULT 1
);
-- 1.5: fila de saída para a Central (outbox). Os gatilhos põem aqui cada evento novo ou alterado e cada registro de
-- auditoria, só enquanto o servidor estiver registrado numa Central (settings 'central:sync' = '1'). O item sai
-- da fila quando a Central confirma que gravou.
CREATE TABLE IF NOT EXISTS sync_outbox (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL,               -- evento / auditoria / evento_apagado
    ref_id INTEGER NOT NULL,
    ref_uid TEXT,                     -- evento_apagado: o identificador global do evento que sumiu
    ref_ts REAL,
    ts REAL NOT NULL
);
"""

# Colunas adicionadas depois da primeira versão (atualização automática do banco)
MIGRATIONS = [
    # 1.3.1: interface do usuário ("simples" = tela do operador; vazio = a do perfil) e a padrão de cada perfil
    ("users", "interface", "TEXT"),
    ("perfis", "interface", "TEXT"),
    # 1.1.1: perfis próprios por empresa (NULL = perfil do servidor, criado pelo superadministrador)
    ("perfis", "company_id", "INTEGER"),
    # 0.18: exceções de permissão por usuário (liberar / bloquear além do perfil)
    ("users", "perm_grant", "TEXT"),
    ("users", "perm_deny", "TEXT"),
    # 0.14: contrato do cliente (plano, vigência, situação comercial e assinatura de integridade)
    ("companies", "plan", "TEXT"),
    ("companies", "price", "REAL"),
    ("companies", "contract_start", "TEXT"),
    ("companies", "contract_end", "TEXT"),
    ("companies", "status", "TEXT NOT NULL DEFAULT 'ativo'"),          # ativo / suspenso / cancelado
    ("companies", "responsible", "TEXT"),
    ("companies", "email", "TEXT"),
    ("companies", "phone", "TEXT"),
    ("companies", "address", "TEXT"),
    ("companies", "max_servers", "INTEGER"),
    ("companies", "storage_limit_gb", "REAL"),
    ("companies", "notes", "TEXT"),
    ("companies", "contract_sig", "TEXT"),
    # 2.0 (Etapa 7): câmeras com IA contratadas pelo cliente (NULL = sem limite próprio, vale a licença)
    ("companies", "max_cameras_ia", "INTEGER"),
    ("camera_health", "latency_ms", "REAL"),
    ("cameras", "group_name", "TEXT NOT NULL DEFAULT 'Grupo Padrão'"),
    ("cameras", "onvif_port", "INTEGER NOT NULL DEFAULT 80"),
    ("cameras", "recorder_id", "INTEGER"),
    ("cameras", "channel", "INTEGER"),
    ("cameras", "live_stream", "TEXT NOT NULL DEFAULT 'auto'"),       # auto / main / sub
    ("cameras", "analytics_stream", "TEXT NOT NULL DEFAULT 'sub'"),   # sub / main
    ("events", "ack_ts", "REAL"),                                     # quando o alerta foi reconhecido
    ("events", "ack_by", "TEXT"),
    # 0.12: plataforma multiempresa, perfis, atendimento de eventos
    ("users", "company_id", "INTEGER"),
    ("users", "full_name", "TEXT"),
    ("users", "email", "TEXT"),
    ("users", "active", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "scope", "TEXT NOT NULL DEFAULT '{}'"),          # câmeras/setores/unidades permitidos
    ("users", "mfa_secret", "TEXT"),
    ("users", "mfa_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "recovery_codes", "TEXT"),
    ("users", "must_change", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "password_changed_at", "REAL"),
    ("users", "last_login", "REAL"),
    ("cameras", "company_id", "INTEGER"),
    ("cameras", "unit_id", "INTEGER"),
    ("cameras", "building", "TEXT"),
    ("cameras", "floor", "TEXT"),
    ("cameras", "sector", "TEXT"),
    ("cameras", "area", "TEXT"),
    ("cameras", "purpose", "TEXT"),
    ("cameras", "location", "TEXT"),
    ("cameras", "notes", "TEXT"),
    ("events", "company_id", "INTEGER"),
    ("events", "category", "TEXT"),
    ("events", "priority", "TEXT"),
    ("events", "status", "TEXT NOT NULL DEFAULT 'novo'"),      # novo/em_atendimento/encaminhado/encerrado
    ("events", "assigned_to", "TEXT"),
    ("events", "closed_ts", "REAL"),
    ("events", "closed_by", "TEXT"),
    ("events", "validation", "TEXT"),                          # confirmado / descartado (revisão humana)
    ("persons", "company_id", "INTEGER"),
    ("persons", "legal_basis", "TEXT"),
    ("persons", "purpose", "TEXT"),
    ("persons", "consent", "INTEGER NOT NULL DEFAULT 0"),
    ("persons", "expires_at", "REAL"),
    ("plates", "company_id", "INTEGER"),
    ("plates", "model", "TEXT"),
    ("plates", "color", "TEXT"),
    ("plates", "unit", "TEXT"),
    ("plates", "valid_until", "REAL"),
    ("recorders", "company_id", "INTEGER"),
    ("recorders", "unit_id", "INTEGER"),
    ("persons", "code", "TEXT"),                               # código autorizado (no lugar do nome, se preferir)
    ("persons", "status", "TEXT NOT NULL DEFAULT 'ativo'"),    # ativo / inativo
    ("persons", "responsible", "TEXT"),                        # responsável pelo cadastro
    ("persons", "consent_ref", "TEXT"),                        # documento/termo do consentimento, quando aplicável
    ("persons", "created_by", "TEXT"),
    ("persons", "updated_at", "REAL"),
    ("face_embeddings", "model_version", "TEXT"),
    ("face_embeddings", "quality", "REAL"),
    ("face_embeddings", "key_version", "INTEGER"),
    ("cameras", "uid", "TEXT"),                                 # identificador global (UUID), igual em toda a plataforma
    # 1.5: identificador global de eventos e auditoria (a Central descarta o que já recebeu)
    ("events", "uid", "TEXT"),
    ("audit", "uid", "TEXT"),
    # 1.7 (D4): câmera transferida para outro servidor pela Central (fica desligada aqui, com as gravações)
    ("cameras", "transferida_para", "TEXT"),
    ("cameras", "transferida_em", "REAL"),
    # 2.0.5: o momento da foto escolhida (a captura junta as passagens seguidas da mesma pessoa)
    ("face_captures", "photo_ts", "REAL"),
]

# UUID versão 4 gerado pelo próprio SQLite (cada randomblob é sorteado por linha)
UUID_SQL = ("lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || "
            "substr(lower(hex(randomblob(2))), 2) || '-' || substr('89ab', 1 + (abs(random()) % 4), 1) || "
            "substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)))")

# Condição dos gatilhos da fila de saída: só com o servidor registrado numa Central
AGORA_SQL = "((julianday('now') - 2440587.5) * 86400.0)"
SYNC_ATIVO = "(SELECT value FROM settings WHERE key = 'central:sync') = '1'"

# Ajustes de dados feitos uma vez (depois das colunas novas)
DATA_MIGRATIONS = [
    ("perfis_012", [
        "UPDATE users SET role = 'superadmin' WHERE role = 'admin'",
        "UPDATE users SET password_changed_at = created_at WHERE password_changed_at IS NULL",
    ]),
    ("eventos_012", [
        "UPDATE events SET category = CASE WHEN type LIKE 'placa%' THEN 'lpr' WHEN type LIKE 'rosto%' THEN 'face' "
        "WHEN type LIKE 'camera%' THEN 'dispositivo' WHEN type = 'linha' THEN 'fluxo' ELSE 'seguranca' END "
        "WHERE category IS NULL",
        "UPDATE events SET priority = CASE WHEN type IN ('intrusao','placa_bloqueada','rosto_bloqueado',"
        "'camera_offline') THEN 'alta' WHEN type IN ('lotacao','permanencia','rosto_desconhecido') THEN 'media' "
        "ELSE 'baixa' END WHERE priority IS NULL",
        "UPDATE events SET status = 'encerrado' WHERE acknowledged = 1 OR type IN ('placa','linha','camera_online',"
        "'rosto_conhecido')",
        "UPDATE events SET assigned_to = ack_by WHERE ack_by IS NOT NULL AND assigned_to IS NULL",
        "CREATE INDEX IF NOT EXISTS idx_events_company ON events(company_id, ts)",
        "CREATE INDEX IF NOT EXISTS idx_events_status ON events(status, ts)",
        "CREATE INDEX IF NOT EXISTS idx_cameras_company ON cameras(company_id)",
    ]),
    ("indices_111", [
        "CREATE INDEX IF NOT EXISTS idx_events_type ON events(type, ts)",
        "CREATE INDEX IF NOT EXISTS idx_events_open ON events(ts) WHERE acknowledged = 0",
        "CREATE INDEX IF NOT EXISTS idx_atividade_bucket ON atividade_ia(bucket)",
        "CREATE INDEX IF NOT EXISTS idx_counts_bucket ON counts(bucket)",
        "CREATE INDEX IF NOT EXISTS idx_platecorr_ts ON plate_corrections(ts)",
        "CREATE INDEX IF NOT EXISTS idx_passages_company ON plate_passages(company_id, ts)",
    ]),
    # Vision Face 1.2: o limiar por câmera era do modelo antigo (EdgeFace) e não vale para o SFace
    ("face_120", [
        "UPDATE cameras SET analytics = json_remove(analytics, '$.face.threshold') WHERE json_valid(analytics)",
    ]),
    # 1.4: identificador global da câmera (independe do servidor que a processa); toda câmera nova ganha o seu
    ("uid_140", [
        f"UPDATE cameras SET uid = {UUID_SQL} WHERE uid IS NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_cameras_uid ON cameras(uid)",
        f"CREATE TRIGGER IF NOT EXISTS cameras_uid AFTER INSERT ON cameras WHEN NEW.uid IS NULL "
        f"BEGIN UPDATE cameras SET uid = {UUID_SQL} WHERE id = NEW.id; END",
    ]),
    # 1.5: eventos e auditoria novos ganham identificador global; enquanto houver Central, entram na fila de saída.
    # Os antigos ganham o identificador quando (e se) forem enviados (sem varrer a tabela inteira na atualização).
    ("sync_150", [
        f"CREATE TRIGGER IF NOT EXISTS events_uid AFTER INSERT ON events WHEN NEW.uid IS NULL "
        f"BEGIN UPDATE events SET uid = {UUID_SQL} WHERE id = NEW.id; END",
        f"CREATE TRIGGER IF NOT EXISTS audit_uid AFTER INSERT ON audit WHEN NEW.uid IS NULL "
        f"BEGIN UPDATE audit SET uid = {UUID_SQL} WHERE id = NEW.id; END",
        f"CREATE TRIGGER IF NOT EXISTS events_sync_novo AFTER INSERT ON events WHEN {SYNC_ATIVO} "
        "BEGIN INSERT INTO sync_outbox (tipo, ref_id, ts) VALUES ('evento', NEW.id, " + AGORA_SQL + "); END",
        # alterações que importam fora do servidor: atendimento, prioridade, revisão e anonimização (LGPD)
        f"CREATE TRIGGER IF NOT EXISTS events_sync_alterado AFTER UPDATE OF status, priority, assigned_to, "
        f"acknowledged, validation, title, data, closed_by ON events WHEN {SYNC_ATIVO} "
        "BEGIN INSERT INTO sync_outbox (tipo, ref_id, ts) VALUES ('evento', NEW.id, " + AGORA_SQL + "); END",
        # evento de reconhecimento facial apagado (pedido do titular ou retenção da LGPD): some também da Central
        f"CREATE TRIGGER IF NOT EXISTS events_sync_apagado AFTER DELETE ON events WHEN OLD.uid IS NOT NULL AND "
        f"OLD.type LIKE 'rosto%' AND {SYNC_ATIVO} BEGIN INSERT INTO sync_outbox (tipo, ref_id, ref_uid, ref_ts, ts) "
        "VALUES ('evento_apagado', OLD.id, OLD.uid, OLD.ts, " + AGORA_SQL + "); END",
        f"CREATE TRIGGER IF NOT EXISTS audit_sync AFTER INSERT ON audit WHEN {SYNC_ATIVO} "
        "BEGIN INSERT INTO sync_outbox (tipo, ref_id, ts) VALUES ('auditoria', NEW.id, " + AGORA_SQL + "); END",
    ]),
    # 2.0.8: até a 2.0.7 o motivo da queda podia guardar o endereço da câmera com a senha
    ("saude_sem_endereco", ["UPDATE camera_health SET error = 'não foi possível abrir o vídeo da câmera' "
                            "WHERE error LIKE '%://%'"]),
]


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")          # seguro com WAL; evita um fsync por gravação
        c.execute("PRAGMA journal_size_limit=67108864")  # o WAL volta a 64 MB depois de um pico
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def migrate(c: sqlite3.Connection):
    """Cria o que falta e aplica as migrações (colunas novas e migrações de dados) na conexão dada.

    Usado na inicialização e no teste de restauração (numa cópia do banco restaurada em pasta temporária)."""
    c.executescript(SCHEMA)
    for table, column, ddl in MIGRATIONS:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    c.commit()
    done = {r[0] for r in c.execute("SELECT key FROM settings WHERE key LIKE 'migracao:%'")}
    for name, statements in DATA_MIGRATIONS:
        if f"migracao:{name}" in done:
            continue
        for sql in statements:
            c.execute(sql)
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (f"migracao:{name}", str(time.time())))
    c.commit()


def init():
    with _write_lock:
        migrate(conn())


def query(sql: str, args: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def execute(sql: str, args: tuple = ()) -> int:
    with _write_lock:
        c = conn()
        try:
            cur = c.execute(sql, args)
            c.commit()
        except Exception:
            # Sem isto, uma escrita recusada (ex.: placa repetida) deixava a transação aberta nesta thread e
            # o banco travado para as outras ("database is locked") até a mesma thread escrever de novo.
            c.rollback()
            raise
        return cur.lastrowid


@contextmanager
def transaction():
    with _write_lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


# Tabelas que guardam dados por câmera: o id de uma câmera apagada nunca pode voltar a ser usado,
# senão a câmera nova "herdaria" gravações, eventos e marcadores da antiga (até de outra empresa).
_CAMERA_DATA = ("recordings", "events", "markers", "camera_health", "counts", "atividade_ia", "plate_passages",
                "vehicle_sightings", "face_matches", "face_captures")


def insert_camera(columns: tuple[str, ...], values: tuple) -> int:
    """Cadastra uma câmera com um id nunca usado antes nesta instalação."""
    with transaction() as c:
        top = int((c.execute("SELECT value FROM settings WHERE key = 'camera_id_max'").fetchone() or ["0"])[0] or 0)
        top = max([top, c.execute("SELECT COALESCE(MAX(id), 0) FROM cameras").fetchone()[0]]
                  + [c.execute(f"SELECT COALESCE(MAX(camera_id), 0) FROM {t}").fetchone()[0] for t in _CAMERA_DATA])
        cid = top + 1
        c.execute(f"INSERT INTO cameras (id, {', '.join(columns)}) VALUES (?{', ?' * len(columns)})", (cid, *values))
        c.execute("INSERT INTO settings (key, value) VALUES ('camera_id_max', ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(cid),))
    return cid


def now() -> float:
    return time.time()


def dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False)
