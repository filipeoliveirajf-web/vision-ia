# Teste de integração — 2026-12-16T01:13:52

Máquina: x86_64 · 4 núcleos · 15.7 GB · Linux 6.18.44-fc-v2641 · sem placa de vídeo. 4 câmeras simuladas (1080p + 360p H.264, vídeo `face-demographics-walking.mp4`), trechos de gravação de 30 s.

**Resultado: todas as verificações passaram**

| Verificação | Resultado | Tempo | Detalhe |
|---|---|---:|---|
| Servidor sobe (supervisor, HTTP e HTTPS) | ok | 0.8 s | HTTP em 0.8 s; HTTPS com o certificado anunciado; login ok |
| Cadastro das câmeras (no ar e gravando) | ok | 2.1 s | 4 câmeras no ar e gravando em 2.0 s |
| Ao vivo direto (mosaico com todas as câmeras) | ok | 3.9 s | vídeo em todas as câmeras (primeiro pacote em até 2.1 s); imagem JPEG ok |
| Analítico gera evento (cerca virtual, pessoa) | ok | 8.0 s | evento de intrusão 8.0 s depois de ligar o analítico; chegou em tempo real; imagem do evento ok |
| Gravação, imagem da gravação e exportação | ok | 26.5 s | trechos fechados em 26 s; imagem da gravação ok; exportação de 10 s → 10.0 s, hash ok |
| Marcador de ocorrência | ok | 0.0 s | marcador criado e listado |
| Falha: câmera cai e volta | ok | 22.2 s | queda percebida em 14.6 s com evento; de volta e gravando 4.6 s depois que o sinal voltou |
| Falha: FFmpeg da gravação morre | ok | 6.0 s | novo FFmpeg da gravação em 2.0 s; gravação continua; sem duplicado |
| Falha: processo de IA morre (ao vivo e gravação continuam) | ok | 11.5 s | novo processo de IA em 1.5 s; detector rodando de novo (conferido 12 s após a queda, numa janela de 10 s toda depois da volta); ao vivo e gravação sem interrupção (76 KB de vídeo durante a queda) |
| Falha: servidor morre (supervisor reinicia) | ok | 6.9 s | servidor de volta em 3.8 s (supervisor), câmeras gravando 6.8 s após a queda; sessão mantida; um gravador por câmera; ao vivo voltou sozinho |
| Backup e teste de restauração | ok | 0.1 s | backup restaurado inteiro na pasta de teste (9 conferências) |
| Continuidade da gravação | ok | 1.6 s | câmera 1: 3.5 s sem gravar em 81 s (maior 3.5 s); câmera 2: 24.6 s sem gravar em 81 s (maior 21.0 s); câmera 3: 6.5 s sem gravar em 81 s (maior 3.5 s); câmera 4: 3.5 s sem gravar em 81 s (maior 3.5 s) |
| Parada controlada (sem processos órfãos) | ok | 0.7 s | supervisor saiu com código 0; nenhum FFmpeg ou processo de IA ficou rodando |

## Recuperação das falhas provocadas

- **Câmera cai e volta**: camera = 2, percebida s = 14.6, voltou s = 4.6, evento = True
- **FFmpeg da gravação morto**: camera = 3, voltou s = 2.0
- **Processo de IA morto**: novo processo s = 1.5, detector conferido s = 11.5, ao vivo bytes durante = 78772
- **Servidor morto (queda)**: voltou s = 3.8, cameras s = 6.8, sessao mantida = True, gravadores por camera = {1: 1, 2: 1, 3: 1, 4: 1}, ao vivo voltou = True
- **Buracos na gravação (duração real dos arquivos)**: por camera = {1: {'buracos': 1, 'segundos_sem_gravar': 3.5, 'maior_s': 3.5, 'fora_das_falhas': [], 'periodo_s': 81.2}, 2: {'buracos': 2, 'segundos_sem_gravar': 24.6, 'maior_s': 21.0, 'fora_das_falhas': [], 'periodo_s': 81.2}, 3: {'buracos': 2, 'segundos_sem_gravar': 6.5, 'maior_s': 3.5, 'fora_das_falhas': [], 'periodo_s': 81.2}, 4: {'buracos': 1, 'segundos_sem_gravar': 3.5, 'maior_s': 3.5, 'fora_das_falhas': [], 'periodo_s': 81.2}}
- **Parada controlada**: segundos = 0.7, processos encerrados = 12

## Servidor durante o teste

2.1 min, 62 amostras, 1 reinício(s) provocado(s). Memória 137 → 156 MB (pico 179); threads 16 → 57 (pico 57); arquivos abertos 18 → 67 (pico 72). Depois da queda provocada, o servidor recomeça do zero: compare o fim com o início do processo novo, não do antigo.
