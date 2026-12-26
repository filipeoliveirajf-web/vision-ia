# Segurança e LGPD do Vision Face

## Criptografia

- Assinaturas faciais, fotos de referência e capturas ficam cifradas com **AES-256-GCM** (`app/face/cripto.py`).
- As chaves faciais são versionadas em `data/face_keys.json`, cada uma cifrada pela chave mestra da
  instalação (`data/secret.key`, derivação HKDF). Sem a chave mestra, banco e fotos não revelam nada.
- O dado autenticado inclui o nome do modelo: um template não pode ser trocado de modelo sem detecção.
- **Rotação** sob demanda: chave nova, recifragem de tudo e só então descarte da antiga.
- Backup com senha: a chave mestra vai cifrada (scrypt + AES-GCM) dentro do arquivo do backup.

## Controle de acesso (RBAC)

| Permissão | Uso |
|---|---|
| `face.view` | Ver monitoramento, ocorrências e capturas das suas câmeras |
| `face.database` | Consultar cadastros e fotos de referência |
| `face.manage` | Cadastrar, alterar, exportar e excluir pessoas e coleções |
| `face.validate` | Revisar ocorrências |
| `face.verify` | Verificação 1:1 |
| `face.forensics` | Identificação 1:N, busca forense e comparação de capturas |
| `face.config` | Ajustes, modelos, chaves, política LGPD, relatório, RIPD, pedidos do titular |

Desde a 1.3.2, o perfil *Operador de CFTV* tem cadastro (`face.database`, `face.manage`) e busca forense
(`face.forensics`), além do monitoramento (`face.view`); não tem revisão, verificação 1:1 nem configurações. Para um
operador sem cadastro ou sem busca, retire a permissão no cadastro dele (*Usuários → Permissões → negar*) ou use um
perfil próprio. A busca forense e a identificação 1:N continuam exigindo justificativa, registrada na auditoria. As
permissões são combinadas com o acesso por câmera, setor ou unidade, e cada uma exige o recurso de licença
correspondente.

## Isolamento entre empresas

Cadastros, coleções, ocorrências, auditoria e a busca na galeria são filtrados pela empresa do usuário
antes de qualquer comparação: um rosto de uma empresa nunca é comparado com o cadastro de outra.

## Logs e auditoria

- Logs técnicos **não** recebem vetores, fotos, nomes ou documentos de titulares (teste automático 22).
- A **auditoria** registra cadastro, alteração, exclusão, exportação, revisão, cada busca (com a
  justificativa) e cada acesso a foto de referência, com usuário, IP e horário.
- Respostas da API nunca trazem as assinaturas.
- **Nada sai do servidor**: o ONNX Runtime 1.2x tem telemetria própria (envio para a Microsoft); o
  Vision IA a desliga (`ORT_DISABLE_TELEMETRY=1`) antes de carregar qualquer modelo, e a suíte de testes
  completa roda sem nenhuma conexão externa.

## LGPD

| Exigência | Como o Vision Face atende |
|---|---|
| Finalidade e base legal (art. 6º e 11) | Política por empresa obrigatória; finalidade e base legal por cadastro e por coleção |
| Necessidade / minimização | Cadastro só por decisão do operador; capturas (de todos que passam) com prazo curto, limite de espaço e desligáveis por câmera; ocorrências de desconhecidos com retenção curta; pseudonimização por código |
| Revisão de decisões automatizadas (art. 20) | Toda ocorrência é candidata e passa por revisão humana |
| Direitos do titular (art. 18) | Exportação em ZIP, correção, exclusão com ou sem ocorrências, registro de pedidos com prazo |
| Retenção | Retenção automática das ocorrências e das capturas (política da empresa ou ajuste global) e validade do cadastro |
| Segurança (art. 46) | Criptografia, RBAC, isolamento, auditoria, exclusão com sobrescrita |
| RIPD (art. 38) | Rascunho gerado com a configuração real (aba LGPD → RIPD) para o DPO completar |
| Transparência | Campo de aviso no local na política; contato do encarregado |

O sistema ajuda a cumprir a LGPD, mas a responsabilidade pelo uso é do controlador (o cliente). Antes
de ligar o reconhecimento, o cliente deve validar a base legal com o seu jurídico/DPO, sinalizar o local
e, idealmente, fazer uma avaliação de precisão com dados autorizados do próprio ambiente.
