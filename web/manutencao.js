"use strict";
// Manutenção do servidor (1.1): serviços e estações no Painel do servidor; atualização offline assinada com reversão,
// backup configurável e verificado, e pacote de suporte sem credenciais. Tudo local; sem nuvem.

const MT_STATE = {
  ok: ["ok", "Funcionando"], atencao: ["warn", "Atenção"], falhou: ["danger", "Com problema"],
  reiniciando: ["warn", "Religando"], parado: ["", "Parado"],
};
const mtBadge = (s) => { const [c, t] = MT_STATE[s] || ["", s]; return `<span class="badge ${c}">${t}</span>`; };
const mtWhen = (ts) => (ts ? new Date(ts * 1000).toLocaleString("pt-BR") : "—");
function mtDur(s) {
  if (s == null) return "—";
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${hh} h` : hh ? `${hh} h ${m} min` : `${m} min`;
}
const mtBps = (v) => (v == null ? "—" : `${fmtBytes(v)}/s`);

// ------------------------------------------------------------------ blocos do Painel do servidor
function mtSupervisor(srv) {
  const w = srv.servico_windows;
  if (w) {
    const extra = w.reinicios ? ` · ${w.reinicios} reinício(s) controlado(s)${w.ultimo_motivo ? ` (último: ${esc(w.ultimo_motivo)})` : ""}` : "";
    return `rodando como <b>Serviço do Windows</b> (parada controlada, volta sozinho se cair ou travar)${extra}`;
  }
  return srv.supervisionado ? "sob o supervisor do Windows (volta sozinho se cair)"
    : "<span style='color:var(--warn)'>sem supervisor (não volta sozinho se cair)</span>";
}
function mtServicesPanel(d) {
  return panel("Serviços do servidor", "server", `
    <p class="muted" style="font-size:12px;margin:0 0 8px">Cada serviço é vigiado: se parar por erro, é religado sozinho (com espera crescente) e o painel avisa.
      Servidor ligado há <b>${mtDur(d.uptime)}</b> · versão <b>${esc(d.versao)}</b> · ${mtSupervisor(d.servidor)}.</p>
    ${table([["label", "Serviço", (v, r) => `<b>${esc(v)}</b>${r.description ? `<div class="muted" style="font-size:11px">${esc(r.description)}</div>` : ""}`],
      ["state", "Estado", (v) => mtBadge(v)], ["detail", "Detalhe", (v, r) => `<span class="muted" style="font-size:12px">${esc(v || (r.last_error && r.restarts ? r.last_error : ""))}</span>`],
      ["restarts", "Religações", (v) => (v ? `<b>${v}</b>` : "0")], ["uptime", "Ligado há", (v, r) => (r.kind === "laço" ? mtDur(v) : "—")]], d.servicos)}`);
}
function mtStationsPanel(d) {
  const st = d.estacoes;
  return panel(`Estações conectadas (${st.filter((s) => s.online).length})`, "users", table([
    ["station", "Estação", (v, r) => `<b>${esc(v || r.ip)}</b>${r.local ? ' <span class="badge">neste servidor</span>' : ""}`],
    ["client", "Programa"], ["user", "Usuário"], ["ip", "Endereço"],
    ["online", "Estado", (v) => (v ? '<span class="badge ok">Conectada</span>' : '<span class="badge">Sem sinal</span>')],
    ["since", "Conectada desde", mtWhen]], st, "Nenhuma estação conectada agora."));
}
function mtNetworkPanel(d) {
  const r = d.rede;
  const p = panel("Rede", "pulse", `<div class="muted" style="font-size:13px;line-height:1.8">
    <b>Endereços:</b> ${r.enderecos.map((a) => `<code>${esc(a)}:${r.porta}</code>`).join(" · ") || "—"}${r.https && !r.porta_principal_https ? ` · HTTPS na porta <code>${r.https_porta}</code>` : ""}<br>
    <b>Comunicação:</b> ${r.https ? `<span class="badge ok">HTTPS (criptografada)</span>${r.porta_principal_https ? "" : r.exigir_https ? ' <span class="badge ok">HTTP recusado</span>' : ' <span class="badge warn">HTTP também aberto</span>'}` : '<span class="badge warn">HTTP (sem criptografia)</span>'}
    ${r.https ? `<br><b>Certificado (SHA-256):</b> <code style="font-size:11px;word-break:break-all">${esc(r.certificado_sha256)}</code> <span class="muted">${r.certificado_proprio ? "certificado da empresa" : "autoassinado"} · confira com o que o Vision IA Cliente mostra na primeira conexão</span>` : ""}
    ${r.https && !r.certificado_proprio ? `<br><b>Edge/Chrome sem aviso:</b> <a href="/api/tls/certificado.crt" download>Baixar o certificado do servidor</a> <span class="muted">e instalar nas estações que usam o navegador, em "Autoridades de Certificação Raiz Confiáveis" (no Prompt de Comando como administrador: <code>certutil -addstore -f Root</code> e o arquivo baixado). O Vision IA Cliente não precisa.</span>` : ""}
    ${r.https && !r.porta_principal_https && can("settings.manage") && state.user?.superadmin ? `<br><label class="inline"><input type="checkbox" id="mt-req-https" ${r.exigir_https ? "checked" : ""}> Exigir HTTPS (recusa HTTP vindo da rede; o próprio servidor continua acessando)</label>` : ""}
    <br><b>Busca automática pelas estações:</b> UDP ${r.descoberta_udp || "desligada"}<br>
    <b>Painéis abertos em tempo real:</b> ${r.painel_em_tempo_real}<br>
    <b>Tráfego agora:</b> ↑ ${mtBps(r.taxa?.enviado_bps)} · ↓ ${mtBps(r.taxa?.recebido_bps)} <span class="muted">(total desde que o Windows ligou: ↑ ${fmtBytes(r.total_enviado)} · ↓ ${fmtBytes(r.total_recebido)})</span><br>
    <b>API:</b> ${r.api.avg_ms} ms em média · ${fmtNum(r.api.requests)} requisições · ${r.api.errors} erro(s)</div>
    ${r.aviso ? `<p style="color:var(--warn);font-size:12px;margin-top:8px">${esc(r.aviso)}</p>` : ""}`);
  p.querySelector("#mt-req-https")?.addEventListener("change", async (e) => {
    const on = e.target.checked;
    if (on && !confirm(`Exigir HTTPS?\n\nEstações com o Vision IA Cliente antigo (sem HTTPS) e navegadores em http:// deixam de conectar e são levados para a porta ${r.https_porta}. Atualize o Cliente nas estações antes.`)) { e.target.checked = false; return; }
    try { await api("/api/servidor/https", { method: "PUT", body: { exigir: on } }); toast(on ? "HTTPS exigido" : "HTTP liberado de novo"); }
    catch (err) { e.target.checked = !on; showError(err); }
  });
  return p;
}
function mtAlertsPanel(d) {
  const b = d.backup;
  return panel("Alertas técnicos (7 dias)", "bell", `
    ${b.problema ? `<p style="color:var(--warn);font-size:13px;margin:0 0 8px">⚠ Backup: ${esc(b.problema)}</p>` : '<p class="muted" style="font-size:12px;margin:0 0 8px">Backup em dia.</p>'}
    ${b.restauracao_problema ? `<p style="color:var(--warn);font-size:13px;margin:0 0 8px">⚠ Restauração: ${esc(b.restauracao_problema)}</p>` : ""}
    ${table([["ts", "Quando", mtWhen], ["title", "Alerta"], ["priority", "Prioridade", (v) => prioBadge(v)]], d.alertas, "Nenhum alerta técnico nos últimos 7 dias.")}`);
}

// ------------------------------------------------------------------ módulo Manutenção
routes["manutencao"] = async () => {
  const el = h(`<div class="stack" style="max-width:1200px"><div id="mt-up"></div><div id="mt-ce"></div><div id="mt-bk"></div><div id="mt-su"></div></div>`);
  page().append(el);

  // ---------------- Central de Infraestrutura (opcional: o servidor funciona igual sem ela)
  const loadCentral = async () => {
    const c = await api("/api/central");
    const est = !c.registrado ? '<span class="badge">não registrado</span>'
      : c.conectado ? '<span class="badge ok">conectado</span>' : '<span class="badge warn">sem conexão</span>';
    const p = panel("Central de Infraestrutura", "server", `
      <p class="muted" style="font-size:13px;margin-top:0">Registre este servidor numa Central Vision IA para que ela acompanhe hardware, câmeras, uso de recursos, eventos, alertas e auditoria de vários servidores num só lugar.
        O servidor abre a conexão até a Central (nada é aberto aqui), com certificado próprio dos dois lados. <b>Sem a Central, ou com ela fora do ar, este servidor continua gravando e monitorando normalmente.</b></p>
      <div class="mt-box">Estado: ${est}${c.registrado ? ` · Central <b>${esc(c.central || "—")}</b> em <code>${esc(c.endereco)}:${esc(String(c.porta || ""))}</code> · instalação <b>${esc(c.instalacao || "—")}</b> · registrado em ${mtWhen(c.registrado_em)}` : ""}
        ${c.registrado && c.conectado ? ` · conectado desde ${mtWhen(c.desde)}` : ""}
        ${c.registrado && !c.conectado && c.erro ? `<div style="color:var(--warn);font-size:12px;margin-top:4px">${esc(c.erro)}${c.tentativas ? ` (tentativa ${c.tentativas}; tenta de novo sozinho)` : ""}</div>` : ""}
        ${c.registrado && c.fila ? `<div style="font-size:12px;margin-top:4px">Eventos e auditoria para a Central: ${c.fila.pendentes ? `<b>${c.fila.pendentes.toLocaleString("pt-BR")}</b> na fila (o mais antigo de ${mtWhen(c.fila.mais_antigo)})` : "tudo enviado"}${c.conectado && !c.sincroniza ? ' · <span style="color:var(--warn)">a Central é de uma versão anterior e ainda não recebe eventos (atualize a Central)</span>' : ""}${c.fila.descartados ? ` · <span style="color:var(--danger)">${c.fila.descartados.toLocaleString("pt-BR")} descartado(s) por tempo demais sem conexão</span>` : ""}</div>` : ""}
        <div class="muted" style="font-size:11px;margin-top:4px">Identificador deste servidor: <code>${esc(c.servidor_uid)}</code></div></div>
      <form id="mt-cf" class="mt-form" style="margin-top:10px">
        <label style="flex:1;min-width:320px">Código de registro (gerado na Central, em Instalações) <input name="codigo" required placeholder="VIAC1-…" autocomplete="off"></label>
        <label>Endereço da Central (opcional) <input name="endereco" placeholder="usa o do código" autocomplete="off"></label>
        <button class="primary">${c.registrado ? "Registrar de novo" : "Registrar"}</button>
      </form>
      ${c.registrado ? '<div class="row-actions" style="margin-top:10px"><button class="btn" id="mt-cd">Desligar da Central</button></div>' : ""}`);
    $("#mt-ce", el).replaceChildren(p);
    paintIcons(p);
    $("#mt-cf", p).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      const b = e.target.querySelector("button");
      b.disabled = true; b.textContent = "Registrando…";
      try {
        const r = await api("/api/central/registrar", { method: "POST", body: { codigo: f.get("codigo").trim(), endereco: (f.get("endereco") || "").trim() || null } });
        toast(`Servidor registrado na Central ${r.central || ""} (instalação ${r.instalacao || ""})`);
      } catch (err) { showError(err); }
      await loadCentral();
    });
    $("#mt-cd", p)?.addEventListener("click", async () => {
      if (!confirm("Desligar este servidor da Central?\n\nO certificado dele é apagado e a Central deixa de receber as informações. O monitoramento local não muda.")) return;
      try { await api("/api/central", { method: "DELETE" }); toast("Servidor desligado da Central"); } catch (err) { showError(err); }
      await loadCentral();
    });
  };

  // ---------------- atualização
  const loadUpdate = async () => {
    const v = await api("/api/atualizacao");
    const st = v.estado;
    const stText = { aplicada: "aplicada, aguardando reinício e confirmação", confirmada: "confirmada (funcionando)", revertida: "revertida", revertida_automaticamente: "revertida automaticamente (a versão nova não conseguiu iniciar)" };
    const p = panel("Atualização do servidor (offline)", "download", `
      <p class="muted" style="font-size:13px;margin-top:0">Versão instalada: <b>${esc(v.versao)}</b>. Receba o arquivo <code>.vupd</code> do fornecedor e envie aqui. O servidor confere a <b>assinatura</b> e o <b>SHA-256</b> de cada arquivo antes de aceitar, faz um <b>backup</b>, guarda a versão anterior e permite <b>reverter</b>. Se a versão nova não conseguir iniciar, o supervisor volta sozinho para a anterior.</p>
      ${st && st.status ? `<div class="mt-box"><b>Última atualização:</b> ${esc(st.de || "?")} → ${esc(st.para || "?")} · ${esc(stText[st.status] || st.status)} · ${mtWhen(st.aplicada_em)}${st.backup ? ` · backup <code>${esc(st.backup)}</code>` : ""}</div>` : ""}
      ${v.aviso_reinicio ? `<p style="color:var(--warn);font-size:12px">${esc(v.aviso_reinicio)}</p>` : ""}
      <div class="row-actions" style="margin:10px 0;align-items:center">
        <input type="file" id="mt-file" accept=".vupd,.zip">
        <label class="inline muted" style="font-size:12px"><input type="checkbox" id="mt-old"> permitir versão mais antiga</label>
        <button class="primary" id="mt-send">Enviar e conferir</button>
      </div>
      <div id="mt-pk">${v.pacotes.length ? table([["versao", "Versão", (x) => `<b>${esc(x)}</b>`], ["notas", "Notas"], ["arquivos", "Arquivos"], ["bytes", "Tamanho", fmtBytes],
        ["enviado_em", "Enviado", mtWhen], ["id", "", (id) => `<button class="btn" data-apply="${esc(id)}">Aplicar</button> <button class="btn" data-drop="${esc(id)}">Descartar</button>`]], v.pacotes) : '<div class="muted" style="font-size:12px">Nenhum pacote conferido aguardando.</div>'}</div>
      <div class="row-actions" style="margin-top:12px">
        <button class="btn" id="mt-rb" ${v.pode_reverter ? "" : "disabled"}>Reverter a última atualização</button>
        <button class="btn" id="mt-rs">Reiniciar o servidor</button>
      </div>
      ${v.historico.length ? `<h4 style="margin:14px 0 6px">Histórico</h4>${table([["ts", "Quando", mtWhen], ["acao", "Ação"], ["de", "De"], ["para", "Para"], ["por", "Por"]], v.historico)}` : ""}`);
    $("#mt-up", el).replaceChildren(p);
    paintIcons(p);
    $("#mt-send", p).addEventListener("click", async (e) => {
      const f = $("#mt-file", p).files[0];
      if (!f) return toast("Escolha o arquivo .vupd", "alta");
      e.target.disabled = true;
      try {
        const fd = new FormData(); fd.append("file", f);
        const m = await api(`/api/atualizacao/pacote?permitir_antiga=${$("#mt-old", p).checked}`, { method: "POST", body: fd });
        toast(`Pacote ${m.versao} conferido: assinatura válida`);
      } catch (err) { showError(err); }
      await loadUpdate();
    });
    p.addEventListener("click", async (e) => {
      const ap = e.target.closest("[data-apply]"), dr = e.target.closest("[data-drop]");
      try {
        if (ap && confirm("Aplicar esta atualização?\n\nSerá feito um backup antes. Depois é preciso reiniciar o servidor (as câmeras ficam alguns segundos sem gravar).")) {
          const r = await api(`/api/atualizacao/${ap.dataset.apply}/aplicar`, { method: "POST" });
          toast(`Atualização ${r.versao} aplicada. Reinicie o servidor para concluir.`);
          await loadUpdate();
        } else if (dr) { await api(`/api/atualizacao/${dr.dataset.drop}`, { method: "DELETE" }); await loadUpdate(); }
      } catch (err) { showError(err); await loadUpdate(); }
    });
    $("#mt-rb", p).addEventListener("click", async () => {
      if (!confirm("Voltar os arquivos da versão anterior? Depois é preciso reiniciar o servidor.")) return;
      try { await api("/api/atualizacao/reverter", { method: "POST" }); toast("Versão anterior restaurada. Reinicie o servidor."); } catch (err) { showError(err); }
      await loadUpdate();
    });
    $("#mt-rs", p).addEventListener("click", async () => {
      if (!confirm("Reiniciar o servidor agora? Todas as estações perdem a conexão por alguns segundos e reconectam sozinhas.")) return;
      try { const r = await api("/api/atualizacao/reiniciar", { method: "POST" }); toast(r.mensagem); } catch (err) { showError(err); }
    });
  };

  // ---------------- backup
  const drillView = (r) => {
    const mark = (ok) => (ok === true ? '<span class="badge ok">ok</span>' : ok === false ? '<span class="badge danger">falhou</span>' : '<span class="badge">aviso</span>');
    return `${r.ok ? '<span class="badge ok">Restaurou inteiro</span>' : '<span class="badge danger">Restauração com problema</span>'} ${esc(r.arquivo)} em ${r.duracao_s} s${r.erro ? `: ${esc(r.erro)}` : ""}
      <ul style="margin:6px 0 0;padding-left:18px">${(r.verificacoes || []).map((c) => `<li>${mark(c.ok)} <b>${esc(c.nome)}</b> ${esc(c.detalhe || "")}</li>`).join("")}</ul>`;
  };
  let drillHtml = "";   // resultado do último "Testar restauração" (continua visível depois de recarregar o painel)
  const loadBackup = async () => {
    const [b, list] = await Promise.all([api("/api/backup/config"), api("/api/backups")]);
    const c = b.config, u = b.ultimo;
    const p = panel("Backup", "folder", `
      <p class="muted" style="font-size:13px;margin-top:0">Cada backup é <b>conferido</b> logo depois de feito (arquivo íntegro e banco abrindo). Inclui banco, chave de cifragem, licença e as chaves e fotos (cifradas) do cadastro facial. Com <b>senha do backup</b>, a chave de cifragem vai protegida por ela: sem a senha, o arquivo não revela senhas de câmeras nem dados biométricos. Guarde a senha em local seguro: sem ela o backup não pode ser restaurado. Para restaurar, use o atalho <b>Restaurar backup do Vision IA</b> com o serviço parado.
        <b>Testar restauração</b> restaura o backup numa pasta temporária (os dados em uso não são tocados) e confere banco, migrações, chave de cifragem, contratos, licença, fotos e as linhas de cada tabela; o backup automático faz esse teste sozinho uma vez por semana.</p>
      ${b.problema ? `<p style="color:var(--warn);font-size:13px">⚠ ${esc(b.problema)}</p>` : ""}
      ${b.restauracao_problema ? `<p style="color:var(--warn);font-size:13px">⚠ ${esc(b.restauracao_problema)}</p>` : ""}
      ${b.restauracao_teste ? `<div class="mt-box">Último teste de restauração: ${mtWhen(b.restauracao_teste.ts)} · ${b.restauracao_teste.ok ? '<span class="badge ok">restaurou inteiro</span>' : '<span class="badge danger">falhou</span>'} <small class="muted">${esc(b.restauracao_teste.arquivo || "")}</small></div>` : ""}
      ${u ? `<div class="mt-box">Último: ${mtWhen(u.ts)} · ${u.ok ? `<span class="badge ok">verificado</span> ${fmtBytes(u.tamanho)}${u.copiado_para ? ` · copiado para <code>${esc(u.copiado_para)}</code>` : ""}` : `<span class="badge danger">falhou</span> ${esc(u.erro || "")}`}</div>` : ""}
      <form id="mt-bf" class="mt-form">
        <label class="inline"><input type="checkbox" name="ativo" ${c.ativo ? "checked" : ""}> Backup automático diário</label>
        <label>Horário <input type="time" name="hora" value="${esc(c.hora)}" required></label>
        <label>Manter os últimos <input type="number" name="manter" min="1" max="365" value="${c.manter}" style="width:70px"> backups</label>
        <label style="flex:1;min-width:260px">Segunda cópia em (pasta completa, disco externo ou rede) <input name="destino" value="${esc(c.destino || "")}" placeholder="D:\\Backups\\VisionIA   ou   \\\\servidor\\backup"></label>
        <label>Senha do backup ${c.com_senha ? `<span class="badge ok">definida</span>` : `<span class="badge">sem senha</span>`}<input type="password" name="senha" minlength="8" autocomplete="new-password" placeholder="${c.com_senha ? "deixe vazio para manter" : "mínimo 8 caracteres"}"></label>
        ${c.com_senha ? `<label class="inline"><input type="checkbox" name="sem_senha"> Remover a senha</label>` : ""}
        <button class="btn">Salvar</button>
      </form>
      <div class="row-actions" style="margin:10px 0"><button class="primary" id="mt-bnow">Fazer backup agora</button>
        <label class="inline" title="Restaura o backup recém-feito numa pasta temporária e confere tudo (leva mais tempo)"><input type="checkbox" id="mt-btest" checked> Testar a restauração em seguida</label></div>
      ${table([["name", "Arquivo"], ["ts", "Data", (v) => mtWhen(v)], ["size", "Tamanho", fmtBytes],
        ["name", "", (n) => `<button class="btn" data-ver="${esc(n)}">Verificar</button> <button class="btn" data-drill="${esc(n)}">Testar restauração</button> <a href="/api/backups/${encodeURIComponent(n)}" download>Baixar</a>`]], list.slice(0, 8), "Nenhum backup ainda.")}
      <div id="mt-vr" class="muted" style="font-size:12px;margin-top:8px">${drillHtml}</div>`);
    $("#mt-bk", el).replaceChildren(p);
    paintIcons(p);
    $("#mt-bf", p).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      try {
        await api("/api/backup/config", { method: "PUT", body: { ativo: f.get("ativo") === "on", hora: f.get("hora"), manter: Number(f.get("manter")), destino: f.get("destino") || "", senha: f.get("sem_senha") === "on" ? "" : (f.get("senha") || null) } });
        toast("Configuração do backup salva");
      } catch (err) { showError(err); }
      await loadBackup();
    });
    $("#mt-bnow", p).addEventListener("click", async (e) => {
      const testar = $("#mt-btest", p).checked;
      e.target.disabled = true; e.target.textContent = testar ? "Fazendo, conferindo e restaurando em teste…" : "Fazendo e conferindo…";
      try {
        const r = await api(`/api/backup/agora${testar ? "?testar=1" : ""}`, { method: "POST" });
        if (r.teste_restauracao) {
          drillHtml = drillView(r.teste_restauracao);
          toast(r.teste_restauracao.ok ? "Backup feito, verificado e restaurado em teste" : "Backup feito, mas o teste de restauração encontrou problemas");
        } else toast("Backup feito e verificado");
      } catch (err) { showError(err); }
      await loadBackup();
    });
    p.addEventListener("click", async (e) => {
      const d = e.target.closest("[data-drill]");
      if (d) {
        d.disabled = true; d.textContent = "Restaurando em teste…";
        try {
          const r = await api(`/api/backups/${encodeURIComponent(d.dataset.drill)}/testar-restauracao`, { method: "POST" });
          drillHtml = drillView(r);
          toast(r.ok ? "Teste de restauração concluído" : "O teste de restauração encontrou problemas");
          await loadBackup();          // atualiza o aviso e o "Último teste de restauração"
          return;
        } catch (err) { showError(err); }
        d.disabled = false; d.textContent = "Testar restauração";
        return;
      }
      const b = e.target.closest("[data-ver]");
      if (!b) return;
      try {
        const r = await api(`/api/backups/${encodeURIComponent(b.dataset.ver)}/verificar`, { method: "POST" });
        $("#mt-vr", p).innerHTML = r.ok
          ? `<span class="badge ok">Íntegro</span> ${esc(r.arquivo)}: ${r.tabelas} tabelas, ${r.usuarios} usuário(s)${r.chave_incluida ? ", com a chave de cifragem" : ""}${r.licenca_incluida ? " e a licença" : ""}.${r.aviso ? ` <span style="color:var(--warn)">${esc(r.aviso)}</span>` : ""}`
          : `<span class="badge danger">Com problema</span> ${esc(r.arquivo)}: ${esc(r.erro)}`;
      } catch (err) { showError(err); }
    });
  };

  // ---------------- suporte
  const su = panel("Pacote de suporte", "report", `
    <p class="muted" style="font-size:13px;margin-top:0">Gera um arquivo <code>.zip</code> para enviar ao suporte: versões, estado dos serviços, hardware, contagem de registros, câmeras e configuração <b>sem usuário, senha ou tokens</b> e o final dos logs com dados sensíveis (senhas, placas, CPF, e-mails) trocados por <code>***</code>.
      <b>Não inclui</b> banco de dados, gravações, fotos, rostos nem chaves. O arquivo traz um LEIA-ME com a lista exata.</p>
    <button class="primary" id="mt-su-go">Gerar pacote de suporte</button>`);
  $("#mt-su", el).replaceChildren(su);
  paintIcons(su);
  $("#mt-su-go", su).addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("/api/suporte/pacote", { method: "POST" });
      const blob = await r.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (r.headers.get("content-disposition") || "").match(/filename="([^"]+)"/)?.[1] || "vision-ia-suporte.zip";
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
      toast("Pacote de suporte gerado");
    } catch (err) { showError(err); }
    e.target.disabled = false;
  });

  await Promise.all([loadUpdate(), loadBackup(), loadCentral().catch(() => {})]);
};
