# Operação

## Dashboard

Câmeras ativas, eventos do dia, alertas pendentes, tempo médio de resposta, pessoas e veículos do dia,
câmeras ao vivo, alertas inteligentes, movimentação por hora, mapa de calor e identificação (rostos e
placas). Cada operador só vê as câmeras e eventos do seu acesso.

## Monitoramento

Mosaicos de 1, 4, 6, 8, 9, 10, 13, 16, 25 e 36 câmeras, mosaicos próprios, favoritos, tour, HD/SD por
quadro, PTZ, janelas extras para outros monitores. Clique duplo amplia; botão direito abre as ações.

## Central de eventos

Menu Eventos. Cada ocorrência tem **categoria** (segurança, LPR, face, fluxo, dispositivos, sistema),
**prioridade** (crítica, alta, média, baixa), **situação** e **responsável**.

| Situação | Quando |
|---|---|
| Novo | Chegou e ninguém atendeu |
| Em atendimento | Um operador assumiu |
| Encaminhado | Passado para outra pessoa/equipe (com comentário) |
| Resolvido / Falso positivo / Encerrado | Finalizada (com o motivo) |

Na ocorrência: foto, vídeo do momento (reprodução), comentários, histórico de ações (quem fez o quê e
quando), assumir, encaminhar, mudar prioridade e encerrar. A fila mostra primeiro as abertas por
prioridade; "Só os meus" filtra as atribuídas ao usuário. Leituras informativas (placa de lista
permitida, rosto conhecido, cruzamento de linha) já nascem encerradas para não poluir a fila.

## Vision LPR (placas)

- **Leituras e cadastro**: histórico diário com busca tolerante a O/0, I/1, B/8, S/5; cadastro de
  placas com lista (permitida, monitorada, bloqueada, visitante), dono, modelo, cor, unidade e validade
  da autorização (vencida = "Autorização vencida").
- **Entradas e saídas**: cada câmera de LPR tem o sentido (entrada, saída ou ambos). A saída é ligada à
  última entrada da mesma placa e o tempo de permanência é calculado. "Veículos no local" lista quem
  entrou e não saiu.
- **Regras**: o que gera alerta (listas, câmeras, setor, sentido, prioridade). Ex.: "não cadastrados na
  entrada da garagem → prioridade alta".
- **Revisão**: leituras de baixa confiança para conferência humana. A correção fica registrada
  (original → corrigida, por quem) e reavalia as listas e as regras.

## Vision Face (reconhecimento facial)

Antes de cadastrar pessoas ou ligar o reconhecimento, o administrador precisa registrar a **política de
uso (LGPD)**: finalidade, base legal, encarregado, contato para o titular, prazos de retenção e aviso
no local. Sem a política o sistema recusa ligar o reconhecimento facial.

- O resultado é sempre uma **correspondência candidata** com a similaridade (%), nunca uma
  identificação definitiva.
- Com "validação humana" ligada (padrão), cada correspondência entra na fila de **validação**, onde o
  operador confirma ou rejeita (fica registrado).
- Cada cadastro tem base legal, finalidade, consentimento e validade; vencido, deixa de ser comparado e
  é apagado pela rotina diária.
- "Dados do titular" exporta tudo o que existe sobre a pessoa (cadastro, fotos e eventos) para atender
  pedidos de acesso; "Excluir" apaga cadastro, fotos e vetores faciais.

## Vision Flow (fluxo)

Relatório de entradas e saídas (linhas virtuais) por hora, dia, semana ou mês, por câmera, com pico,
saldo e gráfico; exporta em PDF, Excel e CSV.

## Vision Heatmap

Mapa de **circulação** (por onde as pessoas passam) ou de **permanência** (onde ficam paradas), por
período, com **comparação** lado a lado com outro período, total de pessoas e permanência média.

## Reprodução das gravações do DVR/NVR (Intelbras NVD, Hikvision)

Em **Reprodução**, escolha a câmera e, em "Gravações de", o **Gravador**. Funciona para:

- câmeras importadas em **Gravadores → Adicionar DVR/NVR**;
- câmeras cadastradas direto pelo endereço RTSP do gravador (Intelbras/Dahua
  `rtsp://usuário:senha@IP:554/cam/realmonitor?channel=N...`, Hikvision `/Streaming/Channels/N01`):
  o Vision IA reconhece o aparelho e o canal pelo próprio endereço.

A lista dos trechos gravados vem da API HTTP do gravador (CGI ou, nos firmwares Intelbras com o CGI
desligado, a mesma API da página web do aparelho). O vídeo vem pelo RTSP. Se a lista não puder ser lida
(porta HTTP diferente, API bloqueada), aparece o aviso e ainda dá para **clicar no horário** na linha do tempo
para assistir e exportar.

Se nada abrir: confira usuário e senha (os mesmos do ao vivo), a porta RTSP (554) e se o relógio do
gravador está certo (as gravações são pedidas pelo horário do aparelho).

## Relatórios

Eventos, leituras de placa, entradas/saídas, fluxo, disponibilidade das câmeras, resumo gerencial,
correções de placa e auditoria, por período, em **PDF, Excel (.xlsx) ou CSV**. Toda exportação fica
registrada na auditoria.
