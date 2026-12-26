# Vision Vehicle — Inteligência veicular (0.19)

Módulo do servidor que identifica **cor, categoria e (com modelo instalado) marca, modelo e geração** de cada
veículo que passa pelas câmeras, cruza com a leitura de placa e com o cadastro, e guarda tudo para busca.
Licenciado junto com o **Vision LPR**; permissões `vehicles.view / review / reid / manage`.

## O que é real e o que depende de você

| Recurso | Situação |
|---|---|
| Detecção, rastreio, seleção do melhor quadro, recorte | Real (mesmo pipeline do LPR). |
| **Cor** (12 classes) e **categoria** (carro, moto, ônibus, caminhão, bicicleta) | Real. Cor por análise da carroceria (ignora vidros, faróis, rodas, sombras). Validada em imagens sintéticas; **a precisão em campo não foi medida**. |
| **Marca / modelo / geração** | **Exige um pacote de modelo ONNX.** Nenhum acompanha o produto. Sem modelo, ficam "não identificado" — o sistema nunca inventa. |
| Cruzamento placa × cadastro × imagem, alerta de divergência | Real. |
| Consulta a API externa de veículos | Estrutura pronta (HTTP configurável, cache, limite, auditoria). Precisa de um provedor **contratado e autorizado** e da chave dele. |
| Re-ID entre câmeras | Real, mas com descritor de aparência simples (cor + contornos). Um modelo Re-ID treinado pode ser instalado como pacote. |
| GPU NVIDIA (CUDA) | Usada pelo ONNX Runtime quando disponível; senão CPU. Não testado em GPU nesta entrega. |
| Capacidade para 64+ câmeras | Arquitetura preparada (filas, limites, descarte); **não foi medida em hardware real**. |

### Sobre modelos (VMMR)
O **UFPR-VeSV** é só um *dataset* (26 marcas, 136 modelos, ~25 mil imagens), sem pesos prontos e
liberado só para pesquisa acadêmica: não serve para um modelo de uso comercial. Para ter marca/modelo
é preciso treinar (ou licenciar) um classificador e empacotá-lo, respeitando a licença dos dados e dos pesos.
O módulo foi feito para receber esse modelo e para a base poder crescer com novas versões.

## Fluxo

captura → detecção → rastreio → **seleção do melhor quadro por veículo** (nitidez, tamanho, não cortado) →
recorte (HD quando há stream de alta) → fila prioritária → **trabalhadores** (cor, categoria, modelo, descritor) →
leitura de placa (OCR do LPR) → cruzamento → gravação no banco + imagens criptografadas → distribuição em tempo real às estações (SSE).

- Não há reconhecimento completo em todo quadro: limite de FPS por câmera, qualidade mínima, reanálise só se o novo quadro for ≥ 1,35× melhor, máximo de análises por veículo.
- Fila com prioridade (placa lida > primeira análise > reanálise), limite de pendentes por câmera e contador de descartes. Sobrecarga **descarta análise**, nunca atrapalha gravação, reprodução ou monitoramento.
- Falhas de inferência são registradas (`vehicle_failures`) e o serviço continua.

## Confiança por atributo

Cada atributo (marca, modelo, geração, cor, categoria) tem pontuação própria:

- **Alta** (≥ limiar alto): mostrado normalmente.
- **Média**: mostrado como **"provável"**.
- **Baixa**: **"não identificado"** / inconclusivo.
- A **geração** só aparece como confirmada acima de um limiar próprio, mais alto.
- A pontuação é a do modelo, **não é probabilidade calibrada** — a tela e a API dizem isso. A taxa de acerto do painel do servidor só usa registros **conferidos por operadores**.

Limiares ficam em *Inteligência → Veículos → Ajustes de veículos*.

## Pacote de modelo

Arquivo `.zip` com `model.onnx` e `manifest.json` (gerado por `scripts/pacote_modelo_veiculos.py`):

```json
{ "task": "vmmr", "id": "meu-modelo", "version": "1.0", "name": "…", "license": "…",
  "classes": [{"make": "Volkswagen", "model": "Gol", "generation": "G6"}, …],
  "input": {"size": [224, 224], "mean": [...], "std": [...]}, "sha256": "…" }
```

Na instalação o servidor confere SHA-256, nomes de arquivo seguros, **licença informada**, número de classes
compatível com a saída do modelo e executa um teste de inferência. Várias versões convivem; troque a ativa a qualquer
momento; modelo ativo não pode ser removido. Tarefas: `vmmr` e `reid`.

## Cruzamento e divergência

Comparam-se marca, modelo e cor da imagem com o cadastro (local ou API externa), considerando apelidos
(VW = Volkswagen) e cores próximas. Resultados: compatível, divergente, inconclusivo (pouca luz/baixa confiança) ou
sem cadastro. Atributos de confiança baixa não entram na comparação.

**Divergência gera um alerta de conferência humana**, nunca uma conclusão de fraude. A origem de cada dado
(IA, cadastro local, API externa, operador) é guardada e exibida. A identificação visual **não depende** da API.

## Re-ID entre câmeras

"Buscar em outras câmeras" lista passagens parecidas com pontuação e rótulo **possível** / **provável**.
Indica semelhança, **não identidade**; placas diferentes excluem o candidato.

## Segurança e LGPD

- Imagens (recorte e cena) gravadas **criptografadas** (AES-GCM) e servidas só a quem tem permissão e acesso à câmera/empresa.
- Chave da API externa guardada criptografada e **nunca devolvida** pela API; HTTP sem TLS só para localhost.
- Consultas, consultas externas, revisões e trocas de modelo vão para a **auditoria**.
- Retenção configurável (dias) com limpeza automática; vale também para as imagens.
- Isolamento por empresa e por câmera, inclusive no tempo real.
- Finalidade e base legal do tratamento de placas/veículos são do controlador; veja `SEGURANCA_LGPD.md`.

## Testes

`tests/test_veiculos.py` (18 testes): cor com variação de luz/ruído e noite, qualidade, validação de pacotes,
tiers, cruzamento, pipeline ponta a ponta com placa tardia, filtros, revisão, Re-ID, permissões, fila/falhas, API externa
(cache, chave protegida, https), retenção. O classificador ONNX dos testes é um modelo minúsculo **só de teste**.

**Ainda não testado:** modelo VMMR real, imagens reais (chuva, oclusão, ângulos), carga com 16/32/64 câmeras,
GPU CUDA. Faça a validação com imagens do seu local antes de depender dos resultados.
