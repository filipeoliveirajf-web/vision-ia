# Administração

## Empresas, unidades e locais

O Vision IA atende várias empresas numa mesma instalação (multiempresa). Cada empresa tem as suas
câmeras, gravadores, pessoas, placas, regras, eventos e usuários, e um usuário de uma empresa nunca vê
dados de outra (a API filtra tudo pelo usuário logado; os testes automatizados conferem isso).

- **Empresas** (menu Gestão → Empresas, só superadministrador): nome, CNPJ, contato, módulos
  contratados, limite de câmeras e retenção. O número de empresas é limitado pela licença.
- **Unidades**: dentro de cada empresa (matriz, filial, condomínio…).
- **Câmera**: unidade, prédio, pavimento, setor, área, finalidade, localização e observações. O setor
  é usado para limitar o acesso de operadores e nas regras de LPR.

O superadministrador troca a empresa em uso no seletor do topo da tela.

## Usuários e perfis

| Perfil | Pode |
|---|---|
| Superadministrador | Tudo, inclusive empresas, licença, backup e configurações do servidor |
| Administrador da empresa | Tudo dentro da própria empresa (câmeras, usuários, analíticos, LGPD, relatórios) |
| Supervisor de segurança | Operação completa, regras de LPR, exportação, atribuir ocorrências |
| Operador de CFTV | Ao vivo, reprodução, PTZ, atender ocorrências, revisar leituras de placa |
| Analista | Relatórios, fluxo, mapa de calor, eventos (sem ao vivo) |
| Auditor | Auditoria, relatórios, licença, usuários (somente leitura) |
| Somente leitura | Painel, ao vivo e eventos |

A matriz completa aparece em Usuários → "Ver o que cada perfil pode fazer". Além do perfil, cada
usuário pode ter o acesso às câmeras limitado por **câmeras**, **setores** ou **unidades**.

### Senhas e acesso

- Mínimo de 8 caracteres, com letras e números; não pode conter o nome do usuário nem ser uma senha
  comum. Senhas guardadas com scrypt (nunca em texto).
- 5 senhas erradas em 10 minutos bloqueiam o usuário (e o IP) por 5 minutos.
- **Verificação em duas etapas (MFA)**: em Minha conta, com qualquer aplicativo autenticador
  (TOTP). Gera 8 códigos de recuperação de uso único.
- Sessões: 12 horas (30 dias com "manter conectado"); o usuário vê e encerra as suas sessões em
  Minha conta; o administrador pode encerrar as de outros. Desativar um usuário encerra as sessões.
- **Esqueci a senha**: o administrador redefine em Usuários → Redefinir senha (gera senha temporária
  com troca obrigatória). Se o único administrador perder o acesso, no próprio servidor use o atalho
  **Redefinir senha de usuário do Vision IA** (menu Iniciar) ou `vision_ia.py --redefinir-senha admin`.
  A senha temporária vale para um acesso, desliga o MFA do usuário e encerra as sessões dele.

## Licença

Menu Gestão → Licenciamento. Sem licença a instalação funciona 30 dias em avaliação (todos os módulos,
até 16 câmeras e 10 usuários).

1. Copie o **código da instalação** (`VIA-XXXX-XXXX-XXXX`) e envie ao fornecedor.
2. Instale o arquivo `.vlic` recebido. A licença é verificada **sem internet** (assinatura digital).
3. Módulos: **CORE** (câmeras, monitoramento, eventos, usuários, relatórios), **FACE**, **LPR**,
   **FLOW** (contagem/fluxo) e **HEATMAP**. Módulo não licenciado aparece no menu como "não
   contratado" e a API responde 402.
4. Vencida a licença, há 7 dias de carência com aviso; depois os módulos param (o CORE continua
   mostrando as câmeras ao vivo, mas não permite alterar cadastros).

## Backup e restauração

- Automático todos os dias às 03:30, guardando os 14 mais recentes em `<dados>/backups/`.
- Manual: Configurações → Backup → "Fazer backup agora", ou `vision_ia.py --backup`.
- O backup contém o banco, a chave de cifra (`secret.key`), a licença, as configurações e os cadastros
  faciais. **Não contém as gravações** (copie a pasta `recordings` à parte, se precisar).
- **Guarde os backups fora do servidor**: sem o `secret.key`, as senhas das câmeras gravadas no banco
  não podem ser lidas.
- Restaurar: no Windows, atalho **Restaurar backup do Vision IA** (para o serviço, restaura e inicia de
  novo); em outros casos, com o serviço parado, `vision_ia.py --restaurar ARQUIVO.zip`. O banco atual é
  guardado como `vms.antes-da-restauracao_<data>.db`.
- Docker: `docker compose run --rm vision-ia python vision_ia.py --backup` e, com o serviço parado,
  `docker compose run --rm -v "$PWD:/restaurar" vision-ia python vision_ia.py --restaurar /restaurar/ARQUIVO.zip`.

## Monitoramento do servidor

- Gestão → Servidores: CPU, memória, disco, GPU, temperatura, câmeras online, fila e atraso da IA,
  tempo de resposta da API, com histórico.
- Gestão → Dispositivos: saúde, latência e disponibilidade (%) de cada câmera nos últimos 7 dias.
- O próprio servidor gera alertas de disco quase cheio, sobrecarga, atraso da IA e câmera sem sinal.
- `/metrics` no formato Prometheus (token `VISIONIA_METRICS_TOKEN` ou sessão com acesso a servidores);
  o `docker-compose.yml` traz Prometheus, regras de alerta e um painel do Grafana prontos.

## Auditoria

Gestão → Auditoria registra login (com sucesso e falha), logout, troca de senha, MFA, criação/alteração/
remoção de usuários, câmeras, gravadores, pessoas, placas, regras, licença, exportações de vídeo e de
relatórios, backups e ações nas ocorrências, com usuário, IP, data e detalhes. A auditoria também pode
ser exportada em Relatórios.
