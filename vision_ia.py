"""Inicializador do Vision IA (usado pelo serviço do Windows e também no Linux).

Uso:
    python vision_ia.py [--config ARQUIVO]           supervisor: mantém o servidor rodando
    python vision_ia.py [--config ARQUIVO] --worker  executa o servidor diretamente
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime sem telemetria: nada sai do computador

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


class SemCredencial(logging.Filter):
    """Senhas nunca vão para o arquivo de log: nem a credencial temporária do operador (vai no endereço dos vídeos),
    nem o usuário e a senha que ficam no endereço da câmera (rtsp://usuário:senha@ip)."""
    PADRAO = re.compile(r"((?:credencial|token)=)[^&\s\"']+")
    CAMERA = re.compile(r"([a-z][a-z0-9+.\-]*://)[^/\s@]*(?:@[^/\s@]*)*@", re.I)

    def filter(self, record):
        try:
            msg = record.getMessage()
        except (TypeError, ValueError):       # mensagem mal formada: o próprio logging avisa, sem parar o programa
            return True
        if "credencial=" in msg or "token=" in msg:
            msg = self.PADRAO.sub(r"\1***", msg)
            record.msg, record.args = msg, ()
        if "://" in msg and "@" in msg:
            record.msg, record.args = self.CAMERA.sub(r"\1***@", msg), ()
        return True


def setup_logging(name: str):
    from app import config

    handler = logging.handlers.RotatingFileHandler(
        config.LOGS_DIR / name, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(SemCredencial())
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stdout and sys.stdout.isatty():
        root.addHandler(logging.StreamHandler())
    return config


def run_worker():
    config = setup_logging("vision-ia.log")
    import uvicorn

    from app.main import app

    from app import tls

    log = logging.getLogger("vms")
    ssl = tls.uvicorn_options()
    if ssl:
        tls.activate(config.PORT, ssl["ssl_certfile"])
    log.info("Vision IA %s iniciando em %s://%s:%s", config.VERSION, "https" if ssl else "http", config.HOST, config.PORT)
    server = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_config=None,
                                           access_log=False, timeout_graceful_shutdown=GRACEFUL_SHUTDOWN, **ssl))
    extra = _https_listener(app, log) if tls.mode() == "duplo" else None
    _watch_stop_file(server)
    _close_streams_on_exit(server)
    try:
        if extra:
            import asyncio

            asyncio.run(_serve_both(server, *extra))
        else:
            server.run()
    except KeyboardInterrupt:  # desligamento pedido (o uvicorn repete o sinal depois de encerrar)
        pass
    from app import atualizacao

    if atualizacao.restart_requested:  # reinício pedido pelo painel (atualização/reversão): o supervisor sobe de novo
        logging.getLogger("vms").info("reiniciando a pedido do painel")
        logging.shutdown()
        sys.exit(atualizacao.RESTART_CODE)


def _https_listener(app, log):
    """Segunda porta, com HTTPS, no mesmo processo (padrão desde a Etapa 7). Qualquer problema (porta ocupada,
    certificado ilegível) vira aviso no log e o servidor segue só com HTTP, como antes."""
    import uvicorn

    from app import config, tls

    try:
        cert, key = tls.files()
        tls.check_pair(cert, key)
        sock = tls.bind(config.HOST, config.HTTPS_PORT)
    except Exception as e:  # noqa: BLE001
        log.warning("HTTPS indisponível (porta %s): %s; seguindo só com HTTP", config.HTTPS_PORT, e)
        return None
    info = tls.activate(config.HTTPS_PORT, cert)
    log.info("HTTPS em https://%s:%s (certificado SHA-256 %s)", config.HOST, config.HTTPS_PORT, tls.pretty(info["sha256"]))
    server = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.HTTPS_PORT, log_config=None,
                                           access_log=False, lifespan="off", ssl_certfile=cert, ssl_keyfile=key,
                                           timeout_graceful_shutdown=GRACEFUL_SHUTDOWN))
    return server, sock


async def _serve_both(main, https, sock):
    """Sobe a porta principal (com o ciclo de vida do app) e, depois que ela está pronta, a porta HTTPS.
    Ao desligar, a porta HTTPS fecha primeiro, antes de o app encerrar câmeras e banco."""
    import asyncio

    log = logging.getLogger("vms")
    with main.capture_signals():
        main_task = asyncio.create_task(main._serve())
        while not main.started and not main_task.done():
            await asyncio.sleep(0.05)
        extra_task = None
        if main.started:
            async def run_https():
                try:
                    await https._serve(sockets=[sock])
                except (Exception, SystemExit) as e:  # noqa: BLE001 — a porta HTTPS nunca derruba a principal
                    log.error("porta HTTPS parou: %s", e)
            extra_task = asyncio.create_task(run_https())
        while not main_task.done():
            if main.should_exit:
                https.should_exit = True
            await asyncio.wait({main_task}, timeout=0.2)
        https.should_exit = True
        if extra_task:
            await extra_task
        await main_task
    sock.close()


STOP_FILE_ENV = "VISIONIA_ARQUIVO_PARAR"   # definido pelo Serviço do Windows (servico/ServicoVisionIA.cs)


def _close_streams_on_exit(server):
    """Assim que a parada começa (Ctrl+C, serviço, reinício pelo painel), encerra as atualizações em tempo real
    abertas: elas só terminariam quando o operador fechasse a tela."""
    import threading

    def watch():
        while not server.should_exit:
            time.sleep(0.2)
        from app import events
        events.bus.close()

    threading.Thread(target=watch, name="fechar-tempo-real", daemon=True).start()


def _stop_requested() -> bool:
    path = os.environ.get(STOP_FILE_ENV)
    return bool(path) and os.path.exists(path)


def _watch_stop_file(server):
    """Parada pedida pelo Serviço do Windows: fecha como num Ctrl+C (gravações, banco e IA encerrados em ordem)."""
    if not os.environ.get(STOP_FILE_ENV):
        return
    import threading

    def watch():
        while not server.should_exit:
            if _stop_requested():
                logging.getLogger("vms").info("parada pedida pelo serviço do Windows; encerrando em ordem")
                server.should_exit = True
                return
            time.sleep(0.5)

    threading.Thread(target=watch, name="parada-servico", daemon=True).start()


def _kill_leftovers(log):
    """Windows: encerra FFmpeg desta instalação que tenham sobrado de uma execução anterior."""
    if os.name != "nt":
        return
    folder = str(ROOT / "ffmpeg")
    script = ("Get-Process ffmpeg, ffprobe -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.Path -and $_.Path.StartsWith('{folder}', 'OrdinalIgnoreCase') }} | "
              "ForEach-Object { $_.Id; Stop-Process -Id $_.Id -Force }")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        n = len([x for x in r.stdout.split() if x.strip().isdigit()])
        if n:
            log.warning("encerrados %s processos do FFmpeg que tinham sobrado", n)
    except Exception as e:  # noqa: BLE001
        log.warning("não foi possível verificar processos antigos do FFmpeg: %s", e)


def restart_delay(failures: int) -> int:
    """Espera antes de subir o servidor de novo depois da falha número `failures` seguida.

    A primeira queda volta em 1 s (sem servidor não há gravação); quedas seguidas (o servidor cai logo ao
    subir) esperam 5, 10, 20... até 5 minutos, para não ficar num ciclo de reinícios."""
    return 1 if failures <= 1 else min(5 * 2 ** (failures - 2), 300)


# Na parada, quanto esperar os pedidos em andamento. A atualização em tempo real (eventos) e o ao vivo ficam abertos
# enquanto o operador estiver com a tela aberta: sem limite, a parada esperava até a estação fechar (o supervisor
# encerrava à força depois de 40 s, sem fechar câmeras e banco em ordem).
GRACEFUL_SHUTDOWN = 5

RESTART_CODE = 75            # igual a app.atualizacao.RESTART_CODE: "reinicie-me", não é falha
AUTO_ROLLBACK_CRASHES = 2    # quedas seguidas da versão recém-atualizada antes de voltar à anterior
CONFIRM_AFTER = 120


def auto_rollback(data_dir: Path, root: Path, code: int, uptime: float) -> str | None:
    """Se a versão recém-atualizada não consegue subir, devolve os arquivos da anterior. Devolve o aviso, ou None.

    Fica aqui (e não em app/) de propósito: o supervisor já está na memória e continua funcionando mesmo que a
    atualização tenha quebrado algum módulo do servidor. Só usa a biblioteca padrão.
    """
    if code in (0, RESTART_CODE):
        return None
    folder = data_dir / "atualizacoes"
    try:
        st = json.loads((folder / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if st.get("status") != "aplicada" or st.get("confirmada") or uptime > CONFIRM_AFTER + 60:
        return None
    st["falhas"] = int(st.get("falhas", 0)) + 1
    if st["falhas"] >= AUTO_ROLLBACK_CRASHES:
        snap = folder / str(st.get("snapshot", "")) / "anterior"
        if snap.is_dir():
            for rel in st.get("arquivos_alterados", []):
                src, dst = snap / rel, root / rel
                if src.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_name(dst.name + ".vupd-novo")
                    tmp.write_bytes(src.read_bytes())
                    os.replace(tmp, dst)
            for rel in st.get("arquivos_novos", []):
                (root / rel).unlink(missing_ok=True)
            st.update(status="revertida_automaticamente", revertida_em=time.time(), revertida_por="supervisor",
                      reinicio_pendente=True, avisada=False)
            msg = f"A versão {st.get('para')} não conseguiu iniciar; os arquivos da versão {st.get('de')} foram restaurados."
        else:
            msg = None
    else:
        msg = None
    tmp = folder / "estado.tmp"
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, folder / "estado.json")
    if msg:
        try:
            hist = json.loads((folder / "historico.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            hist = []
        hist.insert(0, {"ts": time.time(), "acao": "revertida automaticamente", "de": st.get("para"),
                        "para": st.get("de"), "por": "supervisor"})
        (folder / "historico.json").write_text(json.dumps(hist[:50], ensure_ascii=False, indent=1), encoding="utf-8")
    return msg


def run_supervisor(config_path: str | None):
    """Reinicia o servidor se ele encerrar com erro (o Agendador do Windows nem sempre faz isso)."""
    config = setup_logging("supervisor.log")
    from app.winjob import kill_on_close_job

    log = logging.getLogger("vms.supervisor")
    _kill_leftovers(log)
    assign = kill_on_close_job()  # o servidor é encerrado junto com o supervisor
    os.environ["VISIONIA_SUPERVISED"] = "1"   # o servidor sabe que "reiniciar" é atendido por este supervisor
    cmd = [sys.executable, str(ROOT / "vision_ia.py"), "--worker"]
    if config_path:
        cmd += ["--config", config_path]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    failures = 0
    while True:
        started = time.time()
        log.info("iniciando servidor")
        # A saída do servidor vai para um arquivo: erros de inicialização ficam registrados
        console = open(config.LOGS_DIR / "servidor-console.log", "ab")
        proc = subprocess.Popen(cmd, cwd=str(ROOT), creationflags=flags, stdout=console, stderr=subprocess.STDOUT)
        console.close()
        assign(proc)
        stop_at = None
        try:
            while True:
                try:
                    code = proc.wait(1)
                    break
                except subprocess.TimeoutExpired:
                    # Parada pedida pelo serviço: o servidor fecha sozinho; força só se demorar demais
                    if _stop_requested():
                        stop_at = stop_at or time.time()
                        if time.time() - stop_at > 40:
                            log.warning("o servidor não fechou em 40 s após o pedido de parada; encerrando")
                            proc.kill()
        except KeyboardInterrupt:
            proc.terminate()
            proc.wait(15)
            return
        if _stop_requested():
            log.info("parada pedida pelo serviço do Windows (servidor encerrou com código %s)", code)
            return
        if code == 0:
            log.info("servidor encerrado normalmente")
            return
        if code == RESTART_CODE:
            log.info("reinício pedido pelo servidor (atualização ou painel); subindo de novo")
            failures = 0
            continue
        uptime = time.time() - started
        try:
            aviso = auto_rollback(config.DATA_DIR, ROOT, code, uptime)
            if aviso:
                log.error(aviso)
                failures = 0
                continue
        except Exception:  # noqa: BLE001
            log.exception("reversão automática da atualização")
        failures = 1 if uptime > 300 else failures + 1
        delay = restart_delay(failures)
        log.error("servidor encerrou com código %s; reiniciando em %ss", code, delay)
        time.sleep(delay)


def main():
    parser = argparse.ArgumentParser(description="Vision IA")
    parser.add_argument("--config", help="arquivo de configuração (CHAVE=valor)")
    parser.add_argument("--worker", action="store_true", help="executa o servidor sem supervisor")
    parser.add_argument("--redefinir-senha", metavar="USUARIO",
                        help="gera uma senha temporária para o usuário (recuperação local, no servidor)")
    parser.add_argument("--backup", action="store_true", help="gera um backup agora (pasta data/backups)")
    parser.add_argument("--restaurar", metavar="ARQUIVO.zip", help="restaura um backup (com o serviço parado)")
    parser.add_argument("--codigo-instalacao", action="store_true",
                        help="mostra o código desta instalação (para pedir a licença)")
    args = parser.parse_args()
    if args.config:
        os.environ["VMS_CONFIG"] = args.config
    if args.redefinir_senha:
        from app import auth

        temp = auth.reset_password_cli(args.redefinir_senha)
        print(f"Senha temporária de {args.redefinir_senha}: {temp}")
        print("Ela vale para um acesso: o sistema pede uma senha nova logo depois. A verificação em duas etapas "
              "desse usuário foi desligada e as sessões abertas foram encerradas.")
        return
    if args.backup or args.restaurar or args.codigo_instalacao:
        if args.restaurar:
            from app import api_operacao

            print(api_operacao.restore(args.restaurar))
            return
        from app import db

        db.init()
        if args.codigo_instalacao:
            from app import licenca

            print(licenca.installation_id())
        if args.backup:
            from app import api_operacao

            r = api_operacao.make_backup("linha de comando")
            print(f"Backup criado: {api_operacao.BACKUP_DIR / r['name']} ({r['size'] // 1024} KB)")
        return
    if args.worker:
        run_worker()
    else:
        run_supervisor(args.config)


def _report_startup_error():
    """Grava o erro num arquivo quando o programa falha antes de configurar os logs."""
    import traceback

    cfg = None
    if "--config" in sys.argv:
        i = sys.argv.index("--config")
        cfg = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
    folder = Path(cfg).parent / "logs" if cfg else ROOT / "data" / "logs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "erro-inicializacao.log", "a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(sys.argv)}\n")
            traceback.print_exc(file=f)
    except OSError:
        pass
    traceback.print_exc()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        _report_startup_error()
        sys.exit(1)
