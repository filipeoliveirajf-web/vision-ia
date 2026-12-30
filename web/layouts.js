"use strict";
// Mosaicos desenhados pelo usuário: editor em grade e registro junto dos formatos prontos.

const CUSTOM_ORDER = [];

async function loadCustomLayouts() {
  let list = [];
  try { list = await api("/api/layouts"); } catch { /* sem mosaicos personalizados */ }
  for (const k of CUSTOM_ORDER) delete LAYOUTS[k];
  CUSTOM_ORDER.length = 0;
  for (const l of list) {
    const key = `c${l.id}`;
    LAYOUTS[key] = { c: l.c, r: l.r, t: l.t, name: l.name, id: l.id, custom: true };
    CUSTOM_ORDER.push(key);
  }
  return list;
}

function openLayoutDesigner(onSaved) {
  const body = openModal(`<h3>Desenhar mosaico</h3>
    <div class="row">
      <label>Nome<input id="ld-name" value="Meu mosaico" maxlength="40"></label>
      <label style="flex:0 0 110px">Colunas<input id="ld-c" type="number" min="1" max="12" value="4"></label>
      <label style="flex:0 0 110px">Linhas<input id="ld-r" type="number" min="1" max="12" value="4"></label>
    </div>
    <p class="muted" style="margin:6px 0">Clique e arraste sobre a grade para criar um quadro (junta várias células). Clique num quadro para apagá-lo.
      As células que sobrarem viram quadros pequenos ao salvar.</p>
    <div class="ld-wrap"><div class="ld-grid" id="ld-grid"></div></div>
    <div class="toolbar" style="margin-top:10px"><button id="ld-clear">Limpar</button><span class="muted" id="ld-count"></span>
      <button class="primary" id="ld-save" style="margin-left:auto">Salvar mosaico</button></div>
    <h3 style="margin-top:8px">Meus mosaicos</h3><div id="ld-list" class="ld-list"></div>`);
  const grid = $("#ld-grid", body);
  let c = 4, r = 4, tiles = [], start = null, preview = null;

  const cellAt = (e) => {
    const b = grid.getBoundingClientRect();
    return [Math.min(c - 1, Math.max(0, Math.floor(((e.clientX - b.left) / b.width) * c))),
            Math.min(r - 1, Math.max(0, Math.floor(((e.clientY - b.top) / b.height) * r)))];
  };
  const rectOf = (a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.abs(a[0] - b[0]) + 1, Math.abs(a[1] - b[1]) + 1];
  const overlaps = (p, q) => p[0] < q[0] + q[2] && q[0] < p[0] + p[2] && p[1] < q[1] + q[3] && q[1] < p[1] + p[3];
  const place = (el, [x, y, w, h]) => { el.style.gridColumn = `${x + 1} / span ${w}`; el.style.gridRow = `${y + 1} / span ${h}`; };

  function render() {
    grid.style.gridTemplateColumns = `repeat(${c}, 1fr)`;
    grid.style.gridTemplateRows = `repeat(${r}, 1fr)`;
    // células no formato 16:9; a grade cabe na largura da janela e em metade da altura da tela
    grid.style.aspectRatio = `${c * 16} / ${r * 9}`;
    grid.style.width = `min(100%, calc(50vh * ${(c * 16) / (r * 9)}))`;
    grid.innerHTML = "";
    for (let y = 0; y < r; y++) for (let x = 0; x < c; x++) { const cell = h(`<div class="ld-cell"></div>`); place(cell, [x, y, 1, 1]); grid.append(cell); }
    tiles.forEach((t, i) => {
      const el = h(`<div class="ld-tile" data-i="${i}" title="Clique para apagar">${i + 1}<small>${t[2]}×${t[3]}</small></div>`);
      place(el, t);
      grid.append(el);
    });
    preview = h(`<div class="ld-preview hidden"></div>`);
    grid.append(preview);
    const free = c * r - tiles.reduce((n, t) => n + t[2] * t[3], 0);
    $("#ld-count", body).textContent = `${tiles.length} quadro(s) desenhado(s) + ${free} pequeno(s) = ${tiles.length + free} câmeras`;
  }

  grid.addEventListener("pointerdown", (e) => {
    const tileEl = e.target.closest(".ld-tile");
    if (tileEl) { tiles.splice(+tileEl.dataset.i, 1); render(); return; }
    start = cellAt(e);
    grid.setPointerCapture(e.pointerId);
    preview.classList.remove("hidden");
    place(preview, rectOf(start, start));
  });
  grid.addEventListener("pointermove", (e) => { if (start) place(preview, rectOf(start, cellAt(e))); });
  grid.addEventListener("pointerup", (e) => {
    if (!start) return;
    const rect = rectOf(start, cellAt(e));
    start = null;
    if (tiles.some((t) => overlaps(t, rect))) { toast("Os quadros não podem se sobrepor"); render(); return; }
    tiles.push(rect);
    render();
  });

  function resize() {
    const nc = Math.max(1, Math.min(12, +$("#ld-c", body).value || 4));
    const nr = Math.max(1, Math.min(12, +$("#ld-r", body).value || 4));
    if (nc * nr > 64) { toast("No máximo 64 células (ex.: 8×8)"); $("#ld-c", body).value = c; $("#ld-r", body).value = r; return; }
    c = nc; r = nr;
    tiles = tiles.filter((t) => t[0] + t[2] <= c && t[1] + t[3] <= r);
    render();
  }
  $("#ld-c", body).addEventListener("change", resize);
  $("#ld-r", body).addEventListener("change", resize);
  $("#ld-clear", body).addEventListener("click", () => { tiles = []; render(); });

  $("#ld-save", body).addEventListener("click", async () => {
    const all = tiles.map((t) => [...t]);
    for (let y = 0; y < r; y++) for (let x = 0; x < c; x++) {
      if (!all.some((t) => overlaps(t, [x, y, 1, 1]))) all.push([x, y, 1, 1]);
    }
    all.sort((a, b) => a[1] - b[1] || a[0] - b[0]); // ordem de leitura: de cima para baixo, da esquerda para a direita
    try {
      const saved = await api("/api/layouts", { method: "POST", body: { name: $("#ld-name", body).value.trim() || "Meu mosaico", c, r, t: all } });
      await loadCustomLayouts();
      closeModal();
      toast("Mosaico salvo");
      onSaved?.(`c${saved.id}`);
    } catch (err) { showError(err); }
  });

  async function renderList() {
    await loadCustomLayouts();
    const box = $("#ld-list", body);
    box.innerHTML = "";
    if (!CUSTOM_ORDER.length) { box.append(h(`<p class="muted" style="margin:0">Nenhum mosaico desenhado ainda.</p>`)); return; }
    for (const k of CUSTOM_ORDER) {
      const L = LAYOUTS[k];
      const it = h(`<div class="ld-item"><span class="lay-btn">${layoutIcon(k)}</span><span>${esc(L.name)} <small class="muted">(${L.t.length} câmeras)</small></span><button class="danger">Excluir</button></div>`);
      $("button", it).addEventListener("click", async () => {
        if (!await ask(`Excluir o mosaico "${L.name}"?`)) return;
        await api(`/api/layouts/${L.id}`, { method: "DELETE" }).catch(showError);
        renderList();
        onSaved?.(null);
      });
      box.append(it);
    }
  }
  render();
  renderList();
}
