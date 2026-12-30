"use strict";
// Leitura de placas: histórico diário com busca ao digitar + cadastro de placas (listas).

const _plateListRoute = routes["placas"]; // cadastro de placas (tela anterior)
state.platesTab = "historico";

routes["placas"] = async (params) => {
  await loadCameras();
  const el = h(`<div>
    <div class="toolbar"><h2>Leitura de placas</h2>
      <div class="seg-tabs" style="min-width:340px"><button data-t="historico">Histórico de leituras</button><button data-t="cadastro">Placas cadastradas</button></div></div>
    <div id="pl-body"></div></div>`);
  page().append(el);
  $$(".seg-tabs button", el).forEach((b) => {
    b.classList.toggle("on", b.dataset.t === state.platesTab);
    b.addEventListener("click", () => { state.platesTab = b.dataset.t; route(); });
  });
  const box = $("#pl-body", el);
  if (state.platesTab === "cadastro") {
    const prev = renderTarget;
    renderTarget = box;
    try { return await _plateListRoute(params); } finally { renderTarget = prev; }
  }

  const d30 = new Date(Date.now() - 30 * 86400000);
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  box.append(h(`<div class="stack">
    <div class="card row">
      <label style="flex:2 1 240px">Placa (digite parte ou toda)<input id="pq" class="plate-input" placeholder="ABC1D23" autocomplete="off" maxlength="10" value="${esc(params.get("q") || "")}"></label>
      <label>De<input type="date" id="pfrom" value="${iso(d30)}"></label>
      <label>Até<input type="date" id="pto" value="${today()}"></label>
      <label>Câmera<select id="pcam"><option value="">Todas</option>${camOpts}</select></label>
      <button id="pcsv">Exportar CSV</button>
    </div>
    <p class="muted" id="pinfo" style="margin:0"></p>
    <div class="card table-wrap"><table><thead><tr><th>Foto</th><th>Placa</th><th>Dia</th><th>Primeira</th><th>Última</th><th>Leituras</th><th>Câmeras</th><th>Lista</th><th></th></tr></thead>
      <tbody id="ptb"></tbody></table></div>
    <p class="muted" style="font-size:12px;margin:0">Cada placa aparece uma vez por dia, com a primeira e a última leitura e a foto mais nítida. A busca tolera trocas comuns da leitura automática (O/0, I/1, B/8, S/5).</p>
  </div>`));
  const listName = { permitida: "Liberada", bloqueada: "Bloqueada", monitorada: "Suspeita", visitante: "Visitante" };
  const qs = () => {
    const p = new URLSearchParams({ q: $("#pq", box).value.trim(), since: $("#pfrom", box).value, until: $("#pto", box).value });
    if ($("#pcam", box).value) p.set("camera_id", $("#pcam", box).value);
    return p;
  };
  let seq = 0;
  async function search() {
    const my = ++seq;
    const rows = await api(`/api/plate-reads?${qs()}`);
    if (my !== seq) return; // resposta de uma busca antiga
    const tb = $("#ptb", box);
    tb.innerHTML = "";
    $("#pinfo", box).textContent = rows.length
      ? `${rows.length} registro(s)${rows.length >= 300 ? " (mostrando os 300 mais recentes; refine a busca)" : ""}.`
      : "Nenhuma placa encontrada no período.";
    for (const r of rows) {
      const [y, m, d] = r.day.split("-");
      const cams = r.cameras.map(camName).join(", ");
      const tr = h(`<tr>
        <td>${r.snapshot ? `<img class="thumb" src="/media/snapshots/${r.snapshot}" loading="lazy" alt="Foto da placa ${esc(r.plate)}">` : `<span class="muted">sem foto</span>`}</td>
        <td><span class="plate-text ${r.exact ? "exact" : ""}">${esc(r.plate)}</span>${r.variants?.length ? `<div class="muted" style="font-size:12px">Também lida como ${esc(r.variants.join(", "))}</div>` : ""}</td>
        <td>${d}/${m}/${y}</td><td>${fmtHour(r.first_ts)}</td><td>${fmtHour(r.last_ts)}</td><td>${r.count}</td>
        <td style="max-width:220px">${esc(cams)}</td>
        <td>${r.list ? `<span class="badge ${r.list === "bloqueada" ? "danger" : r.list === "monitorada" ? "warn" : "ok"}">${listName[r.list] || r.list}</span>${r.owner ? `<div class="muted" style="font-size:12px">${esc(r.owner)}</div>` : ""}` : `<span class="muted">—</span>`}</td>
        <td style="white-space:nowrap"><button class="rec" title="Ver a gravação do momento da leitura">Gravação</button>${!r.list && can("lpr.manage") ? ` <button class="add" title="Cadastrar esta placa">Cadastrar</button>` : ""}</td></tr>`);
      // a foto segue o prazo das gravações; o registro da placa fica mais tempo
      $("img", tr)?.addEventListener("error", (e) => e.target.replaceWith(h(`<span class="muted">sem foto</span>`)));
      $("img", tr)?.addEventListener("click", () => openModal(`<h3>Placa ${esc(r.plate)}</h3><p class="muted">${esc(cams)} · ${d}/${m}/${y} · ${fmtHour(r.first_ts)} – ${fmtHour(r.last_ts)} · ${r.count} leitura(s)</p><img class="full" src="/media/snapshots/${r.snapshot}" alt="">`));
      $(".rec", tr).addEventListener("click", () => {
        const cam = r.best_camera || r.cameras[0];
        location.hash = `#/gravacoes?camera=${cam}&date=${r.day}&ts=${Math.floor(r.last_ts) - 10}`;
      });
      $(".add", tr)?.addEventListener("click", async () => {
        const list = await askText(`Lista da placa ${r.plate}`, "permitida", [["permitida", "Liberada"], ["monitorada", "Suspeita"], ["bloqueada", "Bloqueada"]]);
        if (!list) return;
        try { await api("/api/plates", { method: "POST", body: { plate: r.plate, list } }); toast("Placa cadastrada"); search(); } catch (e) { showError(e); }
      });
      tb.append(tr);
    }
  }
  let timer = null;
  $("#pq", box).addEventListener("input", (e) => {
    e.target.value = e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
    clearTimeout(timer);
    timer = setTimeout(() => search().catch(showError), 250);
  });
  ["#pfrom", "#pto", "#pcam"].forEach((s) => $(s, box).addEventListener("change", () => search().catch(showError)));
  $("#pcsv", box).addEventListener("click", async () => {
    try {
      const r = await api(`/api/plate-reads.csv?${qs()}`);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob());
      a.download = `placas_${$("#pfrom", box).value}_a_${$("#pto", box).value}.csv`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { showError(e); }
  });
  // novas leituras aparecem sozinhas
  const refresh = throttled(() => (offscreen(box) ? null : search()), 2500);
  const onEv = (e) => { if (e.detail.type?.startsWith("placa")) refresh(); };
  document.addEventListener("vms-event", onEv);
  await search();
  $("#pq", box).focus();
  return () => { refresh.cancel(); document.removeEventListener("vms-event", onEv); };
};
