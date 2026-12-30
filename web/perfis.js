// Perfis de acesso personalizados e permissões individuais (0.18).
// Usado pela tela Usuários (plataforma.js): perfisPanel() desenha o gerenciador de perfis e
// permEditor() a lista de permissões marcáveis, usada tanto no perfil quanto no usuário.

const PERM_MOD_LABEL = { FACE: "Face", LPR: "Placas", FLOW: "Fluxo", HEATMAP: "Mapa de calor" };

// Lista de permissões em grupos, com "marcar todas" por grupo.
//   info: resposta de /api/roles ({groups, permissions, modules, mine})
//   checked: Set com o que está marcado; allowed: Set do que quem edita pode conceder (null = tudo)
function permEditor(info, checked, { allowed = null, readonly = false, onChange = () => {} } = {}) {
  const wrap = h(`<div class="pf-groups"></div>`);
  const can1 = (p) => !readonly && (!allowed || allowed.has(p));
  const counter = () => `${checked.size} de ${Object.keys(info.permissions).length} permissões`;
  const draw = () => {
    wrap.innerHTML = info.groups.map((g) => {
      const on = g.perms.filter((p) => checked.has(p)).length;
      const free = g.perms.filter(can1);
      return `<fieldset class="pf-group"><legend>${esc(g.name)} <small class="muted">${on}/${g.perms.length}</small>
        ${free.length > 1 ? `<a href="#" class="pf-all" data-g="${g.id}">${on === g.perms.length ? "desmarcar todas" : "marcar todas"}</a>` : ""}</legend>
        ${g.perms.map((p) => `<label class="inline pf-perm ${can1(p) ? "" : "pf-locked"}" ${!readonly && !can1(p) ? 'title="Você não possui esta permissão e não pode concedê-la"' : ""}>
          <input type="checkbox" data-p="${p}" ${checked.has(p) ? "checked" : ""} ${can1(p) ? "" : "disabled"}>
          <span>${esc(info.permissions[p])}${info.modules[p] && info.modules[p] !== "CORE" ? ` <small class="muted">(${esc(PERM_MOD_LABEL[info.modules[p]] || info.modules[p])})</small>` : ""}</span></label>`).join("")}
      </fieldset>`;
    }).join("") + `<div class="muted pf-count">${counter()}</div>`;
    $$("input[data-p]", wrap).forEach((i) => i.addEventListener("change", () => {
      i.checked ? checked.add(i.dataset.p) : checked.delete(i.dataset.p);
      onChange(checked); draw();
    }));
    $$(".pf-all", wrap).forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      const g = info.groups.find((x) => x.id === a.dataset.g);
      const free = g.perms.filter(can1);
      const all = free.every((p) => checked.has(p));
      free.forEach((p) => (all ? checked.delete(p) : checked.add(p)));
      onChange(checked); draw();
    }));
  };
  draw();
  wrap.redraw = draw;
  return wrap;
}

function perfisPanel(info, reload) {
  const manage = info.can_manage;
  const mine = state.user.superadmin ? null : new Set(info.mine);
  const roles = info.roles;
  const box = panel("Perfis de acesso", "lock", `<div id="pf-list"></div>
    <p class="muted" style="margin:10px 0 0">Os perfis padrão não mudam. Para personalizar, duplique um deles ou crie um perfil do zero e marque exatamente o que cada função pode fazer. A mudança vale na hora, inclusive para quem já está conectado.</p>`,
    manage ? `<button class="primary" id="pf-new" style="margin-left:auto">Novo perfil</button>` : "");

  const rows = roles.map((r) => `<div class="pf-row" data-id="${esc(r.id)}">
      <div class="pf-main"><b>${esc(r.name)}</b> ${r.builtin ? '<span class="badge">Padrão</span>' : '<span class="badge ok">Personalizado</span>'}${r.interface === "simples" ? ' <span class="badge" title="Quem usa este perfil vê só Monitoramento com os alertas, Eventos e Reprodução">Tela simples</span>' : ""}
        <div class="muted"><small>${esc(r.description || "")}</small></div></div>
      <div class="pf-meta"><span>${r.perms.length} permissões</span><span>${r.users} usuário(s)</span></div>
      <div class="pf-act"><button data-act="open">${r.builtin || !manage ? "Ver" : "Editar"}</button>
        ${manage ? `<button data-act="dup">Duplicar</button>` : ""}
        ${manage && !r.builtin ? `<button class="danger" data-act="del">Excluir</button>` : ""}</div></div>`).join("");
  $("#pf-list", box).innerHTML = rows;

  const editor = (role) => {
    const isNew = !role;
    const ro = !manage || (role && role.builtin);
    const checked = new Set(role ? role.perms : []);
    const body = openModal(`<h3>${isNew ? "Novo perfil" : ro ? esc(role.name) : `Editar ${esc(role.name)}`}</h3>
      <form id="pf-form" class="stack pf-form">
        <div class="row"><label>Nome do perfil<input name="name" required maxlength="60" value="${esc(role?.name || "")}" ${ro ? "disabled" : ""}></label>
          ${isNew ? `<label>Começar a partir de<select name="base"><option value="">Em branco</option>${roles.map((r) => `<option value="${esc(r.id)}">${esc(r.name)}</option>`).join("")}</select></label>` : ""}</div>
        <label>Descrição<input name="description" maxlength="240" value="${esc(role?.description || "")}" ${ro ? "disabled" : ""} placeholder="Para que serve este perfil"></label>
        <label class="inline" title="Não muda as permissões: muda só o que a tela mostra. No cadastro de cada usuário dá para fixar a simples ou a completa."><input type="checkbox" name="simples" ${role?.interface === "simples" ? "checked" : ""} ${ro ? "disabled" : ""}> Interface simples do operador: só Monitoramento com os alertas ao lado, Eventos e Reprodução</label>
        ${role?.builtin ? `<div class="notice">Perfil padrão: não pode ser alterado. Use <b>Duplicar</b> para criar uma versão personalizada.</div>` : ""}
        ${!ro && mine ? `<div class="muted"><small>Você só pode marcar permissões que você mesmo possui.</small></div>` : ""}
        <div id="pf-perms"></div>
        ${ro ? "" : `<button class="primary">Salvar perfil</button>`}
      </form>`);
    const ed = permEditor(info, checked, { allowed: mine, readonly: ro });
    $("#pf-perms", body).append(ed);
    const base = $("select[name=base]", body);
    base?.addEventListener("change", () => {
      checked.clear();
      const b = roles.find((r) => r.id === base.value);
      (b?.perms || []).filter((p) => !mine || mine.has(p)).filter((p) => p !== "companies.manage").forEach((p) => checked.add(p));
      $("input[name=simples]", body).checked = b?.interface === "simples";
      ed.redraw();
    });
    if (ro) return;
    $("#pf-form", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const payload = { name: f.name.value.trim(), description: f.description.value.trim(), perms: [...checked].sort(), base: f.base?.value || null, interface: f.simples.checked ? "simples" : "" };
      if (!payload.perms.length && !await ask("Este perfil não terá nenhuma permissão. Salvar assim mesmo?")) return;
      try {
        if (role) await api(`/api/roles/${encodeURIComponent(role.id)}`, { method: "PUT", body: payload });
        else await api("/api/roles", { method: "POST", body: payload });
        toast(role ? "Perfil atualizado" : "Perfil criado");
        closeModal(); reload();
      } catch (err) { showError(err); }
    });
  };

  $("#pf-new", box)?.addEventListener("click", () => editor(null));
  $$(".pf-row", box).forEach((row) => {
    const role = roles.find((r) => r.id === row.dataset.id);
    $("[data-act=open]", row).addEventListener("click", () => editor(role));
    $("[data-act=dup]", row)?.addEventListener("click", async () => {
      try { const n = await api(`/api/roles/${encodeURIComponent(role.id)}/duplicate`, { method: "POST" }); toast(`Criado: ${n.name}`); reload(); } catch (err) { showError(err); }
    });
    $("[data-act=del]", row)?.addEventListener("click", async () => {
      if (!await ask(`Excluir o perfil "${role.name}"?`)) return;
      try { await api(`/api/roles/${encodeURIComponent(role.id)}`, { method: "DELETE" }); toast("Perfil excluído"); reload(); } catch (err) { showError(err); }
    });
  });
  return box;
}
