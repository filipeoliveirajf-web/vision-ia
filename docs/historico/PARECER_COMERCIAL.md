# Parecer técnico e comercial — Vision IA 1.1.1

> **Documento histórico.** Registro de como o sistema foi planejado e construído; pode citar telas, nomes e versões que já mudaram. Para usar o sistema, veja o [índice da documentação](../README.md).

Data: 12/12/2026. Revisão geral do código, da segurança, do desempenho e das funções, feita como
revisão de engenharia antes da venda.

## Resumo

**O sistema está tecnicamente pronto para um piloto pago, com clientes acompanhados de perto.**
Ainda não recomendo a venda em escala, para qualquer cliente, sem suporte próximo. Faltam quatro
itens, e nenhum deles é de programação:

1. Assinatura digital dos instaladores (certificado de assinatura de código em nome da empresa).
2. Confirmação das licenças dos modelos de IA de terceiros, principalmente o de reconhecimento facial.
3. Teste em campo com câmeras e gravadores reais (Intelbras, Hikvision, Dahua) em 1 ou 2 clientes piloto.
4. Contrato de licença de uso (EULA), termo de tratamento de dados (LGPD) e política de suporte.

## O que foi verificado nesta revisão

| Área | Como | Resultado |
|---|---|---|
| Testes automáticos | 209 testes (API, permissões, empresas, licença, reprodução, LPR, face, veículos, backup, atualização) | **209 passaram** (Linux local e CI) |
| Todas as rotas da API (191) | Varredura: todas exigem login; nenhuma devolve erro 500; injeção de SQL; operador não altera o que não deve | Aprovado |
| Interface (27 módulos) | Navegador automatizado com 3 câmeras RTSP simuladas, abrindo cada módulo | **0 erros de console, 0 respostas de erro** |
| Vídeo | Ao vivo no mosaico, gravação contínua, exportação MP4 | Funcionando |
| Sessão | Ao sair do sistema, o vídeo ao vivo aberto para em até 30 s | Funcionando |
| Análise estática | ruff, vulture, bandit e revisão manual das montagens de SQL | Sem pendências relevantes |

## O que foi corrigido

**Segurança**
- Uma gravação que falhava no banco deixava o banco travado para as outras partes do sistema. Corrigido.
- Uma câmera nova podia reaproveitar o número de uma câmera excluída e "herdar" as gravações, os
  eventos e os marcadores dela, inclusive de outra empresa. Agora o número nunca é reaproveitado.
- O endereço da câmera aceitava arquivo local de qualquer usuário com permissão de câmeras. Agora só o
  superadministrador pode usar arquivo local, e nunca dentro da pasta de dados.
- Câmeras Xiongmai/iCSee guardavam a senha em texto puro e a mostravam na tela. Agora ela é cifrada e mascarada.
- Isolamento entre empresas reforçado: estações conectadas, alertas técnicos, perfis próprios,
  configuração global de veículos e edição de usuários com mais acesso que o editor.
- O vídeo ao vivo e os eventos em tempo real continuavam chegando depois de logout ou de bloqueio do
  usuário. Corrigido.

**LGPD**
- Antes só os eventos faciais eram apagados. Agora há retenção para todos os dados operacionais:
  eventos, imagens, anotações, passagens de placas, contagens e auditoria. O prazo pode ser definido
  por empresa (detalhes em `SEGURANCA_LGPD.md`).

**Desempenho**
- Índices novos no banco.
- O índice de gravações agora é incremental (antes regravava tudo a cada 30 s).
- A latência das câmeras é medida em paralelo (antes, 100 câmeras fora do ar levavam 5 minutos).
- O backup é verificado sem carregar o banco inteiro na memória.
- Limites de memória no rastreio de veículos e no bloqueio de login.

**Interface**
- "Ver gravação" abria o dia errado à noite (por causa do fuso UTC).
- Abas fechadas deixavam timers ativos.
- A tela fazia requisições em rajada durante muitos eventos e continuava buscando dados em abas ocultas.
- A tela não reagia quando o servidor estava reiniciando.

**Removido (estava sobrando)**
- 5 rotas antigas que já tinham substitutas (o Dashboard antigo e as gravações/exportação antigas). Uma
  delas expunha nomes de rostos sem o filtro de permissão.
- O painel antigo duplicado no front-end, funções mortas e 68 regras de CSS sem uso.

## Pontos fortes para a venda

- Pacote completo em um único produto: VMS com gravação, reprodução sincronizada, timeline, marcadores,
  mosaicos e várias telas, além dos módulos de IA (Face, LPR, Vehicle, Flow, Heatmap, cercas virtuais).
- Multiempresa, perfis e permissões personalizáveis, MFA, auditoria e LGPD já embutidos. Isso costuma
  ser decisivo em condomínios, portarias remotas e empresas de monitoramento.
- Licenciamento modular assinado: dá para vender por câmera e por módulo, com vencimento.
- Arquitetura Servidor/Cliente local com serviços vigiados, atualização com volta automática (rollback),
  backup verificado e pacote de suporte.
- Roda sem nuvem e sem mensalidade de terceiros.

## Riscos e limites (honestos)

> **Situação na 1.3.1 (dezembro de 2026):** a assinatura de código está pronta na montagem e falta só o certificado
> da empresa; o servidor foi testado com 128 câmeras por 60 minutos; o Serviço do Windows (início, parada em ordem e
> volta) é testado a cada envio. Detalhes em [MODERNIZACAO.md](MODERNIZACAO.md). A tabela abaixo é a da 1.1.1.

| Item | Risco | O que fazer |
|---|---|---|
| Instaladores sem assinatura | O Windows mostra "editor desconhecido" e antivírus podem bloquear | Comprar um certificado de assinatura de código (OV ou EV) em nome da empresa |
| Modelos de IA de terceiros | Resolvido na 1.2: reconhecimento facial trocado por YuNet (BSD-3/MIT) + SFace (Apache-2.0), com hash conferido; os pesos do OCR de placas têm licença MIT declarada | Manter o inventário em `docs/vision_face/LICENCAS_MODELOS.md` atualizado a cada modelo novo |
| Marca e modelo de veículo | Não há modelo treinado incluído (só cor, categoria e placa) | Vender como "em breve" ou treinar/licenciar um modelo |
| Teste em campo | Câmeras reais variam (firmware, codec H.265, limite de conexões) | Piloto em 1 ou 2 clientes antes da venda ampla |
| Escala | SQLite atende bem uma instalação de até cerca de 100 câmeras por servidor (teste de carga anterior) | Acima disso, usar vários servidores; PostgreSQL fica para depois |
| Testes no Windows | Feitos no CI (instalação e janela), sem reinicialização real da máquina | Validar a reinicialização e o serviço automático no piloto |
| Suporte | Não há central de chamados nem SLA definido | Definir canal, horário e prazos de atendimento |

## Recomendação de lançamento

1. **Agora**: piloto pago (com desconto) em 1 ou 2 clientes, com instalação feita pela sua equipe.
2. **Em 30 a 60 dias**: certificado de assinatura, licenças dos modelos resolvidas, contrato/EULA e
   termo LGPD prontos. Então abrir a venda para integradores.
3. **Depois**: aplicativo de celular, notificações (WhatsApp/e-mail), integração com cancelas e
   vídeo ao vivo em WebRTC. São os pedidos mais comuns nesse mercado.
