"""Dados de DEMONSTRAÇÃO (fictícios) para apresentar o Vision IA sem câmeras reais.

Tudo o que este script cria é FICTÍCIO e vem marcado:
  - nomes começam com "DEMO · " (unidade, câmeras, placas, regra, usuário);
  - eventos têm o título iniciado por "[DEMO]" e "demo": true nos dados;
  - placas usam o prefixo "DEM" e donos "Pessoa fictícia N".
Nenhum dado pessoal real é usado. Não carregue isto num servidor em produção.

Uso (de preferência com o serviço parado; depois inicie o serviço):
    python scripts/dados_demonstracao.py [--dias 14] [--config ARQUIVO]
    python scripts/dados_demonstracao.py --remover      apaga tudo o que foi criado aqui
"""
from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TAG = "DEMO · "
NOTE = "Dado fictício de demonstração (scripts/dados_demonstracao.py)"
PLATES = [  # placa, lista, dono, modelo, cor
    ("DEM1A11", "permitida", "Pessoa fictícia 1", "Sedã", "prata"),
    ("DEM2B22", "permitida", "Pessoa fictícia 2", "Hatch", "branco"),
    ("DEM3C33", "visitante", "Pessoa fictícia 3", "SUV", "preto"),
    ("DEM4D44", "monitorada", "Pessoa fictícia 4", "Picape", "vermelho"),
    ("DEM5E55", "bloqueada", "Pessoa fictícia 5", "Furgão", "branco"),
]
UNKNOWN = ["DEM6F66", "DEM7G77", "DEM8H88"]
CAMERAS = [  # nome, setor, finalidade, arquivo de teste (se existir)
    ("Portaria veículos", "Portaria", "Controle de acesso de veículos (LPR)", "portaria-placa.mp4"),
    ("Recepção", "Recepção", "Fluxo de pessoas", "people-detection.mp4"),
    ("Estacionamento", "Garagem", "Ocupação e circulação", "car-detection.mp4"),
    ("Corredor administrativo", "Administrativo", "Mapa de calor e permanência", "people-detection.mp4"),
]


def setup(config_file: str | None):
    if config_file:
        os.environ["VMS_CONFIG"] = config_file
    from app import auth, config, db, empresas, stats  # noqa: F401 - config lê VMS_CONFIG

    db.init()
    stats.init()
    auth.ensure_admin()  # o administrador vem antes do usuário de demonstração
    empresas.ensure_default()
    return db


def remove(db):
    like = TAG + "%"
    cams = [r["id"] for r in db.query("SELECT id FROM cameras WHERE name LIKE ?", (like,))]
    with db.transaction() as c:
        c.execute("DELETE FROM events WHERE title LIKE '[DEMO]%' OR data LIKE '%\"demo\": true%'")
        c.execute("DELETE FROM plates WHERE notes = ?", (NOTE,))
        c.execute("DELETE FROM lpr_rules WHERE name LIKE ?", (like,))
        c.execute("DELETE FROM users WHERE username LIKE 'demo.%'")
        for cid in cams:
            for t in ("activity", "heatmap", "heatmap_dwell", "counts", "camera_health", "plate_passages"):
                c.execute(f"DELETE FROM {t} WHERE camera_id = ?", (cid,))
            c.execute("DELETE FROM cameras WHERE id = ?", (cid,))
        c.execute("DELETE FROM units WHERE name LIKE ?", (like,))
    print(f"Dados de demonstração removidos ({len(cams)} câmeras e os registros ligados a elas).")


def _event(c, ts, cam, type_, title, data, company, status=None):
    from app import events

    prio = events.PRIORITY.get(type_, "media")
    st = status or ("encerrado" if type_ in events.INFORMATIVE else "novo")
    data = {**data, "demo": True, "aviso": "fictício"}
    c.execute("INSERT INTO events (ts, camera_id, type, title, data, company_id, category, priority, status, "
              "acknowledged, closed_ts, closed_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (ts, cam, type_, "[DEMO] " + title, json.dumps(data, ensure_ascii=False), company,
               events.CATEGORY.get(type_, "seguranca"), prio, st, int(st != "novo"),
               ts + 600 if st in events.CLOSED else None, "demo.supervisor" if st in events.CLOSED else None))


def create(db, days: int):
    import numpy as np

    from app import empresas, stats
    from app.seguranca import seal_url

    if db.one("SELECT id FROM cameras WHERE name LIKE ?", (TAG + "%",)):
        raise SystemExit("Já existem dados de demonstração. Use --remover antes de criar de novo.")
    rnd = random.Random(2026)
    company = empresas.ensure_default()
    now = time.time()
    with db.transaction() as c:
        unit = c.execute("INSERT INTO units (company_id, name, address, created_at) VALUES (?,?,?,?)",
                         (company, TAG + "Unidade Centro (fictícia)", "Endereço fictício, 100", now)).lastrowid
        cams = []
        for name, sector, purpose, video in CAMERAS:
            path = ROOT / "testdata" / video
            url, enabled = (str(path), 1) if path.exists() else ("rtsp://demo:demo@192.0.2.10:554/fictícia", 0)
            cid = c.execute(
                "INSERT INTO cameras (name, main_url, enabled, record, analytics, created_at, company_id, unit_id, "
                "building, floor, sector, purpose, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (TAG + name, seal_url(url), enabled, 0, json.dumps({"enabled": False}), now, company, unit,
                 "Bloco A", "Térreo", sector, purpose, NOTE)).lastrowid
            cams.append(cid)
        for plate, lst, owner, model, color in PLATES:
            c.execute("INSERT OR IGNORE INTO plates (plate, list, owner, notes, created_at, company_id, model, color, unit) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", (plate, lst, owner, NOTE, now, company, model, color, "Bloco A"))
        c.execute("INSERT INTO lpr_rules (company_id, name, lists, cameras, sector, direction, priority, active, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)", (company, TAG + "Bloqueadas na portaria", json.dumps(["bloqueada"]),
                                                  json.dumps([cams[0]]), None, "entrada", "critica", 1, now))

        lpr_cam, people_cam, park_cam, hall_cam = cams
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        for d in range(days, -1, -1):
            day = today - timedelta(days=d)
            dkey = day.strftime("%Y-%m-%d")
            weekend = day.weekday() >= 5
            last_hour = datetime.now().hour if d == 0 else 23
            for hour in range(0, last_hour + 1):
                # Curva de movimento de um dia útil (picos às 8h, 12h e 18h)
                base = max(0.0, np.exp(-((hour - 8) / 1.5) ** 2) + 0.7 * np.exp(-((hour - 12.5) / 1.2) ** 2)
                           + 0.9 * np.exp(-((hour - 18) / 1.5) ** 2) + (0.05 if 6 <= hour <= 22 else 0))
                if weekend:
                    base *= 0.3
                people, cars = int(base * rnd.uniform(40, 60)), int(base * rnd.uniform(15, 25))
                for cam, label, n in ((people_cam, "pessoa", people), (hall_cam, "pessoa", people // 2),
                                      (lpr_cam, "carro", cars), (park_cam, "carro", cars), (park_cam, "pessoa", people // 4)):
                    if n:
                        c.execute("INSERT OR REPLACE INTO activity (day, hour, camera_id, label, n) VALUES (?,?,?,?,?)",
                                  (dkey, hour, cam, label, n))
                bucket = int((day + timedelta(hours=hour)).timestamp())
                if people:
                    ins = people // 2 + rnd.randint(0, 3)
                    c.execute("INSERT INTO counts (camera_id, rule_id, bucket, label, direction, value) VALUES (?,?,?,?,?,?)",
                              (people_cam, "demo-entrada", bucket, "pessoa", "entrada", ins))
                    c.execute("INSERT INTO counts (camera_id, rule_id, bucket, label, direction, value) VALUES (?,?,?,?,?,?)",
                              (people_cam, "demo-entrada", bucket, "pessoa", "saida", max(0, people - ins)))
                # Placas: entradas pela manhã, saídas à tarde
                for _ in range(min(cars // 6, 4)):
                    plate, lst, owner = rnd.choice([(p[0], p[1], p[2]) for p in PLATES] + [(u, None, None) for u in UNKNOWN])
                    ts = bucket + rnd.randint(0, 3500)
                    direction = "entrada" if hour < 14 else "saida"
                    type_ = {"bloqueada": "placa_bloqueada", "monitorada": "placa_monitorada"}.get(lst or "", "placa")
                    if lst is None and direction == "entrada":
                        type_ = "placa_nao_autorizada"
                    title = f"Placa {plate}" + (f" ({lst})" if lst else " (não cadastrada)") + (f" - {owner}" if owner else "")
                    status = None if d == 0 else rnd.choice(["resolvido", "encerrado", "falso_positivo"])
                    _event(c, ts, lpr_cam, type_, title, {"plate": plate, "list": lst, "owner": owner,
                                                          "direction": direction, "confidence": round(rnd.uniform(.8, .99), 2)},
                           company, status if type_ != "placa" else None)
                    entry = None
                    if direction == "saida":
                        e = c.execute("SELECT ts FROM plate_passages WHERE plate = ? AND direction = 'entrada' AND ts < ? "
                                      "ORDER BY ts DESC LIMIT 1", (plate, ts)).fetchone()
                        entry = e[0] if e else None
                    c.execute("INSERT INTO plate_passages (ts, camera_id, company_id, plate, direction, list, owner, "
                              "entry_ts, stay_s) VALUES (?,?,?,?,?,?,?,?,?)",
                              (ts, lpr_cam, company, plate, direction, lst, owner, entry, ts - entry if entry else None))
            # Ocorrências de segurança e de dispositivos
            for _ in range(rnd.randint(1, 4)):
                ts = day.timestamp() + rnd.randint(0, 86399)
                if ts > now:
                    continue
                kind = rnd.choice(["intrusao", "permanencia", "lotacao", "camera_offline"])
                cam = rnd.choice(cams)
                title = {"intrusao": "Intrusão na área restrita (fictícia)", "permanencia": "Permanência acima de 5 min",
                         "lotacao": "Lotação acima de 30 pessoas", "camera_offline": "sem sinal"}[kind]
                st = None if d == 0 else rnd.choice(["resolvido", "falso_positivo", "encerrado"])
                _event(c, ts, cam, kind, title, {}, company, st)
            # Mapas de calor: passagem e permanência concentradas em "corredores"
            for cam in (people_cam, hall_cam, park_cam):
                yy, xx = np.mgrid[0:stats.GRID_H, 0:stats.GRID_W]
                grid = (np.exp(-((xx - 32) ** 2) / 60 - ((yy - 20) ** 2) / 300) * 200
                        + np.exp(-((xx - 12) ** 2) / 40 - ((yy - 28) ** 2) / 40) * 80) * rnd.uniform(.6, 1.2)
                c.execute("INSERT OR REPLACE INTO heatmap (day, camera_id, data) VALUES (?,?,?)",
                          (dkey, cam, grid.astype(np.float32).tobytes()))
                c.execute("INSERT OR REPLACE INTO heatmap_dwell (day, camera_id, data) VALUES (?,?,?)",
                          (dkey, cam, (np.exp(-((xx - 12) ** 2) / 30 - ((yy - 28) ** 2) / 30) * 900).astype(np.float32).tobytes()))
        for cam in cams:
            c.execute("INSERT INTO camera_health (camera_id, ts, online, error) VALUES (?,?,?,?)",
                      (cam, now - days * 86400, 1, None))

    from app import auth

    pw = "Demo" + secrets.token_hex(5) + "7"
    db.execute("INSERT OR IGNORE INTO users (username, password_hash, role, created_at, password_changed_at, must_change, "
               "company_id, full_name, scope) VALUES (?,?,?,?,?,?,?,?,?)",
               ("demo.operador", auth.hash_password(pw), "operador", now, now, 1, company,
                TAG + "Operador fictício", json.dumps({"sectors": ["Portaria", "Recepção"]})))
    print(f"Dados FICTÍCIOS de demonstração criados: {len(cams)} câmeras, {len(PLATES)} placas, {days + 1} dias de histórico.")
    print(f"Usuário de demonstração: demo.operador / {pw} (troca de senha no primeiro acesso)")
    print("Para apagar tudo: python scripts/dados_demonstracao.py --remover")


def main():
    ap = argparse.ArgumentParser(description="Dados FICTÍCIOS de demonstração do Vision IA")
    ap.add_argument("--dias", type=int, default=14, help="dias de histórico (padrão 14)")
    ap.add_argument("--config", help="arquivo de configuração do serviço (vision-ia.env)")
    ap.add_argument("--remover", action="store_true", help="remove os dados de demonstração")
    args = ap.parse_args()
    db = setup(args.config)
    if args.remover:
        remove(db)
    else:
        create(db, max(1, min(args.dias, 90)))


if __name__ == "__main__":
    main()
