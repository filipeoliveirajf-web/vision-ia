# Instalação do Vision IA 0.12

Há três formas de instalar o servidor. Os dados (banco, gravações, chaves, licença) ficam sempre numa
pasta de dados separada do programa, que é o que precisa de backup.

| Forma | Para quem | Pasta de dados |
|---|---|---|
| Instalador Windows (`VisionIA-Servidor-Setup-0.12.0.exe`) | Uso normal, um servidor Windows 10/11 64 bits | `C:\ProgramData\Vision IA` |
| Docker (`docker compose`) | Servidores Linux, ambientes com Prometheus/Grafana | volume `vision-ia-dados` (`/data` no contêiner) |
| Código-fonte (Linux/Windows com Python 3.12+) | Desenvolvimento e testes | `data/` ou `VMS_DATA_DIR` |

## 1. Windows (instalador)

1. Execute `VisionIA-Servidor-Setup-0.12.0.exe` como administrador.
2. Defina a senha do usuário `admin` (mínimo 8 caracteres, letras e números). **Não existe senha
   padrão.** A senha só é usada para criar o primeiro usuário e é apagada do arquivo de configuração
   logo depois da primeira inicialização.
3. O serviço "Vision IA" inicia sozinho com o Windows. O atalho "Vision IA" abre o programa (janela
   própria, sem navegador).
4. Estações de operação: instale `VisionIA-Cliente-Setup-0.12.0.exe`; o Cliente encontra o servidor
   na rede sozinho (porta UDP 37020) ou aceita o endereço digitado.

Instalação silenciosa: `VisionIA-Servidor-Setup-0.12.0.exe /S /PASSWORD=SenhaForte2026 /PORT=8080`.

Atualização a partir da 0.11: execute o instalador novo por cima. O banco é migrado na primeira
inicialização (empresas, perfis, licença, eventos com prioridade e situação) e as senhas das
câmeras e gravadores que estavam em texto passam a ficar cifradas.

## 2. Docker

```bash
cp .env.example .env          # edite: senha do admin, token de métricas, fuso
docker compose up -d --build
docker compose logs vision-ia  # se a senha do admin ficou vazia, a senha gerada aparece aqui (uma vez)
```

Com Prometheus e Grafana:

```bash
docker compose --profile monitoramento up -d
```

- Interface: `http://SERVIDOR:8080` · Prometheus: `http://127.0.0.1:9090` (só local) ·
  Grafana: `http://SERVIDOR:3000` (usuário `admin`, senha de `GRAFANA_SENHA_ADMIN`), com o painel
  "Vision IA — servidor" já carregado.
- GPU NVIDIA: monte a imagem com `--build-arg ORT_PACKAGE="onnxruntime-gpu[cuda,cudnn]"` e descomente
  o bloco `deploy` no `docker-compose.yml` (precisa do NVIDIA Container Toolkit no hospedeiro).
- Busca automática de câmeras (ONVIF) e do servidor pelo Cliente usam multicast: em Linux, troque
  `ports` por `network_mode: host` no serviço `vision-ia`.
- Gravações em outro disco: monte o disco em `/data/recordings`.

## 3. Código-fonte

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt        # requirements-dev.txt para rodar os testes
./scripts/baixar_modelos.sh                       # modelos de IA (~130 MB)
VMS_ADMIN_PASSWORD='SenhaForte2026' .venv/bin/python vision_ia.py
```

Precisa do FFmpeg no sistema (`apt install ffmpeg`).

## HTTPS

`VMS_HTTPS=1` liga o HTTPS na própria porta do servidor.

- Com `VMS_TLS_CERT` e `VMS_TLS_KEY` (arquivos PEM), usa o certificado da empresa: é o recomendado.
- Sem eles, cria um certificado autoassinado em `<dados>/tls/` (válido por 5 anos, com o nome do
  computador e os IPs locais). Os navegadores mostram um aviso até o certificado ser marcado como
  confiável em cada estação.
- Alternativa: deixe o Vision IA em HTTP numa rede interna e publique-o por um proxy reverso (IIS, nginx,
  Caddy) com o certificado da empresa.

Com HTTPS ligado, o cookie de sessão passa a ser `Secure` e o servidor envia HSTS.

## Configuração (variáveis)

As variáveis ficam no `vision-ia.env` (Windows), no `.env` (Docker) ou no ambiente.

| Variável | Padrão | Uso |
|---|---|---|
| `VMS_PORT` | 8080 | Porta da interface e da API |
| `VMS_DATA_DIR` | `data/` | Pasta de dados |
| `VMS_ADMIN_PASSWORD` | (vazio: senha aleatória mostrada uma vez no log) | Senha do primeiro `admin` |
| `VMS_RETENTION_DAYS` / `VMS_MAX_STORAGE_GB` | 15 / 0 | Retenção das gravações |
| `VMS_HTTPS`, `VMS_TLS_CERT`, `VMS_TLS_KEY` | desligado | HTTPS |
| `VISIONIA_METRICS_TOKEN` | (vazio) | Token Bearer para o Prometheus ler `/metrics` |
| `VISIONIA_LIMITE_LOGIN` | 20 | Tentativas de login por minuto por IP |
| `VISIONIA_LIMITE_REQUISICOES` | 900 | Requisições à API por minuto por IP (vídeo não conta) |
| `VMS_DISCOVERY_PORT` | 37020 | Porta UDP da busca do servidor pelo Cliente (0 desliga) |

## Dados de demonstração

Para apresentar o sistema sem câmeras reais:

```bash
python scripts/dados_demonstracao.py --dias 14
# Windows (com o serviço parado):
#   "C:\Program Files\Vision IA\python\python.exe" "C:\Program Files\Vision IA\scripts\dados_demonstracao.py" --config "C:\ProgramData\Vision IA\vision-ia.env"
python scripts/dados_demonstracao.py --remover
```

Tudo o que o script cria é **fictício** e marcado (`DEMO · ` nos nomes, `[DEMO]` nos eventos, placas
`DEM…`, donos "Pessoa fictícia N"). Não use em produção.

## Requisitos de hardware

Veja a tabela de dimensionamento no README (CPU/GPU por número de câmeras com analíticos). Para
100 câmeras com todos os analíticos, a recomendação é GPU NVIDIA (RTX 4070 ou superior), 32 GB de RAM
e disco dedicado às gravações.
