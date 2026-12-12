# Avaliação de precisão — FAR, FRR, EER e ROC

Script: `scripts/face_avaliacao.py`.

## Resultado preliminar (vídeos de teste, SFace + YuNet)

| Vídeo | Pares genuínos | Pares impostores | EER | Limiar no EER | AUC | Limiar FAR 0,1% (FRR) |
|---|---|---|---|---|---|---|
| walking-and-pause | 8.977 | 9.456 | 0,10% | 0,39 | 1,0000 | 0,39 (0,1%) |
| walking | 131 | 110 | 2,05% | 0,33 | 0,9990 | 0,37 (8,4%) |

Relatórios com a curva completa: [walking-and-pause](avaliacao_video_walking-and-pause.md) ·
[walking](avaliacao_video_walking.md).

O limiar padrão do sistema (**0,42**) fica acima do ponto de FAR 0,1% nas duas amostras: prioriza
evitar falsos alertas, ao custo de mais rostos verdadeiros ficarem como "desconhecido" e precisarem de
revisão.

## Limitações (importante)

- **Amostra pequena e sem rótulos**: cada rastro contínuo de rosto vira uma "identidade" (5 a 7
  rastros), e os pares genuínos vêm do mesmo trecho de vídeo. O resultado é **otimista** e serve para
  conferir funcionamento e ordem de grandeza, não para aprovar o módulo.
- **Não há avaliação por grupo demográfico** nesta entrega: ela exige um conjunto rotulado, representativo
  e **autorizado pelos titulares**. Conjuntos acadêmicos públicos (LFW, VGGFace2 etc.) têm restrições de
  uso e não foram usados.

## Avaliação recomendada antes de produção

1. Reúna fotos autorizadas do próprio local (uma pasta por pessoa, 2+ fotos por pessoa, de dias e
   câmeras diferentes).
2. Opcional: `grupos.csv` com `pessoa;grupo` para medir cada grupo separadamente.
3. Rode:

```bash
python scripts/face_avaliacao.py pasta --base conjunto/ --grupos grupos.csv --saida avaliacao_local.md
```

4. Ajuste o limiar (Configurações) pelo ponto de FAR aceito pelo cliente e guarde o relatório junto do RIPD.
