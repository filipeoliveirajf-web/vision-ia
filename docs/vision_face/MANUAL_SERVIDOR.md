# Manual do servidor — Vision Face

## 1. Instalação

O reconhecimento facial já vem no instalador do **Vision IA Servidor 1.2** (Windows 10/11 ou Server
2019+). Os modelos faciais (YuNet + SFace) são instalados em `models\` e conferidos por SHA-256 a cada
carga. Não há instalação separada.

Pelo código-fonte (Linux/Windows):

```bash
pip install -r requirements.txt
./scripts/baixar_modelos.sh
```

## 2. Primeiros passos (ordem obrigatória)

1. **Licença** com o módulo FACE (Administração → Licença). Veja [LICENCIAMENTO.md](LICENCIAMENTO.md).
2. **Política LGPD** da empresa: Inteligência → Reconhecimento Facial → **LGPD**. Finalidade,
   base legal, encarregado (DPO), contato do titular e retenção. Sem isso nada é processado.
3. **Perfis**: dê as permissões `face.*` só a quem precisa (Administração → Usuários e auditoria → Perfis de acesso). Veja [SEGURANCA.md](SEGURANCA.md).
4. **Câmeras**: Cercas e Analíticos → câmera → *Reconhecimento facial*: ligar, modo (*pessoas* ou
   *direto*), análises por segundo, menor rosto em pixels, limiar próprio, coleções e alerta de
   desconhecido.
5. **Cadastros**: aba **Pessoas** ([MANUAL_CADASTRO.md](MANUAL_CADASTRO.md)).

## 3. Configurações (aba Configurações)

| Ajuste | Padrão | Observação |
|---|---|---|
| Backend | `auto` | `auto`, `nvidia`, `intel`, `cpu`; veja [GUIA_GPU.md](GUIA_GPU.md) |
| Usar o processador se a placa falhar | ligado | Desligado: o serviço para e mostra o erro |
| Detector / reconhecimento | YuNet 320 / SFace | Trocar o reconhecimento reprocessa os cadastros |
| Limiar de similaridade | 0,42 (SFace) | Calibrado: FAR < 0,1% na amostra; ajuste com a avaliação local |
| Candidatas por ocorrência | 3 | Guardadas para o revisor |
| Qualidade mínima | 40 px, nitidez 8, brilho 45–215, giro 35°, inclinação 30°, oclusão 25% | Fotos de cadastro e ocorrências |
| Análises por segundo (padrão da câmera) | 4 | A câmera pode definir o seu |
| Fila por câmera | 2 quadros | O excedente é descartado (sem atraso acumulado) |
| Trabalhadores | 0 (automático) | Aumente com GPU |
| Retenção das ocorrências | 90 dias | A política da empresa pode encurtar |
| Espaço máximo das evidências | 2048 MB | As mais antigas saem primeiro |
| Guardar capturas de rosto por | 30 dias | A política da empresa pode encurtar |
| Juntar capturas da mesma pessoa por | 30 min | Tempo sem aparecer na câmera para virar outra captura (no mínimo uma por dia) |
| Limite de espaço das capturas | 2048 MB | As mais antigas saem primeiro |
| Guardar também rostos sem qualidade para comparar | desligado | Ligado, quem passou só de lado, borrado ou no escuro também deixa uma foto |

**Capturas.** Por padrão, toda câmera com reconhecimento facial guarda a foto de quem passa, **inclusive de pessoas não
cadastradas** (dado pessoal sensível: informe isso no aviso do local e no RIPD). Para desligar numa câmera: *Cercas e
analíticos → câmera → Guardar a foto de todo rosto que passar*. A opção *Usar o fluxo principal* deixa o rosto maior e
usa mais processador, porque o servidor decodifica também o vídeo em alta enquanto há gente na cena. As capturas não vão no
backup, e a busca em vários servidores pela Central procura só nas ocorrências.

## 4. Modelos

A aba Configurações → Modelos mostra cada arquivo com hash, licença declarada e situação. Um modelo
próprio (ONNX) pode ser registrado informando família (YuNet/SFace/ArcFace/SCRFD), arquivo, hash e a
declaração de licença comercial; ele só é carregado depois de validado. Ao trocar o reconhecimento,
use **Reprocessar cadastros** (as assinaturas são recalculadas a partir das fotos de referência cifradas).

## 5. Chaves e backup

- **Rotação de chave** (Configurações → Chaves): cria uma chave nova, recifra todas as assinaturas e
  fotos e só então descarta a antiga. Faça periodicamente ou após troca de equipe.
- **Backup** (Administração → Servidor → Manutenção): inclui o banco, `face_keys.json` e a chave mestra. Defina uma
  **senha do backup**: com ela a chave mestra vai cifrada (`secret.key.enc`, scrypt + AES-GCM); sem ela,
  quem tiver o arquivo do backup consegue ler a biometria. A restauração pede a senha
  (`VISION_BACKUP_SENHA` ou digitação).

## 6. Recuperação

| Sintoma | Causa provável | Ação |
|---|---|---|
| Painel mostra "processador (fallback)" | Placa ou driver falhou | Configurações → Diagnóstico da aceleração; corrigir driver; **Recarregar o serviço** |
| "Política LGPD não registrada" | Empresa sem finalidade/base legal | Aba LGPD |
| "Vision Face não licenciado ou licença vencida" | Licença | Instalar licença nova; os dados continuam guardados |
| "fora do limite de câmeras da licença" | Mais câmeras que o contratado | Desligar câmeras ou ampliar a licença |
| Modelo recusado (hash) | Arquivo alterado ou corrompido | `scripts/baixar_modelos.sh` ou reinstalar |
| Latência alta / descartes altos | Processador saturado | Menos análises/s, modo *pessoas*, GPU (veja o benchmark) |
| Restauração recusa a senha | Senha do backup errada | Use a senha vigente na data do backup |
| Perda da chave mestra sem backup | — | As assinaturas não podem ser lidas: recadastre as pessoas |

## 7. Monitoramento

`/api/face/status` (e o Dashboard do módulo) mostra backend, provedor, modelos, latência P50/P95 por
câmera, quadros recebidos/analisados/descartados/atrasados e erros de gravação. As métricas gerais do
servidor (CPU, GPU, RAM) seguem em `/metrics` (Prometheus).
