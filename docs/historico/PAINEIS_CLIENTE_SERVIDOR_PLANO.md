# Painel Cliente (Operador) e Painel Servidor (Administrador) — análise e plano

> **Documento histórico.** Registro de como o sistema foi planejado e construído; pode citar telas, nomes e versões que já mudaram. Para usar o sistema, veja o [índice da documentação](../README.md).

Planejamento. Nenhum código destes painéis foi alterado ainda.

## 1. Base que já existe (0.13.0)

- **Perfis e permissões** (`acesso.py`): superadmin, admin da empresa, supervisor, operador, analista (e visualizador por
  permissões); permissões por módulo/ação, por câmera e por empresa; isolamento por empresa em câmeras, eventos, placas,
  rostos, marcadores e relatórios (`ctx.camera_sql`, `ctx.company_sql`).
- **Multiempresa** (`api_acesso.py`): empresas com CNPJ, contato, módulos contratados, limite de câmeras, retenção em dias.
- **Licenciamento assinado** (`licenca.py`, gerador Windows): módulos FACE/LPR/FLOW/HEATMAP, limite de câmeras,
  assinatura criptográfica; módulos sem licença aparecem bloqueados.
- **Operação:** dashboard, monitoramento (mosaicos 1–64, PTZ, HD/SD, favoritos, tour), linha do tempo no quadro,
  marcadores, reprodução (local e DVR/NVR), central de eventos com atendimento, placas, rostos, fluxo, heatmap,
  relatórios PDF/Excel/CSV, auditoria, servidores (CPU/RAM/GPU/fila de IA), backup, MFA, sessões.

## 2. O que o pedido pede e ainda não existe

| Item | Situação |
|---|---|
| **Dois ambientes** (Cliente e Servidor) com menus próprios | Hoje é um menu único filtrado por permissão. Falta separar a navegação: o operador nunca vê itens técnicos; o master tem o ambiente "Servidor". Permissões e API continuam as mesmas (a segurança fica no backend). |
| Mapa de câmeras (setores, planta, posição, status) | **Não existe.** Tabelas novas (setores, plantas, posições), upload da planta, tela de posicionamento. |
| Gerenciamento de servidores (principal/secundário, vínculo cliente, distribuição de câmeras, redundância) | **Não existe** (um servidor só). Tabela `servers`, atribuição de câmeras a servidores, heartbeat. A execução distribuída real depende do Core 2.0 (nó de processamento). |
| Licença editável pelo master sem reinstalar | Existe a geração da licença (gerador); **falta o fluxo no próprio painel**: editar limite de câmeras/módulos/validade/status, histórico, emitir novo arquivo de licença assinado e aplicar no servidor. A chave privada continua só com o fornecedor: o painel deve gerar a licença no computador do fornecedor ou o servidor deve aceitar um token de ampliação assinado. **Decisão necessária** (ver abaixo). |
| Clientes: plano, valor, servidor vinculado, suspender/reativar, histórico de alterações | Parcial (empresa). Faltam plano, datas de ativação/vencimento, status comercial, suspensão com efeito imediato e histórico. |
| Retenção por cliente e por câmera | Só global e por empresa (campo existe, aplicação parcial). Falta por câmera e a aplicação em `recorder`. |
| Central IA (módulos por cliente, modelos/versões, filas, histórico) | Parcial (painel de carga). Faltam versões de modelo, parâmetros e associação por cliente numa tela única. |
| Cadastro em lote de câmeras (importação CSV) | Não existe (existe busca na rede e importação de DVR/NVR). |
| Rede e conectividade (latência, perda, portas, diagnóstico) | Parcial (saúde por câmera). Faltam diagnóstico de portas/serviços e histórico de latência/perda. |
| Logs e diagnósticos (FFmpeg, IA, câmeras, gravação; filtro; exportar pacote) | Logs em arquivo, sem tela. |
| Atualizações e manutenção (versão, histórico, modelos, restauração, reinício de serviços) | Backup existe; faltam restauração pela tela, histórico de atualizações e reinício controlado. |
| Exportação de evidências com registro | Exportação existe; falta o **registro de exportações** consultável. |
| Preferências (notificações, idioma, grade) | Parcial (senha, MFA, grade local). Falta notificações e idioma persistidos no usuário. |
| Eventos por recurso de IA (histórico, imagem, vídeo, filtros) | Existe por módulo (placas, rostos, fluxo); falta a visão "Inteligência artificial" unificada. |

## 3. Proposta de organização (sem quebrar o que existe)

Uma **chave de ambiente** (`environment`: `cliente` | `servidor`) escolhida pelo perfil: superadmin e administrador técnico
veem o seletor "Cliente/Servidor"; os demais perfis só entram no ambiente Cliente. Cada ambiente tem a sua lista de
módulos em `MODULES`/`NAV`; as rotas atuais continuam funcionando. A API aplica as mesmas permissões (o menu escondido
não é a proteção).

Ordem de entrega sugerida (uma versão por etapa, cada uma testada e com instalador):

1. **0.14 — Separação de ambientes + Clientes/Licenças no painel** (plano, vencimento, suspensão, histórico, ampliação de
   câmeras/módulos sem reinstalar, validação no servidor).
2. **0.15 — Server Core 2.0 fases 0–3** (hardware, Stream Manager, política de captura e JPG; ver `SERVER_CORE_2_PLANO.md`).
3. **0.16 — Armazenamento e gravações** (retenção por cliente/câmera, órfãos, histórico de exclusões) + registro de exportações.
4. **0.17 — Mapa de câmeras** e cadastro em lote.
5. **0.18 — Logs/diagnósticos, rede, atualizações e manutenção.**
6. **0.19 — Servidores (multi-servidor), central de IA e fechamento do Core 2.0** (fases 4–6, bateria de testes 8/16/32/64).

## 4. Decisão importante: licenciamento sem reinstalar

A licença é assinada com a chave privada do fornecedor, que **não pode ficar no servidor do cliente**. Duas formas seguras:

- **A (recomendada):** o master edita a licença no Painel Servidor do *fornecedor* (instalação própria com a chave) e gera o
  arquivo/token assinado; o cliente cola em "Licenciamento" e o limite muda na hora, sem reinstalar.
- **B:** o servidor do cliente consulta um serviço do fornecedor (exige infraestrutura online do fornecedor).

Preciso da sua escolha. Em qualquer caso, a edição e o histórico das licenças ficam no painel e tudo é auditado.
