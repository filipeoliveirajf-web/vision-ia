# Manual de cadastro (enrollment)

Aba **Pessoas** (permissão `face.manage` para cadastrar; `face.database` só consulta).

## Antes de cadastrar

- A empresa precisa ter a **política LGPD** registrada (aba LGPD). Sem ela o cadastro é recusado.
- Cada cadastro precisa de **finalidade** e **base legal** (art. 11 da LGPD). Se você não preencher, valem
  as da política da empresa.
- Cadastre somente quem tem relação com a finalidade (ex.: funcionários para controle de acesso). Não
  existe importação automática de rostos das gravações: cada cadastro é um ato manual e auditado.

## Campos

| Campo | Observação |
|---|---|
| Nome **ou** código | Pode usar só um código interno (pseudonimização) |
| Categoria | **Liberado**, **Suspeito** ou **Bloqueado**. Suspeito e Bloqueado geram alerta de prioridade alta; o sistema avisa, não impede a passagem |
| Finalidade, base legal | Obrigatórios (herdam da política) |
| Consentimento e referência | Quando a base for consentimento: onde está o termo |
| Responsável | Quem responde pelo cadastro |
| Validade | Data em que o cadastro expira e é excluído (ou a retenção da política) |
| Coleções | Listas usadas pelas câmeras e alertas |
| Fotos | 1 a 10 fotos; cada uma passa pela avaliação de qualidade |

## Fotos boas

- Rosto de frente (até ~35° de giro), olhos visíveis, sem óculos escuros, máscara ou mão na frente.
- Luz uniforme, sem contraluz; rosto com pelo menos 40 pixels (ideal acima de 112).
- Duas ou três fotos de dias ou ângulos diferentes melhoram o reconhecimento.

Foto recusada mostra o motivo. A foto de referência fica **cifrada**; só usuários com permissão a
veem, e cada acesso fica registrado.

## Cadastro a partir de uma ocorrência

No detalhe de uma ocorrência de desconhecido, **Cadastrar** usa aquela imagem (se tiver qualidade). É
manual, exige as mesmas informações e fica auditado.

## Coleções

Aba **Coleções**: nome, finalidade, base legal, prioridade (baixa/média/alta), alerta ligado ou não,
câmeras onde vale e retenção própria. Uma pessoa pode estar em várias coleções.

## Alterar, exportar, excluir

- **Alterar**: dados, lista, coleções, validade e fotos (adicionar, trocar, remover). Tudo vai para o
  histórico do titular.
- **Exportar** (pedido do titular, art. 18): ZIP com cadastro, histórico, fotos e ocorrências.
- **Excluir**: apaga cadastro, assinaturas e fotos (os arquivos são sobrescritos antes de apagar).
  Opcional: apagar também as ocorrências; sem isso, as ocorrências ficam **anonimizadas** (sem vínculo
  com a pessoa).
- **Linha do tempo** (recurso TRACKING): por onde a pessoa passou, só com ocorrências não descartadas.
