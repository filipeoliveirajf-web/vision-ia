# Arquitetura do Vision Face

## Componentes

| # | Componente | Arquivo | Responsabilidade |
|---|---|---|---|
| 1 | Hardware Manager | `app/face/hardware.py` | Detecta NVIDIA/Intel, drivers e provedores do ONNX Runtime; escolhe o backend com fallback |
| 2 | Model Registry | `app/face/modelos.py` | Inventário, SHA-256, licença declarada, registro de modelo próprio |
| 3 | Face Manager | `app/face/servico.py` | Carrega detector, reconhecedor e galeria; troca de backend quando a placa falha |
| 4 | Detecção | `app/face/deteccao.py` | Adaptadores YuNet (padrão) e SCRFD (só com licença própria) |
| 5 | Qualidade | `app/face/qualidade.py` | Tamanho, nitidez, brilho, saturação, pose, oclusão, erro de alinhamento |
| 6 | Alinhamento | `app/face/qualidade.py` | Transformação de similaridade pelos 5 pontos para 112×112 |
| 7 | Assinatura | `app/face/reconhecimento.py` | Embedding normalizado (SFace, 128 dimensões) |
| 8 | Galeria | `app/face/galeria.py` | Matriz em memória por modelo, filtrada por empresa e coleção; busca 1:1 e 1:N |
| 9 | Criptografia | `app/face/cripto.py` | AES-256-GCM, chaves versionadas, rotação |
| 10 | Pipeline | `app/face/pipeline.py` | Fila por câmera, trabalhadores, descarte de quadros velhos, métricas |
| 11 | Eventos | `app/face/eventos.py` | Correspondência candidata, evidência, alerta, estados de revisão |
| 12 | LGPD | `app/face/lgpd.py` | Retenção, exclusão segura, relatório, RIPD, pedidos do titular |
| 13 | Licença | `app/face/licenca.py` | Recursos FACE_* e limites (câmeras, cadastros) |
| 14 | API e interface | `app/face/api.py`, `web/face.js` | Rotas com permissão + licença; telas do módulo |

## Fluxo de uma câmera

```mermaid
flowchart LR
  CAM[Câmera RTSP] --> FF[FFmpeg<br/>decodificação]
  FF --> AN[Analíticos<br/>pessoas]
  AN -->|quadro + rastros| SUB[submit<br/>limite de FPS]
  SUB --> Q[(fila por câmera<br/>2 quadros)]
  Q --> W[trabalhador]
  W --> DET[detecção YuNet]
  DET --> QUA[qualidade]
  QUA -->|reprovado| X[guarda só a melhor foto]
  QUA --> ALI[alinhamento 112x112]
  ALI --> EMB[assinatura SFace]
  EMB --> CAP[captura<br/>melhor foto da passagem]
  EMB --> GAL[galeria 1:N<br/>empresa + coleções]
  GAL --> EV[evento candidato<br/>pendente]
  EV --> REV[revisão humana]
  EV --> AL[alerta / pop-up]
```

- **Backpressure**: cada câmera tem uma fila curta; quando está cheia, o quadro mais antigo sai. Quadros
  com mais de 3 s de atraso não são analisados. Uma câmera nunca é processada por dois trabalhadores ao
  mesmo tempo (sem duplicidade) e uma câmera lenta não atrasa as outras.
- **Rastros**: no modo *pessoas*, o rosto só é procurado dentro de pessoas rastreadas, com um número
  máximo de tentativas por pessoa; no modo *direto*, o quadro inteiro é analisado.
- **Fluxo principal**: a pessoa é localizada na imagem analisada (normalmente a secundária) e o rosto é procurado no
  mesmo lugar do fluxo principal, que tem mais pixels. Desligável por câmera; sem o fluxo principal, usa a imagem analisada.
- **Captura**: cada passagem grava uma foto (`app/face/capturas.py`) já no primeiro quadro com qualidade e a troca se
  aparecer uma melhor, mesmo depois de identificar (até 12 olhadas, uma por segundo). A nota da foto favorece rosto de
  frente, inteiro e nítido. Se nenhum quadro teve qualidade para comparar, nada é gravado; com
  `capture_low_quality` ligado, a melhor foto é gravada quando a pessoa sai de cena, marcada como tal. As passagens da mesma pessoa
  na câmera são juntadas pela assinatura (até 6 ângulos na memória) e, para fotos ruins, também pelo lugar e momento;
  dois rostos em lugares diferentes do mesmo quadro nunca são juntados. Ajuste: `capture_merge_min`.
- **Falha de gravação**: se o banco recusar uma gravação, o evento fica numa fila de nova tentativa; se a
  correspondência não puder ser gravada, o evento é removido (sem órfãos nem duplicados).

## Backends

`auto` tenta NVIDIA → Intel → processador. NVIDIA usa TensorRT/CUDA (`onnxruntime-gpu`) ou DirectML;
Intel usa OpenVINO (`onnxruntime-openvino`) ou DirectML. Após 3 erros seguidos de inferência o backend é
marcado como falho e o serviço recarrega no próximo. Com `cpu_fallback` desligado, o serviço para e
mostra o erro no painel. Detalhes em [GUIA_GPU.md](GUIA_GPU.md).

## Dados

| Tabela | Conteúdo |
|---|---|
| `persons` | Cadastro: nome, documento, empresa, finalidade, base legal, validade, situação |
| `face_embeddings` | Assinaturas cifradas (`VFT…`) e foto de referência cifrada (`VFI…`) por modelo |
| `face_collections`, `face_collection_members` | Coleções (listas) por empresa, com prioridade e alerta |
| `face_matches` | Correspondências: câmera, similaridade, limiar, qualidade, candidatas, estado de revisão |
| `face_captures` | Capturas: câmera, hora, foto (`data/face_capturas/`) e assinatura cifradas, pessoa sugerida, conferência |
| `face_person_history` | Histórico do titular (cadastro, alteração, exportação, exclusão) |
| `face_requests` | Pedidos do titular (acesso, correção, exclusão) com prazo |
| `face_models` | Modelos próprios registrados (hash, licença declarada) |

A galeria fica em memória como matriz `float32` normalizada (busca por produto interno), reconstruída a
partir dos templates cifrados ao iniciar e atualizada a cada cadastro. Isolamento: toda busca filtra por
empresa (`company_id`) antes de comparar.

## Decisões

| Pedido | Decisão | Motivo |
|---|---|---|
| DeepStream | Não usado | Não roda no Windows nem em placas Intel; ONNX Runtime cobre NVIDIA e Intel |
| PostgreSQL + pgvector | SQLite + galeria em memória | Instalação local simples; busca exata em milissegundos até dezenas de milhares de cadastros |
| InsightFace / EdgeFace | Substituídos por YuNet + SFace | Pesos públicos sem licença comercial |
| Identificação definitiva | Correspondência candidata + revisão | LGPD e redução de dano por falso positivo |
