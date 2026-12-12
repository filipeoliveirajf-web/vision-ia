# Manual do operador — Reconhecimento Facial

Menu: **Inteligência Artificial → Reconhecimento Facial**. Você só vê as abas e câmeras liberadas para o
seu perfil.

> Toda ocorrência é uma **correspondência candidata**: indica semelhança, não confirma identidade.
> Nunca tome uma ação contra uma pessoa só pelo resultado do sistema.

## Abas

| Aba | O que faz |
|---|---|
| Dashboard | Ocorrências do dia, pendentes de revisão, câmeras ativas, backend e latência |
| Monitoramento | Vídeo ao vivo das câmeras com reconhecimento e a lista de ocorrências chegando em tempo real |
| Revisão | Fila de ocorrências pendentes para conferir (permissão `face.validate`) |
| Histórico | Todas as ocorrências com filtros (dia, câmera, situação, pessoa) |
| Pessoas / Coleções | Cadastros (veja o [manual de cadastro](MANUAL_CADASTRO.md)) |
| Verificação e busca | 1:1, 1:N e busca forense (com justificativa obrigatória) |

## Conferir uma ocorrência

Clique numa ocorrência para abrir o detalhe:

- **à esquerda**, a imagem da câmera; **à direita**, a foto de referência do cadastro;
- a **similaridade** e o limiar usado (em desconhecidos: *maior similaridade encontrada no cadastro*);
- as outras **candidatas** e a tabela de **qualidade** (tamanho, nitidez, luz, pose, oclusão);
- o link **Ver gravação** abre o vídeo no momento da ocorrência.

Decida com os botões:

| Situação | Quando usar |
|---|---|
| Em análise | Você está conferindo (outros veem que já tem alguém cuidando) |
| Confirmado | Você conferiu por outro meio (documento, crachá, conhecimento direto) |
| Não correspondente | Não é a pessoa (falso positivo) |
| Inconclusivo | A imagem não permite decidir |
| Encerrado | Depois de confirmado, não correspondente ou inconclusivo |

Escreva uma observação sempre que possível. Tudo fica registrado em auditoria com o seu usuário.

## Verificação e busca

- **Verificação 1:1**: compara uma foto com um cadastro específico. Responde *compatível* ou *não
  compatível* com a similaridade. Motivo obrigatório.
- **Identificação 1:N**: procura a foto em todo o cadastro (ou em coleções) e mostra as candidatas.
- **Busca forense**: procura a foto nas ocorrências guardadas, por período e câmera.

A foto precisa passar na avaliação de qualidade; se for recusada, o motivo aparece (ex.: rosto
pequeno, borrado, de perfil ou coberto). Cada busca é registrada com a justificativa.

## Alertas

Ocorrências de coleções com alerta ligado (ex.: lista de atenção) aparecem como pop-up com foto e na
Central de Eventos, com a prioridade da coleção. O alerta também é uma candidata: confira antes de agir.
