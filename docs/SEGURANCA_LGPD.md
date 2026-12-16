# Segurança e LGPD

## Controles de segurança

| Controle | Implementação |
|---|---|
| Credenciais padrão | Não existem: a senha do `admin` é definida na instalação (e apagada do arquivo de configuração após o primeiro uso) ou gerada aleatoriamente com troca obrigatória |
| Senhas dos usuários | scrypt com sal; política mínima (8+ caracteres, letras e números, sem o nome do usuário, sem senhas comuns) |
| Senhas das câmeras e gravadores | Cifradas com AES-256-GCM (chave derivada de `secret.key`); a interface e a API nunca devolvem a senha (mostram `********`) |
| Comunicação | HTTPS por padrão (porta 8443) com certificado fixado no Vision IA Cliente (impressão digital SHA-256 conferida na primeira conexão; certificado diferente bloqueia a conexão e o Cliente nunca volta sozinho para HTTP); opção "Exigir HTTPS" recusa HTTP vindo da rede |
| Sessões | Cookie `HttpOnly`, `SameSite=Strict` e `Secure` com HTTPS; sessões registradas no servidor, revogáveis; troca de senha encerra as outras |
| MFA | TOTP (RFC 6238) com códigos de recuperação de uso único |
| Força bruta | 5 erros em 10 min bloqueiam usuário e IP por 5 min; limite de logins por minuto por IP |
| Abuso da API | Limite de requisições por minuto por IP (o vídeo não conta) |
| Autorização | Todas as rotas exigem permissão explícita; dados filtrados por empresa, unidade, setor e câmera |
| Cabeçalhos | `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, HSTS quando o servidor é só HTTPS |
| Validação | Modelos Pydantic em todas as entradas; endereços de câmera validados; upload restrito a imagens e licenças |
| Auditoria | Login, falhas, alterações de cadastro, exportações, licença, backups e atendimento de ocorrências |
| Backup | Diário, com a chave de cifra (protegida pela senha do backup) e o certificado HTTPS; restauração protegida contra arquivos adulterados; teste de restauração semanal em pasta temporária (banco, migrações, chave, contratos, licença, linhas de cada tabela) com aviso se falhar ou ficar mais de 35 dias sem teste |
| Licença entre clientes | O que o administrador distribui aos clientes (câmeras, câmeras com IA, módulos) não passa da licença da instalação; contrato assinado (HMAC) contra alteração direta no banco |

## LGPD no reconhecimento facial

O reconhecimento facial trata **dado pessoal sensível** (biometria, art. 11 da LGPD). O sistema oferece
os controles; a decisão de uso, a base legal e a comunicação aos titulares são responsabilidade do
controlador (o cliente).

- **Política obrigatória**: finalidade, base legal (consentimento, obrigação legal, proteção da vida,
  tutela da saúde, prevenção à fraude e segurança do titular etc.), encarregado (DPO), contato para o
  titular, aviso no local e prazos. Sem política registrada, o reconhecimento não pode ser ligado.
- **Minimização**: guarda vetores faciais e as fotos de cadastro, não vídeo extra; eventos faciais têm
  retenção própria (padrão 30 dias) e são apagados automaticamente.
- **Validade do cadastro**: cada pessoa pode ter data de expiração; vencida, deixa de ser comparada e é
  apagada pela rotina diária.
- **Não discriminação e revisão humana**: o resultado é uma "correspondência candidata" com a
  similaridade; com a validação humana ligada (padrão), nenhum alerta é tratado como identificação
  sem a confirmação de um operador. Confirmações e rejeições ficam registradas.
- **Direitos do titular**: exportação de todos os dados da pessoa (acesso/portabilidade) e exclusão
  completa (cadastro, fotos e vetores).
- **Acesso**: só perfis com permissão de Face veem cadastros e correspondências; tudo fica auditado.

Para placas de veículos (LPR), as mesmas regras de retenção de eventos e de acesso por perfil se aplicam.

## Retenção dos dados operacionais

Uma rotina diária apaga o que passou do prazo, em lotes (sem parar o servidor):

| Dado | Prazo padrão | Como mudar |
|---|---|---|
| Eventos, imagens dos eventos, anotações do atendimento | 180 dias | `VMS_EVENT_RETENTION_DAYS`; por empresa, campo **Retenção (dias)** no cadastro da empresa |
| Passagens e correções de placas | igual aos eventos | idem |
| Contagens (fluxo de pessoas/veículos) | 400 dias | `VMS_COUNT_RETENTION_DAYS` |
| Trilha de auditoria | 730 dias | `VMS_AUDIT_RETENTION_DAYS` |
| Cadastro de placa com validade (dono, unidade, veículo) | 90 dias depois de vencer | `VMS_PLATE_EXPIRED_RETENTION_DAYS` |
| Pedidos de titulares encerrados (atendidos/indeferidos) | 5 anos depois de encerrar | `VMS_SUBJECT_REQUEST_RETENTION_DAYS` |
| Eventos faciais | política facial da empresa (padrão 30 dias) | tela Face → Política |
| Gravações | 15 dias ou limite de disco | `VMS_RETENTION_DAYS`, `VMS_MAX_STORAGE_GB` |
| Arquivos exportados no servidor | 1 hora (o arquivo baixado fica com quem baixou) | — |

Valor `0` desliga a limpeza daquele item (não recomendado).

## Recomendações de implantação

1. Atualize o Vision IA Cliente nas estações e ligue "Exigir HTTPS" (Manutenção → Rede). Para acesso fora da rede
   local, use um certificado da empresa (`VMS_TLS_CERT`/`VMS_TLS_KEY`) ou um proxy reverso.
2. Ligue o MFA para administradores e supervisores.
3. Coloque as câmeras numa rede separada (VLAN) sem acesso à internet.
4. Guarde os backups fora do servidor (eles contêm a chave de cifra).
5. Revise a auditoria e os usuários ativos periodicamente.
6. Registre o relatório de impacto (RIPD) antes de ligar o reconhecimento facial.
7. Use o [mapa de dados pessoais](LGPD_MAPA_DE_DADOS.md) como base do registro das operações de tratamento.
