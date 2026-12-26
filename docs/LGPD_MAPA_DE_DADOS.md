# Mapa de dados pessoais do Vision IA (LGPD)

Inventário do que o servidor guarda sobre pessoas: onde fica, para quê, por quanto tempo e como sai. Serve de
base para o registro das operações de tratamento (art. 37) e para o RIPD. O RIPD do reconhecimento facial é gerado
em **Reconhecimento Facial → LGPD**.

Este documento descreve o software. Finalidade, base legal e prazos de cada instalação são decisão do
controlador (o cliente que opera as câmeras). Os prazos abaixo são os padrões e podem ser ajustados.

Revisado na Etapa 7 da modernização (dezembro de 2026).

## Onde os dados ficam

Tudo fica no servidor local: o banco SQLite `data/vms.db`, as pastas em `data/` e as gravações no disco
configurado. Nada vai para a nuvem. A única saída automática para fora é opcional: a consulta do cadastro de
veículos por API, se o administrador configurar uma.

## Inventário

| Dado | Onde | Finalidade | Prazo padrão | Como sai | Proteção |
|---|---|---|---|---|---|
| Imagens gravadas (pessoas, placas) | arquivos de gravação no disco | segurança patrimonial, prova de ocorrência | `VMS_RETENTION_DAYS` (15 dias) ou limite de disco; trechos com marcador "manter" ficam | limpeza automática do gravador | acesso por permissão `recordings.*` e câmera; exportação auditada |
| Eventos e imagens dos eventos | `events` + `data/snapshots/` | alertas e investigação | `VMS_EVENT_RETENTION_DAYS` (180 dias) ou prazo do contrato do cliente | limpeza diária (`saude.prune_operational`) apaga evento e imagem | permissão `events.view` e escopo da câmera |
| Anotações dos eventos (podem citar pessoas) | `event_notes` | tratamento da ocorrência | junto com o evento | `ON DELETE CASCADE` (coberto por teste) | idem eventos |
| Marcadores de gravação | `markers` | localizar e preservar trechos | sem "manter": prazo dos eventos; com "manter": até alguém excluir | limpeza diária / exclusão manual | permissão `markers.manage` |
| Histórico de exportações (quem, quando, IP) | `exports` | cadeia de custódia | `VMS_AUDIT_RETENTION_DAYS` (730 dias) | limpeza diária | permissão `exports.history` |
| Passagens de placa | `plate_passages`, `plate_corrections` | controle de acesso de veículos | prazo dos eventos (ou do cliente) | limpeza diária | permissão `lpr.view` |
| Lista de placas com proprietário | `plates` (`owner`, `unit`) | liberar ou bloquear acesso | sem validade: enquanto o cadastro existir; com validade: até 90 dias depois de vencer (`VMS_PLATE_EXPIRED_RETENTION_DAYS`) | limpeza diária (`saude.prune_personal`) ou exclusão manual; a auditoria registra só a quantidade | permissão `lpr.manage` |
| Registros de veículos e fotos | `vehicle_sightings` + imagens | identificação de veículos | 30 dias (configurável) | `veiculos.cleanup` apaga registro e imagens | imagens cifradas (AES-256-GCM, chave da instalação) |
| Cache da consulta de cadastro de veículos | `vehicle_registry_cache` | evitar consultas repetidas à API | validade do cache (30 dias) | `veiculos.cleanup` (Etapa 7) | só existe se a API estiver configurada |
| Cadastro facial (nome, observações, coleções) | `persons`, `face_collections*` | reconhecimento facial | até o vencimento do cadastro (`expires_at`) ou exclusão | `face.lgpd.retention` / `delete_person` (exclusão segura) | **dado sensível** (art. 11); exige finalidade e base legal registradas antes de ligar |
| Assinaturas faciais e fotos do cadastro | `face_embeddings`, `data/faces/` | comparação | junto com o cadastro | exclusão segura do cadastro | cifradas com chaves próprias (`face_keys.json`, cifrado pela chave mestra) e com rotação de chave |
| Correspondências faciais | `face_matches` + eventos `rosto*` | alertas de reconhecimento | 90 dias ou o prazo menor da política do cliente | `face.lgpd.retention` | permissão `face.view` |
| Capturas de rosto (foto e assinatura de toda pessoa que passa, cadastrada ou não) | `face_captures`, `data/face_capturas/` | conferência e comparação por operador autorizado | 30 dias (ajustável) ou o prazo menor da política do cliente; limite de espaço de 2 GB (ajustável) | `face.lgpd.retention` | cifradas com as chaves faciais; permissão `face.view`; fora do backup; desligável por câmera |
| Histórico do cadastro facial | `face_person_history` | auditoria do cadastro (sem foto nem assinatura) | enquanto o cadastro existir | sai com o cadastro | — |
| Solicitações de titulares | `face_requests` | comprovar atendimento (art. 18) | em aberto: até encerrar; encerradas: 5 anos como prova (`VMS_SUBJECT_REQUEST_RETENTION_DAYS`) | limpeza diária (`saude.prune_personal`); a auditoria registra só a quantidade | permissão `face.config` |
| Usuários do sistema (nome, e-mail, senha, 2FA) | `users` | acesso ao sistema | enquanto a conta existir | exclusão pelo administrador | senha com hash; segredo do 2FA cifrado |
| Sessões (IP, navegador) | `sessions` | segurança do acesso | 7 dias depois de expirar | limpeza automática | — |
| Trilha de auditoria (usuário, IP, ação) | `audit` | segurança e responsabilização | `VMS_AUDIT_RETENTION_DAYS` (730 dias) | limpeza diária | só leitura; permissão `audit.view` |
| Contatos do cliente (responsável, e-mail, telefone) | `companies` | contrato comercial | enquanto o cliente existir | exclusão pelo administrador master | permissão `companies.manage` |
| Senhas das câmeras e gravadores | `cameras`, `recorders` | acesso aos equipamentos | enquanto o equipamento existir | exclusão do equipamento | cifradas (AES-256-GCM, `secret.key`) |

Não há dado pessoal em `counts`, `atividade_ia`, mapas de calor, `capture_stats`, `camera_health` e
`system_metrics`: são números agregados por câmera e por hora.

## Cópias de segurança

Os backups (`data/backups/`, mais a segunda cópia se configurada) contêm o banco inteiro. Um dado eliminado
continua nos backups até eles saírem da rotação (padrão: os 14 mais recentes). Com **senha do backup**, a chave
de cifragem vai protegida: sem a senha, o arquivo não revela senhas de câmeras nem dados biométricos.

O **teste de restauração** (Manutenção → Backup → Testar restauração, e semanalmente depois do backup
automático) restaura o backup numa pasta temporária e confere:

- a integridade do banco;
- as migrações;
- se a chave abre os dados cifrados e as chaves faciais;
- os contratos e a licença;
- as fotos do cadastro facial;
- as linhas de cada tabela.

A pasta temporária é apagada no fim.

## Pacote de suporte

O pacote de suporte não leva banco, gravações, fotos, rostos nem chaves. Os logs saem com senhas, placas, CPF e
e-mails trocados por `***`.

## Pontos de atenção para o controlador

- O cadastro de placas com proprietário e as solicitações de titulares não têm prazo automático. Defina uma rotina
  de revisão.
- Marcadores com "manter gravação" preservam imagens além do prazo normal. Use-os só para ocorrências e exclua-os
  quando o caso encerrar.
- O reconhecimento facial só liga depois de registradas a finalidade e a base legal. Revise o RIPD gerado pelo
  sistema antes de usar.
