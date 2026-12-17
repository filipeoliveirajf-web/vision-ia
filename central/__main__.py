"""Vision IA — Central de Infraestrutura.

    python -m central              sobe a Central (HTTPS da interface + canal gRPC dos servidores)
    python -m central --migrar     só aplica as migrações do banco e sai
    python -m central --senha-admin  gera uma senha nova para o usuário admin e mostra na tela
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import secrets
import signal
import sys
import threading

from . import config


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


def montar():
    from .ac import Autoridade
    from .banco import Banco
    from .nucleo import Central

    banco = Banco(config.BANCO)
    banco.migrar()
    central = Central(banco, Autoridade(config.DIR / "certificados"))
    central.ac.garantir([central.endereco_publico()])
    return central


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="central")
    ap.add_argument("--migrar", action="store_true")
    ap.add_argument("--senha-admin", action="store_true")
    args = ap.parse_args(argv)
    _logs()
    log = logging.getLogger("central")
    central = montar()

    if args.migrar:
        print(f"banco na versão {central.banco.versao_schema()}")
        return 0
    if args.senha_admin:
        from .web import hash_senha

        senha = secrets.token_urlsafe(12)
        if not central.banco.executar("UPDATE usuarios SET senha = %s, ativo = TRUE, trocar_senha = TRUE "
                                      "WHERE usuario = 'admin'", (hash_senha(senha),)):
            print("usuário admin não existe")
            return 1
        central.operacao("console", "senha do admin redefinida pelo console", "admin")
        print(f"Nova senha do usuário admin: {senha}")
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

    parar = threading.Event()
    grpc_srv, porta = canal.iniciar(central, config.OUVIR, config.PORTA_GRPC)
    log.info("canal dos servidores (gRPC com mTLS) na porta %d", porta)
    iniciar_lacos(central, parar)

    app = criar_app(central)
    servidor = uvicorn.Server(uvicorn.Config(
        app, host=config.OUVIR, port=config.PORTA_WEB, log_level="warning", access_log=False,
        ssl_certfile=str(central.ac.cert_file), ssl_keyfile=str(central.ac.key_file)))

    def sair(*_):
        parar.set()
        servidor.should_exit = True

    signal.signal(signal.SIGTERM, sair)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, sair)
    log.info("Central de Infraestrutura %s em https://%s:%d", config.VERSAO, central.endereco_publico(), config.PORTA_WEB)
    try:
        servidor.run()
    finally:
        parar.set()
        grpc_srv.stop(5).wait(6)
        central.banco.fechar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
