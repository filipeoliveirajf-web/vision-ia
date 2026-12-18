"""Segurança da Central (D7): verificação em duas etapas obrigatória e backups cifrados.

Verificação em duas etapas (TOTP, a mesma do servidor: ``app/protocolo/totp.py``)
    Administradores e usuários de somente leitura sempre precisam dela; operadores também, a não ser que o
    administrador desligue isso em Segurança. Quem ainda não cadastrou entra com a senha numa sessão que só serve
    para o cadastro (nenhuma tela da Central abre antes). O segredo fica cifrado no banco (AES-256-GCM, chave em
    ``certificados/segredos.key``, que vai no backup). Cada código vale uma vez; há 8 códigos de recuperação de uso
    único. O administrador pode zerar a verificação de alguém (perdeu o celular): a pessoa cadastra de novo.

Backup cifrado
    Um arquivo ``central-backup_AAAAMMDD_HHMMSS.vcbk`` com o banco inteiro (pg_dump), a pasta de certificados
    (autoridade certificadora, chave das credenciais de vídeo, chave dos segredos) e a configuração. Cifrado com a
    senha de backup (scrypt + AES-256-GCM em blocos; um bloco final marcado impede cortar o arquivo sem perceber):
    sem a senha, o arquivo não revela nada. A senha fica guardada cifrada na Central para os backups automáticos;
    quem restaura em outra máquina precisa dela. O teste de restauração decifra, confere o manifesto e restaura o
    banco num banco temporário, contando as linhas de cada tabela.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.protocolo import totp

from . import config

log = logging.getLogger("central.seguranca")

MAGICO = b"VCBK1\n"
BLOCO = 4 * 1024 * 1024
PADRAO_BACKUP = {"ativo": True, "hora": "02:30", "manter": 14, "pasta": ""}
PAPEIS_SEMPRE = ("admin", "leitura")


class ErroBackup(Exception):
    pass


# ---------------------------------------------------------------------- arquivo cifrado em blocos
def _chave_senha(senha: str, sal: bytes) -> bytes:
    return hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)


def cifrar_arquivo(origem: Path, destino: Path, senha: str) -> None:
    sal, base = os.urandom(16), os.urandom(8)
    aes = AESGCM(_chave_senha(senha, sal))
    with open(origem, "rb") as f, open(destino, "wb") as out:
        out.write(MAGICO + sal + base)
        n = 0
        bloco = f.read(BLOCO)
        while True:
            prox = f.read(BLOCO) if bloco else b""
            final = not prox
            aad = MAGICO + struct.pack(">I?", n, final)
            ct = aes.encrypt(base + struct.pack(">I", n), bloco, aad)
            out.write(struct.pack(">I", len(ct)) + ct)
            if final:
                break
            bloco, n = prox, n + 1


def decifrar_arquivo(origem: Path, destino: Path, senha: str) -> None:
    with open(origem, "rb") as f, open(destino, "wb") as out:
        cab = f.read(len(MAGICO) + 24)
        if cab[:len(MAGICO)] != MAGICO:
            raise ErroBackup("Arquivo não é um backup da Central")
        sal, base = cab[len(MAGICO):len(MAGICO) + 16], cab[len(MAGICO) + 16:]
        aes = AESGCM(_chave_senha(senha, sal))
        n = 0
        while True:
            tam = f.read(4)
            if len(tam) < 4:
                raise ErroBackup("Backup incompleto (arquivo cortado)")
            ct = f.read(struct.unpack(">I", tam)[0])
            final = None
            for marca in (False, True):
                try:
                    pt = aes.decrypt(base + struct.pack(">I", n), ct, MAGICO + struct.pack(">I?", n, marca))
                    final = marca
                    break
                except InvalidTag:
                    continue
            if final is None:
                raise ErroBackup("Senha do backup incorreta ou arquivo alterado" if n == 0
                                 else "Backup alterado ou corrompido")
            out.write(pt)
            if final:
                if f.read(1):
                    raise ErroBackup("Backup alterado (dados depois do fim)")
                return
            n += 1


# ---------------------------------------------------------------------- ferramentas do PostgreSQL
def _binario(nome: str) -> str:
    from .postgres_local import EXE, procurar_binarios

    pasta = procurar_binarios(config.ROOT, config.PG_BIN)
    if pasta and (Path(pasta) / f"{nome}{EXE}").exists():
        return str(Path(pasta) / f"{nome}{EXE}")
    achado = shutil.which(nome)
    if not achado:
        raise ErroBackup(f"{nome} não encontrado (vem com o PostgreSQL da Central)")
    return achado


def _conexao(dsn: str) -> tuple[str, dict]:
    """DSN sem a senha (que vai por variável de ambiente e não aparece na lista de processos)."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    d = conninfo_to_dict(dsn)
    env = dict(os.environ)
    senha = d.pop("password", None)
    if senha:
        env["PGPASSWORD"] = str(senha)
    return make_conninfo(**{k: str(v) for k, v in d.items()}), env


def _sem_janela() -> dict:
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def _rodar(args: list[str], env: dict, timeout: float = 3600) -> None:
    r = subprocess.run(args, env=env, capture_output=True, check=False, timeout=timeout, **_sem_janela())
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        raise ErroBackup(f"{Path(args[0]).stem}: {msg[-1] if msg else 'falhou'}")


def contar_tabelas(con) -> dict[str, int]:
    nomes = [r["relname"] if isinstance(r, dict) else r[0] for r in con.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition ORDER BY 1").fetchall()]
    out = {}
    for nome in nomes:
        r = con.execute(f'SELECT count(*) AS n FROM "{nome}"').fetchone()
        out[nome] = int(r["n"] if isinstance(r, dict) else r[0])
    return out


class Seguranca:
    def __init__(self, central):
        self.central = central
        self.banco = central.banco
        self.arquivo_chave = central.ac.pasta / "segredos.key"
        self._aes: AESGCM | None = None
        self._trava_backup = threading.Lock()
        self._em_andamento = False

    # ------------------------------------------------------------------ segredos guardados
    def _cifra(self) -> AESGCM:
        if self._aes is None:
            if not self.arquivo_chave.exists():
                self.arquivo_chave.write_bytes(secrets.token_bytes(32))
                with contextlib.suppress(OSError):
                    self.arquivo_chave.chmod(0o600)
            mestra = self.arquivo_chave.read_bytes()
            self._aes = AESGCM(HKDF(algorithm=SHA256(), length=32, salt=b"vision-ia-central",
                                    info=b"segredos").derive(mestra))
        return self._aes

    def cifrar(self, texto: str) -> str:
        nonce = os.urandom(12)
        return "c1." + (nonce + self._cifra().encrypt(nonce, texto.encode(), b"central")).hex()

    def decifrar(self, valor: str) -> str:
        if not valor or not valor.startswith("c1."):
            return ""
        blob = bytes.fromhex(valor[3:])
        return self._cifra().decrypt(blob[:12], blob[12:], b"central").decode()

    # ------------------------------------------------------------------ política
    def politica(self) -> dict:
        try:
            p = json.loads(self.central.config("seguranca", "{}"))
        except ValueError:
            p = {}
        return {"mfa_operadores": bool(p.get("mfa_operadores", True))}

    def salvar_politica(self, mfa_operadores: bool) -> dict:
        self.central.set_config("seguranca", json.dumps({"mfa_operadores": bool(mfa_operadores)}))
        return self.politica()

    def exige(self, papel: str) -> bool:
        return papel in PAPEIS_SEMPRE or (papel == "operador" and self.politica()["mfa_operadores"])

    # ------------------------------------------------------------------ verificação em duas etapas
    def iniciar_cadastro(self, uid: int, usuario: str) -> dict:
        segredo = totp.novo_segredo()
        self.banco.executar("UPDATE usuarios SET mfa_segredo = %s, mfa_ativo = FALSE, mfa_recuperacao = '{}' "
                            "WHERE id = %s", (self.cifrar(segredo), uid))
        uri = totp.uri(segredo, usuario, f"Vision IA Central ({self.central.nome()})"[:60])
        return {"segredo": segredo, "uri": uri, "qr_svg": totp.qr_svg(uri)}

    def ativar(self, uid: int, codigo: str) -> list[str]:
        r = self.banco.um("SELECT mfa_segredo, mfa_ativo FROM usuarios WHERE id = %s", (uid,))
        if not r or not r["mfa_segredo"]:
            raise ValueError("Comece o cadastro de novo")
        if r["mfa_ativo"]:
            raise ValueError("A verificação em duas etapas já está ativa")
        passo = totp.passo(codigo, self.decifrar(r["mfa_segredo"]))
        if passo is None:
            raise ValueError("Código incorreto: confira o horário do celular e digite o código atual")
        codigos = totp.codigos_recuperacao()
        self.banco.executar("UPDATE usuarios SET mfa_ativo = TRUE, mfa_passo = %s, mfa_recuperacao = %s "
                            "WHERE id = %s", (passo, [totp.hash_recuperacao(c) for c in codigos], uid))
        return codigos

    def conferir(self, uid: int, codigo: str) -> str | None:
        """'codigo' ou 'recuperacao' quando vale (e gasta o código), None quando não vale."""
        codigo = (codigo or "").strip()
        with self.banco.conexao() as c:
            r = c.execute("SELECT mfa_segredo, mfa_ativo, mfa_passo, mfa_recuperacao FROM usuarios "
                          "WHERE id = %s FOR UPDATE", (uid,)).fetchone()
            if not r or not r["mfa_ativo"]:
                return None
            if re.fullmatch(r"\d{3}\s?\d{3}", codigo):
                passo = totp.passo(codigo, self.decifrar(r["mfa_segredo"]))
                if passo is None or passo <= (r["mfa_passo"] or 0):   # o mesmo código não vale duas vezes
                    return None
                c.execute("UPDATE usuarios SET mfa_passo = %s WHERE id = %s", (passo, uid))
                return "codigo"
            h = totp.hash_recuperacao(codigo)
            if h in (r["mfa_recuperacao"] or []):
                c.execute("UPDATE usuarios SET mfa_recuperacao = array_remove(mfa_recuperacao, %s) WHERE id = %s",
                          (h, uid))
                return "recuperacao"
            return None

    def zerar(self, uid: int) -> None:
        self.banco.executar("UPDATE usuarios SET mfa_segredo = NULL, mfa_ativo = FALSE, mfa_passo = 0, "
                            "mfa_recuperacao = '{}' WHERE id = %s", (uid,))
        self.banco.executar("DELETE FROM sessoes WHERE usuario_id = %s", (uid,))

    def restantes(self, uid: int) -> int:
        r = self.banco.um("SELECT cardinality(mfa_recuperacao) AS n FROM usuarios WHERE id = %s", (uid,))
        return int(r["n"] or 0) if r else 0

    # ------------------------------------------------------------------ configuração do backup
    def config_backup(self) -> dict:
        try:
            cfg = {**PADRAO_BACKUP, **json.loads(self.central.config("backup", "{}"))}
        except ValueError:
            cfg = dict(PADRAO_BACKUP)
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(cfg.get("hora", ""))):
            cfg["hora"] = PADRAO_BACKUP["hora"]
        cfg["manter"] = max(1, min(365, int(cfg.get("manter") or 14)))
        return cfg

    def pasta_backup(self) -> Path:
        return Path(self.config_backup().get("pasta") or config.DIR / "backups")

    def senha_backup(self) -> str | None:
        enc = self.config_backup().get("senha_cifrada")
        if not enc:
            return None
        try:
            return self.decifrar(enc) or None
        except (InvalidTag, ValueError):
            log.warning("senha do backup ilegível (chave dos segredos trocada?)")
            return None

    def salvar_config_backup(self, ativo: bool, hora: str, manter: int, pasta: str, senha: str | None) -> dict:
        cfg = self.config_backup()
        pasta = (pasta or "").strip()
        if pasta:
            p = Path(pasta)
            if not p.is_absolute():
                raise ValueError("Informe o caminho completo da pasta (ex.: D:\\Backups\\Central)")
            try:
                p.mkdir(parents=True, exist_ok=True)
                teste = p / ".teste-escrita"
                teste.write_bytes(b"ok")
                teste.unlink()
            except OSError as e:
                raise ValueError(f"Não consegui gravar na pasta {pasta}: {e.strerror or e}") from None
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora or ""):
            raise ValueError("Horário inválido (use HH:MM)")
        cfg.update({"ativo": bool(ativo), "hora": hora, "manter": max(1, min(365, int(manter))), "pasta": pasta})
        if senha is not None:
            if len(senha) < 12:
                raise ValueError("A senha do backup precisa de pelo menos 12 caracteres")
            cfg["senha_cifrada"] = self.cifrar(senha)
        self.central.set_config("backup", json.dumps(cfg))
        return self.situacao_backup()

    def situacao_backup(self) -> dict:
        cfg = self.config_backup()
        try:
            ultimo = json.loads(self.central.config("backup_ultimo", "{}"))
        except ValueError:
            ultimo = {}
        try:
            teste = json.loads(self.central.config("backup_teste", "{}"))
        except ValueError:
            teste = {}
        problema = None
        if not cfg.get("senha_cifrada"):
            problema = "Defina a senha do backup: sem ela a Central não faz backup."
        elif not cfg["ativo"]:
            problema = "O backup automático está desligado."
        elif not ultimo:
            problema = "Nenhum backup feito ainda."
        elif not ultimo.get("ok"):
            problema = f"O último backup falhou: {ultimo.get('erro', 'erro desconhecido')}"
        elif time.time() - ultimo.get("ts", 0) > 36 * 3600:
            problema = f"O último backup tem {int((time.time() - ultimo['ts']) / 3600)} horas."
        return {"ativo": cfg["ativo"], "hora": cfg["hora"], "manter": cfg["manter"], "pasta": cfg.get("pasta", ""),
                "pasta_efetiva": str(self.pasta_backup()), "senha_definida": bool(cfg.get("senha_cifrada")),
                "ultimo": ultimo, "teste": teste, "problema": problema, "em_andamento": self._em_andamento,
                "arquivos": self.arquivos()}

    def arquivos(self) -> list[dict]:
        pasta = self.pasta_backup()
        if not pasta.is_dir():
            return []
        return [{"nome": f.name, "tamanho": f.stat().st_size, "ts": f.stat().st_mtime}
                for f in sorted(pasta.glob("central-backup_*.vcbk"), reverse=True)]

    def arquivo(self, nome: str) -> Path:
        if not re.fullmatch(r"central-backup_\d{8}_\d{6}\.vcbk", nome or ""):
            raise ValueError("Nome de backup inválido")
        p = self.pasta_backup() / nome
        if not p.is_file():
            raise FileNotFoundError(nome)
        return p

    # ------------------------------------------------------------------ fazer o backup
    def fazer_backup(self, nota: str = "") -> dict:
        senha = self.senha_backup()
        if not senha:
            raise ErroBackup("Defina a senha do backup em Segurança")
        if not self._trava_backup.acquire(blocking=False):
            raise ErroBackup("Já há um backup em andamento")
        self._em_andamento = True
        inicio = time.time()
        try:
            r = self._fazer(senha, nota)
            r.update(ok=True, ts=time.time(), duracao_s=round(time.time() - inicio, 1), nota=nota)
            self.central.set_config("backup_ultimo", json.dumps(r))
            self.central.operacao("Central", "backup da Central", r["nome"], {"tamanho": r["tamanho"], "nota": nota})
            return r
        except Exception as e:
            erro = str(e) if isinstance(e, (ErroBackup, OSError)) else f"{type(e).__name__}: {e}"
            self.central.set_config("backup_ultimo", json.dumps({"ok": False, "ts": time.time(), "erro": erro[:300]}))
            log.exception("backup da Central")
            raise ErroBackup(erro) from None
        finally:
            self._em_andamento = False
            self._trava_backup.release()

    def _fazer(self, senha: str, nota: str) -> dict:
        pasta = self.pasta_backup()
        pasta.mkdir(parents=True, exist_ok=True)
        nome = f"central-backup_{dt.datetime.now():%Y%m%d_%H%M%S}.vcbk"  # noqa: DTZ005 — hora local no nome
        destino = pasta / nome
        with tempfile.TemporaryDirectory(dir=pasta, prefix=".backup-") as tmp:
            tmp = Path(tmp)
            dsn, env = _conexao(self.banco.dsn)
            _rodar([_binario("pg_dump"), "--format=custom", "--no-owner", "--no-privileges",
                    "--file", str(tmp / "banco.dump"), "--dbname", dsn], env)
            with self.banco.conexao() as c:
                tabelas = contar_tabelas(c)
            certificados = sorted(f.name for f in self.central.ac.pasta.iterdir() if f.is_file())
            manifesto = {"produto": "central", "versao": config.VERSAO, "criado": time.time(), "nota": nota,
                         "central": self.central.nome(), "schema": self.banco.versao_schema(),
                         "tabelas": tabelas, "certificados": certificados}
            plano = tmp / "backup.zip"
            with zipfile.ZipFile(plano, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(tmp / "banco.dump", "banco.dump")
                for n in certificados:
                    z.write(self.central.ac.pasta / n, f"certificados/{n}")
                if config.ARQUIVO.is_file():
                    z.write(config.ARQUIVO, "central.env")
                z.writestr("backup.json", json.dumps(manifesto, ensure_ascii=False))
            parcial = pasta / f".{nome}.parcial"
            cifrar_arquivo(plano, parcial, senha)
            os.replace(parcial, destino)
        manter = self.config_backup()["manter"]
        for velho in sorted(pasta.glob("central-backup_*.vcbk"))[:-manter]:
            velho.unlink(missing_ok=True)
        return {"nome": nome, "tamanho": destino.stat().st_size, "tabelas": len(tabelas)}

    # ------------------------------------------------------------------ teste de restauração
    def testar(self, nome: str, senha: str | None = None) -> dict:
        """Decifra, confere o manifesto e restaura o banco num banco temporário (contando as linhas)."""
        arquivo = self.arquivo(nome)
        senha = senha or self.senha_backup()
        if not senha:
            raise ErroBackup("Informe a senha do backup")
        etapas: list[dict] = []
        r = {"nome": nome, "ok": False, "ts": time.time(), "etapas": etapas}
        temp_db = f"visionia_teste_{secrets.token_hex(4)}"
        with tempfile.TemporaryDirectory(dir=arquivo.parent, prefix=".teste-") as tmp:
            tmp = Path(tmp)
            try:
                decifrar_arquivo(arquivo, tmp / "backup.zip", senha)
                etapas.append({"etapa": "decifrar", "ok": True})
                with zipfile.ZipFile(tmp / "backup.zip") as z:
                    man = json.loads(z.read("backup.json"))
                    faltam = [n for n in man.get("certificados", []) if f"certificados/{n}" not in z.namelist()]
                    etapas.append({"etapa": "manifesto", "ok": not faltam and man.get("produto") == "central",
                                   "detalhe": f"versão {man.get('versao')}, {len(man.get('tabelas', {}))} tabelas"
                                   + (f"; faltam {', '.join(faltam)}" if faltam else "")})
                    z.extract("banco.dump", tmp)
                _, env = _conexao(self.banco.dsn)
                import psycopg
                from psycopg.conninfo import conninfo_to_dict, make_conninfo

                base = conninfo_to_dict(self.banco.dsn)
                adm = make_conninfo(**{**{k: str(v) for k, v in base.items()}, "dbname": "postgres"})
                with psycopg.connect(adm, autocommit=True, connect_timeout=10) as c:
                    c.execute(f'CREATE DATABASE "{temp_db}" TEMPLATE template0')
                try:
                    alvo, _ = _conexao(make_conninfo(**{**{k: str(v) for k, v in base.items()}, "dbname": temp_db}))
                    _rodar([_binario("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error",
                            "--dbname", alvo, str(tmp / "banco.dump")], env)
                    etapas.append({"etapa": "restaurar o banco", "ok": True})
                    with psycopg.connect(make_conninfo(**{**{k: str(v) for k, v in base.items()},
                                                          "dbname": temp_db}), connect_timeout=10) as c:
                        contagem = contar_tabelas(c)
                    diferentes = {t: (n, contagem.get(t)) for t, n in man.get("tabelas", {}).items()
                                  if contagem.get(t) != n}
                    etapas.append({"etapa": "conferir as tabelas", "ok": not diferentes,
                                   "detalhe": f"{sum(contagem.values())} linhas em {len(contagem)} tabelas"
                                   + (f"; diferentes: {diferentes}" if diferentes else "")})
                finally:
                    with psycopg.connect(adm, autocommit=True, connect_timeout=10) as c:
                        c.execute(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)')
            except (ErroBackup, OSError, zipfile.BadZipFile, KeyError, ValueError) as e:
                etapas.append({"etapa": "erro", "ok": False, "detalhe": str(e)})
            except Exception as e:  # noqa: BLE001 — falha do banco de teste: aparece no relatório
                etapas.append({"etapa": "erro", "ok": False, "detalhe": f"{type(e).__name__}: {e}"[:300]})
        r["ok"] = bool(etapas) and all(e["ok"] for e in etapas)
        self.central.set_config("backup_teste", json.dumps(r))
        self.central.operacao("Central", "teste de restauração do backup", nome, {"ok": r["ok"]})
        return r

    # ------------------------------------------------------------------ agenda
    def vigiar(self, agora: dt.datetime | None = None) -> None:
        cfg = self.config_backup()
        if not cfg["ativo"] or not cfg.get("senha_cifrada") or self._em_andamento:
            return
        agora = agora or dt.datetime.now()  # noqa: DTZ005 — horário do backup é o local
        h, m = (int(x) for x in cfg["hora"].split(":"))
        alvo = agora.replace(hour=h, minute=m, second=0, microsecond=0)
        if agora < alvo:
            alvo -= dt.timedelta(days=1)
        try:
            ultimo = json.loads(self.central.config("backup_ultimo", "{}"))
        except ValueError:
            ultimo = {}
        if ultimo.get("ts", 0) >= alvo.timestamp():
            return
        if not ultimo.get("ok", True) and time.time() - ultimo.get("ts", 0) < 3600:
            return   # falhou há pouco: tenta de novo em uma hora
        threading.Thread(target=self._automatico, name="central-backup", daemon=True).start()

    def _automatico(self) -> None:
        with contextlib.suppress(ErroBackup):
            self.fazer_backup("automático")


# ---------------------------------------------------------------------- restauração (console)
def restaurar(arquivo: Path, senha: str, dsn: str, pasta_certificados: Path) -> dict:
    """Restaura um backup sobre a Central parada: banco (apagado e recriado) e pasta de certificados.

    A pasta de certificados atual é guardada ao lado (``certificados.antes-AAAAMMDD_HHMMSS``)."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    with tempfile.TemporaryDirectory(prefix="vision-ia-restaurar-") as tmp:
        tmp = Path(tmp)
        decifrar_arquivo(arquivo, tmp / "backup.zip", senha)
        with zipfile.ZipFile(tmp / "backup.zip") as z:
            man = json.loads(z.read("backup.json"))
            if man.get("produto") != "central":
                raise ErroBackup("O arquivo não é um backup da Central")
            z.extractall(tmp / "x")
        base = {k: str(v) for k, v in conninfo_to_dict(dsn).items()}
        nome_db = base.get("dbname", "visionia_central")
        adm = make_conninfo(**{**base, "dbname": "postgres"})
        with psycopg.connect(adm, autocommit=True, connect_timeout=10) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{nome_db}" WITH (FORCE)')
            c.execute(f'CREATE DATABASE "{nome_db}" ENCODING \'UTF8\' TEMPLATE template0')
        alvo, env = _conexao(dsn)
        _rodar([_binario("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error",
                "--dbname", alvo, str(tmp / "x" / "banco.dump")], env)
        if pasta_certificados.exists():
            agora = dt.datetime.now()  # noqa: DTZ005
            guardada = pasta_certificados.with_name(f"certificados.antes-{agora:%Y%m%d_%H%M%S}")
            shutil.move(str(pasta_certificados), guardada)
        shutil.copytree(tmp / "x" / "certificados", pasta_certificados)
        if (tmp / "x" / "central.env").is_file():
            shutil.copy2(tmp / "x" / "central.env", pasta_certificados.parent / "central.env.do-backup")
    return man

