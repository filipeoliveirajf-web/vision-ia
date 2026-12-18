# Capacidade medida por hardware

Gerado por `scripts/relatorio_capacidade.py` a partir dos relatórios desta pasta. **Só entram números medidos**, no computador em que foram medidos, com o link do relatório de origem. "≥ N" quer dizer que nenhuma etapa testada passou do limite: a capacidade real pode ser maior e não foi medida. Nada aqui vale para outro computador, outras câmeras ou outra placa de vídeo: para dimensionar uma instalação, rode a bancada no hardware dela (veja [README.md](README.md)).

## processador não identificado (x86_64) · 4 núcleos físicos / 4 lógicos · 15.7 GB · sem placa de vídeo

Medições antigas, de antes da identificação do modelo do processador nos relatórios.

### Servidor Vision IA (por cenário)

| Data | Origem do vídeo | Aceleração | Cenário | Câmeras dentro do limite | Maior etapa testada | Relatório |
|---|---|---|---|---|---:|---|
| 2026-12-15 14:24 | simulada | processador | Só gravação | ≥ 128 (nenhuma etapa testada passou do limite) | 128 | [teste_carga_20261215_1424.md](teste_carga_20261215_1424.md) |
| 2026-12-15 14:24 | simulada | processador | Gravação + mosaico em JPEG | 32 | 64 | [teste_carga_20261215_1424.md](teste_carga_20261215_1424.md) |
| 2026-12-15 14:24 | simulada | processador | Gravação + mosaico em vídeo direto | ≥ 128 (nenhuma etapa testada passou do limite) | 128 | [teste_carga_20261215_1424.md](teste_carga_20261215_1424.md) |
| 2026-12-15 14:24 | simulada | processador | Gravação + analíticos | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1424.md](teste_carga_20261215_1424.md) |
| 2026-12-15 14:24 | simulada | processador | Gravação + analíticos + mosaico | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1424.md](teste_carga_20261215_1424.md) |
| 2026-12-15 15:47 | simulada | processador | Gravação + analíticos | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1547_ia-processo.md](teste_carga_20261215_1547_ia-processo.md) |
| 2026-12-15 15:47 | simulada | processador | Gravação + analíticos + mosaico | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1547_ia-processo.md](teste_carga_20261215_1547_ia-processo.md) |
| 2026-12-15 15:49 | simulada | processador | Gravação + analíticos | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1549_ia-local.md](teste_carga_20261215_1549_ia-local.md) |
| 2026-12-15 15:49 | simulada | processador | Gravação + analíticos + mosaico | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1549_ia-local.md](teste_carga_20261215_1549_ia-local.md) |
| 2026-12-15 16:56 | simulada | processador | Gravação + analíticos | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1656_sem-distribuicao.md](teste_carga_20261215_1656_sem-distribuicao.md) |
| 2026-12-15 17:31 | simulada | processador | Gravação + analíticos | 0 (nem a menor etapa ficou dentro do limite) | 8 | [teste_carga_20261215_1731_com-distribuicao.md](teste_carga_20261215_1731_com-distribuicao.md) |

## Intel(R) Xeon(R) Processor @ 2.30GHz · 4 núcleos físicos / 4 lógicos · 15.7 GB · sem placa de vídeo

### Servidor Vision IA (por cenário)

| Data | Origem do vídeo | Aceleração | Cenário | Câmeras dentro do limite | Maior etapa testada | Relatório |
|---|---|---|---|---|---:|---|
| 2026-12-18 23:10 | simulada | processador | Só gravação | ≥ 256 (nenhuma etapa testada passou do limite) | 256 | [teste_carga_20261218_2310_d8-servidor.md](teste_carga_20261218_2310_d8-servidor.md) |
| 2026-12-18 23:10 | simulada | processador | Gravação + mosaico em vídeo direto | 128 | 256 | [teste_carga_20261218_2310_d8-servidor.md](teste_carga_20261218_2310_d8-servidor.md) |

### Central de Infraestrutura (servidores simulados)

| Data | Câmeras por servidor | Eventos por câmera/min | Câmeras dentro do limite | Servidores | Central + PostgreSQL (processador) | Atraso dos eventos p95 | Telas p95 | Reconexão de todos | Relatório |
|---|---:|---:|---|---:|---:|---:|---:|---:|---|
| 2026-12-18 23:18 | 16 | 2.0 | ≥ 1024 (nenhuma etapa testada passou do limite) | 64 | 7.1% | 0.24 s | 85 ms | 0.91 s | [bancada_central_20261218_2326_padrao.md](bancada_central_20261218_2326_padrao.md) |
| 2026-12-18 23:27 | 4 | 2.0 | ≥ 1024 (nenhuma etapa testada passou do limite) | 256 | 10.1% | 0.23 s | 187 ms | 4.99 s | [bancada_central_20261218_2336_servidores-pequenos.md](bancada_central_20261218_2336_servidores-pequenos.md) |
| 2026-12-18 23:36 | 16 | 20.0 | ≥ 1024 (nenhuma etapa testada passou do limite) | 64 | 10.4% | 0.24 s | 101 ms | 0.74 s | [bancada_central_20261218_2339_eventos-intensos.md](bancada_central_20261218_2339_eventos-intensos.md) |

