# Vision Face 1.2 — Reconhecimento facial do Vision IA

Módulo de reconhecimento facial local (sem nuvem), integrado ao Vision IA em
**Inteligência Artificial → Reconhecimento Facial**. Funciona com placa NVIDIA, Intel ou só com o
processador, é licenciado por recursos e segue a LGPD (rosto é dado pessoal sensível).

| Documento | Para quem | Conteúdo |
|---|---|---|
| [ARQUITETURA.md](ARQUITETURA.md) | Técnico / integrador | Componentes, fluxo, banco, decisões e limites |
| [API.md](API.md) | Integrador | Rotas, permissões e recursos de licença exigidos |
| [MANUAL_SERVIDOR.md](MANUAL_SERVIDOR.md) | Administrador | Instalação, ajustes, modelos, chaves, backup e recuperação |
| [GUIA_GPU.md](GUIA_GPU.md) | Administrador | NVIDIA e Intel: drivers, pacotes, diagnóstico e dimensionamento |
| [MANUAL_OPERADOR.md](MANUAL_OPERADOR.md) | Operador | Monitoramento, revisão, histórico, buscas |
| [MANUAL_CADASTRO.md](MANUAL_CADASTRO.md) | Responsável pelo cadastro | Finalidade, base legal, fotos, coleções, exclusão |
| [LICENCIAMENTO.md](LICENCIAMENTO.md) | Fornecedor / comercial | Recursos FACE_*, limites, vencimento |
| [SEGURANCA.md](SEGURANCA.md) | Segurança / DPO | Criptografia, perfis, isolamento, auditoria, LGPD |
| [LICENCAS_MODELOS.md](LICENCAS_MODELOS.md) | Jurídico / comercial | Inventário de modelos e dependências |
| [benchmark/](benchmark/README.md) | Técnico | Teste com 32 câmeras RTSP |
| [avaliacao/](avaliacao/README.md) | Técnico / DPO | FAR, FRR, EER e ROC |

## Princípios

1. **Correspondência é candidata, nunca identificação definitiva.** Toda ocorrência nasce *pendente* e
   só um operador com a permissão `face.validate` a confirma ou descarta.
2. **Sem política, sem reconhecimento.** O módulo só processa câmeras depois que a empresa registra
   finalidade, base legal, encarregado (DPO) e retenção. Cada cadastro exige finalidade e base legal.
3. **Nada de biometria em texto.** Assinaturas e fotos de referência ficam cifradas (AES-256-GCM); os
   logs nunca recebem vetores, fotos ou nomes de titulares.
4. **Só modelos com licença comercial** são distribuídos (YuNet + SFace); o servidor confere o SHA-256.
5. **Telas reais**: tudo o que aparece na interface vem do servidor; sem dados simulados.

## Limitações conhecidas (1.2.0)

- Testado aqui apenas com processador (4 núcleos). NVIDIA e Intel estão implementados e cobertos por
  testes com provedores simulados, mas precisam de validação no hardware do cliente (veja o guia de GPU).
- DeepStream não é usado (não roda no Windows nem em Intel); a inferência é ONNX Runtime.
- Banco SQLite com galeria em memória (busca exata, sem índice aproximado): adequado até dezenas de
  milhares de cadastros por servidor. PostgreSQL/pgvector não estão incluídos.
- A avaliação de precisão incluída usa uma amostra pequena de vídeo. A avaliação por grupo demográfico
  exige um conjunto rotulado e **autorizado** pelos titulares (`scripts/face_avaliacao.py pasta`).
- O SFace (128 dimensões) é menos preciso que modelos acadêmicos maiores, que não têm licença comercial.
  Um modelo próprio licenciado pode ser registrado em Configurações → Modelos.
