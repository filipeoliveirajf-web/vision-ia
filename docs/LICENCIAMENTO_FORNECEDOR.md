# Licenciamento (uso do fornecedor)

As licenças são arquivos `.vlic` assinados com **Ed25519**. O servidor do cliente tem só a chave
**pública** (`app/licenca_publica.pem`) e confere a assinatura sem internet. Quem tem a chave
**privada** consegue emitir licenças: guarde-a fora do repositório, com backup e acesso restrito.

## Pasta do fornecedor

```
fornecedor-vision-ia/
  chave_privada.pem      NUNCA enviar a clientes nem ao GitHub
  chave_publica.pem      a mesma de app/licenca_publica.pem
  registro.json          registro de instalações e licenças emitidas
  emitidas/              cópias dos .vlic emitidos
```

O `.gitignore` do projeto ignora `chave_privada.pem`, `*.vlic` e `fornecedor*/`.

Trocar o par de chaves (por exemplo, se a privada vazar): `python scripts/licencas.py gerar-chaves
--pasta NOVA_PASTA`, copie a `chave_publica.pem` nova para `app/licenca_publica.pem` e gere uma versão
nova do programa. Licenças antigas deixam de valer nessa versão.

## Gerador de Licenças (Windows, sem Python)

O jeito mais simples: o programa **VisionIA-Gerador-de-Licencas.exe** (pasta portátil, não precisa
instalar; usa o .NET Framework que já vem no Windows 10/11).

1. Abra o programa. O Gerador montado para o fornecedor já traz a chave privada **embutida** (a partir da
   2.0.1) e abre pronto para emitir, sem arquivo. Sem chave embutida, coloque `chave_privada.pem` na mesma
   pasta do programa (ou use "Escolher chave…"). Nos dois casos o programa confere se a chave é a desta versão
   do Vision IA antes de liberar a emissão.
2. Cole o código da instalação, preencha cliente, plano, câmeras e vencimento e clique em **Gerar licença**.
3. O `.vlic` fica em `Licenças emitidas\` e o histórico em `licencas-emitidas.csv` (abre no Excel).
   Dois cliques numa licença da lista preenchem o formulário para renovar ou ampliar.

Montagem: `./installer/build_gerador.sh` (gera `dist/VisionIA-Gerador-de-Licencas.zip`, com a chave
pública de `app/licenca_publica.pem` embutida). Fonte em `gerador/GeradorLicencas.cs`; a assinatura
Ed25519 é feita pelo próprio programa e produz exatamente o mesmo conteúdo que o `scripts/licencas.py`.
Se trocar o par de chaves, monte o gerador de novo.

**Gerador com a chave embutida** (só no computador do fornecedor):
`VISIONIA_CHAVE_EMBUTIDA=/caminho/chave_privada.pem ./installer/build_gerador.sh`. O script confere que a chave é o
par de `app/licenca_publica.pem` (`scripts/licencas.py conferir-par`) e recusa rodar na CI. **Quem tiver esse
`.exe` consegue emitir licenças**: guarde-o como a própria chave, nunca no GitHub nem num instalador publicado. A
montagem da CI continua sem chave nenhuma.

## Emitir uma licença pela linha de comando (Python)

1. O cliente envia o **código da instalação** (tela Licenciamento ou `vision_ia.py --codigo-instalacao`).
2. Emita:

```bash
python scripts/licencas.py emitir --pasta ../fornecedor-vision-ia \
  --instalacao VIA-2E92-34BF-A9BD --cliente "Cliente Exemplo Ltda" --documento 00.000.000/0001-00 \
  --plano seguranca --cameras 64 --usuarios 30 --empresas 1 --vencimento 2027-12-31
```

Planos: `core`, `seguranca` (CORE+FACE+LPR), `varejo` (CORE+FLOW+HEATMAP), `estacionamento`
(CORE+LPR+FLOW), `completo`. Ou `--modulos CORE,LPR` à vontade. Vencimento por módulo:
`--modulo-vencimento LPR=2027-06-30`. Limite de câmeras com IA: `--cameras-ia 32`.

3. Envie o `.vlic` ao cliente, que instala em Licenciamento → "Instalar arquivo de licença".

## Licença de central (a partir da 1.8.0)

Quem usa a **Central de Infraestrutura** pode ter uma licença só para a Central, repartida entre os servidores.

1. O cliente abre *Licenciamento* na Central e envia o **código da Central** (`VIC1-` seguido de 43 caracteres;
   o identificador curto `VIC-XXXX-XXXX-XXXX` serve para conferir). Copie o código inteiro, sem mudar
   maiúsculas e minúsculas.
2. No **Gerador de Licenças**, cole o código no mesmo campo do código da instalação: a linha *Licença de central*
   é liberada. Preencha **Servidores** (0 = sem limite) e **Dias sem a Central** (tolerância, de 1 a 365; padrão
   30) além de cliente, plano, câmeras e vencimento. O arquivo sai como `central_<id>_LCC-….vlic`.
   Pela linha de comando:

```bash
python scripts/licencas.py emitir-central --pasta ../fornecedor-vision-ia \
  --central VIC1-... --cliente "Cliente Exemplo Ltda" --plano seguranca --cameras 200 --cameras-ia 64 \
  --usuarios 30 --empresas 1 --servidores 4 --tolerancia 30 --vencimento 2027-12-31
```

3. O cliente instala o `.vlic` em *Licenciamento* da Central e reparte as cotas entre os servidores. Os servidores
   não precisam de licença própria; câmeras e câmeras com IA são somadas entre eles e nunca passam do total.
   Usuários e empresas valem para cada servidor.

Para **ampliar ou renovar**, emita uma licença nova para o mesmo código: ela substitui a anterior e a Central
reemite as cotas. Uma licença menor do que o já repartido é recusada até o cliente reduzir as cotas.
A licença só vale na Central cujo código foi informado. Se o cliente perder a pasta dos certificados da Central,
ela ganha outro código e precisa de licença nova.

## Acompanhar

```bash
python scripts/licencas.py clientes --pasta ../fornecedor-vision-ia     # instalações, centrais e licenças
python scripts/licencas.py vencendo --pasta ../fornecedor-vision-ia --dias 30
python scripts/licencas.py ver arquivo.vlic --pasta ../fornecedor-vision-ia
```

## O que a licença controla no servidor

- Módulos (CORE, FACE, LPR, FLOW, HEATMAP); módulo fora da licença → menu "não contratado" e API 402.
- Número de câmeras, de câmeras com IA, de usuários e de empresas.
- Vencimento geral e por módulo, com aviso a partir de 15 dias antes e 7 dias de carência depois.
- Vínculo com a instalação: o arquivo só vale no servidor cujo código foi informado.
- Qualquer alteração no arquivo invalida a assinatura.

Observação: um sistema que roda no computador do cliente pode, em tese, ser modificado por quem tiver
acesso de administrador à máquina. A assinatura impede licenças falsas e alteradas, mas não substitui
um contrato de licença de uso.

## Pacote de atualização offline (.vupd)

Para levar uma versão nova a um servidor sem internet, gere um pacote assinado com a mesma chave privada das licenças
(`chave_privada.pem`, **nunca** no repositório nem no instalador do cliente):

```
python scripts/fornecedor_gerar_atualizacao.py --chave C:\fornecedor-vision-ia\chave_privada.pem ^
    --saida VisionIA-1.3.1.vupd --versao 1.3.1 --notas "o que mudou" [--remover app/antigo.py] [--com-modelos]
```

Sem `--versao` usa a de `app/config.py`. O pacote leva `app/`, `web/`, `docs/`, `scripts/` e os iniciadores (sem este
manual, sem as ferramentas do fornecedor e sem a chave pública), com o SHA-256 de cada arquivo no manifesto assinado. O
script imprime o SHA-256 do pacote: envie-o ao cliente por outro canal para ele conferir. Entrega: o cliente envia o
arquivo em *Manutenção → Atualização*. Mudanças no Python embutido, FFmpeg, executáveis ou na chave pública exigem o
instalador completo.

**Versão mínima.** Sem `--minima`, o pacote só é aceito por instalações a partir de `RUNTIME_DESDE` (em
`app/config.py`; hoje **1.3.0**): a 1.3 trocou o Python (3.12 → 3.13) e as bibliotecas, que o `.vupd` não leva, então
servidores 1.2.x ou anteriores precisam do instalador completo. Uma `--minima` menor é recusada, a não ser com
`--aceitar-runtime-antigo` (só depois de testar o pacote numa instalação daquela versão). Quando uma versão nova trocar
o Python ou uma biblioteca, suba `RUNTIME_DESDE` junto.

Teste sempre o pacote num servidor de homologação antes de enviar ao cliente.
