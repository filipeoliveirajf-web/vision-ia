"use strict";
// Plataforma: conta, usuários e perfis, empresas, licenciamento, auditoria, servidores, dispositivos,
// central de eventos, Vision Face/LPR/Flow/Heatmap, relatórios exportáveis e backup.

const BASE = { ...routes };     // telas anteriores (reaproveitadas dentro das novas)
const PRIO = { critica: "Crítica", alta: "Alta", media: "Média", baixa: "Baixa" };
const STATUS = { novo: "Novo", em_atendimento: "Em atendimento", encaminhado: "Encaminhado", resolvido: "Resolvido", falso_positivo: "Falso positivo", encerrado: "Encerrado" };
const MOD_NAMES = { CORE: "Core", FACE: "Vision Face", LPR: "Vision LPR", FLOW: "Vision Flow", HEATMAP: "Vision Heatmap" };

function panel(title, icon, body = "", extra = "") {
  return h(`<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="${icon}"></span>${esc(title)}</h3>${extra}</div>${body}</div>`);
}
// Bloco recolhido: guarda o que só o técnico consulta, sem ocupar a tela de quem administra
function techBlock(title, hint = "") {
  return h(`<details class="panel tech"><summary>${esc(title)}${hint ? `<small>${esc(hint)}</small>` : ""}</summary><div class="tech-body"></div></details>`);
}
// Detalhes da auditoria em "campo: valor", sem os campos vazios
function auditDetails(v) {
  const out = [];
  const walk = (o, k) => {
    if (o === null || o === undefined || o === "") return;
    if (Array.isArray(o)) { if (o.length) out.push(`${k}: ${o.map((x) => (x && typeof x === "object" ? Object.values(x).join(" ") : x)).join(", ")}`); return; }
    if (typeof o === "object") { for (const [a, b] of Object.entries(o)) walk(b, a); return; }
    out.push(`${k}: ${o === true ? "sim" : o === false ? "não" : o}`);
  };
  walk(v || {}, "");
  return out.map((x) => x.replaceAll("_", " ")).join(" · ");
}
function table(cols, rows, empty = "Nenhum registro.") {
  if (!rows.length) return `<div class="empty">${esc(empty)}</div>`;
  return `<div class="table-wrap"><table class="data"><thead><tr>${cols.map(([, l]) => `<th>${esc(l)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map(([k, , f]) => `<td>${f ? f(r[k], r) : esc(r[k] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function prioBadge(p) { return `<span class="badge prio-${esc(p || "baixa")}">${esc(PRIO[p] || p || "—")}</span>`; }
function statusBadge(s) { return `<span class="badge st-${esc(s || "novo")}">${esc(STATUS[s] || s || "—")}</span>`; }
function daysAgo(n) { const d = new Date(); d.setDate(d.getDate() - n); return dayStr(d); }
function pct(v) { return v == null ? "—" : `${String(v).replace(".", ",")}%`; }
function download(url) { const a = document.createElement("a"); a.href = url; a.download = ""; document.body.append(a); a.click(); a.remove(); }
function withCompany(url) { return state.company ? url + (url.includes("?") ? "&" : "?") + companyParam() : url; }

// ------------------------------------------------------------------ módulo bloqueado (sem licença)
function lockedModule(name) {
  const m = MODULES[name];
  page().append(h(`<div class="card locked-card" style="max-width:640px">
    <h2>🔒 ${esc(m.title)} não está licenciado</h2>
    <p>Este módulo não faz parte da licença atual${state.user.company ? " ou do contrato desta empresa" : ""}. O bloqueio vale também no servidor:
      nenhum processamento ou consulta deste módulo é feito sem licença.</p>
    <p class="muted">Para contratar, envie o <b>código da instalação</b> (em Administração → Licença) ao fornecedor e instale o arquivo de licença recebido.</p>
    ${can("license.view") ? `<button class="primary" id="go-lic">Abrir Licença</button>` : ""}</div>`));
  $("#go-lic", page())?.addEventListener("click", () => openModule("licenciamento"));
}

// ------------------------------------------------------------------ aviso de licença
function licenseBanner() {
  const lic = state.user.license || {};
  const el = $("#license-banner");
  const msgs = [...(lic.avisos || [])];
  if (msgs.some((m) => m.startsWith("Período de avaliação"))) { /* o servidor já mandou o aviso da avaliação */ }
  else if (lic.status === "avaliacao") msgs.unshift(`Versão de avaliação: ${lic.dias} dia(s) restantes.`);
  else if (lic.status === "avaliacao_encerrada") msgs.unshift("A avaliação terminou: cadastros e módulos de IA estão bloqueados (gravação e ao vivo continuam).");
  if (lic.status === "vencida") msgs.unshift("Licença vencida: cadastros e módulos de IA estão bloqueados (gravação e ao vivo continuam).");
  if (lic.status === "invalida") msgs.unshift("Licença inválida para esta instalação.");
  if (lic.status === "carencia") msgs.unshift(`Licença vencida — período de carência (${Math.abs(lic.dias || 0)} dia(s)). Renove para não bloquear.`);
  if (!msgs.length || !can("license.view")) { el.classList.add("hidden"); return; }
  el.className = `license-banner ${["vencida", "invalida", "avaliacao_encerrada", "cota_vencida", "cota_invalida"].includes(lic.status) ? "bad" : ""}`;
  el.innerHTML = `<span>${msgs.map((m) => esc(t(m))).join(" · ")}</span><button>Licença</button>`;
  $("button", el).addEventListener("click", () => openModule("licenciamento"));
}

// ------------------------------------------------------------------ empresa (superadministrador)
async function setupCompanySwitch() {
  const sel = $("#company-switch");
  if (!state.user.superadmin) { sel.classList.add("hidden"); state.company = null; return; }
  let list = [];
  try { list = await api("/api/companies"); } catch { return; }
  if (list.length < 2) { sel.classList.add("hidden"); state.company = null; return; }
  const saved = Number(loadLocal("vision.company") || 0);
  state.company = list.some((c) => c.id === saved) ? saved : null;
  sel.innerHTML = `<option value="">Todas as empresas</option>${list.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}`;
  sel.value = state.company || "";
  sel.classList.remove("hidden");
  sel.onchange = async () => {
    state.company = Number(sel.value) || null;
    saveLocal("vision.company", state.company || "");
    await loadCameras();
    connectEvents();
    for (const t of state.tabs) renderTab(t);
  };
}

// ------------------------------------------------------------------ troca de senha obrigatória
function forcePasswordChange() {
  const known = state.loginPassword;       // acabou de entrar com ela
  $("#login").classList.add("hidden");
  $("#shell").classList.remove("hidden");
  const body = openModal(`<h3>Defina uma nova senha</h3>
    <p class="muted">Este é o seu primeiro acesso com esta senha. Crie a sua própria para continuar.</p>
    <p class="muted">Mínimo de 8 caracteres, com letras e números.</p>
    <form id="fp" class="stack">${known ? "" : `<label>Senha usada para entrar<input type="password" name="current" required autocomplete="current-password"></label>`}
      <label>Nova senha<input type="password" name="new" required minlength="8" autocomplete="new-password"></label>
      <label>Repita a nova senha<input type="password" name="again" required minlength="8" autocomplete="new-password"></label>
      <button class="primary">Salvar e entrar</button><p class="error" id="fp-err"></p></form>`);
  $(".modal-close").classList.add("hidden");
  $("#fp", body).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    if (f.new !== f.again) { $("#fp-err").textContent = "As senhas não conferem"; return; }
    try {
      await api("/api/me/password", { method: "POST", body: { current: known || f.current, new: f.new } });
      $(".modal-close").classList.remove("hidden");
      closeModal();
      boot();
    } catch (err) { $("#fp-err").textContent = err.message; }
  });
}

// ------------------------------------------------------------------ senha definida pelo administrador
function passwordFields() {
  return `<div class="row"><label>Senha<input name="password" type="password" required minlength="8" maxlength="200" autocomplete="new-password"></label>
      <label>Repita a senha<input name="again" type="password" required maxlength="200" autocomplete="new-password"></label></div>
    <div class="row"><label class="inline"><input type="checkbox" name="show"> Mostrar senha</label><button type="button" data-gen>Gerar uma senha</button></div>
    <small class="muted">Mínimo de 8 caracteres, com letras e números.</small>
    <label class="inline"><input type="checkbox" name="must_change"> Pedir para a pessoa trocar a senha no primeiro acesso</label>`;
}
function bindPasswordFields(f) {
  const show = () => { f.password.type = f.again.type = f.show.checked ? "text" : "password"; };
  const check = () => f.again.setCustomValidity(f.again.value === f.password.value ? "" : t("As senhas não conferem"));
  f.show.addEventListener("change", show);
  f.password.addEventListener("input", check);
  f.again.addEventListener("input", check);
  $("[data-gen]", f).addEventListener("click", () => {
    // sem letras e números que se confundem (0/O, 1/l/I); sempre com os dois tipos
    const pick = (abc, n) => [...crypto.getRandomValues(new Uint32Array(n))].map((x) => abc[x % abc.length]).join("");
    f.password.value = f.again.value = pick("ABCDEFGHJKMNPQRSTUVWXYZ", 1) + pick("abcdefghjkmnpqrstuvwxyz", 6) + pick("23456789", 4);
    f.show.checked = true;
    show();
    check();
  });
}

// ------------------------------------------------------------------ Minha conta
routes["conta"] = async () => {
  const me = await api("/api/me");
  const el = h(`<div class="grid-2" style="max-width:1200px"></div>`);
  const pw = panel("Minha senha", "lock", `<form id="pw" class="stack"><label>Senha atual<input type="password" name="current" required autocomplete="current-password"></label>
    <label>Nova senha (mín. 8, letras e números)<input type="password" name="new" required minlength="8" autocomplete="new-password"></label><button class="primary">Alterar senha</button></form>`);
  const mfa = panel("Verificação em duas etapas", "key", `<div id="mfa"></div>`);
  const ses = panel("Sessões abertas", "users", `<div id="ses"></div>`);
  const info = panel("Meu acesso", "user", `<p><b>${esc(me.full_name || me.username)}</b> · ${esc(me.role_name)}${me.company ? ` · ${esc(me.company.name)}` : ""}</p>
    <p class="muted" style="font-size:12px">Permissões: ${me.perms.length}. ${me.perms_unlicensed.length ? `${me.perms_unlicensed.length} dependem de módulos não licenciados.` : ""}</p>`);
  const idioma = panel("Idioma", "info", `<p class="muted" style="font-size:12px">Idioma da interface neste computador.</p><div data-lang-select></div>`);
  el.append(pw, mfa, ses, info, idioma);
  page().append(el);
  i18nFillSelects(el);
  $("#pw", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/me/password", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Senha alterada. As outras sessões foram encerradas."); e.target.reset(); } catch (err) { showError(err); }
  });
  const box = $("#mfa", el);
  const paintMfa = () => {
    if (me.mfa_enabled) {
      box.innerHTML = `<p><span class="badge ok">Ativa</span> O login pede o código do aplicativo autenticador.</p>
        <form id="mfa-off" class="row"><label>Senha<input type="password" name="password" required></label><button class="danger">Desativar</button></form>`;
      $("#mfa-off", box).addEventListener("submit", async (e) => {
        e.preventDefault();
        try { await api("/api/me/mfa/disable", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); me.mfa_enabled = false; paintMfa(); toast("Verificação em duas etapas desativada"); } catch (err) { showError(err); }
      });
      return;
    }
    box.innerHTML = `<p class="muted">Proteja a conta com um código do celular (Google Authenticator, Microsoft Authenticator, Authy…).</p><button class="primary" id="mfa-on">Ativar</button>`;
    $("#mfa-on", box).addEventListener("click", async () => {
      let s; try { s = await api("/api/me/mfa/setup", { method: "POST" }); } catch (err) { showError(err); return; }
      box.innerHTML = `<p>1. Leia o QR code no aplicativo autenticador:</p><div class="qr">${s.qr_svg}</div>
        <p class="muted" style="font-size:12px">Ou digite a chave: <code>${esc(s.secret)}</code></p>
        <form id="mfa-code" class="row"><label>2. Código de 6 dígitos<input name="code" inputmode="numeric" maxlength="6" required></label><button class="primary">Confirmar</button></form>`;
      $("#mfa-code", box).addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const r = await api("/api/me/mfa/enable", { method: "POST", body: Object.fromEntries(new FormData(e.target)) });
          me.mfa_enabled = true;
          box.innerHTML = `<p><span class="badge ok">Ativada</span> Guarde estes códigos de recuperação (cada um vale uma vez, se perder o celular):</p>
            <pre class="codes">${r.recovery_codes.map(esc).join("\n")}</pre><button id="mfa-done">Já guardei</button>`;
          $("#mfa-done", box).addEventListener("click", paintMfa);
        } catch (err) { showError(err); }
      });
    });
  };
  paintMfa();
  const paintSessions = async () => {
    const rows = await api("/api/me/sessions");
    $("#ses", el).innerHTML = table([["created_at", "Início", (v) => fmtTime(v)], ["last_seen", "Último uso", (v) => fmtTime(v)], ["ip", "IP"],
      ["agent", "Programa", (v) => esc(String(v || "").slice(0, 60))], ["id", "", (v, r) => r.current ? `<span class="badge ok">esta</span>` : `<button data-s="${esc(v)}">Encerrar</button>`]], rows);
    $$("[data-s]", el).forEach((b) => b.addEventListener("click", async () => { await api(`/api/me/sessions/${b.dataset.s}`, { method: "DELETE" }).catch(showError); paintSessions(); }));
  };
  await paintSessions();
};

// ------------------------------------------------------------------ Usuários
routes["usuarios"] = async () => {
  const manage = can("users.manage");
  const [users, rolesInfo, comps] = await Promise.all([api("/api/users"), api("/api/roles"), state.user.superadmin ? api("/api/companies") : Promise.resolve([])]);
  const org = await api("/api/organization").catch(() => ({ sectors: [], units: [] }));
  const roles = rolesInfo.roles;
  const roleName = Object.fromEntries(roles.map((r) => [r.id, r.name]));
  const compName = Object.fromEntries(comps.map((c) => [c.id, c.name]));
  const roleOptions = (sel) => {
    const opt = (r) => `<option value="${esc(r.id)}" ${r.id === sel ? "selected" : ""}>${esc(r.name)}</option>`;
    const custom = roles.filter((r) => !r.builtin);
    return `<optgroup label="Perfis padrão">${roles.filter((r) => r.builtin).map(opt).join("")}</optgroup>` + (custom.length ? `<optgroup label="Perfis personalizados">${custom.map(opt).join("")}</optgroup>` : "");
  };
  const el = h(`<div class="stack" style="max-width:1300px"></div>`);
  const list = panel("Usuários", "users", `<div id="ul"></div>`, manage ? `<button class="primary" id="u-new" style="margin-left:auto">Novo usuário</button>` : "");
  el.append(list);
  const scopeText = (s) => {
    const p = [];
    if (s?.sectors?.length) p.push(`setores: ${s.sectors.join(", ")}`);
    if (s?.units?.length) p.push(`${s.units.length} unidade(s)`);
    if (s?.cameras?.length) p.push(`${s.cameras.length} câmera(s)`);
    return p.join(" · ") || "todas as câmeras";
  };
  $("#ul", el).innerHTML = table([
    ["username", "Usuário", (v, u) => `<b>${esc(v)}</b>${u.id === state.user.id ? ' <small class="muted">(você)</small>' : ""}<br><small class="muted">${esc(u.full_name || "")}</small>`],
    ["role", "Perfil", (v, u) => `<span class="badge">${esc(roleName[v] || v)}</span>${(u.perm_grant?.length || u.perm_deny?.length) ? ' <span class="badge warn" title="Tem permissões individuais">ajustado</span>' : ""}${u.interface_efetiva === "simples" ? ' <span class="badge" title="Interface simples: só Monitoramento com os alertas, Eventos e Reprodução">tela simples</span>' : ""}`],
    ...(state.user.superadmin && state.user.multiempresa ? [["company_id", "Empresa", (v) => esc(compName[v] || (v ? `#${v}` : "—"))]] : []),
    ["scope", "Acesso a câmeras", (v) => esc(scopeText(v))],
    ["active", "Situação", (v, u) => (v ? `<span class="badge ok">ativo</span>` : `<span class="badge">inativo</span>`) + (u.mfa_enabled ? ' <span class="badge">2 etapas</span>' : "") + (u.must_change ? ' <span class="badge warn">trocar senha</span>' : "")],
    ["last_login", "Último acesso", (v) => (v ? fmtTime(v) : "—")],
    ["id", "", (v, u) => manage && u.id !== state.user.id ? `<button data-edit="${v}">Editar</button> <button data-reset="${v}">Definir senha</button> <button data-more="${v}">…</button>` : ""],
  ], users);
  // Matriz de permissões dos perfis
  const perms = rolesInfo.permissions;
  const matrix = panel("Comparar perfis", "lock", `<details><summary>Ver lado a lado o que cada perfil pode fazer</summary><div class="table-wrap"><table class="data matrix"><thead><tr><th>Permissão</th>${roles.map((r) => `<th>${esc(r.name)}</th>`).join("")}</tr></thead>
    <tbody>${Object.entries(perms).map(([p, label]) => `<tr><td>${esc(label)}${rolesInfo.modules[p] ? ` <small class="muted">(${esc(MOD_NAMES[rolesInfo.modules[p]] || rolesInfo.modules[p])})</small>` : ""}</td>${roles.map((r) => `<td>${r.perms.includes(p) ? "✔" : ""}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>`);
  el.append(perfisPanel(rolesInfo, () => renderTab(state.active)));
  el.append(matrix);
  page().append(el);
  if (!manage) return;

  const form = (u = {}) => {
    const sc = u.scope || {};
    const body = openModal(`<h3>${u.id ? `Editar ${esc(u.username)}` : "Novo usuário"}</h3>
      <form id="uf" class="stack">
        <div class="row">${u.id ? "" : `<label>Usuário<input name="username" required pattern="[A-Za-z0-9._@\\-]+" autocomplete="off"></label>`}
          <label>Nome completo<input name="full_name" value="${esc(u.full_name || "")}"></label><label>E-mail<input name="email" type="email" value="${esc(u.email || "")}"></label></div>
        <div class="row"><label>Perfil<select name="role">${roleOptions(u.role || "operador")}</select></label>
          <label title="Simples: só Monitoramento com os alertas ao lado, Eventos e Reprodução, sem telas de configuração. Não muda as permissões.">Interface<select name="interface">
            <option value="">Conforme o perfil</option><option value="simples" ${u.interface === "simples" ? "selected" : ""}>Simples (operador)</option><option value="completa" ${u.interface === "completa" ? "selected" : ""}>Completa</option></select></label>
          ${state.user.superadmin && state.user.multiempresa && comps.length ? `<label>Empresa<select name="company_id">${comps.map((c) => `<option value="${c.id}" ${c.id === u.company_id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>` : ""}
          ${u.id ? `<label class="inline"><input type="checkbox" name="active" ${u.active ? "checked" : ""}> Ativo</label>` : ""}</div>
        ${u.id ? "" : passwordFields()}
        <fieldset><legend>Câmeras que pode ver (vazio = todas da empresa)</legend>
          <label>Setores<select name="sectors" multiple size="4">${org.sectors.map((s) => `<option ${sc.sectors?.includes(s) ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
          <label>Unidades<select name="units" multiple size="3">${org.units.map((x) => `<option value="${x.id}" ${sc.units?.includes(x.id) ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>
          <label>Câmeras específicas<select name="cameras" multiple size="5">${state.cameras.map((c) => `<option value="${c.id}" ${sc.cameras?.includes(c.id) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>
        </fieldset>
        <details class="pf-user" ${(u.perm_grant?.length || u.perm_deny?.length) ? "open" : ""}><summary>Permissões individuais <small class="muted" id="pf-ex"></small></summary>
          <p class="muted"><small>Parte do perfil escolhido. Marque ou desmarque para liberar ou bloquear algo só para este usuário.</small></p><div id="pf-up"></div></details>
        <p class="muted" style="margin:0"><small>Interface simples: o usuário vê só Monitoramento (com os alertas ao lado), Eventos e Reprodução. Quem administra usuários, perfis, licença ou o servidor usa sempre a completa.</small></p>
        <button class="primary">Salvar</button></form>`);
    if (!u.id) bindPasswordFields($("#uf", body));
    const roleOf = (id) => roles.find((r) => r.id === id);
    const ifaceHint = () => { $("select[name=interface] option", body).textContent = `Conforme o perfil (${roleOf($("select[name=role]", body).value)?.interface === "simples" ? "simples" : "completa"})`; };
    ifaceHint();
    const mineSet = state.user.superadmin ? null : new Set(rolesInfo.mine);
    let baseSet = new Set(roleOf(u.role || "operador")?.perms || []);
    const eff = new Set([...baseSet].filter((p) => !(u.perm_deny || []).includes(p)));
    (u.perm_grant || []).forEach((p) => eff.add(p));
    const upHost = $("#pf-up", body);
    const exText = () => {
      const g = [...eff].filter((p) => !baseSet.has(p)).length, d = [...baseSet].filter((p) => !eff.has(p)).length;
      $("#pf-ex", body).textContent = g || d ? `(${g ? `+${g} liberada(s)` : ""}${g && d ? ", " : ""}${d ? `−${d} bloqueada(s)` : ""})` : "";
    };
    const paintPerms = () => { upHost.innerHTML = ""; upHost.append(permEditor(rolesInfo, eff, { allowed: mineSet, onChange: exText })); exText(); };
    paintPerms();
    $("select[name=role]", body).addEventListener("change", (e) => {
      baseSet = new Set(roleOf(e.target.value)?.perms || []);
      eff.clear(); baseSet.forEach((p) => eff.add(p)); paintPerms(); ifaceHint();
    });
    $("#uf", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const multi = (n) => [...f[n].selectedOptions].map((o) => o.value);
      const b = { full_name: f.full_name.value, email: f.email.value, role: f.role.value, interface: f.interface.value,
        scope: { sectors: multi("sectors"), units: multi("units").map(Number), cameras: multi("cameras").map(Number) } };
      if (f.company_id) b.company_id = Number(f.company_id.value);
      b.perm_grant = f.role.value === "superadmin" ? [] : [...eff].filter((p) => !baseSet.has(p));
      b.perm_deny = f.role.value === "superadmin" ? [] : [...baseSet].filter((p) => !eff.has(p));
      try {
        if (u.id) { b.active = f.active.checked; await api(`/api/users/${u.id}`, { method: "PUT", body: b }); toast("Usuário atualizado"); }
        else {
          Object.assign(b, { username: f.username.value, password: f.password.value, must_change: f.must_change.checked });
          await api("/api/users", { method: "POST", body: b });
          toast("Usuário criado");
        }
        closeModal(); renderTab(state.active);
      } catch (err) { showError(err); }
    });
  };
  $("#u-new", el).addEventListener("click", () => form());
  $$("[data-edit]", el).forEach((b) => b.addEventListener("click", () => form(users.find((u) => u.id === Number(b.dataset.edit)))));
  $$("[data-reset]", el).forEach((b) => b.addEventListener("click", () => {
    const u = users.find((x) => x.id === Number(b.dataset.reset));
    const body = openModal(`<h3>Definir senha de ${esc(u.username)}</h3><form id="up" class="stack">${passwordFields()}
      <small class="muted">Se a pessoa estiver com o sistema aberto, terá de entrar de novo com a senha nova.</small>
      <button class="primary">Salvar senha</button></form>`);
    const f = $("#up", body);
    bindPasswordFields(f);
    f.password.focus();
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api(`/api/users/${u.id}/reset`, { method: "POST", body: { password: f.password.value, must_change: f.must_change.checked } });
        toast("Senha definida"); closeModal(); renderTab(state.active);
      } catch (err) { showError(err); }
    });
  }));
  $$("[data-more]", el).forEach((b) => b.addEventListener("click", async () => {
    const u = users.find((x) => x.id === Number(b.dataset.more));
    const sessions = await api(`/api/users/${u.id}/sessions`).catch(() => []);
    const body = openModal(`<h3>${esc(u.username)}</h3>
      <h4>Sessões abertas</h4>${table([["created_at", "Início", fmtTime], ["last_seen", "Último uso", fmtTime], ["ip", "IP"]], sessions, "Nenhuma sessão aberta.")}
      <div class="toolbar" style="margin-top:12px"><button id="m-end">Encerrar todas as sessões</button>
        ${u.mfa_enabled ? `<button id="m-mfa">Desligar verificação em duas etapas</button>` : ""}<button class="danger" id="m-del" style="margin-left:auto">Excluir usuário</button></div>`);
    $("#m-end", body).addEventListener("click", async () => { await api(`/api/users/${u.id}/sessions`, { method: "DELETE" }).catch(showError); toast("Sessões encerradas"); closeModal(); });
    $("#m-mfa", body)?.addEventListener("click", async () => { await api(`/api/users/${u.id}/mfa-reset`, { method: "POST" }).catch(showError); toast("Verificação em duas etapas desligada"); closeModal(); renderTab(state.active); });
    $("#m-del", body).addEventListener("click", async () => {
      if (!await ask(`Excluir o usuário ${u.username}?`)) return;
      await api(`/api/users/${u.id}`, { method: "DELETE" }).catch(showError); closeModal(); renderTab(state.active);
    });
  }));
};

// ------------------------------------------------------------------ Empresas e unidades
const CONTRACT_STATE = { ativo: ["ok", "Ativo"], carencia: ["warn", "Em carência"], vencido: ["warn", "Vencido"], suspenso: ["warn", "Suspenso"], cancelado: ["", "Cancelado"], violacao: ["warn", "Inconsistente"] };
const CONTRACT_ACTION = { criacao: "Criação", contrato: "Dados", ampliacao: "Ampliação", reducao: "Redução", renovacao: "Renovação", modulos: "Módulos de IA", suspensao: "Suspensão", reativacao: "Reativação", cancelamento: "Cancelamento" };
const fmtDay = (d) => (d ? new Date(d + "T12:00").toLocaleDateString(LOCALE) : "—");
const stateBadge = (st) => { const [c, t] = CONTRACT_STATE[st.state] || ["", st.state]; return `<span class="badge ${c}">${esc(t)}</span>${st.days != null && st.state === "ativo" && st.days <= 30 ? `<br><small class="muted">vence em ${st.days} dia(s)</small>` : ""}`; };

routes["unidades"] = async () => {
  const units = await api("/api/units");
  const el = h(`<div class="stack" style="max-width:1100px"></div>`);
  const u = panel("Unidades", "home", `<p class="muted" style="margin-top:0">Locais ou prédios atendidos por este servidor. Servem para agrupar as câmeras e limitar o que cada usuário vê (cadastro do usuário → acesso por unidade).</p>
    <div id="unl"></div><form id="un" class="row" style="margin-top:10px"><label>Nome da unidade<input name="name" required></label>
    <label>Endereço<input name="address"></label><button class="primary">Adicionar</button></form>`);
  $("#unl", u).innerHTML = table([["name", "Unidade"], ["address", "Endereço"], ["cameras", "Câmeras"], ["id", "", (v) => `<button class="danger" data-u="${v}">Excluir</button>`]], units,
    "Nenhuma unidade cadastrada.");
  el.append(u);
  page().append(el);
  $("#un", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/units", { method: "POST", body: { name: e.target.name.value, address: e.target.address.value } }); renderTab(state.active); } catch (err) { showError(err); }
  });
  $$("[data-u]", el).forEach((b) => b.addEventListener("click", async () => {
    if (!await ask("Excluir esta unidade? As câmeras ficam sem unidade.")) return;
    await api(`/api/units/${b.dataset.u}`, { method: "DELETE" }).catch(showError); renderTab(state.active);
  }));
};

routes["empresas"] = async () => {
  const [comps, units, lic] = await Promise.all([api("/api/companies"), api("/api/units"), api("/api/license")]);
  const mods = Object.keys(lic.modulos_disponiveis || MOD_NAMES);
  const el = h(`<div class="stack" style="max-width:1400px"></div>`);
  const p = panel("Clientes", "building", `<div class="filters"><input type="search" id="c-q" placeholder="Buscar cliente, CNPJ ou plano" aria-label="Buscar cliente"><select id="c-st" aria-label="Situação"><option value="">Todas as situações</option><option value="ativo">Ativos</option><option value="suspenso">Suspensos</option><option value="cancelado">Cancelados</option></select></div><div id="cl"></div>`,
    `<button class="primary" id="c-new" style="margin-left:auto">Novo cliente</button>`);
  const u = panel("Unidades", "home", `<div id="unl"></div><form id="un" class="row" style="margin-top:10px"><label>Nome da unidade<input name="name" required></label>
    <label>Endereço<input name="address"></label>${comps.length > 1 ? `<label>Cliente<select name="company_id">${comps.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>` : ""}<button class="primary">Adicionar</button></form>`);
  $("#unl", u).innerHTML = table([["name", "Unidade"], ["address", "Endereço"], ["company_name", "Cliente"], ["cameras", "Câmeras"], ["id", "", (v) => `<button class="danger" data-u="${v}">Excluir</button>`]], units);
  el.append(p, u);
  page().append(el);

  const paint = () => {
    const q = $("#c-q", el).value.trim().toLowerCase(), st = $("#c-st", el).value;
    const rows = comps.filter((c) => (!st || (c.status || "ativo") === st) && (!q || [c.name, c.document, c.plan, c.responsible].some((x) => (x || "").toLowerCase().includes(q))));
    $("#cl", el).innerHTML = table([
      ["name", "Cliente", (v, c) => `<b>${esc(v)}</b><br><small class="muted">${esc(c.document || "")}${c.responsible ? " · " + esc(c.responsible) : ""}</small>`],
      ["plan", "Plano", (v) => esc(v || "—")],
      ["modules", "Módulos de IA", (v) => (v ? v.filter((m) => m !== "CORE").map((m) => `<span class="badge">${esc(MOD_NAMES[m] || m)}</span>`).join(" ") || '<span class="muted">somente o núcleo</span>' : '<span class="muted">todos os da licença</span>')],
      ["cameras", "Câmeras", (v, c) => `<b>${v}</b>${c.max_cameras ? ` / ${c.max_cameras}` : ""}`],
      ["contract_end", "Vencimento", (v) => fmtDay(v)],
      ["state", "Situação", (v) => stateBadge(v)],
      ["id", "", (v, c) => `<div class="row-actions"><button data-c="${v}" class="primary">Contrato</button>${(c.status || "ativo") === "ativo" ? `<button data-s="${v}:suspenso">Suspender</button>` : `<button data-s="${v}:ativo">Reativar</button>`}</div>`],
    ], rows, "Nenhum cliente encontrado.");
    $$("[data-c]", el).forEach((b) => b.addEventListener("click", () => contract(Number(b.dataset.c))));
    $$("[data-s]", el).forEach((b) => b.addEventListener("click", () => { const [id, st] = b.dataset.s.split(":"); changeStatus(Number(id), st); }));
  };
  $("#c-q", el).addEventListener("input", paint);
  $("#c-st", el).addEventListener("change", paint);
  paint();

  async function changeStatus(id, st) {
    const c = comps.find((x) => x.id === id);
    let reason = "";
    if (st !== "ativo") {
      reason = await askText(`${st === "cancelado" ? "Cancelar" : "Suspender"} o cliente "${c.name}"?\nOs usuários dele perdem o acesso na hora; a gravação das câmeras continua.\n\nMotivo (opcional):`);
      if (reason === null) return;
    }
    try { await api(`/api/companies/${id}/status`, { method: "POST", body: { status: st, reason } }); toast(st === "ativo" ? "Cliente reativado" : "Situação alterada"); renderTab(state.active); setupCompanySwitch(); } catch (err) { showError(err); }
  }

  // Contrato completo do cliente: dados, limites, módulos de IA, câmeras vinculadas e histórico
  async function contract(id) {
    let d;
    try { d = await api(`/api/companies/${id}/contract`); } catch (err) { showError(err); return; }
    const m = d.modules;
    const body = openModal(`<h3>Contrato — ${esc(d.name)} ${stateBadge(d.state)}</h3>
      ${d.warnings.map((w) => `<p class="warn-text">⚠ ${esc(w)}</p>`).join("")}
      <div class="seg-tabs" id="ct-tabs"><button data-t="a" class="on">Contrato e limites</button><button data-t="b">Dados do cliente</button><button data-t="c">Câmeras (${d.cameras_used})</button><button data-t="d">Histórico</button></div>
      <form id="ct" class="stack">
        <div data-p="a" class="stack">
          <div class="row"><label>Plano<input name="plan" value="${esc(d.plan || "")}" placeholder="Ex.: Completo 64 câmeras"></label><label>Valor mensal (R$)<input name="price" type="number" step="0.01" min="0" value="${d.price ?? ""}"></label></div>
          <div class="row"><label>Data de ativação<input name="contract_start" type="date" value="${esc(d.contract_start || "")}"></label><label>Data de vencimento<input name="contract_end" type="date" value="${esc(d.contract_end || "")}"></label></div>
          <div class="row"><label>Câmeras contratadas (vazio = sem limite próprio)<input name="max_cameras" type="number" min="0" value="${d.max_cameras || ""}"></label>
            <label>Câmeras com IA contratadas (vazio = sem limite próprio)<input name="max_cameras_ia" type="number" min="0" value="${d.max_cameras_ia || ""}"></label></div>
          <div class="row"><label>Servidores autorizados<input name="max_servers" type="number" min="0" value="${d.max_servers || ""}"></label><span></span></div>
          <div class="row"><label>Limite de armazenamento (GB)<input name="storage_limit_gb" type="number" min="0" step="1" value="${d.storage_limit_gb || ""}"></label>
            <label>Retenção das gravações (dias)<input name="retention_days" type="number" min="0" value="${d.retention_days || ""}"></label></div>
          <p class="muted" style="font-size:12px;margin:0">Em uso: <b>${d.cameras_used}</b> câmera(s), <b>${d.cameras_ia_used ?? 0}</b> com IA${d.license_max_cameras_ia ? ` (a licença permite ${d.license_max_cameras_ia} com IA no total)` : ""}. Limite efetivo agora: <b>${d.cameras_effective_limit || "sem limite"}</b> (o menor entre o contrato e a licença desta instalação${d.license_max_cameras ? `: ${d.license_max_cameras}` : ""}). Mudanças valem na hora, sem reinstalar. O limite de armazenamento é registrado agora e passa a ser aplicado na etapa de armazenamento.</p>
          <fieldset><legend>Módulos de IA contratados</legend><label class="inline"><input type="checkbox" name="all" ${!m ? "checked" : ""}> Todos os módulos da licença da instalação</label>
            <div class="checks">${mods.map((x) => `<label class="inline"><input type="checkbox" name="mod" value="${x}" ${x === "CORE" ? "checked disabled" : (m || []).includes(x) ? "checked" : d.license_modules.includes(x) ? "" : "disabled"}> ${esc(MOD_NAMES[x] || x)}${d.license_modules.includes(x) ? "" : ' <small class="muted">(sem licença na instalação)</small>'}</label>`).join("")}</div></fieldset>
        </div>
        <div data-p="b" class="stack hidden">
          <div class="row"><label>Nome da empresa<input name="name" required value="${esc(d.name)}"></label><label>CNPJ<input name="document" value="${esc(d.document || "")}"></label></div>
          <div class="row"><label>Responsável<input name="responsible" value="${esc(d.responsible || "")}"></label><label>Telefone<input name="phone" value="${esc(d.phone || "")}"></label></div>
          <div class="row"><label>E-mail<input name="email" type="email" value="${esc(d.email || "")}"></label><label>Endereço<input name="address" value="${esc(d.address || "")}"></label></div>
          <label>Observações administrativas<textarea name="notes" rows="3" maxlength="2000">${esc(d.notes || "")}</textarea></label>
        </div>
        <div data-p="c" class="hidden">${table([["name", "Câmera"], ["group_name", "Grupo"], ["enabled", "Situação", (v) => (v ? '<span class="badge ok">ativa</span>' : '<span class="badge">desativada</span>')], ["record", "Gravação", (v) => (v ? "sim" : "não")]], d.cameras, "Nenhuma câmera vinculada.")}<p class="muted" style="font-size:12px">${d.users} usuário(s) neste cliente.</p></div>
        <div data-p="d" class="hidden">${table([["ts", "Quando", fmtTime], ["action", "Tipo", (v) => esc(CONTRACT_ACTION[v] || v)], ["text", "O que mudou"], ["username", "Quem"]], d.history, "Sem alterações registradas.")}</div>
        <div class="toolbar" id="ct-bar"><button class="primary">Salvar contrato</button><button type="button" id="ct-close">Fechar</button>
          <button type="button" class="danger" id="ct-cancel" style="margin-left:auto">${(d.status || "ativo") === "cancelado" ? "" : "Cancelar contrato"}</button></div>
      </form>`);
    $$("#ct-tabs button", body).forEach((b) => b.addEventListener("click", () => {
      $$("#ct-tabs button", body).forEach((x) => x.classList.toggle("on", x === b));
      $$("[data-p]", body).forEach((x) => x.classList.toggle("hidden", x.dataset.p !== b.dataset.t));
      $("#ct-bar button.primary", body).classList.toggle("hidden", b.dataset.t === "c" || b.dataset.t === "d");
    }));
    $("#ct-close", body).addEventListener("click", () => closeModal());
    if (!$("#ct-cancel", body).textContent) $("#ct-cancel", body).remove();
    $("#ct-cancel", body)?.addEventListener("click", () => { closeModal(); changeStatus(id, "cancelado"); });
    $("#ct", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const num = (n) => (f[n].value === "" ? null : Number(f[n].value));
      const b = { name: f.name.value, document: f.document.value, responsible: f.responsible.value, email: f.email.value, phone: f.phone.value,
        address: f.address.value, notes: f.notes.value, plan: f.plan.value, price: num("price"), contract_start: f.contract_start.value || null,
        contract_end: f.contract_end.value || null, max_cameras: num("max_cameras"), max_cameras_ia: num("max_cameras_ia"), max_servers: num("max_servers"),
        storage_limit_gb: num("storage_limit_gb"), retention_days: num("retention_days"),
        modules: f.all.checked ? null : ["CORE", ...$$("input[name=mod]:checked:not(:disabled)", f).map((i) => i.value)] };
      try { await api(`/api/companies/${id}/contract`, { method: "PUT", body: b }); closeModal(); toast("Contrato salvo"); renderTab(state.active); setupCompanySwitch(); } catch (err) { showError(err); }
    });
  }

  $("#c-new", el).addEventListener("click", () => {
    const body = openModal(`<h3>Novo cliente</h3><form id="cn" class="stack"><div class="row"><label>Nome da empresa<input name="name" required></label><label>CNPJ<input name="document"></label></div>
      <p class="muted" style="font-size:12px;margin:0">Depois de criar, abra o contrato para definir plano, câmeras, módulos e vencimento.</p>
      <div class="toolbar"><button class="primary">Criar cliente</button><button type="button" id="cn-x">Cancelar</button></div></form>`);
    $("#cn-x", body).addEventListener("click", () => closeModal());
    $("#cn", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      try { const c = await api("/api/companies", { method: "POST", body: { name: e.target.name.value, document: e.target.document.value } }); closeModal(); await setupCompanySwitch(); renderTab(state.active); setTimeout(() => contract(c.id), 600); } catch (err) { showError(err); }
    });
  });
  $("#un", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(e.target));
    if (b.company_id) b.company_id = Number(b.company_id);
    try { await api("/api/units", { method: "POST", body: b }); renderTab(state.active); } catch (err) { showError(err); }
  });
  $$("[data-u]", el).forEach((b) => b.addEventListener("click", async () => {
    if (!await ask("Excluir esta unidade? As câmeras ficam sem unidade.")) return;
    await api(`/api/units/${b.dataset.u}`, { method: "DELETE" }).catch(showError); renderTab(state.active);
  }));
};

// ------------------------------------------------------------------ Licenciamento
routes["licenciamento"] = async () => {
  const [lic, hist] = await Promise.all([api("/api/license"), api("/api/license/history")]);
  const STN = { ativa: "Ativa", carencia: "Em carência", vencida: "Vencida", invalida: "Inválida", avaliacao: "Avaliação", avaliacao_encerrada: "Avaliação encerrada",
    cota_vencida: "Sem renovação da Central", cota_invalida: "Licença da Central inválida" };
  const dataHora = (t) => new Date(t * 1000).toLocaleString(LOCALE, { dateStyle: "short", timeStyle: "short" });
  const central = lic.origem === "central" ? `<div class="lic-central"><div class="muted">Licença pela Central de Infraestrutura</div>
      <p style="margin:4px 0">Central <code>${esc(lic.central)}</code> · licença <code>${esc(lic.licenca || lic.id)}</code> · cota nº ${esc(lic.cota_seq)}</p>
      <p class="muted" style="font-size:12px;margin:0">Os limites deste servidor são uma parte da licença da Central, renovada todo dia pela conexão com ela.
        ${lic.valida_ate ? `Sem falar com a Central, vale até <b>${dataHora(lic.valida_ate)}</b>${lic.status !== "cota_vencida" ? ` (${lic.dias_sem_central} dia(s))` : ""}.` : ""}
        ${lic.licenca_propria ? ` A licença própria desta instalação (${esc(lic.licenca_propria.id || "")}) fica guardada e volta a valer se a Central deixar de mandar a cota.` : ""}</p></div>`
    : lic.aviso_central ? `<p class="warn-text">⚠ ${esc(lic.aviso_central)} — valendo a licença própria desta instalação.</p>` : "";
  const good = ["ativa", "avaliacao"].includes(lic.status);
  const el = h(`<div class="stack" style="max-width:1200px"></div>`);
  const head = panel("Licença desta instalação", "key", `<div class="lic-grid">
      <div><div class="muted">Código da instalação</div><div class="lic-code"><code id="inst">${esc(lic.instalacao)}</code> <button id="copy">Copiar</button></div>
        <p class="muted" style="font-size:12px">Envie este código ao fornecedor para receber o arquivo de licença (.vlic). A licença funciona sem internet.</p></div>
      <div><div class="muted">Situação</div><div class="stat"><span class="badge ${good ? "ok" : "warn"}" style="font-size:15px">${esc(STN[lic.status] || lic.status)}</span></div>
        <p>${esc(lic.plano || "")}${lic.cliente ? ` · ${esc(lic.cliente.nome)}` : ""}${lic.vencimento ? ` · vence em ${new Date(lic.vencimento + "T12:00").toLocaleDateString(LOCALE)}` : ""}${lic.dias != null ? ` (${lic.dias} dia(s))` : ""}</p>
        ${lic.erro ? `<p class="error">${esc(lic.erro)}</p>` : ""}</div></div>
    ${central}
    ${(lic.avisos || []).map((a) => `<p class="warn-text">⚠ ${esc(a)}</p>`).join("")}
    ${can("license.manage") && state.user.superadmin ? `<div class="toolbar" style="margin-top:10px"><label class="button primary">Instalar arquivo de licença<input type="file" id="lic-file" accept=".vlic,.json,.txt" class="hidden"></label></div>` : ""}`);
  const uso = lic.uso || {};
  const limits = panel("Uso e limites", "chart", table([["k", "Item"], ["u", "Em uso"], ["l", "Limite"]], [
    { k: "Câmeras", u: uso.cameras, l: lic.max_cameras || "—" },
    { k: "Câmeras com IA", u: uso.por_modulo?.IA, l: lic.max_cameras_ia || "—" },
    { k: "Usuários ativos", u: uso.usuarios, l: lic.max_usuarios || "—" },
    ...(state.user.multiempresa ? [{ k: "Empresas", u: uso.empresas, l: lic.max_empresas || "—" }] : []),
  ]));
  const modules = panel("Módulos", "grid", table([
    ["m", "Módulo", (v) => `<b>${esc(MOD_NAMES[v] || v)}</b><br><small class="muted">${esc(((lic.modulos_disponiveis || {})[v] || "").split(" — ").pop())}</small>`],
    ["ativo", "Situação", (v, r) => (v ? `<span class="badge ok">${r.status === "carencia" ? "carência" : "liberado"}</span>` : `<span class="badge">${r.status ? "vencido" : "não contratado"}</span>`)],
    ["vencimento", "Vencimento", (v) => (v ? new Date(v + "T12:00").toLocaleDateString(LOCALE) : "—")],
    ["uso", "Câmeras usando", (v) => esc(v ?? "—")],
  ], Object.keys(lic.modulos_disponiveis || MOD_NAMES).map((m) => ({ m, ...(lic.modulos[m] || { ativo: false }), uso: m === "CORE" ? uso.cameras : uso.por_modulo?.[m] }))));
  let dist = null;
  if (state.user.multiempresa && can("companies.manage")) {
    const d = await api("/api/license/distribuicao").catch(() => null);
    if (d && d.companies.length) {
      const lim = (v) => (v ? v : '<span class="muted">sem limite próprio</span>');
      const sum = (k, label) => { const x = d[k]; return `<b>${label}:</b> ${x.license ? `licença ${x.license} · distribuídas ${x.allocated} · livres ${x.free}` : `distribuídas ${x.allocated} (licença sem limite)`} · em uso ${x.used}${x.unlimited_companies ? ` · ${x.unlimited_companies} cliente(s) sem limite próprio` : ""}${x.over ? ' <span class="badge warn">distribuído além da licença</span>' : ""}`; };
      dist = panel("Distribuição entre os clientes", "building", `<p style="margin:0 0 6px">${sum("max_cameras", "Câmeras")}<br>${sum("max_cameras_ia", "Câmeras com IA")}</p>
        <p class="muted" style="font-size:12px;margin:0 0 8px">O total contratado pelos clientes não pode passar do que a licença desta instalação permite. Cliente sem limite próprio usa o que estiver livre na licença. Altere em Clientes → Contrato.</p>` +
        table([["name", "Cliente"], ["state", "Situação", (v) => stateBadge({ state: v })],
          ["cameras", "Câmeras (em uso / contratadas)", (v, r) => `${v} / ${lim(r.max_cameras)}`],
          ["cameras_ia", "Com IA (em uso / contratadas)", (v, r) => `${v} / ${lim(r.max_cameras_ia)}`],
          ["modules", "Módulos", (v) => (v ? v.filter((m) => m !== "CORE").map((m) => `<span class="badge">${esc(MOD_NAMES[m] || m)}</span>`).join(" ") || '<span class="muted">somente o núcleo</span>' : '<span class="muted">todos os da licença</span>')]],
        d.companies));
    }
  }
  const h2 = panel("Histórico", "clock", table([["ts", "Quando", fmtTime], ["text", "Descrição"], ["username", "Usuário", (v) => esc(v || "sistema")]], hist, "Nenhuma licença instalada ainda."));
  el.append(head, modules, limits, ...(dist ? [dist] : []), h2);
  page().append(el);
  $("#copy", el).addEventListener("click", () => { navigator.clipboard?.writeText(lic.instalacao); toast("Código copiado"); });
  $("#lic-file", el)?.addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try { await api("/api/license", { method: "POST", body: { content: await f.text() } }); toast("Licença instalada"); state.user = await api("/api/me"); licenseBanner(); $("#sidenav").innerHTML = ""; renderNav(); renderTab(state.active); }
    catch (err) { showError(err); }
  });
};

// ------------------------------------------------------------------ Auditoria
routes["auditoria"] = async () => {
  const el = h(`<div class="stack" style="max-width:1400px"><form class="card row" id="af">
      <label>De<input type="date" name="start" value="${daysAgo(7)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
      <label>Usuário<input name="user" placeholder="todos"></label><label>Ação<select name="action"><option value="">Todas</option></select></label>
      <label>Busca<input name="q" placeholder="alvo ou detalhe"></label><button class="primary">Filtrar</button><button type="button" id="acsv">Exportar CSV</button></form>
    <div class="panel"><div id="al"></div></div></div>`);
  page().append(el);
  const f = $("#af", el);
  const params = () => {
    const p = new URLSearchParams();
    p.set("since", new Date(f.start.value + "T00:00").getTime() / 1000);
    p.set("until", new Date(f.end.value + "T23:59:59").getTime() / 1000);
    for (const k of ["user", "action", "q"]) if (f[k].value) p.set(k, f[k].value);
    return p;
  };
  const load = async () => {
    const r = await api(`/api/audit?${params()}&limit=500`);
    if (f.action.options.length === 1) f.action.innerHTML += Object.entries(r.actions).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("#al", el).innerHTML = table([["ts", "Data e hora", fmtTime], ["username", "Usuário"], ["ip", "IP"], ["action_name", "Ação"], ["target", "Alvo"],
      ["ok", "Resultado", (v) => (v ? `<span class="badge ok">ok</span>` : `<span class="badge warn">recusado</span>`)],
      ["details", "Detalhes", (v) => `<small class="muted">${esc(auditDetails(v).slice(0, 220))}</small>`]], r.rows, "Nenhum registro no período.");
  };
  f.addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
  $("#acsv", el).addEventListener("click", () => download(withCompany(`/api/audit.csv?${params()}`)));
  await load();
};

// ------------------------------------------------------------------ Servidores
routes["servidores"] = async () => {
  const el = h(`<div class="stack" style="max-width:1500px"><div class="kpis" id="sk"></div><div id="sv-line"></div><div class="grid-2" id="sp1"></div><div class="grid-2" id="sg"></div></div>`);
  page().append(el);
  const tech = (id, title, hint) => { const d = techBlock(title, hint); $(".tech-body", d).id = id; el.append(d); return d; };
  const svBlock = tech("st-sv", "Serviços internos", "o que o servidor vigia e religa sozinho");
  tech("st-net", "Rede e certificado", "endereços, HTTPS e tráfego");
  tech("st-hw", "Hardware e testes", "aceleração de vídeo, discos e velocidade");
  tech("st-ph", "Fotos gravadas em disco", "quantidade e limite por câmera");
  tech("st-api", "Desempenho interno", "tempo de resposta e métricas para monitoração externa");
  let timer;
  const load = async () => {
    const r = await api("/api/servers?hours=24");
    const s = r.servers[0].sample;
    const gpu = (s.gpus || [])[0];
    const k = $("#sk", el);
    k.innerHTML = "";
    k.append(
      kpi({ label: `Processador (${s.cpu_count} núcleos)`, value: `${Math.round(s.cpu)}%`, icon: "pulse", color: s.cpu > 90 ? "red" : "cyan", foot: s.temp ? `Temperatura ${s.temp} °C` : "" }),
      kpi({ label: "Memória", value: `${Math.round(s.ram_percent)}%`, icon: "server", color: "violet", foot: `${fmtBytes(s.ram_used)} de ${fmtBytes(s.ram_total)} · Vision IA ${fmtBytes(s.process_ram)}` }),
      kpi({ label: "Placa de vídeo", value: gpu?.util != null ? `${Math.round(gpu.util)}%` : "—", icon: "grid", color: "green", foot: gpu ? `${esc(gpu.name)}${gpu.vram_total_mb ? ` · VRAM ${gpu.vram_used_mb != null ? Math.round(gpu.vram_used_mb) : "—"} / ${Math.round(gpu.vram_total_mb)} MB` : ""}${gpu.temp != null ? ` · ${gpu.temp} °C` : ""}${(s.gpus || []).length > 1 ? ` · +${s.gpus.length - 1} placa(s)` : ""}` : "Sem placa de vídeo (IA no processador)" }),
      kpi({ label: "Disco das gravações", value: s.disk?.percent != null ? `${Math.round(s.disk.percent)}%` : "—", icon: "folder", color: (s.disk?.percent || 0) > 90 ? "red" : "blue", foot: s.disk?.free != null ? `${fmtBytes(s.disk.free)} livres` : "" }),
      kpi({ label: "Câmeras com imagem", value: `${s.cameras_online ?? 0}/${s.cameras_total ?? 0}`, icon: "camera", color: "cyan", foot: `${s.recording ?? 0} gravando` }),
      kpi({ label: "Análises por segundo", value: fmtNum(s.fps), icon: "chart", color: "violet", foot: s.ai_behind ? `${s.ai_behind} câmera(s) abaixo do ritmo` : "IA em dia" }),
    );
    const hist = r.history;
    const labels = hist.map((x) => hm(x.ts));
    const g = $("#sg", el);
    g.innerHTML = "";
    const p1 = panel("Uso nas últimas 24 horas (%)", "pulse");
    p1.append(hist.length > 1 ? lineChart([{ name: "CPU", color: "#338ced", values: hist.map((x) => x.cpu || 0) }, { name: "Memória", color: "#a371f7", values: hist.map((x) => x.ram || 0) }, { name: "GPU", color: "#00a888", values: hist.map((x) => x.gpu || 0) }], labels, { unit: "%" }) : h(`<div class="empty">O histórico aparece depois de alguns minutos de funcionamento.</div>`));
    const p2 = panel("Câmeras com imagem e análises", "camera");
    p2.append(hist.length > 1 ? lineChart([{ name: "Câmeras", color: "#22c3e6", values: hist.map((x) => x.online || 0) }, { name: "Análises/s", color: "#e76624", values: hist.map((x) => x.fps || 0) }], labels) : h(`<div class="empty">Sem histórico ainda.</div>`));
    g.append(p1, p2);
    $("#st-api", el).replaceChildren(h(`<div><p class="muted" style="margin-top:0">Tempo médio de resposta <b>${r.api.avg_ms} ms</b> · ${fmtNum(r.api.requests)} requisições · ${r.api.errors} erro(s)</p>${table([["route", "Rota"], ["avg_ms", "Média (ms)"], ["max_ms", "Máximo (ms)"], ["count", "Chamadas"]], r.api.slowest)}
      <p class="muted" style="font-size:12px;margin-top:10px">Métricas para Prometheus/Grafana em <code>/metrics</code> (token em VISIONIA_METRICS_TOKEN).</p></div>`));
    paintIcons(el);
  };
  const loadMaint = async () => {
    const d = await api("/api/servidor/painel");
    const bad = d.servicos.filter((x) => !["ok", "parado"].includes(x.state));
    $("#sv-line", el).innerHTML = `<div class="sv-line ${bad.length ? "bad" : ""}"><i></i><b>${bad.length ? `${bad.length} serviço(s) com problema: ${bad.map((x) => esc(x.label)).join(", ")}` : "Todos os serviços funcionando"}</b>
      <span class="muted">Ligado há ${mtDur(d.uptime)} · ${mtSupervisor(d.servidor)}</span></div>`;
    if (bad.length) svBlock.open = true;
    $("#sp1", el).replaceChildren(mtStationsPanel(d), mtAlertsPanel(d));
    $("#st-sv", el).replaceChildren(mtServicesTable(d));
    $("#st-net", el).replaceChildren(mtNetworkPanel(d));
    paintIcons(el);
  };
  const ACCEL = { cuda: "NVIDIA CUDA", qsv: "Intel Quick Sync", d3d11va: "Direct3D 11 (DXVA)", dxva2: "DXVA 2", vaapi: "VA-API" };
  const loadHardware = async () => {
    const [hw, cap] = await Promise.all([api("/api/hardware"), api("/api/captures/stats?hours=24")]);
    const g = el;
    const t = hw.teste;
    const gpus = hw.gpus.length ? hw.gpus.map((x) => `${esc(x.name)}${x.vram_mb ? ` · ${Math.round(x.vram_mb)} MB` : ""}${x.driver ? ` · driver ${esc(x.driver)}` : ""}`).join("<br>") : "Nenhuma placa de vídeo detectada";
    const dec = t ? Object.entries(t.decodificadores).map(([a, r]) => `<tr><td>${esc(ACCEL[a] || a)}</td><td>${r.ok ? '<span class="badge st-resolvido">Aprovado</span>' : '<span class="badge st-descartado">Reprovado</span>'}</td><td class="muted" style="font-size:12px">${r.ok ? `${r.ms} ms` : esc(r.erro || "")}</td></tr>`).join("") : "";
    const enc = t ? Object.entries(t.codificadores).map(([a, r]) => `<tr><td>${esc(a)}</td><td>${r.ok ? '<span class="badge st-resolvido">Aprovado</span>' : '<span class="badge st-descartado">Reprovado</span>'}</td><td class="muted" style="font-size:12px">${r.ok ? `${r.ms} ms` : esc(r.erro || "")}</td></tr>`).join("") : "";
    const disks = hw.discos.map((d) => `<tr><td>${esc(d.uso)}</td><td class="muted">${esc(d.caminho)}</td><td>${d.livre_gb} de ${d.total_gb} GB livres</td></tr>`).join("");
    const alerta = hw.discos.find((d) => d.alerta)?.alerta;
    const nets = hw.rede.map((n) => `${esc(n.nome)}${n.velocidade_mbps ? ` · ${n.velocidade_mbps} Mb/s` : ""}`).join(" · ") || "—";
    const p1 = h(`<div>
      <div class="muted" style="font-size:13px;line-height:1.7">
        <b>Processador:</b> ${esc(hw.cpu.modelo)} · ${hw.cpu.nucleos_fisicos ?? "?"} núcleos / ${hw.cpu.threads} threads<br>
        <b>Memória:</b> ${hw.ram.total_gb} GB (${hw.ram.livre_gb} GB livres)<br>
        <b>Placa(s) de vídeo:</b> ${gpus}<br>
        <b>FFmpeg:</b> ${esc(hw.ffmpeg.version || "não encontrado")}${t?.codificador_processador != null ? ` · H.264 no processador: ${t.codificador_processador ? esc(t.codificador_processador) : '<span class="badge st-descartado">nenhum</span>'}` : ""}${t?.amostra ? `<br><span class="badge st-descartado">Amostra do teste não gerada</span> ${esc(t.amostra)}` : ""}<br>
        <b>Rede:</b> ${nets}<br>
        <b>Decodificação em uso:</b> <span class="badge">${hw.hwaccel_em_uso === "none" ? "Processador" : esc(ACCEL[hw.hwaccel_em_uso] || hw.hwaccel_em_uso)}</span>
        <span class="muted">(configuração: ${esc(hw.configurado)})</span>
      </div>
      ${t ? `<h4 style="margin:14px 0 6px">Testes reais de decodificação</h4><table class="data"><tbody>${dec}</tbody></table>
        ${enc ? `<h4 style="margin:14px 0 6px">Testes de codificação</h4><table class="data"><tbody>${enc}</tbody></table>` : ""}
        <p class="muted" style="font-size:12px;margin-top:8px">Testado em ${new Date(t.testado_em * 1000).toLocaleString(LOCALE)}. A aceleração só é ligada no modo automático quando passa neste teste; sem aprovação, o servidor usa o processador.</p>`
        : `<div class="empty">A aceleração ainda não foi testada. Enquanto isso, o servidor usa o processador.</div>`}
      <h4 style="margin:14px 0 6px">Discos</h4><table class="data"><tbody>${disks}</tbody></table>
      ${alerta ? `<p style="color:var(--amber,#e8a317);font-size:12px;margin-top:6px">${esc(alerta)}</p>` : ""}
      <div class="row-actions" style="margin-top:12px">
        ${can("settings.manage") ? '<button class="btn" id="hw-test">Testar aceleração agora</button><button class="btn" id="hw-disk">Medir velocidade do disco</button>' : ""}
      </div><div id="hw-out" class="muted" style="font-size:12px;margin-top:8px"></div></div>`);
    const total = cap.by_origin.reduce((s, o) => s + o.saved, 0);
    const dropped = cap.by_origin.reduce((s, o) => s + o.dropped, 0);
    const bytes = cap.by_origin.reduce((s, o) => s + o.bytes, 0);
    const labels = cap.per_hour.map((x) => hm(x.hour));
    const p2 = h(`<div>
      <div class="muted" style="font-size:13px;margin-bottom:8px">O mosaico ao vivo não grava arquivos: as imagens ficam só na memória. Só são gravadas fotos de eventos, placas, rostos cadastrados e o fundo do mapa de calor, e cada origem segue o limite abaixo.</div>
      ${cap.per_hour.length > 1 ? "" : '<div class="empty">Ainda não há fotos gravadas neste período.</div>'}</div>`);
    if (cap.per_hour.length > 1) p2.append(lineChart([{ name: "Fotos/hora", color: "#e76624", values: cap.per_hour.map((x) => x.saved) }], labels));
    p2.append(h(`<div style="margin:8px 0;font-size:13px"><b>${fmtNum(total)}</b> gravadas · <b>${fmtNum(dropped)}</b> descartadas pela política · ${fmtBytes(bytes)} · média ${fmtNum(cap.per_hour_avg)} por hora</div>`));
    if (cap.by_origin.length) p2.append(h(table([["name", "Origem"], ["saved", "Gravadas"], ["dropped", "Descartadas"], ["bytes", "Volume", (v) => fmtBytes(v)]], cap.by_origin)));
    if (cap.top_cameras?.length) p2.append(h(`<div class="muted" style="font-size:12px;margin-top:8px">Câmeras que mais geram fotos: ${cap.top_cameras.slice(0, 5).map((c) => `${esc(c.camera)} (${c.saved})`).join(", ")}</div>`));
    p2.append(h(`<div class="row-actions" style="margin-top:12px;align-items:center"><label class="muted" style="font-size:13px">Limite: fotos por minuto por câmera e origem (0 = sem limite; eventos de prioridade alta têm ${cap.policy.priority_factor}x)</label>
      <input id="cap-lim" type="number" min="0" max="600" value="${cap.policy.per_minute}" style="width:80px" ${can("settings.manage") ? "" : "disabled"}>
      ${cap.policy.central ? '<span class="badge" title="A Central de Infraestrutura define este limite: uma mudança aqui vale até a próxima configuração enviada por ela">definido pela Central</span>' : ""}
      ${can("settings.manage") ? '<button class="btn" id="cap-save">Salvar</button>' : ""}</div>`));
    $("#st-hw", el).replaceChildren(p1);
    $("#st-ph", el).replaceChildren(p2);
    paintIcons(el);
    $("#hw-test", g)?.addEventListener("click", async (e) => {
      e.target.disabled = true; $("#hw-out", g).textContent = "Testando (alguns segundos)…";
      try { await api("/api/hardware/test", { method: "POST" }); toast("Teste concluído"); await loadHardware(); } catch (err) { showError(err); e.target.disabled = false; }
    });
    $("#hw-disk", g)?.addEventListener("click", async (e) => {
      e.target.disabled = true; $("#hw-out", g).textContent = "Medindo o disco das gravações…";
      try {
        const r = await api("/api/hardware/disk-test", { method: "POST" });
        $("#hw-out", g).textContent = r.ok ? `Escrita ${r.escrita_mb_s} MB/s · leitura ${r.leitura_mb_s} MB/s (${r.tamanho_mb} MB em ${r.caminho}). ${r.nota || ""}` : `Não foi possível medir: ${r.erro}`;
      } catch (err) { showError(err); }
      e.target.disabled = false;
    });
    $("#cap-save", g)?.addEventListener("click", async () => {
      try { await api("/api/captures/policy", { method: "PUT", body: { capture_per_min: Number($("#cap-lim", g).value) } }); toast("Limite salvo"); await loadHardware(); } catch (err) { showError(err); }
    });
  };
  loadHardware().catch(() => {});
  loadMaint().catch(() => {});
  await load();
  timer = setInterval(() => { if (state.active?.name === "servidores") { load().catch(() => {}); loadMaint().catch(() => {}); } }, 30000);
  return () => clearInterval(timer);
};

// ------------------------------------------------------------------ Dispositivos (saúde)
routes["dispositivos"] = async () => {
  const r = await api("/api/devices");
  const el = h(`<div class="stack" style="max-width:1500px"><div class="kpis" id="dk"></div></div>`);
  $("#dk", el).append(
    kpi({ label: "Câmeras", value: r.summary.total, icon: "camera", color: "cyan", foot: `${r.summary.disabled} desativada(s)` }),
    kpi({ label: "Com imagem", value: r.summary.online, icon: "eye", color: "green", foot: "agora" }),
    kpi({ label: "Sem sinal", value: r.summary.offline, icon: "alert", color: r.summary.offline ? "red" : "blue", foot: "agora" }),
    kpi({ label: "Gravadores", value: r.recorders.length, icon: "film", color: "violet", foot: "DVR/NVR" }),
  );
  const loc = (c) => [c.unit_name, c.building, c.floor, c.sector, c.area].filter(Boolean).join(" › ");
  const p = panel("Câmeras", "pulse", `<div class="toolbar"><input id="df" placeholder="Filtrar por nome, setor ou local"></div><div id="dl"></div>`);
  el.append(p);
  page().append(el);
  const paint = () => {
    const q = $("#df", el).value.toLowerCase();
    const rows = r.cameras.filter((c) => !q || `${c.name} ${loc(c)} ${c.location || ""} ${c.purpose || ""}`.toLowerCase().includes(q));
    $("#dl", el).innerHTML = table([
      ["online", "", (v, c) => `<span class="st-dot ${!c.enabled ? "" : v ? "on" : "off"}" title="${!c.enabled ? "desativada" : v ? "com imagem" : "sem sinal"}"></span>`],
      ["name", "Câmera", (v, c) => `<b>${esc(v)}</b><br><small class="muted">${esc(c.purpose || "")}</small>`],
      ["sector", "Local", (v, c) => esc(loc(c) || c.location || "—")],
      ["availability_24h", "Disponível (24 h)", (v) => pct(v)],
      ["drops_24h", "Quedas (24 h)"],
      ["drops_1h", "Reconexões (1 h)", (v, c) => `${v ? `<span class="badge ${v >= 5 ? "warn" : ""}">${v}</span>` : "0"}${[v ? c.drop_reason : "", c.live_note, c.audio_off ? "gravando sem som: a câmera anuncia som, mas não envia" : ""].filter(Boolean).map((t) => `<br><small class="muted">${esc(t)}</small>`).join("")}`],
      ["latency_ms", "Latência", (v, c) => (v != null ? `${v} ms` : `<span class="muted" title="${esc(c.latency_error || "")}">—</span>`)],
      ["latency_avg_ms", "Latência média", (v) => (v != null ? `${v} ms` : "—")],
      ["id", "", (v) => `<button data-h="${v}">Histórico</button>`],
    ], rows, "Nenhuma câmera.");
    $$("[data-h]", el).forEach((b) => b.addEventListener("click", () => healthModal(Number(b.dataset.h))));
  };
  $("#df", el).addEventListener("input", paint);
  paint();
};

async function healthModal(cid) {
  const r = await api(`/api/cameras/${cid}/health?days=14`);
  const body = openModal(`<h3>${esc(camName(cid))}: disponibilidade</h3>
    <div class="kpis" id="hk"></div><h4>Por dia</h4><div id="hd"></div><h4>Quedas recentes</h4><div id="ho"></div>`);
  $("#hk", body).append(
    kpi({ label: "Disponível (14 dias)", value: pct(r.availability), icon: "eye", color: "green" }),
    kpi({ label: "Quedas", value: r.drops, icon: "alert", color: "red", foot: `${fmtDur(r.offline_seconds)} sem sinal` }),
    kpi({ label: "Latência média", value: r.latency_avg_ms != null ? `${r.latency_avg_ms} ms` : "—", icon: "clock", color: "cyan", foot: r.latency_max_ms != null ? `máx. ${r.latency_max_ms} ms` : "" }),
  );
  $("#hd", body).append(hBars(r.daily.map((d) => ({ label: new Date(d.day + "T12:00").toLocaleDateString(LOCALE), value: d.availability ?? 0 })), "#00a888"));
  $("#ho", body).innerHTML = table([["start", "Início", fmtTime], ["end", "Volta", (v) => (v ? fmtTime(v) : "sem sinal ainda")], ["seconds", "Duração", fmtDur]], [...r.outages].reverse(), "Nenhuma queda no período.");
  paintIcons(body);
}

// ------------------------------------------------------------------ Gravadores
routes["gravadores"] = async () => {
  const recs = await api("/api/recorders");
  const el = panel("DVRs e NVRs", "film", table([["name", "Nome"], ["brand", "Marca"], ["host", "Endereço"], ["model", "Modelo"], ["cameras", "Canais cadastrados"]], recs, "Nenhum gravador cadastrado.") +
    `<div class="toolbar" style="margin-top:12px">${can("cameras.manage") ? `<button class="primary" id="go-cams">Adicionar DVR/NVR</button>` : ""}</div>
    <p class="muted" style="font-size:12px">As gravações do próprio DVR/NVR ficam em Reprodução → Gravador. As senhas dos gravadores ficam cifradas no servidor.</p>`);
  el.style.maxWidth = "1100px";
  page().append(el);
  $("#go-cams", el)?.addEventListener("click", () => openModule("cameras"));
};

// ------------------------------------------------------------------ Central de eventos
routes["eventos"] = async (params) => {
  const top = h(`<div class="stack" style="margin-bottom:16px"><div class="kpis" id="qk"></div>
    <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="bell"></span>Fila de atendimento</h3>
      <label class="inline" style="margin-left:auto"><input type="checkbox" id="q-mine"> Só os meus</label>
      <button id="q-cfg">Alertas e sons</button>${can("events.handle") ? `<button id="q-close">Encerrar todos</button>` : ""}</div><div id="ql"></div></div></div>`);
  page().append(top);
  const load = async () => {
    const q = await api("/api/events-queue");
    const k = $("#qk", top);
    k.innerHTML = "";
    for (const [p, color] of [["critica", "red"], ["alta", "red"], ["media", "violet"], ["baixa", "cyan"]]) {
      if (p === "critica" && !q.counts.critica) continue;
      k.append(kpi({ label: `Abertos · ${PRIO[p]}`, value: q.counts[p] || 0, icon: "bell", color }));
    }
    k.append(kpi({ label: "Comigo", value: q.mine.length, icon: "user", color: "green" }));
    const rows = $("#q-mine", top).checked ? q.mine : q.open;
    $("#ql", top).innerHTML = table([
      ["priority", "Prioridade", prioBadge], ["ts", "Quando", fmtTime], ["camera_id", "Câmera", (v) => esc(v ? camName(v) : "Sistema")],
      ["title", "Ocorrência", (v, r) => `<a href="#" data-ev="${r.id}">${esc(v)}</a>`], ["status", "Situação", statusBadge], ["assigned_to", "Responsável", (v) => esc(v || "—")],
    ], rows.slice(0, 100), "Nenhum evento aberto. 👍");
    $$("[data-ev]", top).forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); openEventCenter(Number(a.dataset.ev), load); }));
    paintIcons(top);
  };
  $("#q-cfg", top).addEventListener("click", openAlertSettings);
  $("#q-close", top)?.addEventListener("click", () => closeAllAlerts(load));
  $("#q-mine", top).addEventListener("change", () => load().catch(showError));
  await load();
  const onEv = throttled(() => (state.active?.name === "eventos" ? load() : null), 3000);
  document.addEventListener("vms-event", onEv);
  page().append(h(`<h3 style="margin:6px 0 10px">Histórico de eventos</h3>`));
  const r = await BASE.eventos(params);
  if (params?.get("id")) openEventCenter(Number(params.get("id")), load);
  return () => { onEv.cancel(); document.removeEventListener("vms-event", onEv); if (typeof r === "function") r(); };
};

async function openEventCenter(id, onChange) {
  let e;
  try { e = await api(`/api/events/${id}`); } catch (err) { showError(err); return; }
  const isFace = e.type.startsWith("rosto"), isPlate = e.type.startsWith("placa");
  const canVal = (isFace && can("face.validate")) || (isPlate && can("lpr.review"));
  const users = can("events.assign") ? await api("/api/users").catch(() => []) : [];
  const data = eventDataRows(e.data);
  const body = openModal(`<h3>${esc(e.title)}</h3>
    <p class="muted">${esc(e.camera_name || "Sistema")} · ${fmtTime(e.ts)} · ${esc(state.eventTypes[e.type] || e.type)}</p>
    <div class="toolbar">${prioBadge(e.priority)} ${statusBadge(e.status)} ${e.assigned_to ? `<span class="badge">responsável: ${esc(e.assigned_to)}</span>` : ""} ${e.validation ? `<span class="badge">validação: ${esc(e.validation)}</span>` : ""}</div>
    ${isFace ? `<p class="warn-text" style="font-size:12px">Correspondência facial é uma <b>sugestão</b> do sistema (similaridade ${Math.round((e.data.similarity || 0) * 100)}%). Confirme visualmente antes de qualquer ação.</p>` : ""}
    ${e.snapshot ? `<img class="full" src="/media/snapshots/${e.snapshot}" alt="">` : ""}
    <table>${data}</table>
    <h4>Atendimento</h4>
    <div class="notes">${e.notes.map((n) => `<div class="note"><b>${esc(n.username || "sistema")}</b> <small class="muted">${fmtTime(n.ts)} · ${esc(n.action)}</small><div>${esc(n.text || "")}</div></div>`).join("") || '<p class="muted">Sem registros ainda.</p>'}</div>
    ${can("events.handle") ? `<form id="ec" class="stack" style="margin-top:10px">
      <label>Comentário<textarea name="text" rows="2" placeholder="O que foi feito / observado"></textarea></label>
      <div class="row"><label>Situação<select name="status">${Object.entries(STATUS).map(([k, v]) => `<option value="${k}" ${k === e.status ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label>Prioridade<select name="priority">${Object.entries(PRIO).map(([k, v]) => `<option value="${k}" ${k === e.priority ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        ${users.length ? `<label>Encaminhar para<select name="to"><option value="">—</option>${users.filter((u) => u.active).map((u) => `<option>${esc(u.username)}</option>`).join("")}</select></label>` : ""}</div>
      <div class="toolbar"><button class="primary">Salvar atendimento</button>
        ${canVal ? `<button type="button" id="ev-ok">Confirmar ocorrência</button><button type="button" id="ev-fp">Falso positivo</button>` : ""}
        ${isPlate && can("lpr.review") ? `<button type="button" id="ev-fix">Corrigir placa</button>` : ""}
        ${e.camera_id && can("playback.view") ? `<button type="button" id="ev-rec2" style="margin-left:auto">Ver gravação</button>` : ""}</div></form>` : ""}`);
  const act = (b) => api(`/api/events/${id}/action`, { method: "POST", body: b });
  const done = () => { closeModal(); onChange?.(); };
  $("#ec", body)?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    try {
      if (f.priority.value !== e.priority) await act({ action: "priority", priority: f.priority.value });
      if (f.to?.value) await act({ action: "forward", username: f.to.value, text: f.text.value });
      if (f.status.value !== e.status) await act({ action: "status", status: f.status.value, text: f.to?.value ? "" : f.text.value });
      else if (f.text.value.trim() && !f.to?.value) await act({ action: "comment", text: f.text.value });
      toast("Atendimento registrado"); done();
    } catch (err) { showError(err); }
  });
  $("#ev-ok", body)?.addEventListener("click", async () => { try { await act({ action: "validate", result: "confirmado", text: $("#ec textarea", body).value }); toast("Confirmado"); done(); } catch (err) { showError(err); } });
  $("#ev-fp", body)?.addEventListener("click", async () => { try { await act({ action: "validate", result: "falso_positivo", text: $("#ec textarea", body).value }); toast("Marcado como falso positivo"); done(); } catch (err) { showError(err); } });
  $("#ev-fix", body)?.addEventListener("click", async () => {
    const p = await askText("Placa correta:", e.data.plate || "");
    if (!p) return;
    try { await api("/api/lpr/corrections", { method: "POST", body: { event_id: id, plate: p } }); toast("Placa corrigida"); done(); } catch (err) { showError(err); }
  });
  $("#ev-rec2", body)?.addEventListener("click", () => { closeModal(); location.hash = `#/gravacoes?camera=${e.camera_id}&date=${dayStr(new Date(e.ts * 1000))}&ts=${e.ts - 10}`; });
}

// (Reconhecimento Facial fica em face.js)

// ------------------------------------------------------------------ Vision LPR
routes["placas"] = async (params) => {
  const wrap = h(`<div class="stack" style="margin-bottom:16px"><div class="seg-tabs lpr-tabs"><button data-t="leituras" class="on">Leituras e cadastro</button><button data-t="passagens">Entradas e saídas</button><button data-t="regras">Regras</button>${can("lpr.review") ? `<button data-t="revisao">Revisão</button>` : ""}</div><div id="lt"></div></div>`);
  page().append(wrap);
  const box = $("#lt", wrap);
  const tabs = {
    async passagens() {
      const [inside] = await Promise.all([api("/api/lpr/inside")]);
      box.innerHTML = "";
      const f = h(`<form class="card row"><label>De<input type="date" name="start" value="${daysAgo(0)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
        <label>Placa<input name="plate"></label><label>Sentido<select name="direction"><option value="">Todos</option><option value="entrada">Entrada</option><option value="saida">Saída</option></select></label>
        <button class="primary">Buscar</button>${can("reports.export") ? `<button type="button" data-x="pdf">PDF</button><button type="button" data-x="xlsx">Excel</button><button type="button" data-x="csv">CSV</button>` : ""}</form>`);
      const res = h(`<div class="panel" style="margin-top:12px"></div>`);
      const ins = panel(`No local agora (${inside.length})`, "car", table([["plate", "Placa"], ["owner", "Responsável"], ["list", "Lista"], ["camera", "Entrou por"], ["ts", "Entrada", fmtTime], ["tempo", "Há"]], inside, "Nenhum veículo com entrada sem saída."));
      ins.style.marginTop = "12px";
      box.append(f, res, ins);
      const load = async () => {
        const q = new URLSearchParams(new FormData(f));
        const rows = await api(`/api/lpr/passages?${q}`);
        res.innerHTML = table([["hora", "Data e hora"], ["plate", "Placa"], ["direction", "Sentido"], ["camera", "Câmera"], ["list", "Lista", (v) => esc(v || "não cadastrada")], ["owner", "Responsável"], ["permanencia", "Permanência"]], rows, "Nenhuma passagem. Defina o sentido (entrada/saída) da câmera em Cercas e analíticos → Placas.");
      };
      f.addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
      $$("[data-x]", f).forEach((b) => b.addEventListener("click", () => download(withCompany(`/api/reports/export?kind=placas&fmt=${b.dataset.x}&start=${f.start.value}&end=${f.end.value}`))));
      await load();
    },
    async regras() {
      const rules = await api("/api/lpr/rules");
      const LISTS = { bloqueada: "Bloqueada", monitorada: "Suspeita", permitida: "Liberada", visitante: "Visitante", nao_cadastrada: "Não cadastrada", vencida: "Autorização vencida" };
      box.innerHTML = "";
      const p = panel("Regras de alerta", "plate", table([["name", "Regra"], ["lists", "Listas", (v) => v.map((x) => LISTS[x] || x).join(", ")],
        ["cameras", "Câmeras", (v) => (v ? v.map(camName).map(esc).join(", ") : "todas")], ["sector", "Setor", (v) => esc(v || "todos")],
        ["direction", "Sentido"], ["priority", "Prioridade", prioBadge], ["active", "Ativa", (v) => (v ? "sim" : "não")],
        ["id", "", (v) => (can("lpr.manage") ? `<button class="danger" data-d="${v}">Excluir</button>` : "")]], rules, "Sem regras: placas bloqueadas e suspeitas já geram alerta automaticamente.") +
        (can("lpr.manage") ? `<form id="rf" class="stack" style="margin-top:14px"><h4>Nova regra</h4><div class="row"><label>Nome<input name="name" required placeholder="Ex.: Não cadastrados na saída do estacionamento"></label>
          <label>Sentido<select name="direction"><option value="ambos">Ambos</option><option value="entrada">Entrada</option><option value="saida">Saída</option></select></label>
          <label>Prioridade<select name="priority">${Object.entries(PRIO).map(([k, v]) => `<option value="${k}" ${k === "alta" ? "selected" : ""}>${v}</option>`).join("")}</select></label></div>
          <div class="checks">${Object.entries(LISTS).map(([k, v]) => `<label class="inline"><input type="checkbox" name="lists" value="${k}" ${k === "bloqueada" ? "checked" : ""}> ${v}</label>`).join("")}</div>
          <div class="row"><label>Câmeras (nenhuma = todas)<select name="cameras" multiple size="4">${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label><label>Setor<input name="sector" placeholder="opcional"></label></div>
          <button class="primary">Criar regra</button></form>` : ""));
      box.append(p);
      $("#rf", box)?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const f = e.target;
        const cams = [...f.cameras.selectedOptions].map((o) => Number(o.value));
        const b = { name: f.name.value, direction: f.direction.value, priority: f.priority.value, sector: f.sector.value,
          lists: $$("input[name=lists]:checked", f).map((i) => i.value), cameras: cams.length ? cams : null };
        try { await api("/api/lpr/rules", { method: "POST", body: b }); tabs.regras(); } catch (err) { showError(err); }
      });
      $$("[data-d]", box).forEach((b) => b.addEventListener("click", async () => { await api(`/api/lpr/rules/${b.dataset.d}`, { method: "DELETE" }).catch(showError); tabs.regras(); }));
    },
    async revisao() {
      const rows = await api("/api/lpr/review");
      box.innerHTML = "";
      box.append(panel(`Leituras para conferir (${rows.length})`, "plate", rows.length ? `<div class="people">${rows.map((r) => `<div class="card" style="padding:10px">
        ${r.snapshot ? `<img class="full" src="/media/snapshots/${r.snapshot}" loading="lazy" alt="">` : ""}
        <div><b class="plate-txt">${esc(r.data.plate || "")}</b> · ${Math.round((r.data.confidence || 0) * 100)}% · ${esc(state.eventTypes[r.type] || r.type)}</div><small class="muted">${esc(r.camera)} · ${fmtTime(r.ts)}</small>
        <div class="toolbar" style="margin:8px 0 0"><button data-ok="${r.id}">Correta</button><button data-fix="${r.id}" data-p="${esc(r.data.plate || "")}">Corrigir</button><button data-fp="${r.id}">Falsa leitura</button></div></div>`).join("")}</div>` : `<div class="empty">Nada para revisar.</div>`));
      const act = (id, body) => api(`/api/events/${id}/action`, { method: "POST", body });
      $$("[data-ok]", box).forEach((b) => b.addEventListener("click", async () => { await act(b.dataset.ok, { action: "validate", result: "confirmado" }).catch(showError); b.closest(".card").remove(); }));
      $$("[data-fp]", box).forEach((b) => b.addEventListener("click", async () => { await act(b.dataset.fp, { action: "validate", result: "falso_positivo" }).catch(showError); b.closest(".card").remove(); }));
      $$("[data-fix]", box).forEach((b) => b.addEventListener("click", async () => {
        const p = await askText("Placa correta:", b.dataset.p);
        if (!p) return;
        try { await api("/api/lpr/corrections", { method: "POST", body: { event_id: Number(b.dataset.fix), plate: p } }); b.closest(".card").remove(); toast("Placa corrigida"); } catch (err) { showError(err); }
      }));
    },
  };
  const holder = h(`<div></div>`);
  let cleanup = null;
  const show = async (t) => {
    $$(".lpr-tabs button", wrap).forEach((b) => b.classList.toggle("on", b.dataset.t === t));
    if (t === "leituras") { box.innerHTML = ""; box.append(holder); holder.classList.remove("hidden"); return; }
    holder.remove();
    await tabs[t]().catch(showError);
    paintIcons(box);
  };
  $$(".lpr-tabs button", wrap).forEach((b) => b.addEventListener("click", () => show(b.dataset.t)));
  box.append(holder);
  const prev = renderTarget;
  renderTarget = holder;
  try { cleanup = await BASE.placas(params); } finally { renderTarget = prev; }
  return cleanup;
};

// ------------------------------------------------------------------ Vision Flow
// "2026-12-24" vira a data no formato do idioma; hora, semana e mês ficam como vieram
function fmtPeriod(p) { return /^\d{4}-\d\d-\d\d$/.test(p) ? new Date(`${p}T12:00`).toLocaleDateString(LOCALE) : p; }
routes["contagem"] = async (params) => {
  const p = panel("Relatório de fluxo", "chart", `<form id="ff" class="row"><label>De<input type="date" name="start" value="${daysAgo(6)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
    <label>Agrupar por<select name="group"><option value="hour">Hora</option><option value="day" selected>Dia</option><option value="week">Semana</option><option value="month">Mês</option></select></label>
    <label>Câmera<select name="camera_id"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
    <button class="primary">Ver</button>${can("reports.export") ? `<button type="button" data-x="pdf">PDF</button><button type="button" data-x="xlsx">Excel</button><button type="button" data-x="csv">CSV</button>` : ""}</form>
    <div class="kpis" id="fk" style="margin-top:12px"></div><div id="fc"></div><div id="ft"></div>`);
  p.style.marginBottom = "16px";
  page().append(p);
  const f = $("#ff", p);
  const load = async () => {
    const q = new URLSearchParams(new FormData(f));
    if (!f.camera_id.value) q.delete("camera_id");
    const r = await api(`/api/flow/report?${q}`, { timeout: 120000 });
    const k = $("#fk", p);
    k.innerHTML = "";
    k.append(kpi({ label: "Entradas", value: fmtNum(r.total_in), icon: "chart", color: "green" }), kpi({ label: "Saídas", value: fmtNum(r.total_out), icon: "chart", color: "violet" }),
      kpi({ label: "Pico", value: r.peak ? fmtNum(r.peak.total) : "—", icon: "pulse", color: "red", foot: r.peak ? esc(fmtPeriod(r.peak.periodo)) : "" }));
    $("#fc", p).replaceChildren(r.series.length > 1 ? lineChart([{ name: "Entradas", color: "#00a888", values: r.series.map((s) => s.entradas) }, { name: "Saídas", color: "#a371f7", values: r.series.map((s) => s.saidas) }], r.series.map((s) => fmtPeriod(s.periodo))) : h(`<div class="empty">${r.series.length ? "Um único período no intervalo." : "Sem contagens no período. Crie linhas de contagem em Cercas e analíticos."}</div>`));
    $("#ft", p).innerHTML = table([["periodo", "Período", (v) => esc(fmtPeriod(v))], ["camera", "Câmera"], ["entradas", "Entradas"], ["saidas", "Saídas"], ["total", "Total"], ["saldo", "Saldo"]], r.rows.slice(0, 300));
    paintIcons(p);
  };
  f.addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
  $$("[data-x]", f).forEach((b) => b.addEventListener("click", () => download(withCompany(`/api/reports/export?kind=fluxo&fmt=${b.dataset.x}&start=${f.start.value}&end=${f.end.value}&group=${f.group.value}`))));
  await load();
  return BASE.contagem(params);
};

// ------------------------------------------------------------------ Vision Heatmap
routes["heatmap"] = async () => {
  const cams = state.cameras;
  const el = h(`<div class="stack" style="max-width:1500px"><form id="hf" class="card row">
      <label>Câmera<select name="cam">${cams.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Mapa<select name="kind"><option value="passagem">Circulação (por onde passam)</option><option value="permanencia">Permanência (onde ficam paradas)</option></select></label>
      <label>De<input type="date" name="start" value="${daysAgo(6)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
      <label>Comparar com: de<input type="date" name="cstart" value="${daysAgo(13)}"></label><label>até<input type="date" name="cend" value="${daysAgo(7)}"></label>
      <button class="primary">Ver</button></form>
    <div class="grid-2"><div class="panel"><div class="panel-head"><h3>Período</h3></div><img class="heat-img" id="h1" alt=""><div id="s1"></div></div>
      <div class="panel"><div class="panel-head"><h3>Comparação</h3></div><img class="heat-img" id="h2" alt=""><div id="s2"></div></div></div></div>`);
  page().append(el);
  if (!cams.length) { el.replaceChildren(h(`<div class="empty">Cadastre câmeras e ligue os analíticos para gerar mapas de calor.</div>`)); return; }
  const f = $("#hf", el);
  const stat = (s, ch) => `<div class="kpis" style="margin-top:10px">
    <div class="kpi"><div class="kpi-label">Pessoas</div><div class="kpi-value">${fmtNum(s.people)}</div><div class="kpi-foot">${ch?.people != null ? `${ch.people > 0 ? "+" : ""}${String(ch.people).replace(".", ",")}% vs. comparação` : ""}</div></div>
    <div class="kpi"><div class="kpi-label">Permanência média</div><div class="kpi-value">${fmtDur(s.avg_dwell_seconds)}</div><div class="kpi-foot">total ${fmtDur(s.dwell_seconds)}</div></div>
    <div class="kpi"><div class="kpi-label">Passagens</div><div class="kpi-value">${fmtNum(s.passages)}</div><div class="kpi-foot">${ch?.passages != null ? `${ch.passages > 0 ? "+" : ""}${String(ch.passages).replace(".", ",")}%` : ""}</div></div></div>`;
  const load = async () => {
    const cid = f.cam.value;
    const q = `start=${f.start.value}&end=${f.end.value}&compare_start=${f.cstart.value}&compare_end=${f.cend.value}`;
    const r = await api(`/api/heatmap/${cid}/stats?${q}`);
    $("#h1", el).src = withCompany(`/api/cameras/${cid}/heatmap.jpg?kind=${f.kind.value}&start=${f.start.value}&end=${f.end.value}&t=${Date.now()}`);
    $("#h2", el).src = withCompany(`/api/cameras/${cid}/heatmap.jpg?kind=${f.kind.value}&start=${f.cstart.value}&end=${f.cend.value}&t=${Date.now()}`);
    $("#s1", el).innerHTML = stat(r.period, r.change);
    $("#s2", el).innerHTML = r.compare ? stat(r.compare) : "";
  };
  f.addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
  await load();
};

// ------------------------------------------------------------------ Relatórios (exportação)
routes["relatorios"] = async (params) => {
  const kinds = await api("/api/reports/kinds");
  const p = panel("Exportar relatório", "report", `<form id="rx" class="row"><label>Relatório<select name="kind">${kinds.map((k) => `<option value="${k.kind}">${esc(k.title)}</option>`).join("")}</select></label>
    <label>De<input type="date" name="start" value="${daysAgo(6)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
    <label>Agrupar (fluxo)<select name="group"><option value="hour">Hora</option><option value="day" selected>Dia</option><option value="week">Semana</option><option value="month">Mês</option></select></label>
    <button class="primary">Visualizar</button>${can("reports.export") ? `<button type="button" data-x="pdf">PDF</button><button type="button" data-x="xlsx">Excel</button><button type="button" data-x="csv">CSV</button>` : ""}</form><div id="rp" style="margin-top:12px"></div>`);
  p.style.marginBottom = "16px";
  page().append(p);
  const f = $("#rx", p);
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api(`/api/reports/data?${new URLSearchParams(new FormData(f))}`, { timeout: 120000 });
      $("#rp", p).innerHTML = `<p class="muted">${esc(r.subtitle)} · ${fmtNum(r.total)} linha(s)${r.total > r.rows.length ? ` (mostrando ${r.rows.length})` : ""}</p>` +
        table(r.columns.map((c) => [c.key, c.label]), r.rows);
    } catch (err) { showError(err); }
  });
  $$("[data-x]", f).forEach((b) => b.addEventListener("click", () => download(withCompany(`/api/reports/export?${new URLSearchParams(new FormData(f))}&fmt=${b.dataset.x}`))));
  return BASE.relatorios(params);
};
