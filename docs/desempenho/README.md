# Teste de carga e dimensionamento

`scripts/teste_carga.py` mede o servidor com quantidades crescentes de câmeras e diz até quantas cada
cenário aguenta dentro dos limites. **O dimensionamento de uma instalação deve vir desta medição, feita
no servidor de produção** (mesmo processador, mesma placa de vídeo, mesmas câmeras), e não de estimativas.

## Como rodar

O teste sobe uma instância própria do Vision IA (pasta de dados temporária, outra porta, licença de teste
válida só dentro dela). Não mexe na instalação em uso, mas disputa processador e placa de vídeo com ela:
rode fora do horário de operação ou num servidor ainda não instalado.

Câmeras simuladas (precisa do [mediamtx](https://github.com/bluenviron/mediamtx/releases), licença MIT):

```
python scripts/teste_carga.py --mediamtx C:\ferramentas\mediamtx.exe
```

Câmeras reais (só leitura; um arquivo com `rtsp_principal;rtsp_extra` por linha):

```
python scripts/teste_carga.py --cameras-arquivo cameras.txt --etapas 16,32,64,128
```

Opções úteis: `--etapas 8,16,32,64,128`, `--cenarios gravacao,ao_vivo_direto,analiticos`,
`--analiticos-fps 5`, `--mosaico-fps 8`, `--limite-cpu 80`, `--hwaccel cuda`, `--testar-tudo`
(não para no primeiro resultado acima do limite). O relatório sai em `docs/desempenho/`
(`teste_carga_<data>.md` e `.json`).

## Cenários

| Cenário | O que roda |
|---|---|
| `gravacao` | Gravação contínua de todas as câmeras, ninguém assistindo |
| `ao_vivo_jpeg` | Gravação + um mosaico com todas as câmeras pelo caminho JPEG (servidor decodifica e gera imagens) |
| `ao_vivo_direto` | Gravação + um mosaico com todas as câmeras pelo vídeo direto (servidor só repassa o vídeo) |
| `analiticos` | Gravação + detecção de pessoas e veículos em todas as câmeras |
| `completo` | Gravação + analíticos + mosaico pelo vídeo direto |

Uma etapa fica **dentro do limite** quando: processador do computador abaixo do limite (80%), todas as
câmeras no ar e gravando, ao vivo com pelo menos 80% dos quadros pedidos (JPEG) ou todas as câmeras com
vídeo (direto), análises com pelo menos 80% do pedido em todas as câmeras e memória da placa de vídeo
abaixo de 90%.

## GTX 1660 e 128 câmeras

Não presuma que uma GTX 1660 (6 GB) processa todos os analíticos em todas as câmeras. Rode o teste com
`--cenarios analiticos,completo` no servidor com a placa e use a capacidade medida para decidir quantas
câmeras terão analíticos, a quantos quadros por segundo, e se é preciso uma segunda placa. O relatório
mostra o uso da placa, do decodificador de vídeo (NVDEC) e da memória de vídeo em cada etapa.

## Resultados registrados

Os relatórios de cada execução ficam nesta pasta. O de 15/12/2026 ([teste_carga_20261215_1424.md](teste_carga_20261215_1424.md))
foi medido no ambiente de desenvolvimento (4 núcleos, 15 GB, **sem placa de vídeo**), com câmeras simuladas
(1080p + 360p H.264, 15 q/s). Serve para comparar os caminhos do ao vivo; **não serve para dimensionar**
um servidor de produção nem a GTX 1660.

| Câmeras | Só gravação | Mosaico em JPEG (antigo) | Mosaico em vídeo direto (novo) |
|---:|---|---|---|
| 8 | 0,06 núcleo | 0,49 núcleo | 0,12 núcleo |
| 16 | 0,11 núcleo | 1,02 núcleo | 0,22 núcleo |
| 32 | 0,20 núcleo | 1,95 núcleo | 0,42 núcleo |
| 64 | 0,40 núcleo | 3,11 núcleos — **não aguentou** (1,2 de 8 quadros/s) | 0,82 núcleo |
| 128 | 0,75 núcleo | (não testado: já estourou em 64) | 1,59 núcleo (50% de 4 núcleos), todas com vídeo |

- Analíticos só no processador (sem GPU): com 8 câmeras a 5 análises/s ficou em ~2,7 por câmera (o
  detector no processador é o limite). Ligar o vídeo direto ao mesmo tempo **não reduziu** as análises
  (2,74 sem e 2,76 com). A capacidade de analíticos precisa ser medida no servidor com a placa de vídeo.
- Memória medida como memória exclusiva dos processos (servidor + FFmpeg): 4,5 GB com 128 câmeras
  gravando e no mosaico direto.

### IA em processo separado (Etapa 5)

Mesmo computador, 8 câmeras, 5 análises/s pedidas, 60 s de medição por cenário
([processo separado](teste_carga_20261215_1547_ia-processo.md), [no próprio servidor](teste_carga_20261215_1549_ia-local.md),
este com `VMS_IA_PROCESSO=0`). O processador e a memória somam o servidor, o processo de IA e os FFmpeg.

| Cenário | IA no processo separado (padrão) | IA no próprio servidor (antigo) |
|---|---|---|
| Analíticos | 2,55 análises/s por câmera · 1,95 núcleo · 761 MB | 2,62 · 1,93 núcleo · 748 MB |
| Completo (+ mosaico direto) | 2,71 · 1,96 núcleo · 768 MB | 2,78 · 1,90 núcleo · 756 MB |

Custo do isolamento: ~2,5% nas análises e ~13 MB de memória, dentro da variação entre medições
(a Etapa 4 mediu 2,74 e 2,76 com o mesmo código). As imagens vão por memória compartilhada; o tempo
por análise é o mesmo nos dois modos (~100 ms no processador, medido à parte).

### Distribuição da IA por prioridade (Etapa 6)

Mesmo computador (4 núcleos, sem placa de vídeo), 8 câmeras pedindo 5 análises/s, IA no limite, 2 câmeras
de prioridade alta, 4 normais e 2 baixas (`--prioridades 25,50,25`), economia por movimento ligada, 60 s
de medição, duas rodadas de cada modo (relatórios da primeira: [sem distribuição](teste_carga_20261215_1656_sem-distribuicao.md),
comportamento anterior com `VMS_IA_DISTRIBUIR=0`; [com distribuição](teste_carga_20261215_1731_com-distribuicao.md), padrão).

| | Sem distribuição (antes) | Com distribuição (padrão) |
|---|---|---|
| Espera na fila do detector (média) | 540 e 634 ms | 299 e 277 ms |
| Espera no pior trecho de 10 s | 667 e 831 ms | 651 e 579 ms |
| Análises por câmera (conferência da imagem) | 2,79 e 2,60 de 5 | 3,84 e 3,96 de 5 |
| Detector por câmera: alta / normal / baixa | 0,92 / 0,92 / 0,90 e 0,77 / 0,78 / 0,79 por s | 1,12 / 0,80 / 0,57 e 1,16 / 0,77 / 0,55 por s |
| Detector no total | 7,3 e 6,2 imagens/s | 6,6 e 6,5 imagens/s |
| Processador · memória | 47,8% · 759 MB | 48,7% · 760 MB |

- **Atraso médio das análises cai pela metade**: só 85% da capacidade medida é distribuída, a fila fica
  mais curta. O pior trecho melhora menos: neste computador o limite é o processador inteiro (8 vídeos +
  IA em 4 núcleos), e a capacidade do detector oscila com a decodificação.
- **Prioridade respeitada**: as câmeras de prioridade alta recebem cerca de 2 vezes o detector das de
  prioridade baixa (pesos 4:2:1; a diferença real é menor porque o vídeo tem trechos parados, em que a
  câmera não pede o detector). Antes, todas recebiam o mesmo.
- **Mais análises**: o detector é que é dividido (balde de fichas por câmera), não as análises. A
  conferência de movimento continua no ritmo pedido e, quando a imagem muda e há ficha, o detector roda na
  hora. A primeira versão desta etapa dividia as análises e ficou **pior** neste teste (1,31 análises/s por
  câmera, porque com análises espaçadas quase toda imagem muda e precisa do detector); o desenho foi
  trocado antes da entrega por causa dessa medição.
- No servidor com a GTX 1660, repita com `--prioridades 25,50,25` e compare com `--sem-distribuicao`, e use
  o botão **Medir capacidade** (Desempenho da IA) para ver imagens/s por lote e a memória de vídeo por sessão.
