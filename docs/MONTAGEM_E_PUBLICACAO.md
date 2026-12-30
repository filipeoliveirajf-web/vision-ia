# Montar e publicar os instaladores (fornecedor)

Guia interno: não vai junto no instalador. Para instalar o sistema, veja [INSTALACAO.md](INSTALACAO.md); para emitir licenças, [LICENCIAMENTO_FORNECEDOR.md](LICENCIAMENTO_FORNECEDOR.md).

## Montar os instaladores (versões fixas)

```bash
sudo apt install nsis unzip osslsigncode mono-mcs libmono-system-windows-forms4.0-cil   # makensis, assinatura e compilador C#
python3.13 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.lock
./installer/build_windows.sh        # dist/VisionIA-Servidor-Setup-<versão>.exe e VisionIA-Cliente-Setup-<versão>.exe
./installer/build_central.sh        # dist/VisionIA-Central-Setup-<versão>.exe (Central de Infraestrutura)
./installer/build_gerador.sh        # Gerador de Licenças (uso do fornecedor)
```

Tudo o que entra no instalador tem versão exata e hash conferido; se a origem trocar um arquivo, a montagem para:

| O quê | Onde fica a versão |
|---|---|
| Bibliotecas Python (Windows) | `installer/requirements-windows.lock` (as mesmas versões de `requirements-dev.lock`, usadas nos testes) |
| Bibliotecas Python da Central (Windows) | `installer/requirements-central.lock` (mesmas versões testadas) |
| PostgreSQL 17 para Windows (Central; binários oficiais da EDB) | `installer/versoes.env` (`PG_*`; o fluxo *PostgreSQL para Windows (conferir versão)* da CI procura e mostra a versão e o hash) |
| Bibliotecas Python (Linux/Docker) | `requirements.lock` |
| Python 3.13 embutido, FFmpeg 8.1.4, runtime do Visual C++, WebView2 SDK, .NET (referências) | `installer/versoes.env` |
| Modelos de IA | `scripts/baixar_modelos.sh` (hash de cada modelo) |
| Imagem base do Docker | `Dockerfile` (digest da imagem `python:3.13.17-slim`) |

Para atualizar as bibliotecas: editar `requirements*.txt` (as fontes) e rodar `scripts/atualizar_versoes.sh` (mantém
as versões atuais e só resolve o que mudou) ou `scripts/atualizar_versoes.sh --novas` (procura versões novas); depois,
rodar todos os testes. A CI confere que as listas batem com as fontes (`--conferir`). O instalador do WebView2
Runtime (da Microsoft) é o único item sem versão fixa: a Microsoft só publica o mais recente; o hash do que foi
incluído fica no `MANIFESTO.txt`.

A CI (`.github/workflows/windows-installer.yml`) monta tudo a cada envio, publica `SHA256SUMS.txt` e os manifestos
junto dos instaladores e testa num Windows de verdade: instala a 1.2.0, cadastra e grava, atualiza por cima com a
versão nova e confere dados, gravações e o hash de cada arquivo instalado; depois testa gravação, analíticos, placas,
processo de IA, parada do serviço, Cliente, janela própria, HTTPS e desinstalação. Num segundo Windows, instala a
Central, faz o primeiro acesso, registra um servidor instalado na mesma máquina, reinicia o serviço (parada
controlada do banco), redefine a senha pelo console, atualiza por cima conferindo que banco e certificados ficam e
desinstala.

## Publicar uma versão (Release do GitHub)

Depois de uma execução do *Instalador Windows* que passou inteira na branch `main`: **Actions > Publicar versão > Run
workflow**, com o número dessa execução (o número na URL dela). O workflow (`.github/workflows/publicar-versao.yml`):

- confere que a execução é do *Instalador Windows*, da `main`, e que passou em tudo, inclusive nos testes do Windows;
- publica **os mesmos arquivos testados** nessa execução: nada é montado de novo;
- cria a etiqueta `v<versão>` (de `app/config.py`) no commit testado e recusa publicar uma versão que já existe;
- anexa os instaladores do Servidor e do Cliente, os manifestos e o `SHA256SUMS.txt`;
- copia nas notas a seção da versão em `docs/NOTAS_DA_VERSAO.md`, com os hashes e um aviso se os instaladores
  estiverem sem assinatura de código.

Marcando **rascunho**, o workflow só prepara a versão: os mesmos arquivos ficam em *Releases* como rascunho, visível
apenas para quem administra o repositório, sem etiqueta e sem aparecer ao público. Serve para baixar e conferir os
instaladores antes de publicar. Rodar de novo sem marcar substitui o rascunho pela versão publicada.

Publique a execução do **commit mais recente da `main`** sempre que algum arquivo de `.github/workflows` tiver mudado
depois dela: o GitHub recusa (erro 403, "Resource not accessible by integration") criar a versão num commit cujos
workflows são diferentes dos da `main`. Mudanças só em código ou documentação não causam isso.

O Gerador de Licenças não entra na versão publicada (o repositório é público e ele é de uso do fornecedor): fica só
nos artefatos da execução, para quem tem acesso ao repositório.

## Assinatura de código (Authenticode)

Sem assinatura, o Windows mostra "editor desconhecido" ao abrir os instaladores, e alguns antivírus desconfiam deles.
Com o certificado de assinatura de código da empresa (`.pfx`, emitido por uma autoridade como DigiCert ou Sectigo,
de preferência do tipo EV), a montagem assina:

- os programas do Vision IA: Cliente, Serviço do Windows e Gerador de Licenças;
- os instaladores e o desinstalador de cada um.

Os programas de terceiros (Python, FFmpeg) não são assinados por nós. No FFmpeg, a montagem só troca uma importação das
DLLs (`installer/windows_antigo.py`) e acrescenta o nome mostrado no Gerenciador de Tarefas
(`installer/nome_no_windows.py`).

```bash
export VMS_ASSINATURA_PFX=/caminho/certificado.pfx VMS_ASSINATURA_SENHA='...'
export VMS_ASSINATURA_OBRIGATORIA=1     # versão para clientes: para a montagem se faltar o certificado
./installer/build_windows.sh
```

Cada assinatura leva carimbo de tempo (DigiCert, ou o servidor em `VMS_ASSINATURA_CARIMBO`), então continua válida
depois que o certificado vencer.

**Na CI:** cadastre em *Settings → Secrets and variables → Actions* dois segredos:

- `ASSINATURA_PFX_BASE64`: o `.pfx` em base64, gerado com `base64 -w0 certificado.pfx`;
- `ASSINATURA_SENHA`: a senha do `.pfx`.

Sem eles, os instaladores saem sem assinatura e a CI avisa. A cada envio, a CI testa o caminho inteiro com um
certificado temporário, numa cópia que não é publicada: assina um instalador pequeno, instala no Windows e confere a
assinatura do instalador e do desinstalador.

A chave do certificado **nunca** vai para o repositório. `installer/assinar.sh` só lê o caminho e a senha das
variáveis acima.
