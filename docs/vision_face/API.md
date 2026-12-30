# API do Vision Face

Todas as rotas exigem sessão (cookie do login) ou token de API, a **permissão** indicada e, quando
marcado, o **recurso de licença**. Sem a permissão: `403`. Sem o recurso licenciado: `403` com a mensagem
da licença. Toda consulta é filtrada pela empresa do usuário. A documentação interativa completa fica em
`/api/docs` no servidor.

| Método | Rota | Permissão | Recurso | Uso |
|---|---|---|---|---|
| GET | `/api/face/status` | `face.view` | — | Backend, modelos, fila e latência por câmera |
| GET | `/api/face/cameras` | `face.view` | — | Câmeras com reconhecimento ligado |
| GET | `/api/face/live/{cid}` | `face.view` | DETECTION | Últimos rostos da câmera |
| GET/PUT | `/api/face/settings` | `face.config` (+ `settings.manage` para gravar) | — | Ajustes do módulo |
| GET | `/api/face/hardware` | `face.config` | — | Diagnóstico NVIDIA/Intel/CPU |
| POST | `/api/face/service/reload` | `face.config` + `settings.manage` | — | Recarrega modelos e backend |
| GET/POST | `/api/face/models` | `face.config` (+ `settings.manage`) | — | Inventário e registro de modelo próprio |
| POST | `/api/face/models/reprocess` | `face.config` + `settings.manage` | — | Recalcula assinaturas a partir das fotos |
| GET | `/api/face/keys` · POST `/api/face/keys/rotate` | `face.config` (+ `settings.manage`) | — | Versões de chave e rotação |
| GET | `/api/persons` · `/api/persons/{pid}` | `face.database` | DATABASE | Consulta de cadastros |
| POST/PUT/DELETE | `/api/persons[/{pid}]` | `face.manage` | DATABASE | Cadastro, alteração e exclusão (`?ocorrencias=1` apaga também as ocorrências) |
| POST/DELETE | `/api/persons/{pid}/photos[/{tid}]` | `face.manage` | DATABASE | Fotos de referência (qualidade conferida) |
| POST | `/api/persons/from-event/{eid}` | `face.manage` | DATABASE | Cadastro manual a partir da foto de um evento |
| GET | `/api/persons/{pid}/export` | `face.manage` | DATABASE | ZIP com os dados do titular (LGPD art. 18) |
| GET | `/api/persons/{pid}/timeline` | `face.database` | TRACKING | Trajeto da pessoa pelas câmeras |
| GET | `/api/face/photos/{tid}` | `face.database` | DATABASE | Foto de referência (decifrada sob demanda) |
| GET | `/api/face/matches/{mid}/reference` | `face.validate` ou `face.database` | — | Foto de referência para o revisor |
| GET/POST/PUT/DELETE | `/api/face/collections[/{cid}]` | leitura: `face.database`, `face.config` ou `face.validate`; escrita: `face.manage` | DATABASE | Coleções (listas) |
| GET | `/api/face/matches` · `/api/face/matches/{mid}` | `face.view` | — | Ocorrências (filtros: dia, câmera, estado, pessoa) |
| POST | `/api/face/matches/{mid}/review` | `face.validate` | IDENTIFICATION | Revisão: `em_analise`, `confirmado`, `nao_correspondente`, `inconclusivo`, `encerrado` |
| POST | `/api/face/verify` | `face.verify` | VERIFICATION | 1:1 — foto × cadastro (justificativa obrigatória) |
| POST | `/api/face/identify` | `face.forensics` | IDENTIFICATION | 1:N — foto × base (justificativa obrigatória) |
| POST | `/api/face/forensics` | `face.forensics` | FORENSICS | Foto × ocorrências e capturas (justificativa obrigatória) |
| GET | `/api/face/captures` · `/api/face/captures/{id}` | `face.view` | — | Capturas das câmeras (filtros: `start`, `end`, `camera`, `person`, `kind` = `reconhecidas`, `sem_cadastro`, `baixa_qualidade`) |
| GET | `/api/face/captures/{id}/photo` | `face.view` | — | Foto da captura (decifrada sob demanda) |
| POST | `/api/face/captures/{id}/compare` | `face.forensics` | — | Captura × cadastro (`{"reason": "…"}`, justificativa obrigatória) |
| POST | `/api/face/captures/{id}/similar` | `face.forensics` | — | Captura × outras capturas (`reason`, `start`, `end`, `camera`) |
| POST | `/api/face/captures/{id}/review` | `face.validate` | — | `{"person_id": n}` confirma; `{"person_id": null}` descarta a pessoa sugerida |
| POST | `/api/face/captures/{id}/person` | `face.manage` | DATABASE | Cadastra uma pessoa com a foto da captura |
| POST · GET | `/api/face/captures/merge` | `face.config` | — | Junta as capturas repetidas já guardadas (em segundo plano) · andamento |
| DELETE | `/api/face/captures/low-quality` | `face.config` | — | Apaga as capturas sem qualidade para comparar que ninguém conferiu |
| DELETE | `/api/face/captures/{id}` | `face.manage` | — | Apaga a captura (foto e assinatura) |
| GET | `/api/face/license` | `face.view` | — | Recursos e limites licenciados |
| GET | `/api/face/lgpd/report` · `/api/face/lgpd/ripd` | `face.config` | — | Relatório e RIPD (rascunho) |
| GET | `/api/face/lgpd/audit` | `face.config` ou `audit.view` | — | Auditoria das ações faciais |
| GET/POST/PUT | `/api/face/lgpd/requests[/{rid}]` | `face.config` | — | Pedidos do titular |
| GET/PUT | `/api/face/policy` | leitura `face.view`; gravação `face.config` | — | Política LGPD da empresa |

## Exemplos

Verificação 1:1 (formulário multipart; `reason` com no mínimo 10 caracteres):

```bash
curl -b cookies.txt -F person_id=12 -F reason="Conferência de acesso no portão 2" -F photo=@foto.jpg \
     https://servidor:8443/api/face/verify
```

```json
{"person_id": 12, "person": "Maria S.", "similarity": 0.71, "threshold": 0.42, "result": "compativel",
 "note": "Resultado algorítmico: indica compatibilidade, não confirma identidade.", "quality": {...}}
```

Identificação 1:N: `POST /api/face/identify` com `photo`, `reason`, `collections` (ids separados por
vírgula, opcional) e `k` (até 20). Busca forense: `POST /api/face/forensics` com `photo`, `reason`,
`start`/`end` (AAAA-MM-DD) e `camera` opcionais.

Revisão de uma ocorrência:

```json
POST /api/face/matches/381/review
{"status": "confirmado", "notes": "Conferido com o crachá"}
```

Respostas nunca trazem assinaturas (vetores). Fotos só saem pelas rotas de foto, com permissão e
registro em auditoria.
