"""Vision IA — Central de Infraestrutura.

    python -m central              sobe a Central (HTTPS da interface + canal gRPC dos servidores)
    python -m central --migrar     só aplica as migrações do banco e sai
    python -m central --senha-admin  gera uma senha nova para o usuário admin e mostra na tela
"""
from __future__ import annotations

import argparse
import contextlib
import logging
import logging.handlers
import os
import secrets
import signal
import sys
import threading

from . import config

PRAZO_PARADA_WEB = 5  # segundos para as conexões web abertas terminarem quando a Central para


def _logs() -> None:
    config.garantir_pastas()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    arq = logging.handlers.RotatingFileHandler(config.DIR / "logs" / "central.log", maxBytes=5_000_000, backupCount=5,
                                               encoding="utf-8")
    arq.setFormatter(fmt)
    raiz.addHandler(arq)
    tela = logging.StreamHandler()
    tela.setFormatter(fmt)
    raiz.addHandler(tela)


_pg_local = None


def _dsn() -> str:
    """Banco informado na configuração ou o PostgreSQL próprio da Central (criado e iniciado aqui)."""
    global _pg_local
    if config.BANCO:
        return config.BANCO
    from .postgres_local import PostgresLocal, procurar_binarios

    binarios = procurar_binarios(config.ROOT, config.PG_BIN)
    if not binarios:
        raise SystemExit("Banco da Central não configurado: informe VISIONIA_CENTRAL_BANCO em "
                         f"{config.ARQUIVO} ou instale o PostgreSQL da Central (pasta pgsql)")
    _pg_local = PostgresLocal(binarios, config.PG_DADOS, config.DIR, config.PG_PORTA)
    return _pg_local.subir()


def parar_banco_local(so_se_iniciado_aqui: bool = False) -> None:
    """Para o PostgreSQL próprio. Nos comandos avulsos (--migrar, --senha-admin) só para o que eles mesmos subiram:
    com o serviço rodando, o banco é dele e continua no ar."""
    if _pg_local is not None and (_pg_local.iniciado_aqui or not so_se_iniciado_aqui):
        _pg_local.parar()


def montar():
    from .ac import Autoridade
    from .banco import Banco
    from .nucleo import Central

    banco = Banco(_dsn())
    banco.migrar()
    central = Central(banco, Autoridade(config.DIR / "certificados"))
    central.ac.garantir([central.endereco_publico()])
    return central


def _restaurar(arquivo: str) -> int:
    """Restaura um backup cifrado sobre esta Central (banco e certificados). A Central precisa estar parada."""
    import getpass
    import socket
    from pathlib import Path

    from .seguranca import ErroBackup, restaurar

    caminho = Path(arquivo.strip('"'))
    if not caminho.is_file():
        print(f"Arquivo não encontrado: {caminho}")
        return 1
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", config.PORTA_WEB), timeout=2):
        print("A Central está rodando: pare o serviço \"Vision IA Central\" antes de restaurar.")
        return 1
    senha = os.environ.get("VISIONIA_CENTRAL_SENHA_BACKUP") or getpass.getpass("Senha do backup: ")
    try:
        man = restaurar(caminho, senha, _dsn(), config.DIR / "certificados")
    except ErroBackup as e:
        print(f"Não restaurado: {e}")
        return 1
    finally:
        parar_banco_local(so_se_iniciado_aqui=True)
    logging.getLogger("central").warning("backup restaurado: %s (Central %s, versão %s)", caminho.name,
                                         man.get("central"), man.get("versao"))
    print(f"Backup restaurado: Central \"{man.get('central')}\", versão {man.get('versao')}, "
          f"{sum(man.get('tabelas', {}).values())} linhas. Inicie o serviço.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="central")
    ap.add_argument("--migrar", action="store_true")
    ap.add_argument("--senha-admin", action="store_true")
    ap.add_argument("--restaurar-backup", metavar="ARQUIVO", help="restaura um backup cifrado (com a Central parada)")
    args = ap.parse_args(argv)
    _logs()
    log = logging.getLogger("central")
    if args.restaurar_backup:
        return _restaurar(args.restaurar_backup)
    central = montar()

    if args.migrar:
        print(f"banco na versão {central.banco.versao_schema()}")
        central.banco.fechar()
        parar_banco_local(so_se_iniciado_aqui=True)
        return 0
    if args.senha_admin:
        from .web import hash_senha

        senha = secrets.token_urlsafe(12)
        # zera também a verificação em duas etapas: é o caminho de quem perdeu a senha E o celular
        if not central.banco.executar("UPDATE usuarios SET senha = %s, ativo = TRUE, trocar_senha = TRUE, "
                                      "mfa_ativo = FALSE, mfa_segredo = NULL, mfa_passo = 0, mfa_recuperacao = '{}' "
                                      "WHERE usuario = 'admin'", (hash_senha(senha),)):
            print("usuário admin não existe")
            return 1
        central.operacao("console", "senha do admin redefinida pelo console", "admin")
        print(f"Nova senha do usuário admin: {senha}")
        central.banco.fechar()
        parar_banco_local(so_se_iniciado_aqui=True)
        return 0

    import uvicorn

    from . import canal
    from .nucleo import iniciar_lacos
    from .web import criar_app, garantir_admin

    senha = garantir_admin(central)
    if senha:
        (config.DIR / "senha-inicial.txt").write_text(
            f"Usuário: admin\r\nSenha: {senha}\r\n\r\nTroque a senha no primeiro acesso e apague este arquivo.\r\n",
            encoding="utf-8")
        log.warning("administrador criado: a senha inicial está em %s", config.DIR / "senha-inicial.txt")

    central.fechar_conexoes_abertas("Central reiniciada")  # períodos deixados abertos pela execução anterior
    parar = threading.Event()
    grpc_srv, porta = canal.iniciar(central, config.OUVIR, config.PORTA_GRPC)
    log.info("canal dos servidores (gRPC com mTLS) na porta %d, até %d servidores conectados", porta,
             config.MAX_SERVIDORES)
    iniciar_lacos(central, parar)

    app = criar_app(central)
    servidor = uvicorn.Server(uvicorn.Config(
        app, host=config.OUVIR, port=config.PORTA_WEB, log_level="warning", access_log=False,
        # Uma conexão do navegador ou do Cliente que caiu sem avisar (comum no Windows) não pode
        # prender a parada: depois deste prazo as que sobraram são encerradas.
        timeout_graceful_shutdown=PRAZO_PARADA_WEB,
        ssl_certfile=str(central.ac.cert_file), ssl_keyfile=str(central.ac.key_file)))

    def sair(*_):
        parar.set()
        servidor.should_exit = True

    signal.signal(signal.SIGTERM, sair)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, sair)
    if config.ARQUIVO_PARAR:
        # Serviço do Windows: pede a parada criando este arquivo (e espera o banco fechar antes de encerrar)
        from pathlib import Path

        def vigiar_parada():
            while not parar.wait(1):
                if Path(config.ARQUIVO_PARAR).exists():
                    log.info("parada pedida pelo serviço do Windows")
                    sair()
                    return

        threading.Thread(target=vigiar_parada, name="parada", daemon=True).start()
    log.info("Central de Infraestrutura %s em https://%s:%d", config.VERSAO, central.endereco_publico(), config.PORTA_WEB)
    try:
        servidor.run()
    finally:
        log.info("servidor web parado; fechando o canal dos servidores e o banco")
        parar.set()
        grpc_srv.stop(5).wait(6)
        central.banco.fechar()
        parar_banco_local()
        log.info("Central parada")
    return 0


if __name__ == "__main__":
    sys.exit(main())
