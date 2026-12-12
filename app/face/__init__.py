"""Vision Face — reconhecimento facial profissional integrado ao Vision IA.

Componentes (cada um num arquivo, com contrato de entrada/saída documentado no próprio módulo):

    Face Manager ............ servico.py     (carrega modelos, escolhe o backend, recupera falhas)
    Face Capture ............ pipeline.py    (recebe quadros das câmeras, fila limitada por câmera)
    Face Detection .......... deteccao.py    (YuNet; SCRFD só com modelo de licença comercial registrada)
    Face Alignment .......... qualidade.py   (alinhamento por 5 pontos e erro do alinhamento)
    Face Quality ............ qualidade.py   (nitidez, iluminação, exposição, tamanho, ângulos, oclusão)
    Face Recognition ........ reconhecimento.py (assinatura facial: SFace; ArcFace/compatível registrado)
    Face Matching ........... galeria.py     (busca 1:1 e 1:N por empresa e coleção autorizada)
    Face Tracking ........... pipeline.py    (rastreio: um rosto é identificado uma vez por passagem)
    Face Database ........... galeria.py + cripto.py (modelos biométricos cifrados AES-256-GCM)
    Face Event Manager ...... eventos.py     (correspondências e revisão humana)
    Face Alert Manager ...... eventos.py     (alertas por coleção e prioridade)
    Face API ................ api.py         (rotas /api/face/*)
    Face License Manager .... licenca.py     (recursos FACE_* e limites da licença)
    Face Audit .............. lgpd.py + app/auditoria.py (registro de consultas e alterações)
    Face Performance Monitor  pipeline.py + hardware.py (vazão, latência, CPU, GPU, memória)

Regras que valem para todo o pacote:
- uma correspondência do algoritmo é sempre uma CANDIDATA; quem confirma é um operador autorizado;
- nenhum dado biométrico (assinatura facial) vai para log;
- o vídeo e a gravação nunca dependem do reconhecimento facial (filas separadas, descarte controlado);
- só entram modelos com origem, integridade (SHA-256) e licença comercial conferidas (modelos.py).
"""
