"""Manutenção do servidor local: painel (serviços, estações, rede, alertas), backup configurável e verificado,
atualização offline assinada com reversão e pacote de suporte sem credenciais.

Tudo funciona na rede local, sem nuvem. Ações que mudam o servidor (backup, atualização, reinício) exigem o
superadministrador e ficam na auditoria.
"""
from __future__ import annotations

import io
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import atualizacao, auditoria, config, config_central, db, events, saude, servicos
from .acesso import need

log = logging.getLogger("vms.manutencao")
router = APIRouter()
STARTED = time.time()

BACKUP_KEY = "backup:config"
BACKUP_LAST = "backup:ultimo"
DRILL_KEY = "backup:restauracao_teste"
_SEALED = re.compile(r"enc\.v1\.[A-Za-z0-9_-]+")
DRILL_EVERY_DAYS = 7        # teste automático de restauração depois do backup agendado
DRILL_ALERT_DAYS = 35       # sem teste bem-sucedido há mais que isso: aviso no painel


# ------------------------------------------------------------------ configuração guardada (tabela settings)
def _get(key: str, default):
    row = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    if not row:
        return default
    try:
        v = json.loads(row["value"])
        return {**default, **v} if isinstance(default, dict) and isinstance(v, dict) else v
    except ValueError:
        return default


def _set(key: str, value):
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (key, json.dumps(value, ensure_ascii=False)))


def _superadmin(ctx):
    if not ctx.superadmin:
        raise HTTPException(403, "Somente o superadministrador")


# ------------------------------------------------------------------ serviços supervisionados
def _probe_db():
    t = time.perf_counter()
    db.one("SELECT 1 AS x")
    ms = (time.perf_counter() - t) * 1000
    return ms < 2000, f"respondeu em {ms:.1f} ms"


def _probe_storage():
    try:
        u = shutil.disk_usage(config.RECORDINGS_DIR if config.RECORDINGS_DIR.exists() else config.DATA_DIR)
    except OSError as e:
        return False, f"disco inacessível: {e}"
    free_pct = u.free / u.total * 100
    from . import recorder

    err = recorder.last_error
    if err and time.time() - err.get("ts", 0) < 300:
        return False, f"limpeza das gravações com erro: {err.get('erro')} ({free_pct:.0f}% livre)"
    if config.MAX_STORAGE_GB > 0:
        used = recorder.storage_info()["recordings_bytes"] / 2**30
        if used > config.MAX_STORAGE_GB * 1.15:
            return False, f"gravações com {used:.0f} GB, acima do limite de {config.MAX_STORAGE_GB:g} GB"
    return free_pct >= 2, f"{free_pct:.0f}% livre ({u.free // 2**30} GB)"


def _probe_cameras():
    from .camera import manager

    ws = list(manager.workers.values())
    on = sum(1 for w in ws if w.online)
    dead = sum(1 for w in ws if not w.leitor_ok())
    if dead:
        return False, f"{dead} leitor(es) de câmera parado(s)"
    return True, f"{on} de {len(ws)} com imagem"


def _probe_ai():
    from .analytics import AIService

    d = AIService._detector
    if d is None:
        return True, "carrega no primeiro uso"
    return True, f"{d.provider}, {d.plan.workers} sessão(ões)"


def _probe_ai_process():
    """Processo de IA separado: em ordem, reiniciando ou com queda recente (o ao vivo não depende dele)."""
    from . import config
    from .ai import processo

    origem = processo.origem()
    if origem == "nenhuma":
        return True, "este servidor não tem IA (funções)"
    if origem == "remota":
        st = processo.process().status()
        par = st.get("servidor_ia") or {}
        quem = par.get("nome") or st.get("endereco")
        if st["state"] == "parado":
            return True, f"IA remota em {st.get('endereco')}: conecta no primeiro uso"
        if st["state"] != "ok":
            return False, f"IA remota ({quem}) {st['state']}: {st['detail']} — o vídeo e a gravação continuam"
        remoto = st.get("remoto_estado")
        extra = f"; lá: processo de IA {remoto} ({st.get('remoto_detalhe')})" if remoto and remoto != "ok" else ""
        return not extra, f"IA remota em {quem} ({st.get('endereco')}), {st['models']} modelo(s){extra}"
    if not config.AI_PROCESS:
        return True, "desligado (IA no próprio servidor)"
    procs = [p for p in processo.all_processes() if p.state != "parado" or p.targets]
    if not procs:
        return True, "inicia no primeiro uso"
    oks, msgs = [], []
    for p in procs:
        st = p.status()
        who = f"placa {p.device}: " if len(procs) > 1 and p.device is not None else ""
        extra = f", {st['rss_mb']} MB" if st.get("rss_mb") else ""
        extra += ", só processador (a placa de vídeo derrubou a IA)" if st["force_cpu"] else ""
        if st["state"] != "ok":
            oks.append(False)
            msgs.append(f"{who}{st['state']}: {st['detail']}")
        elif st["last_crash"] and time.time() - st["last_crash"] < 60:
            oks.append(False)
            msgs.append(f"{who}reiniciado há pouco ({st['history'][0]['erro'] if st['history'] else ''})")
        else:
            oks.append(True)
            msgs.append(f"{who}pid {st['pid']}, {st['restarts']} reinício(s){extra}")
    if len(procs) > 1 and not all(oks):   # as outras placas continuam atendendo
        msgs.append("as outras placas continuam atendendo as câmeras")
    return all(oks), "; ".join(msgs)


def _windows_service() -> dict | None:
    """Situação gravada pelo Serviço do Windows (servico/ServicoVisionIA.cs); None fora do serviço."""
    if os.environ.get("VISIONIA_SERVICO") != "1":
        return None
    try:
        st = json.loads((config.DATA_DIR / "servico-estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"situacao": "desconhecida"}
    return {k: st.get(k) for k in ("situacao", "reinicios", "ultimo_motivo", "iniciado_em", "ultima_resposta")}


def _probe_vehicles():
    from . import veiculos

    st = veiculos.service
    ths = [t for t in getattr(st, "threads", []) if t is not None]
    if not ths:
        return True, "desligado ou sem câmeras"
    alive = sum(1 for t in ths if t.is_alive())
    return alive == len(ths), f"{alive}/{len(ths)} trabalhadores"


def start(stop: threading.Event):
    """Registra e liga os serviços internos e a vigia. Chamado na subida do servidor."""
    from . import api_operacao, funcoes, recorder, server

    if funcoes.tem("gravacao"):
        servicos.register_loop("gravacao", "Manutenção das gravações", recorder.maintenance_loop, (stop,), stale_after=900,
                               description="Indexa as gravações, aplica a retenção e libera espaço no disco")
    servicos.register_loop("saude", "Saúde e métricas do servidor", saude._loop, (stop,), stale_after=300,
                           description="Mede CPU, memória, disco, GPU e latência das câmeras")
    servicos.register_loop("backup", "Backup automático", api_operacao.backup_loop, (stop,), stale_after=1800,
                           description="Cópia diária do banco, chaves, licença e cadastros")
    servicos.register_loop("descoberta", "Descoberta do servidor na rede", server._announce_loop, critical=False,
                           description="Responde às estações que procuram servidores na rede local (UDP)")
    servicos.register_probe("banco", "Banco de dados", _probe_db, critical=True, description="SQLite (modo WAL)")
    servicos.register_probe("armazenamento", "Espaço das gravações", _probe_storage, critical=True)
    servicos.register_probe("cameras", "Leitores de câmera", _probe_cameras)
    servicos.register_probe("ia", "Motor de IA", _probe_ai)
    servicos.register_probe("processo_ia", "Processo de IA", _probe_ai_process,
                            description="Inferência fora do servidor: se cair ou travar, é reiniciada sozinha")
    servicos.register_probe("veiculos", "Identificação de veículos", _probe_vehicles)
    if os.name == "nt":
        from . import energia

        servicos.register_probe("energia", "Suspensão do Windows", energia.probe,
                                description="Computador suspenso não grava: o servidor pede ao Windows para não "
                                            "suspender por inatividade enquanto está no ar")
    servicos.start_watchdog(stop)
    atualizacao.worker_started()


# ------------------------------------------------------------------ painel do servidor
_net_last: dict = {}


def _network() -> dict:
    import psutil

    from . import server

    now = time.time()
    io_ = psutil.net_io_counters()
    prev = _net_last.get("io")
    rate = None
    if prev and now > prev[0]:
        dt = now - prev[0]
        rate = {"enviado_bps": int((io_.bytes_sent - prev[1]) / dt), "recebido_bps": int((io_.bytes_recv - prev[2]) / dt)}
    _net_last["io"] = (now, io_.bytes_sent, io_.bytes_recv)
    return {"enderecos": server.addresses(), "porta": config.PORT, "escuta": config.HOST,
            "descoberta_udp": server.DISCOVERY_PORT, **https_state(),
            "painel_em_tempo_real": len(events.bus.subscribers), "taxa": rate,
            "total_enviado": io_.bytes_sent, "total_recebido": io_.bytes_recv,
            "api": saude.api_summary()}


def https_state() -> dict:
    from . import tls

    on = bool(tls.ACTIVE)
    mode = tls.mode()
    if not on:
        aviso = ("A comunicação não é criptografada (HTTP). O HTTPS está desligado (VMS_HTTPS=0)." if mode == "http" else
                 f"A porta HTTPS ({config.HTTPS_PORT}) não abriu: veja o log do servidor. A comunicação segue por HTTP.")
    elif mode == "duplo" and not tls.required():
        aviso = (f"HTTP na porta {config.PORT} continua aberto para estações antigas. Depois de atualizar o Vision IA "
                 "Cliente em todas as estações, ligue \"Exigir HTTPS\".")
    else:
        aviso = None
    return {"https": on, "https_modo": mode, "https_porta": tls.ACTIVE.get("https_port"),
            "certificado_sha256": tls.pretty(tls.ACTIVE.get("sha256")),
            "certificado_proprio": bool(os.environ.get("VMS_TLS_CERT")), "exigir_https": tls.required(),
            "exigir_https_central": "exigir_https" in config_central.gerenciadas(),
            "porta_principal_https": mode == "https", "aviso": aviso}


class HttpsIn(BaseModel):
    exigir: bool


@router.get("/api/servidor/https")
def https_get(ctx=need("servers.view")):
    return https_state()


@router.put("/api/servidor/https")
def https_put(body: HttpsIn, ctx=need("settings.manage")):
    from . import tls

    _superadmin(ctx)
    if body.exigir and not tls.ACTIVE:
        raise HTTPException(409, "O HTTPS não está ativo neste servidor: não dá para exigi-lo.")
    tls.set_required(body.exigir)
    auditoria.log_action(ctx, "configuracao", "https", {"exigir_https": body.exigir})
    return https_state()


def _alerts(ctx=None) -> list[dict]:
    # Administrador de empresa só vê alertas das próprias câmeras (os do servidor ficam para o superadmin)
    cs, ca = ctx.camera_sql() if ctx is not None else ("", [])
    rows = db.query("SELECT id, ts, type, title, priority, status FROM events WHERE category IN ('sistema','dispositivo') "
                    "AND ts > ? AND type != 'camera_online'" + cs + " ORDER BY ts DESC LIMIT 25", (time.time() - 7 * 86400, *ca))
    return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "title": r["title"], "priority": r["priority"],
             "status": r["status"]} for r in rows]


def backup_settings() -> dict:
    cfg = _get(BACKUP_KEY, DEFAULT_BACKUP)
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(cfg.get("hora", ""))):
        cfg["hora"] = DEFAULT_BACKUP["hora"]
    cfg["manter"] = max(1, min(365, int(cfg.get("manter") or 14)))
    return cfg


def backup_status() -> dict:
    cfg = backup_settings()
    last = _get(BACKUP_LAST, {})
    age = (time.time() - last["ts"]) / 3600 if last.get("ts") else None
    problem = None
    if cfg["ativo"]:
        if not last:
            problem = "Nenhum backup feito ainda."
        elif not last.get("ok"):
            problem = f"O último backup falhou: {last.get('erro', 'erro desconhecido')}"
        elif age is not None and age > 36:
            problem = f"O último backup tem {int(age)} horas."
    else:
        problem = "O backup automático está desligado."
    drill = _get(DRILL_KEY, {}) or None
    ok_ts = (drill or {}).get("ultimo_ok_ts")
    drill_problem = None
    if cfg["ativo"] and last.get("ok"):
        if drill and not drill.get("ok"):
            drill_problem = f"O último teste de restauração falhou: {drill.get('erro') or 'veja os detalhes'}"
        elif not ok_ts:
            drill_problem = "Nenhum teste de restauração feito ainda."
        elif time.time() - ok_ts > DRILL_ALERT_DAYS * 86400:
            drill_problem = f"O último teste de restauração bem-sucedido tem {int((time.time() - ok_ts) // 86400)} dias."
    cfg = {k: v for k, v in cfg.items() if k != "senha_cifrada"}
    cfg["com_senha"] = bool(_get(BACKUP_KEY, DEFAULT_BACKUP).get("senha_cifrada"))
    cfg["central"] = "backup" in config_central.gerenciadas()   # D7: horário, quantidade e senha vêm da Central
    return {"config": cfg, "ultimo": last or None, "idade_horas": round(age, 1) if age is not None else None, "problema": problem,
            "restauracao_teste": drill, "restauracao_problema": drill_problem}


@router.get("/api/servidor/painel")
def panel(ctx=need("servers.view")):
    from . import api_operacao, licenca, server

    servicos.check_all()  # estado fresco (as verificações são leves)
    st = atualizacao.state()
    return {
        "versao": config.VERSION, "iniciado_em": STARTED, "uptime": int(time.time() - STARTED),
        "servidor": {**server.public_info(), "so": platform.platform(), "python": platform.python_version(),
                     "supervisionado": os.environ.get("VISIONIA_SUPERVISED") == "1",
                     "servico_windows": _windows_service()},
        "servicos": servicos.status(), "resumo_servicos": servicos.summary(),
        "estacoes": server.stations(None if ctx.superadmin else (ctx.company_id or -1)), "rede": _network(), "alertas": _alerts(ctx),
        "backup": backup_status(),
        "atualizacao": {"estado": st.get("status"), "para": st.get("para"), "reinicio_pendente": st.get("reinicio_pendente", False)},
        "licenca": {k: licenca.state().get(k) for k in ("status", "mensagem", "vencimento")},
        "backups_existentes": len(list(api_operacao.BACKUP_DIR.glob("vision-ia-backup_*.zip"))) if api_operacao.BACKUP_DIR.exists() else 0,
    }


# ------------------------------------------------------------------ backup: configuração, verificação, rotina
DEFAULT_BACKUP = {"ativo": True, "hora": "03:30", "manter": 14, "destino": ""}


class BackupConfigIn(BaseModel):
    ativo: bool = True
    hora: str = Field("03:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    manter: int = Field(14, ge=1, le=365)
    destino: str = Field("", max_length=300)
    senha: str | None = Field(None, max_length=200)   # None = mantém; "" = remove


def backup_passphrase() -> str | None:
    from . import seguranca

    enc = _get(BACKUP_KEY, DEFAULT_BACKUP).get("senha_cifrada")
    if not enc:
        return None
    try:
        return seguranca.decrypt(enc) or None
    except Exception:  # noqa: BLE001 — chave trocada: segue sem senha e avisa no status
        log.warning("senha do backup ilegível; backup segue sem proteção da chave")
        return None


@router.get("/api/backup/config")
def backup_config(ctx=need("settings.manage")):
    _superadmin(ctx)
    return backup_status()


@router.put("/api/backup/config")
def backup_config_save(body: BackupConfigIn, ctx=need("settings.manage")):
    _superadmin(ctx)
    dest = body.destino.strip()
    if dest:
        p = Path(dest)
        if not p.is_absolute():
            raise HTTPException(422, "Informe o caminho completo da pasta de destino (ex.: D:\\Backups ou \\\\servidor\\pasta)")
        try:
            p.mkdir(parents=True, exist_ok=True)
            t = p / ".teste-escrita"
            t.write_text("ok")
            t.unlink()
        except OSError as e:
            raise HTTPException(422, f"Não foi possível gravar na pasta de destino: {e}") from None
    from . import seguranca

    old = _get(BACKUP_KEY, DEFAULT_BACKUP).get("senha_cifrada", "")
    if body.senha is not None and body.senha and len(body.senha) < 8:
        raise HTTPException(422, "A senha do backup precisa de pelo menos 8 caracteres")
    enc = old if body.senha is None else (seguranca.encrypt(body.senha) if body.senha else "")
    _set(BACKUP_KEY, {"ativo": body.ativo, "hora": body.hora, "manter": body.manter, "destino": dest,
                      "senha_cifrada": enc})
    auditoria.log_action(ctx, "configuracao", "backup", {"ativo": body.ativo, "hora": body.hora, "manter": body.manter,
                                                          "destino": bool(dest), "com_senha": bool(enc)})
    return backup_status()


def verify_backup(path: Path) -> dict:
    """Confere se um backup realmente serve: zip íntegro, banco abre e passa na verificação de integridade."""
    out = {"arquivo": path.name, "ok": False, "tamanho": path.stat().st_size if path.exists() else 0}
    try:
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            if bad:
                out["erro"] = f"arquivo corrompido dentro do zip: {bad}"
                return out
            from . import api_operacao

            if not api_operacao.has_db(z.namelist()):
                out["erro"] = "falta o banco de dados (vms.db)"
                return out
            key = None
            if api_operacao.BANCO_CIFRADO in z.namelist():
                try:
                    key = api_operacao.open_key(z, backup_passphrase(), ask=False)
                except ValueError as e:
                    out["erro"] = f"banco cifrado: {e} (a senha do backup mudou desde que este arquivo foi feito?)"
                    return out
            with tempfile.TemporaryDirectory() as tmp:
                dbf = Path(tmp) / "vms.db"
                try:
                    api_operacao.extract_db(z, key, dbf)
                except ValueError as e:
                    out["erro"] = str(e)
                    return out
                con = sqlite3.connect(dbf)
                try:
                    res = con.execute("PRAGMA quick_check").fetchone()[0]
                    tables = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
                    users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                finally:
                    con.close()
            if res != "ok":
                out["erro"] = f"banco com problemas: {res}"
                return out
            names = z.namelist()
            out.update(ok=True, tabelas=tables, usuarios=users,
                       chave_incluida="secret.key" in names or "secret.key.enc" in names,
                       chave_protegida="secret.key.enc" in names, licenca_incluida="licenca.vlic" in names,
                       banco_cifrado=api_operacao.BANCO_CIFRADO in names,
                       chaves_faciais="face_keys.json" in names)
            if not out["chave_incluida"]:
                out["aviso"] = "O backup não tem a chave de cifragem: senhas de câmeras guardadas não poderiam ser lidas."
    except (zipfile.BadZipFile, OSError, sqlite3.Error) as e:
        out["erro"] = str(e)
    return out


@router.post("/api/backups/{name}/verificar")
def backup_verify(name: str, ctx=need("settings.manage")):
    from . import api_operacao

    _superadmin(ctx)
    p = (api_operacao.BACKUP_DIR / name).resolve()
    if p.parent != api_operacao.BACKUP_DIR.resolve() or not p.exists():
        raise HTTPException(404, "Backup não encontrado")
    r = verify_backup(p)
    auditoria.log_action(ctx, "backup", name, {"acao": "verificacao", "ok": r["ok"]})
    return r


def restore_drill(path: Path, passphrase: str | None = None) -> dict:
    """Teste de restauração: restaura o backup numa pasta temporária (nunca nos dados em uso) e confere se a
    instalação voltaria inteira: integridade completa do banco, migrações desta versão, chave de cifragem abrindo
    os dados cifrados, assinaturas dos contratos, licença, fotos do cadastro facial e linhas de cada tabela."""
    from . import api_operacao, contratos, licenca, seguranca

    t0 = time.time()
    out = {"arquivo": path.name, "ts": t0, "ok": False, "verificacoes": []}

    def check(nome: str, ok: bool | None, detalhe: str = ""):
        out["verificacoes"].append({"nome": nome, "ok": ok, "detalhe": detalhe})

    try:
        with tempfile.TemporaryDirectory(prefix=".restauracao-teste-", dir=config.DATA_DIR) as tmp:
            tmp = Path(tmp)
            dbf, faces = tmp / "vms.db", tmp / "faces"
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                if not api_operacao.has_db(names):
                    raise ValueError("falta o banco de dados (vms.db)")
                bad = z.testzip()
                if bad:
                    raise ValueError(f"arquivo corrompido dentro do zip: {bad}")
                meta = json.loads(z.read("backup.json")) if "backup.json" in names else {}
                if "secret.key.enc" in names and passphrase is None:
                    passphrase = backup_passphrase()
                key = api_operacao.open_key(z, passphrase, ask=False)
                api_operacao.restore_files(z, key, tmp, dbf, faces)
                photos = sum(1 for n in names if n.startswith("faces/") and n.endswith(".jpg"))
                has_tls = "tls/certificado.pem" in names
            out["versao_backup"] = meta.get("versao")
            check("Arquivos restaurados", True, f"banco de {dbf.stat().st_size // 1024} KB em pasta temporária")
            con = sqlite3.connect(dbf)
            try:
                res = [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()]
                check("Integridade completa do banco", res == ["ok"], "ok" if res == ["ok"] else "; ".join(res[:3]))
                counts = api_operacao.table_counts(dbf)
                manifest = meta.get("tabelas")
                if manifest:
                    diff = [f"{t}: {n} → {counts.get(t)}" for t, n in manifest.items() if counts.get(t) != n]
                    check("Linhas de cada tabela", not diff,
                          f"{len(manifest)} tabelas, {sum(manifest.values())} linhas" if not diff else "; ".join(diff[:5]))
                else:
                    check("Linhas de cada tabela", None, "backup de versão anterior, sem manifesto para comparar")
                try:
                    con.row_factory = sqlite3.Row
                    db.migrate(con)
                    check("Migrações desta versão", True, f"aplicadas na cópia (backup da versão {meta.get('versao') or '?'})")
                except sqlite3.Error as e:
                    check("Migrações desta versão", False, str(e))
                if key is None:
                    check("Chave de cifragem", False, "o backup não tem a chave: senhas de câmeras não poderiam ser lidas")
                else:
                    sealed = []
                    for sql in ("SELECT main_url AS v FROM cameras", "SELECT sub_url AS v FROM cameras",
                                "SELECT mfa_secret AS v FROM users", "SELECT password AS v FROM recorders",
                                "SELECT value AS v FROM settings"):
                        try:
                            for r in con.execute(sql):
                                sealed += _SEALED.findall(r["v"] or "")
                        except sqlite3.Error:
                            pass
                    closed = sum(1 for t in sealed if not seguranca.opens_with(key, t))
                    check("Chave de cifragem", closed == 0,
                          f"{len(sealed)} dado(s) cifrado(s) conferido(s)" if not closed
                          else f"{closed} de {len(sealed)} dado(s) cifrado(s) não abrem com a chave do backup")
                    fk = tmp / "face_keys.json"
                    if fk.exists():
                        from .face import cripto

                        try:
                            opened, total = cripto.keys_open_with(key, fk)
                            check("Chaves do cadastro facial", opened == total,
                                  f"{opened} de {total} chave(s) abrem com a chave do backup")
                        except (ValueError, KeyError) as e:
                            check("Chaves do cadastro facial", False, f"arquivo ilegível: {e}")
                    rows = [dict(r) for r in con.execute("SELECT * FROM companies WHERE contract_sig IS NOT NULL")]
                    wrong = [r["name"] for r in rows if contratos._sig(r, key) != r["contract_sig"]]
                    check("Contratos dos clientes", not wrong,
                          f"{len(rows)} assinatura(s) conferida(s)" if not wrong else "não conferem: " + ", ".join(wrong[:5]))
            finally:
                con.close()
            lic = tmp / "licenca.vlic"
            if lic.exists():
                try:
                    licenca.verify(json.loads(lic.read_text(encoding="utf-8")))
                    check("Licença", True, "assinatura válida para esta instalação")
                except licenca.LicenseError as e:
                    check("Licença", None if "instalação" in str(e) else False, str(e))
                except ValueError:
                    check("Licença", False, "arquivo de licença ilegível")
            else:
                check("Licença", None, "o backup não tem arquivo de licença (instalação em avaliação)")
            cert, tkey = tmp / "tls" / "certificado.pem", tmp / "tls" / "chave.pem"
            if api_operacao.company_tls_warning(meta):  # as estações fixaram o da empresa, que fica fora do backup
                check("Certificado HTTPS", None, api_operacao.company_tls_warning(meta))
            elif cert.exists() and tkey.exists():
                from . import tls

                try:
                    tls.check_pair(cert, tkey)
                    check("Certificado HTTPS", True, f"SHA-256 {tls.pretty(tls.fingerprint(cert))[:23]}… (as estações "
                                                      "continuam reconhecendo o servidor)")
                except Exception as e:  # noqa: BLE001
                    check("Certificado HTTPS", False, f"certificado e chave não formam par: {e}")
            elif has_tls:
                check("Certificado HTTPS", False, "a chave do certificado não abre com a chave de cifragem do backup")
            restored = len(list(faces.glob("*.jpg")))
            check("Fotos do cadastro facial", restored == photos, f"{restored} de {photos}")
    except (zipfile.BadZipFile, OSError, sqlite3.Error, ValueError) as e:
        out["erro"] = str(e)[:300]
    out["duracao_s"] = round(time.time() - t0, 2)
    out["ok"] = "erro" not in out and all(c["ok"] is not False for c in out["verificacoes"])
    if not out["ok"] and "erro" not in out:
        out["erro"] = "; ".join(f"{c['nome']}: {c['detalhe']}" for c in out["verificacoes"] if c["ok"] is False)[:300]
    prev = _get(DRILL_KEY, {}) or {}
    _set(DRILL_KEY, {**out, "ultimo_ok_ts": t0 if out["ok"] else prev.get("ultimo_ok_ts")})
    if not out["ok"]:
        try:
            events.record(None, "restauracao_falhou", "Teste de restauração do backup falhou", {"erro": out["erro"]})
        except Exception:  # noqa: BLE001
            pass
    return out


@router.post("/api/backups/{name}/testar-restauracao")
def backup_restore_drill(name: str, ctx=need("settings.manage")):
    from . import api_operacao

    _superadmin(ctx)
    p = (api_operacao.BACKUP_DIR / name).resolve()
    if p.parent != api_operacao.BACKUP_DIR.resolve() or not p.exists():
        raise HTTPException(404, "Backup não encontrado")
    r = restore_drill(p)
    auditoria.log_action(ctx, "backup", name, {"acao": "teste_restauracao", "ok": r["ok"]}, ok=r["ok"])
    return r


def _drill_due() -> bool:
    ok_ts = (_get(DRILL_KEY, {}) or {}).get("ultimo_ok_ts")
    return not ok_ts or time.time() - ok_ts > DRILL_EVERY_DAYS * 86400


def run_scheduled_backup(note: str = "automático") -> dict:
    """Backup + verificação + cópia para o destino + retenção. Registra o resultado e avisa se falhar."""
    from . import api_operacao

    cfg = backup_settings()
    try:
        r = api_operacao.make_backup(note, keep=int(cfg["manter"]))
        path = api_operacao.BACKUP_DIR / r["name"]
        v = verify_backup(path)
        if not v["ok"]:
            raise RuntimeError(f"backup criado mas não passou na verificação: {v.get('erro')}")
        copy_to = None
        if cfg.get("destino"):
            dest = Path(cfg["destino"])
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest / path.name)
            copy_to = str(dest)
            for old in sorted(dest.glob("vision-ia-backup_*.zip"))[:-int(cfg["manter"])]:
                old.unlink(missing_ok=True)
        for old in sorted(api_operacao.BACKUP_DIR.glob("vision-ia-backup_*.zip"))[:-int(cfg["manter"])]:
            old.unlink(missing_ok=True)
        last = {"ts": time.time(), "ok": True, "name": r["name"], "tamanho": r["size"], "verificado": True, "copiado_para": copy_to}
        if note == "automático" and _drill_due():     # uma vez por semana, o backup do dia é restaurado em teste
            last["restauracao_teste"] = restore_drill(path)["ok"]
    except Exception as e:  # noqa: BLE001
        log.exception("backup")
        last = {"ts": time.time(), "ok": False, "erro": str(e)[:300]}
        try:
            events.record(None, "backup_falhou", "Backup não concluído", {"erro": last["erro"]})
        except Exception:  # noqa: BLE001
            pass
    _set(BACKUP_LAST, last)
    return last


@router.post("/api/backup/agora")
def backup_now(testar: bool = False, ctx=need("settings.manage")):
    """Backup manual. Com testar=1, o backup recém-feito também é restaurado em teste (pasta temporária)."""
    from . import api_operacao

    _superadmin(ctx)
    last = run_scheduled_backup(f"manual por {ctx.username}")
    auditoria.log_action(ctx, "backup", last.get("name", "-"), {"manual": True, "ok": last["ok"]})
    if not last["ok"]:
        raise HTTPException(500, f"Backup falhou: {last.get('erro')}")
    out = backup_status()
    if testar:
        r = restore_drill(api_operacao.BACKUP_DIR / last["name"])
        auditoria.log_action(ctx, "backup", last["name"], {"acao": "teste_restauracao", "ok": r["ok"]}, ok=r["ok"])
        last["restauracao_teste"] = r["ok"]
        _set(BACKUP_LAST, last)
        out = {**backup_status(), "teste_restauracao": r}
    return out


# ------------------------------------------------------------------ atualização
def _upd_view() -> dict:
    st = atualizacao.state()
    rb = atualizacao.can_rollback()
    return {"versao": config.VERSION, "estado": st or None, "pacotes": atualizacao.staged(), "historico": atualizacao.history()[:15],
            "pode_reverter": bool(rb), "supervisionado": os.environ.get("VISIONIA_SUPERVISED") == "1",
            "aviso_reinicio": None if os.environ.get("VISIONIA_SUPERVISED") == "1" else
            "Este servidor não está rodando sob o supervisor do Windows: depois de aplicar, reinicie o serviço manualmente."}


@router.get("/api/atualizacao")
def update_info(ctx=need("settings.manage")):
    _superadmin(ctx)
    return _upd_view()


@router.post("/api/atualizacao/pacote")
async def update_upload(file: UploadFile = File(...), permitir_antiga: bool = False, ctx=need("settings.manage")):
    _superadmin(ctx)
    data = await file.read(atualizacao.MAX_PACKAGE + 1)
    try:
        meta = atualizacao.stage(data, by=ctx.username, allow_older=permitir_antiga)
    except atualizacao.UpdateError as e:
        auditoria.log_action(ctx, "atualizacao_recusada", file.filename or "-", {"motivo": str(e)}, ok=False)
        raise HTTPException(400, str(e)) from None
    auditoria.log_action(ctx, "atualizacao_conferida", meta["versao"], {"sha256": meta["sha256_pacote"], "arquivos": meta["arquivos"]})
    return meta


@router.post("/api/atualizacao/{pid}/aplicar")
def update_apply(pid: str, ctx=need("settings.manage")):
    from . import api_operacao

    _superadmin(ctx)
    try:
        r = atualizacao.apply(pid, by=ctx.username, backup=lambda note: api_operacao.make_backup(note))
    except atualizacao.UpdateError as e:
        auditoria.log_action(ctx, "atualizacao_recusada", pid, {"motivo": str(e)}, ok=False)
        raise HTTPException(400, str(e)) from None
    auditoria.log_action(ctx, "atualizacao_aplicada", r["versao"], {"de": config.VERSION, "arquivos": r["arquivos"], "backup": r["backup"]})
    return {**r, **_upd_view()}


@router.delete("/api/atualizacao/{pid}")
def update_discard(pid: str, ctx=need("settings.manage")):
    _superadmin(ctx)
    try:
        atualizacao.discard(pid)
    except atualizacao.UpdateError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@router.post("/api/atualizacao/reverter")
def update_rollback(ctx=need("settings.manage")):
    _superadmin(ctx)
    try:
        st = atualizacao.rollback(by=ctx.username)
    except atualizacao.UpdateError as e:
        raise HTTPException(400, str(e)) from None
    auditoria.log_action(ctx, "atualizacao_revertida", str(st.get("para")), {"voltou_para": st.get("de")})
    return _upd_view()


@router.post("/api/atualizacao/reiniciar")
def update_restart(ctx=need("settings.manage")):
    _superadmin(ctx)
    auditoria.log_action(ctx, "servidor_reiniciado", config.VERSION, {})
    atualizacao.request_restart()
    return {"ok": True, "supervisionado": os.environ.get("VISIONIA_SUPERVISED") == "1",
            "mensagem": "O servidor vai reiniciar em instantes. As estações reconectam sozinhas."}


# ------------------------------------------------------------------ pacote de suporte (sem credenciais)
_URL_CRED = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s:@]+(:[^@\s/]*)?@")
_KV = re.compile(r"(?i)\b(password|passwd|senha|pwd|secret|segredo|token|api[_-]?key|apikey|chave|cookie|set-cookie|session)"
                 r"([\"'\s]*[:=]\s*[\"']?)([^\s,;\"'}&]+)")
_AUTH = re.compile(r"(?i)\b(authorization|proxy-authorization)(\s*[:=]\s*)(\S+(?:\s+\S+)?)")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{8,}")
_ENC = re.compile(r"enc\.v1\.[A-Za-z0-9_\-=]+")
_PLATE = re.compile(r"\b[A-Z]{3}-?\d[A-Z0-9]\d{2}\b")
_CPF = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_EMAIL = re.compile(r"\b[\w.+\-]+@[\w\-]+\.[\w.\-]+\b")
_LONG_SECRET = re.compile(r"\b[A-Za-z0-9_\-]{40,}\b")


def redact(text: str) -> str:
    """Tira de um texto o que não deve sair do servidor: senhas, chaves, tokens, placas, CPF e e-mails."""
    text = _URL_CRED.sub(r"\1***:***@", text)
    text = _AUTH.sub(r"\1\2***", text)
    text = _BEARER.sub("Bearer ***", text)
    text = _KV.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _ENC.sub("enc.v1.***", text)
    text = _CPF.sub("***CPF***", text)
    text = _PLATE.sub("***PLACA***", text)
    text = _EMAIL.sub("***@***", text)
    return _LONG_SECRET.sub("***", text)


def sanitize_url(url: str | None) -> str:
    if not url:
        return ""
    url = _URL_CRED.sub(r"\1", url)
    return url.split("?")[0]


def _tail(path: Path, limit: int = 400_000) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _packages() -> dict:
    from importlib import metadata

    out = {}
    for p in ("fastapi", "uvicorn", "starlette", "pydantic", "onnxruntime", "opencv-python-headless", "numpy", "psutil",
              "cryptography"):
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            out[p] = None
    # No Windows o ONNX Runtime vem como onnxruntime-directml (ou -gpu na versão para NVIDIA)
    for p in ("onnxruntime-directml", "onnxruntime-gpu"):
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pass
    return out


def _manifest_path() -> Path:
    """MANIFESTO.txt da instalação (versões e hashes de tudo o que veio no instalador; ver installer/manifesto.py)."""
    return config.ROOT / "MANIFESTO.txt"


def build_support_bundle(by: str = "") -> bytes:
    from . import hardware, licenca, server

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("LEIA-ME.txt",
                   "Pacote de suporte do Vision IA\n\n"
                   "Contém: versões (e o MANIFESTO.txt da instalação), estado dos serviços, hardware, resumo do banco (só contagens), câmeras (sem usuário, senha ou "
                   "parâmetros de endereço), configuração (valores sensíveis ocultos) e o final dos logs.\n"
                   "Não contém: banco de dados, gravações, fotos, rostos, chaves de cifragem, senhas, tokens, chave da licença, "
                   "chaves de API nem dados de eventos.\n"
                   "Nos logs, senhas/tokens, placas, CPF e e-mails são substituídos por ***. Revise antes de enviar, se quiser.\n")
        info = {"gerado_em": datetime.now().isoformat(timespec="seconds"), "gerado_por": by, "versao": config.VERSION,
                "so": platform.platform(), "python": sys.version, "pacotes": _packages(), "uptime_s": int(time.time() - STARTED),
                "servidor": server.public_info(), "supervisionado": os.environ.get("VISIONIA_SUPERVISED") == "1"}
        z.writestr("sistema.json", json.dumps(info, ensure_ascii=False, indent=1, default=str))
        try:                                   # só versões e hashes: nada de dado do cliente
            z.writestr("MANIFESTO.txt", _manifest_path().read_bytes())
        except OSError:
            pass                               # execução a partir do código-fonte (sem instalador)
        z.writestr("servicos.json", json.dumps(servicos.status(), ensure_ascii=False, indent=1, default=str))
        try:
            z.writestr("hardware.json", json.dumps(hardware.detect(), ensure_ascii=False, indent=1, default=str))
        except Exception as e:  # noqa: BLE001
            z.writestr("hardware.json", json.dumps({"erro": str(e)}))
        last = saude.last() or {}
        z.writestr("saude.json", json.dumps({k: v for k, v in last.items() if k != "camera_states"}, ensure_ascii=False, indent=1, default=str))
        st = licenca.state()
        z.writestr("licenca.json", json.dumps({k: st.get(k) for k in ("status", "mensagem", "vencimento", "plano", "modulos",
                                                                      "max_cameras", "max_usuarios")}, ensure_ascii=False, indent=1, default=str))
        z.writestr("atualizacao.json", json.dumps({"estado": atualizacao.state(), "historico": atualizacao.history()[:20]},
                                                  ensure_ascii=False, indent=1, default=str))
        tables = {}
        for r in db.query("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            try:
                tables[r["name"]] = db.one(f'SELECT COUNT(*) AS n FROM "{r["name"]}"')["n"]
            except Exception:  # noqa: BLE001
                tables[r["name"]] = None
        z.writestr("banco.json", json.dumps({"tabelas": tables, "tamanho_bytes": config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0},
                                            ensure_ascii=False, indent=1))
        cams = [{"id": c["id"], "nome": c["name"], "grupo": c.get("group_name"), "ligada": bool(c["enabled"]), "grava": bool(c["record"]),
                 "principal": sanitize_url(c["main_url"]), "extra": sanitize_url(c["sub_url"]),
                 "analiticos": bool(json.loads(c["analytics"] or "{}").get("enabled"))}
                for c in db.query("SELECT id, name, group_name, enabled, record, main_url, sub_url, analytics FROM cameras")]
        z.writestr("cameras.json", json.dumps(cams, ensure_ascii=False, indent=1))
        env = {k: ("***" if re.search(r"PASS|SECRET|TOKEN|KEY|SENHA|CHAVE", k, re.I) else v)
               for k, v in os.environ.items() if k.startswith(("VMS_", "VISIONIA_"))}
        z.writestr("configuracao.json", json.dumps(env, ensure_ascii=False, indent=1))
        z.writestr("configuracoes_chaves.json", json.dumps(
            sorted(r["key"] for r in db.query("SELECT key FROM settings")), ensure_ascii=False, indent=1))
        ev = {r["type"]: r["n"] for r in db.query("SELECT type, COUNT(*) AS n FROM events WHERE ts > ? GROUP BY type", (time.time() - 7 * 86400,))}
        z.writestr("eventos_7_dias_contagem.json", json.dumps(ev, ensure_ascii=False, indent=1))
        alerts = [{"ts": a["ts"], "type": a["type"], "title": redact(a["title"])} for a in _alerts()]
        z.writestr("alertas_tecnicos.json", json.dumps(alerts, ensure_ascii=False, indent=1))
        for name in ("vision-ia.log", "supervisor.log", "servidor-console.log", "erro-inicializacao.log"):
            text = _tail(config.LOGS_DIR / name)
            if text:
                z.writestr(f"logs/{name}", redact(text))
    return buf.getvalue()


@router.post("/api/suporte/pacote")
def support_bundle(ctx=need("settings.manage")):
    _superadmin(ctx)
    data = build_support_bundle(ctx.username)
    auditoria.log_action(ctx, "suporte_pacote", "gerado", {"bytes": len(data)})
    name = f"vision-ia-suporte_{datetime.now():%Y%m%d_%H%M%S}.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
