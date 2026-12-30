"""Registro de auditoria: quem fez o quê, quando e de onde (ações sensíveis e consultas biométricas)."""
from __future__ import annotations

import json
import logging
import time

from . import db

log = logging.getLogger("vms.auditoria")

ACTIONS = {
    "login": "Entrada no sistema", "login_falhou": "Tentativa de entrada recusada", "logout": "Saída do sistema",
    "login_bloqueado": "Entrada bloqueada (muitas tentativas)",
    "senha_alterada": "Senha alterada", "senha_redefinida": "Senha redefinida por administrador",
    "mfa_ativado": "Verificação em duas etapas ativada", "mfa_desativado": "Verificação em duas etapas desativada",
    "sessao_encerrada": "Sessão encerrada",
    "usuario_criado": "Usuário criado", "usuario_alterado": "Usuário alterado", "usuario_excluido": "Usuário excluído",
    "perfil_criado": "Perfil de acesso criado", "perfil_alterado": "Perfil de acesso alterado",
    "perfil_excluido": "Perfil de acesso excluído",
    "veiculo_consulta": "Consulta de veículos (IA visual)", "veiculo_consulta_externa": "Consulta externa de dados veiculares",
    "veiculo_revisao": "Identificação de veículo conferida", "veiculo_modelo": "Modelo de IA de veículos alterado",
    "empresa_criada": "Empresa criada", "empresa_alterada": "Empresa alterada", "empresa_excluida": "Empresa excluída",
    "contrato_alterado": "Contrato do cliente alterado", "contrato_situacao": "Situação do cliente alterada",
    "unidade_criada": "Unidade criada", "unidade_alterada": "Unidade alterada", "unidade_excluida": "Unidade excluída",
    "camera_criada": "Câmera criada", "camera_alterada": "Câmera alterada", "camera_excluida": "Câmera excluída",
    "camera_recebida": "Câmera recebida de outro servidor (Central)",
    "camera_transferida": "Câmera transferida para outro servidor (Central)",
    "analiticos_alterados": "Analíticos alterados", "regras_exportadas": "Regras de analíticos exportadas", "gravador_criado": "Gravador cadastrado",
    "gravador_excluido": "Gravador excluído",
    "licenca_instalada": "Licença instalada", "licenca_recusada": "Licença recusada",
    "pessoa_criada": "Pessoa cadastrada (biometria)", "pessoa_alterada": "Pessoa alterada",
    "pessoa_excluida": "Pessoa excluída (biometria apagada)", "face_consulta": "Consulta ao cadastro facial",
    "face_validacao": "Correspondência facial validada", "face_exportacao": "Dados do titular exportados",
    "face_politica": "Política LGPD do reconhecimento facial alterada",
    "placa_cadastrada": "Veículo cadastrado", "placa_alterada": "Veículo alterado", "placa_excluida": "Veículo excluído",
    "placa_corrigida": "Leitura de placa corrigida", "regra_lpr": "Regra de placas alterada",
    "evento_status": "Atendimento de evento", "eventos_encerrados": "Alertas encerrados de uma vez", "evento_encaminhado": "Evento encaminhado",
    "marcador_criado": "Marcador de gravação criado", "marcador_alterado": "Marcador alterado",
    "marcador_excluido": "Marcador excluído", "video_exportado": "Vídeo exportado", "captura_exportada": "Imagem (JPG) exportada", "relatorio_exportado": "Relatório exportado",
    "configuracao": "Configuração alterada", "backup": "Backup",
    "atualizacao_conferida": "Pacote de atualização conferido", "atualizacao_recusada": "Pacote de atualização recusado",
    "atualizacao_aplicada": "Atualização aplicada", "atualizacao_revertida": "Atualização revertida",
    "servidor_reiniciado": "Servidor reiniciado pelo painel",
    "central_registrado": "Servidor registrado na Central", "central_registro_recusado": "Registro na Central recusado",
    "central_desligado": "Servidor desligado da Central", "funcoes_alteradas": "Funções do servidor alteradas",
    "ia_rede_autorizado": "Servidor autorizado a usar a IA deste", "ia_rede_recusado": "Pedido de uso da IA recusado",
    "ia_rede_revogado": "Acesso à IA deste servidor revogado", "suporte_pacote": "Pacote de suporte gerado", "retencao": "Limpeza por retenção",
    "retencao_lgpd": "Apagamento por prazo (LGPD)",
    "face_busca_forense": "Busca facial no histórico", "face_busca_1n": "Busca facial no cadastro", "face_revisao": "Revisão de correspondência facial",
    "face_verificacao": "Comparação facial 1:1", "face_relatorio": "Relatório de tratamento (LGPD) consultado",
    "face_captura_vista": "Foto de captura facial vista", "face_captura_revisao": "Captura facial conferida",
    "face_captura_excluida": "Captura facial excluída", "face_capturas_juntadas": "Capturas faciais repetidas juntadas",
    "face_captura_comparada": "Captura comparada com o cadastro",
    "face_captura_busca": "Busca facial nas capturas",
    "face_foto_vista": "Foto do cadastro facial vista", "face_titular_solicitacao": "Solicitação de titular (LGPD)",
    "face_configuracao": "Configuração do reconhecimento facial alterada",
    "face_servico_recarregado": "Serviço de reconhecimento facial recarregado",
    "face_modelo_registrado": "Modelo de reconhecimento facial registrado",
    "face_reprocessamento": "Fotos do cadastro facial reprocessadas",
    "face_chave_rotacionada": "Chave de cifragem biométrica trocada",
    "face_colecao_criada": "Coleção facial criada", "face_colecao_alterada": "Coleção facial alterada",
    "face_colecao_excluida": "Coleção facial excluída",
    "central_busca_placas": "Busca de placas pela Central", "central_credencial": "Acesso a vídeo pela Central",
    "login_central": "Entrada pela Central", "configuracao_central": "Configuração recebida da Central",
    "atualizacao_central": "Atualização enviada pela Central",
    "atualizacao_revertida_central": "Atualização revertida pela Central",
}


def log_action(ctx_or_user, action: str, target: str = "", details: dict | None = None, ok: bool = True,
               ip: str = "", company_id: int | None = None):
    user = getattr(ctx_or_user, "user", ctx_or_user) or {}
    ip = ip or getattr(ctx_or_user, "ip", "") or ""
    if company_id is None:
        company_id = getattr(ctx_or_user, "company_id", None) or (user.get("company_id") if user else None)
    try:
        db.execute("INSERT INTO audit (ts, user_id, username, company_id, ip, action, target, details, ok) "
                   "VALUES (?,?,?,?,?,?,?,?,?)",
                   (time.time(), user.get("id"), user.get("username"), company_id, ip, action, str(target)[:200],
                    json.dumps(details or {}, ensure_ascii=False, default=str)[:4000], int(ok)))
    except Exception:  # noqa: BLE001 - auditoria nunca derruba a ação principal, mas fica no log
        log.exception("falha ao registrar auditoria %s", action)


def search(company_id: int | None, since: float | None = None, until: float | None = None, user: str = "",
           action: str = "", q: str = "", limit: int = 500, offset: int = 0) -> list[dict]:
    sql, args = "SELECT * FROM audit WHERE 1=1", []
    if company_id is not None:
        sql += " AND company_id = ?"; args.append(company_id)
    if since:
        sql += " AND ts >= ?"; args.append(since)
    if until:
        sql += " AND ts <= ?"; args.append(until)
    if user:
        sql += " AND username = ?"; args.append(user)
    if action:
        acts = action.split(",")
        sql += f" AND action IN ({','.join('?' * len(acts))})"; args += acts
    if q:
        sql += " AND (target LIKE ? OR details LIKE ? OR username LIKE ?)"; args += [f"%{q}%"] * 3
    sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
    args += [min(limit, 5000), offset]
    rows = db.query(sql, tuple(args))
    for r in rows:
        r["details"] = json.loads(r["details"] or "{}")
        r["action_name"] = ACTIONS.get(r["action"], r["action"])
    return rows
