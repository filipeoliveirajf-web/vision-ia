# Licenciamento do Vision Face

O Vision Face usa o **mesmo sistema de licença** do Vision IA: arquivo `.vlic` assinado com Ed25519
pelo fornecedor, conferido localmente (sem internet). Alterar o arquivo invalida a assinatura.

## Recursos

| Recurso | Libera |
|---|---|
| `FACE_DETECTION` | Detecção e rastreio de rostos nas câmeras (base do processamento) |
| `FACE_VERIFICATION` | Verificação 1:1 (foto × cadastro) |
| `FACE_IDENTIFICATION` | Identificação 1:N nas câmeras e revisão das ocorrências |
| `FACE_TRACKING` | Linha do tempo da pessoa pelas câmeras |
| `FACE_ALERTS` | Alertas de correspondência por coleção |
| `FACE_FORENSICS` | Busca por foto no histórico e 1:N manual |
| `FACE_DATABASE` | Cadastro biométrico de pessoas e coleções |

Sem a lista de recursos, a licença libera todos (compatível com licenças anteriores à 1.2).

## Limites

- `max_cameras`: quantas câmeras podem ter reconhecimento ligado. Ligar uma câmera além do limite é
  recusado com mensagem clara; se a licença for reduzida, só as primeiras N (ordem de cadastro) seguem.
- `max_cadastros`: quantas pessoas podem ser cadastradas.
- `0` ou ausente = sem limite.

## Vencimento

A licença vencida **bloqueia o processamento e os cadastros novos**, mas **nunca apaga** cadastros,
ocorrências ou evidências. Ao instalar a licença renovada, tudo volta a funcionar com os dados intactos.
A aba Dashboard do módulo mostra os recursos, limites e uso atual (`/api/face/license`).

## Emissão (fornecedor)

Pelo **Gerador de Licenças** (Windows): marque o módulo Face e, na linha *Recursos do Face*, os
recursos vendidos (todos marcados = todos os recursos), as câmeras Face e o limite de cadastros.
Ao renovar uma licença pelo histórico (dois cliques), confira de novo os recursos e limites do Face.

Pela linha de comando:

```bash
python scripts/licencas.py emitir --pasta PASTA_DO_FORNECEDOR --instalacao VIA-XXXX-XXXX-XXXX \
  --cliente "Cliente" --plano seguranca --cameras 64 --vencimento 2027-12-31 \
  --face-recursos DETECTION,IDENTIFICATION,ALERTS,DATABASE --face-cameras 32 --face-cadastros 5000
```

O executável do Gerador aceita as mesmas opções (`--face-recursos`, `--face-cameras`,
`--face-cadastros`). A chave privada do fornecedor nunca deve ficar no repositório nem no servidor do
cliente.

## Sugestão de pacotes

| Pacote | Recursos |
|---|---|
| Face Acesso | DETECTION, VERIFICATION, DATABASE |
| Face Segurança | DETECTION, IDENTIFICATION, ALERTS, DATABASE |
| Face Investigação | Todos (inclui TRACKING e FORENSICS) |
