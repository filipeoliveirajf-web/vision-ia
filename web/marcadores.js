"use strict";
// Módulo Marcadores: consulta dos momentos marcados nas gravações, com filtros por câmera, data, categoria e operador.
// Ao escolher um marcador, a câmera abre no mosaico e a reprodução começa no horário salvo.

routes["marcadores"] = async () => {
  await loadCameras();
  const cats = await api("/api/markers/categories");
  const el = h(`<div class="stack" style="max-width:1400px">
    <form class="card row" id="mf">
      <label>Câmera<select name="camera_id"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>De<input type="date" name="start" value="${daysAgo(30)}"></label>
      <label>Até<input type="date" name="end" value="${today()}"></label>
      <label>Categoria<select name="category"><option value="">Todas</option>${cats.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Operador<select name="user"><option value="">Todos</option></select></label>
      <label>Busca<input name="q" placeholder="título ou descrição"></label>
      <button class="primary">Filtrar</button>
    </form>
    <div class="panel"><div id="ml"></div><div class="toolbar" id="mmore" style="margin:8px 0 0"></div></div></div>`);
  page().append(el);
  const f = $("#mf", el);
  let rows = [], total = 0, opsLoaded = false;

  const query = (offset) => {
    const p = new URLSearchParams();
    p.set("since", new Date(f.start.value + "T00:00").getTime() / 1000);
    p.set("until", new Date(f.end.value + "T23:59:59").getTime() / 1000);
    for (const k of ["camera_id", "category", "user", "q"]) if (f[k].value) p.set(k, f[k].value);
    p.set("limit", 100);
    p.set("offset", offset);
    return p;
  };

  async function load(more = false) {
    const r = await api(`/api/markers?${query(more ? rows.length : 0)}`);
    rows = more ? rows.concat(r.rows) : r.rows;
    total = r.total;
    if (!opsLoaded) {
      f.user.innerHTML += r.operators.map((u) => `<option value="${esc(u)}">${esc(u)}</option>`).join("");
      opsLoaded = true;
    }
    paint();
  }

  function paint() {
    $("#ml", el).innerHTML = table([
      ["ts", "Data e hora", (t) => esc(tlFull(t))],
      ["camera_name", "Câmera"],
      ["title", "Título", (t, r) => `<b>${esc(t)}</b>${r.description ? `<br><small class="muted">${esc(r.description.slice(0, 160))}</small>` : ""}`],
      ["category_name", "Categoria", (t) => `<span class="badge">${esc(t)}</span>`],
      ["operator_name", "Operador", (t, r) => esc(t || r.username)],
      ["keep", "Gravação", (k, r) => (r.source === "dvr" ? `<small class="muted">no gravador</small>` : k ? `<span class="badge ok" title="Não é apagada pela limpeza automática">protegida</span>` : `<small class="muted">normal</small>`)],
      ["id", "", (id, r) => `<div class="row-actions"><button data-a="open" data-id="${esc(id)}" class="primary">Abrir no mosaico</button>${r.can_edit ? `<button data-a="edit" data-id="${esc(id)}">Editar</button><button data-a="del" data-id="${esc(id)}" class="danger">Excluir</button>` : ""}</div>`],
    ], rows, "Nenhum marcador encontrado. Para criar um, passe o mouse sobre uma câmera no Monitoramento, abra a Linha do tempo e use o botão Marcador.");
    const more = $("#mmore", el);
    more.innerHTML = rows.length ? `<span class="muted">${rows.length} de ${total}</span>${rows.length < total ? `<button id="mload">Carregar mais</button>` : ""}` : "";
    $("#mload", more)?.addEventListener("click", () => load(true).catch(showError));
    $$("[data-a]", $("#ml", el)).forEach((b) => b.addEventListener("click", () => act(b.dataset.a, rows.find((r) => r.id === b.dataset.id))));
  }

  async function act(a, m) {
    if (!m) return;
    if (a === "open") {
      if (state.viewerApi) { openModule("visualizacao"); await state.viewerApi.openMarker(m); }
      else openModule("visualizacao", new URLSearchParams({ marker: m.id }));
    } else if (a === "del") {
      if (!await ask(`Excluir o marcador "${m.title}"?`)) return;
      try { await api(`/api/markers/${m.id}`, { method: "DELETE" }); toast("Marcador excluído"); await load(); } catch (e) { showError(e); }
    } else if (a === "edit") {
      const body = openModal(`<h3>Editar marcador</h3>
        <p class="muted" style="margin:0 0 8px">${esc(m.camera_name)} · <b>${esc(tlFull(m.ts))}</b></p>
        <form class="stack" id="me">
          <label>Título<input name="title" maxlength="120" required value="${esc(m.title)}"></label>
          <label>Categoria<select name="category">${cats.map((c) => `<option value="${c.id}" ${c.id === m.category ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>
          <label>Descrição<textarea name="description" rows="4" maxlength="2000">${esc(m.description || "")}</textarea></label>
          ${m.source === "local" ? `<label class="inline"><input type="checkbox" name="keep" ${m.keep ? "checked" : ""}> Manter a gravação (não apagar automaticamente)</label>` : ""}
          <div class="toolbar" style="margin:0"><button class="primary" type="submit">Salvar</button><button type="button" id="me-cancel">Cancelar</button></div>
        </form>`);
      $("#me-cancel", body).addEventListener("click", () => closeModal());
      $("#me", body).addEventListener("submit", async (e) => {
        e.preventDefault();
        const x = e.target;
        const patch = { title: x.title.value, category: x.category.value, description: x.description.value };
        if (x.keep) patch.keep = x.keep.checked;
        try { await api(`/api/markers/${m.id}`, { method: "PATCH", body: patch }); closeModal(); toast("Marcador atualizado"); await load(); } catch (err) { showError(err); }
      });
    }
  }

  f.addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
  await load();
};
