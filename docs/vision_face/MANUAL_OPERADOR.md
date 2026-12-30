# Manual do operador — Reconhecimento Facial

Menu: **Inteligência → Reconhecimento Facial**. Você só vê as abas e câmeras liberadas para o
seu perfil.

> Toda ocorrência é uma **correspondência candidata**: indica semelhança, não confirma identidade.
> Nunca tome uma ação contra uma pessoa só pelo resultado do sistema.

## Abas

| Aba | O que faz |
|---|---|
| Dashboard | Ocorrências do dia, pendentes de revisão, câmeras ativas, backend e latência |
| Capturas | A foto de cada rosto que passou nas câmeras, cadastrado ou não |
| Monitoramento | Vídeo ao vivo das câmeras com reconhecimento e a lista de ocorrências chegando em tempo real |
| Revisão | Fila de ocorrências pendentes para conferir (permissão `face.validate`) |
| Histórico | Todas as ocorrências com filtros (dia, câmera, situação, pessoa) |
| Pessoas / Coleções | Cadastros (veja o [manual de cadastro](MANUAL_CADASTRO.md)) |
| Verificação e busca | 1:1, 1:N e busca forense (com justificativa obrigatória) |

## Capturas

Como no registro de placas, toda pessoa que passa por uma câmera com reconhecimento facial deixa **uma foto**, a
melhor dela, mesmo sem cadastro. Rosto borrado, de lado ou escuro demais para comparar não é salvo. Se voltar à mesma câmera em até 30 minutos (ajustável), continua na mesma captura, que
mostra o período e o número de passagens. **Juntar fotos repetidas** (permissão `face.config`) faz o mesmo com as capturas
já guardadas: fica a melhor foto e as outras são apagadas, sem volta. Filtre por dia, câmera e tipo e clique numa foto para:

- **Comparar com o cadastro**: mostra as pessoas cadastradas mais parecidas, com a similaridade. *É esta pessoa* registra
  a sua conferência (permissão `face.validate`);
- **Procurar outras passagens**: mostra outras capturas parecidas, em todas as câmeras que você pode ver;
- **Cadastrar pessoa** com aquela foto (permissão `face.manage`);
- **Ver gravação deste momento** ou **Excluir captura**.

As duas buscas pedem uma justificativa, que vai para a auditoria. *Sem qualidade para comparar* quer dizer que o rosto
passou pequeno, borrado, de lado ou coberto: a foto fica guardada só para conferência visual.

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
- **Busca forense**: procura a foto nas ocorrências e capturas guardadas, por período e câmera.

A foto precisa passar na avaliação de qualidade; se for recusada, o motivo aparece (ex.: rosto
pequeno, borrado, de perfil ou coberto). Cada busca é registrada com a justificativa.

## Alertas

Ocorrências de coleções com alerta ligado (ex.: lista de atenção) aparecem como pop-up com foto e na
Central de Eventos, com a prioridade da coleção. O alerta também é uma candidata: confira antes de agir.
