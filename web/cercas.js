// Cercas e Analíticos 2.0: editor de regras (áreas, linhas, placas, rostos) com vídeo ao vivo, parâmetros por regra,
// regras ativas de todas as câmeras (ações em lote, cópia, importação/exportação) e histórico de disparos.
// Tudo é gravado no servidor e vale para todas as estações; coordenadas são relativas à imagem (0 a 1).
(() => {
const CATS = [
  { id: "cercas", label: "Cercas virtuais", icon: "zone", mod: null, hint: "Áreas com alerta de intrusão, permanência ou lotação" },
  { id: "linhas", label: "Linhas e contagem", icon: "chart", mod: "FLOW", hint: "Cruzamento de linha e contagem de fluxo (Vision Flow)" },
  { id: "placas", label: "Placas (LPR)", icon: "plate", mod: "LPR", hint: "Leitura de placas (Vision LPR)" },
  { id: "rostos", label: "Rostos", icon: "face", mod: "FACE", hint: "Reconhecimento facial (Vision Face)" },
  { id: "geral", label: "Detecção geral", icon: "pulse", mod: null, hint: "Liga a análise, velocidade e tipos de objeto" },
];
const ZONE_TYPES = { intrusao: "Intrusão (alerta ao entrar)", permanencia: "Permanência (alerta se ficar parado)", lotacao: "Lotação (alerta acima do limite)" };
const ZONE_SHORT = { intrusao: "Intrusão", permanencia: "Permanência", lotacao: "Lotação", linha: "Linha" };
const SENS = { baixa: 0.60, media: 0.45, alta: 0.30 };
const SENS_NAMES = { baixa: "Baixa (menos alertas, mais certeza)", media: "Média", alta: "Alta (mais alertas)" };
const DAYS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];
const PRIO = { "": "Padrão do tipo de regra", baixa: "Baixa", media: "Média", alta: "Alta" };
const HIST_TYPES = { intrusao: "Intrusão", permanencia: "Permanência", lotacao: "Lotação", linha: "Cruzamento de linha" };

const num = (v, d = null) => { const x = parseFloat(v); return Number.isFinite(x) ? x : d; };
const dayOf = (ts) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
function segDist(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2)) : 0;
  return dist(p, [a[0] + t * dx, a[1] + t * dy]);
}
function inPoly(p, pts) {
  let c = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    if ((pts[i][1] > p[1]) !== (pts[j][1] > p[1]) && p[0] < ((pts[j][0] - pts[i][0]) * (p[1] - pts[i][1])) / (pts[j][1] - pts[i][1]) + pts[i][0]) c = !c;
  }
  return c;
}
function scheduleText(s) {
  if (!s) return "sempre";
  const hrs = s.start && s.end ? `${s.start}–${s.end}` : "";
  const days = s.days?.length ? s.days.map((d) => DAYS[d]).join(", ") : "";
  return [hrs, days].filter(Boolean).join(" · ") || "sempre";
}

routes["analiticos"] = async (params) => {
  await loadCameras();
  if (!state.cameras.length) { page().append(h(`<div class="card">Cadastre uma câmera primeiro.</div>`)); return; }
  let mods = {};
  try { mods = await api("/api/cercas/modulos"); } catch { /* sem permissão para ver módulos: tudo liberado na tela, o servidor decide */ }
  const licensed = (mod) => !mod || (mods[cam?.id] ? mods[cam.id][mod] !== false : true);

  const el = h(`<div class="ce">
    <div class="ce-cats" id="ce-cats" role="tablist" aria-label="Categorias"></div>
    <div class="ce-grid">
      <aside class="card ce-cams">
        <input type="search" id="an-q" placeholder="Buscar câmera ou grupo…" aria-label="Buscar câmera">
        <div class="seg-tabs three"><button data-f="all" class="on">Todas</button><button data-f="on">Ligados</button><button data-f="off">Desligados</button></div>
        <div id="an-items" class="an-items"></div>
        <p class="muted" style="font-size:12px;margin:0">O interruptor liga ou desliga os analíticos da câmera na hora.</p>
      </aside>
      <section class="ce-center">
        <div class="toolbar ce-bar"><h2 id="an-title">Analíticos</h2><span class="badge warn hidden" id="ce-dirty">alterações não salvas</span><span class="grow"></span>
          <label class="inline"><input type="checkbox" id="ce-live" checked> Ao vivo</label>
          <button id="snap" class="auto">Atualizar imagem</button>
          <button id="ce-export" class="auto" title="Baixar as regras desta câmera em um arquivo">Exportar</button>
          <button id="ce-import" class="auto" title="Carregar regras de um arquivo exportado">Importar</button>
          <button id="ce-discard" class="auto">Descartar</button><button class="primary auto" id="save">Salvar</button></div>
        <div class="ce-conflict hidden" id="ce-conflict"></div>
        <div class="ce-tools" id="ce-tools"></div>
        <div class="canvas-wrap"><canvas id="cv"></canvas></div>
      </section>
      <aside class="ce-side" id="ce-side"></aside>
    </div>
    <div class="card ce-bottom">
      <div class="seg-tabs ce-btabs"><button data-b="regras" class="on">Regras ativas</button><button data-b="historico">Histórico de disparos</button></div>
      <div id="ce-bottom"></div>
    </div>
    <input type="file" id="ce-file" accept="application/json,.json" class="hidden">
  </div>`);
  page().append(el);
  const cv = $("#cv", el), ctx = cv.getContext("2d");
  const img = new Image();

  let cam = null, cfg = null, savedJson = "", cat = "cercas", selId = null, tool = null, draft = null, hover = null, drag = null;
  let listFilter = "all", bottom = "regras", live = { counts: {} }, rulesRows = [], picked = new Set();
  let rf = { scope: "all", q: "", tipo: "", estado: "" }, hf = { scope: "cam", regra: "", tipo: "", dias: 1 }, histState = { items: [], total: 0 };
  const timers = [];
  const dirty = () => !!cfg && JSON.stringify(cfg) !== savedJson;
  const allRules = () => [...cfg.zones.map((r) => ({ kind: "zona", r })), ...cfg.lines.map((r) => ({ kind: "linha", r }))];
  const findRule = (id) => allRules().find((x) => x.r.id === id);
  const cfgBase = () => state.cameras.find((c) => c.id === cam.id)?.analytics;

  // ------------------------------------------------------------------ categorias
  function renderCats() {
    const box = $("#ce-cats", el);
    box.innerHTML = "";
    for (const c of CATS) {
      const locked = !licensed(c.mod);
      const b = h(`<button role="tab" class="ce-cat ${c.id === cat ? "on" : ""} ${locked ? "locked" : ""}" title="${esc(c.hint)}${locked ? " — módulo não licenciado" : ""}"><span class="ico" data-icon="${c.icon}"></span>${esc(c.label)}${locked ? " 🔒" : ""}</button>`);
      b.addEventListener("click", () => { cat = c.id; tool = null; draft = null; renderCats(); renderTools(); renderSide(); draw(); });
      box.append(b);
    }
    if (typeof paintIcons === "function") paintIcons(box);
  }

  // ------------------------------------------------------------------ lista de câmeras
  function featText(a) {
    const f = [a.zones?.length && `${a.zones.length} área(s)`, a.lines?.length && `${a.lines.length} linha(s)`, a.lpr?.enabled && "placas", a.face?.enabled && "rostos"].filter(Boolean);
    return f.join(", ") || "só detecção";
  }
  function renderList() {
    const q = $("#an-q", el).value.trim().toLowerCase();
    const box = $("#an-items", el);
    box.innerHTML = "";
    const list = state.cameras.filter((c) => {
      if (q && !`${c.name} ${c.group_name || ""}`.toLowerCase().includes(q)) return false;
      if (listFilter === "on") return c.analytics.enabled;
      if (listFilter === "off") return !c.analytics.enabled;
      return true;
    });
    if (!list.length) box.append(h(`<p class="muted" style="font-size:13px">Nenhuma câmera encontrada.</p>`));
    for (const c of list) {
      const it = h(`<div class="an-item ${cam && c.id === cam.id ? "on" : ""}">
        <button class="an-name" title="Editar ${esc(c.name)}"><strong>${esc(c.name)}</strong>
          <small>${esc(c.group_name || "Grupo Padrão")} · ${c.analytics.enabled ? esc(featText(c.analytics)) : "desligados"}</small></button>
        <label class="switch" title="Ligar/desligar analíticos"><input type="checkbox" ${c.analytics.enabled ? "checked" : ""} aria-label="Analíticos de ${esc(c.name)}"><span></span></label></div>`);
      $(".an-name", it).addEventListener("click", () => selectCam(c.id));
      $("input", it).addEventListener("change", async (e) => {
        const on = e.target.checked;
        if (cam && c.id === cam.id && dirty()) { e.target.checked = !on; toast("Salve ou descarte as alterações desta câmera antes."); return; }
        try {
          const saved = await api(`/api/cameras/${c.id}/analytics`, { method: "PUT", body: { ...c.analytics, enabled: on } });
          c.analytics = saved;
          if (cam && c.id === cam.id) adopt(saved);
          toast(`Analíticos ${on ? "ligados" : "desligados"}: ${c.name}`);
          renderList(); loadRules();
        } catch (err) { e.target.checked = !on; showError(err); }
      });
      box.append(it);
    }
  }
  $("#an-q", el).addEventListener("input", renderList);
  $$(".ce-cams .seg-tabs button", el).forEach((b) => b.addEventListener("click", () => {
    listFilter = b.dataset.f;
    $$(".ce-cams .seg-tabs button", el).forEach((x) => x.classList.toggle("on", x === b));
    renderList();
  }));

  function adopt(c) { cfg = structuredClone(c); savedJson = JSON.stringify(cfg); markDirty(); renderSide(); renderTools(); draw(); }
  async function selectCam(id, ruleId = null, category = null) {
    if (cam && cam.id !== +id && dirty() && !await ask("Há alterações não salvas nesta câmera. Descartar e trocar de câmera?")) return;
    cam = state.cameras.find((c) => c.id === +id);
    snapFail = 0;
    if (!cam) return;
    cfg = structuredClone(cam.analytics); savedJson = JSON.stringify(cfg);
    selId = ruleId; tool = null; draft = null; drag = null;
    if (category) cat = category;
    $("#an-title", el).textContent = cam.name;
    $("#ce-conflict", el).classList.add("hidden");
    snapBusy = 0; markDirty(); renderCats(); renderTools(); renderSide(); renderList(); loadSnap(); loadLive(); draw();
    if (bottom === "regras" && rf.scope === "cam") loadRules(); else if (bottom === "historico" && hf.scope === "cam") loadHistory(true);
  }
  function markDirty() { $("#ce-dirty", el).classList.toggle("hidden", !dirty()); $("#save", el).classList.toggle("pulse", dirty()); }

  // ------------------------------------------------------------------ imagem e vídeo ao vivo
  let snapFail = 0;     // câmera sem imagem: espera 15 s entre tentativas em vez de 2 s
  let snapBusy = 0;     // uma imagem por vez: câmera lenta ou fora do ar não pode entupir as conexões do navegador
  function loadSnap(quiet) {
    if (!cam) return;
    if (quiet && Date.now() - snapFail < 15000) return;
    if (snapBusy && Date.now() - snapBusy < 8000) return;
    snapBusy = Date.now();
    const im = new Image();
    im.onload = () => { snapBusy = 0; snapFail = 0; img.src = im.src; if (cv.width !== im.naturalWidth || cv.height !== im.naturalHeight) { cv.width = im.naturalWidth; cv.height = im.naturalHeight; } draw(); };
    im.onerror = () => { snapBusy = 0; snapFail = Date.now(); if (!img.naturalWidth) { cv.width = 1280; cv.height = 720; draw(); } if (!quiet) toast("Sem imagem da câmera no momento"); };
    im.src = `/api/cameras/${cam.id}/snapshot.jpg?t=${Date.now()}`;
  }
  img.onload = () => draw();
  $("#snap", el).addEventListener("click", () => loadSnap());
  timers.push(setInterval(() => { if ($("#ce-live", el)?.checked && !offscreen(el) && !drag) loadSnap(true); }, 2000));
  let liveBusy = false;
  async function loadLive() {
    if (!cam || liveBusy) return;
    liveBusy = true;
    try {
      const rows = await api(`/api/cercas/regras?camera_id=${cam.id}`);
      live.counts = Object.fromEntries(rows.map((r) => [r.id, r.inside_now]));
      draw();
    } catch { /* sem permissão */ } finally { liveBusy = false; }
  }
  timers.push(setInterval(() => { if ($("#ce-live", el)?.checked && !offscreen(el)) loadLive(); }, 3000));

  // ------------------------------------------------------------------ desenho
  const px = (p) => [p[0] * cv.width, p[1] * cv.height];
  function draw() {
    if (!cfg) return;
    ctx.clearRect(0, 0, cv.width, cv.height);
    if (img.complete && img.naturalWidth) ctx.drawImage(img, 0, 0, cv.width, cv.height);
    else { ctx.fillStyle = "#0b1220"; ctx.fillRect(0, 0, cv.width, cv.height); }
    const lw = Math.max(2, cv.width / 400), fs = Math.max(14, cv.width / 60);
    ctx.lineWidth = lw; ctx.font = `${fs}px system-ui`;
    const focus = (kind) => (cat === "cercas" && kind === "zona") || (cat === "linhas" && kind === "linha");
    for (const { kind, r } of allRules()) {
      const on = r.enabled !== false, sel = r.id === selId, dim = !focus(kind);
      ctx.save();
      ctx.globalAlpha = dim ? 0.35 : 1;
      if (!on) ctx.setLineDash([lw * 3, lw * 3]);
      if (kind === "zona") {
        ctx.beginPath(); r.points.forEach((p, i) => (i ? ctx.lineTo(...px(p)) : ctx.moveTo(...px(p)))); ctx.closePath();
        ctx.fillStyle = !on ? "rgba(140,150,170,.18)" : sel ? "rgba(47,129,247,.30)" : "rgba(248,81,73,.22)";
        ctx.strokeStyle = !on ? "#8b97ab" : sel ? "#2f81f7" : "#f85149";
        ctx.fill(); ctx.stroke();
        const n = live.counts[r.id];
        ctx.fillStyle = "#fff";
        ctx.fillText(`${r.name}${on && n != null ? ` · ${n} dentro` : ""}`, ...px(r.points[0]));
      } else {
        const [ax, ay] = px(r.a), [bx, by] = px(r.b);
        ctx.strokeStyle = !on ? "#8b97ab" : sel ? "#2f81f7" : "#d16bff";
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
        const mx = (ax + bx) / 2, my = (ay + by) / 2, dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
        const nx = -dy / len, ny = dx / len, s = Math.max(20, cv.width / 40);
        ctx.setLineDash([]);
        ctx.beginPath(); ctx.moveTo(mx + nx * s, my + ny * s); ctx.lineTo(mx - nx * s, my - ny * s); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(mx - nx * s, my - ny * s);
        ctx.lineTo(mx - nx * s * 0.5 + (dx / len) * s * 0.4, my - ny * s * 0.5 + (dy / len) * s * 0.4);
        ctx.moveTo(mx - nx * s, my - ny * s);
        ctx.lineTo(mx - nx * s * 0.5 - (dx / len) * s * 0.4, my - ny * s * 0.5 - (dy / len) * s * 0.4); ctx.stroke();
        ctx.fillStyle = "#fff"; ctx.fillText(`${r.name} (seta = entrada)`, ax, ay - 6);
      }
      ctx.restore();
      if (sel && focus(kind)) {
        const pts = kind === "zona" ? r.points : [r.a, r.b];
        for (const p of pts) { const [x, y] = px(p); ctx.fillStyle = "#fff"; ctx.strokeStyle = "#2f81f7"; ctx.fillRect(x - 6, y - 6, 12, 12); ctx.strokeRect(x - 6, y - 6, 12, 12); }
      }
    }
    const roi = cfg.lpr?.enabled && cfg.lpr.roi;
    if (roi) {
      const [rx1, ry1] = px([roi[0], roi[1]]), [rx2, ry2] = px([roi[2], roi[3]]);
      ctx.save(); ctx.setLineDash([lw * 4, lw * 3]); ctx.strokeStyle = "#f2c200"; ctx.globalAlpha = cat === "placas" ? 1 : 0.45;
      ctx.strokeRect(rx1, ry1, rx2 - rx1, ry2 - ry1); ctx.restore();
      ctx.fillStyle = "#f2c200"; ctx.fillText("Área de leitura de placas", rx1 + 4, ry1 + fs + 2);
    }
    if (draft?.length) {
      ctx.strokeStyle = "#2ea043"; ctx.fillStyle = "#2ea043";
      ctx.beginPath(); draft.forEach((p, i) => (i ? ctx.lineTo(...px(p)) : ctx.moveTo(...px(p))));
      if (hover && tool !== "roi") ctx.lineTo(...px(hover));
      ctx.stroke();
      if (tool === "roi" && hover) {
        const [a, b] = [px(draft[0]), px(hover)];
        ctx.strokeStyle = "#f2c200"; ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      }
      for (const p of draft) ctx.fillRect(px(p)[0] - 4, px(p)[1] - 4, 8, 8);
    }
  }
  function pos(e) {
    const r = cv.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
  }
  const css = (p) => { const r = cv.getBoundingClientRect(); return [p[0] * r.width, p[1] * r.height]; };

  // acerto do ponteiro: pontas da regra selecionada, depois corpo das regras da categoria (a de cima primeiro)
  function hit(p) {
    const cp = css(p);
    const sel = selId && findRule(selId);
    const inFocus = (kind) => (cat === "cercas" && kind === "zona") || (cat === "linhas" && kind === "linha");
    if (sel && inFocus(sel.kind)) {
      const pts = sel.kind === "zona" ? sel.r.points : [sel.r.a, sel.r.b];
      for (let i = 0; i < pts.length; i++) if (dist(css(pts[i]), cp) <= 11) return { type: "vertex", rule: sel, idx: i };
    }
    const list = allRules().filter((x) => inFocus(x.kind)).reverse();
    for (const x of list) {
      if (x.kind === "zona" && inPoly(cp, x.r.points.map(css))) return { type: "body", rule: x };
      if (x.kind === "linha" && segDist(cp, css(x.r.a), css(x.r.b)) <= 9) return { type: "body", rule: x };
    }
    return null;
  }
  const clamp01 = (v) => Math.min(1, Math.max(0, v));
  const pointsOf = (x) => (x.kind === "zona" ? x.r.points : [x.r.a, x.r.b]);

  cv.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.button !== 2) return;
    const p = pos(e);
    if (tool) {
      e.preventDefault();
      if (!draft) draft = [];
      if (tool === "zona" && draft.length >= 3 && dist(css(p), css(draft[0])) <= 12) { finishDraw(); return; }
      const last = draft[draft.length - 1];
      if (last && dist(p, last) < 0.004) return;
      draft.push(p);
      if ((tool === "linha" || tool === "roi") && draft.length === 2) finishDraw();
      else { renderTools(); draw(); }
      return;
    }
    const x = hit(p);
    if (e.button === 2) return;
    if (!x) { if (selId) { selId = null; renderSide(); draw(); } return; }
    if (x.type === "vertex" && e.altKey && x.rule.kind === "zona") {            // Alt + clique apaga o ponto
      if (x.rule.r.points.length > 3) { x.rule.r.points.splice(x.idx, 1); touch(); } else toast("Uma área precisa de pelo menos 3 pontos");
      return;
    }
    const changed = selId !== x.rule.r.id;
    selId = x.rule.r.id;
    drag = { type: x.type, rule: x.rule, idx: x.idx, start: p, orig: structuredClone(pointsOf(x.rule)), moved: false };
    cv.setPointerCapture(e.pointerId);
    if (changed) renderSide();
    draw();
  });
  cv.addEventListener("pointermove", (e) => {
    const p = pos(e);
    hover = p;
    if (drag) {
      const dx = p[0] - drag.start[0], dy = p[1] - drag.start[1];
      if (!drag.moved && Math.hypot(...css([dx, dy])) < 3) return;
      drag.moved = true;
      const pts = pointsOf(drag.rule);
      if (drag.type === "vertex") pts[drag.idx] = [clamp01(drag.orig[drag.idx][0] + dx), clamp01(drag.orig[drag.idx][1] + dy)];
      else {
        const minx = Math.min(...drag.orig.map((q) => q[0])), maxx = Math.max(...drag.orig.map((q) => q[0]));
        const miny = Math.min(...drag.orig.map((q) => q[1])), maxy = Math.max(...drag.orig.map((q) => q[1]));
        const sx = Math.min(1 - maxx, Math.max(-minx, dx)), sy = Math.min(1 - maxy, Math.max(-miny, dy));
        drag.orig.forEach((q, i) => { pts[i][0] = q[0] + sx; pts[i][1] = q[1] + sy; });
      }
      markDirty(); draw();
      return;
    }
    if (tool) { cv.style.cursor = "crosshair"; if (draft?.length) draw(); return; }
    const x = hit(p);
    cv.style.cursor = !x ? "default" : x.type === "vertex" ? "pointer" : "move";
  });
  const endDrag = () => { if (drag) { const moved = drag.moved; drag = null; if (moved) { markDirty(); } } };
  cv.addEventListener("pointerup", endDrag);
  cv.addEventListener("pointercancel", endDrag);
  cv.addEventListener("contextmenu", (e) => { e.preventDefault(); if (tool && draft?.length) { draft.pop(); if (!draft.length) draft = null; renderTools(); draw(); } });
  cv.addEventListener("dblclick", (e) => {
    e.preventDefault();
    if (tool === "zona") { if (draft?.length >= 3) finishDraw(); return; }
    const sel = selId && findRule(selId);
    if (!tool && sel?.kind === "zona" && cat === "cercas") {                     // duplo clique numa borda: novo ponto
      const p = css(pos(e)), pts = sel.r.points;
      for (let i = 0; i < pts.length; i++) {
        const a = pts[i], b = pts[(i + 1) % pts.length];
        if (segDist(p, css(a), css(b)) <= 9 && pts.length < 64) { pts.splice(i + 1, 0, pos(e)); touch(); return; }
      }
    }
  });
  const keyHandler = (e) => {
    if (!el.isConnected || el.closest(".tab-panel")?.classList.contains("hidden")) return;
    if (e.target.matches("input, select, textarea")) return;
    if (e.key === "Escape" && tool) { tool = null; draft = null; renderTools(); draw(); }
    else if (e.key === "Enter" && tool === "zona" && draft?.length >= 3) finishDraw();
    else if (e.key === "Backspace" && tool && draft?.length) { e.preventDefault(); draft.pop(); if (!draft.length) draft = null; renderTools(); draw(); }
    else if (e.key === "Delete" && !tool && selId && (cat === "cercas" || cat === "linhas")) removeSelected();
  };
  document.addEventListener("keydown", keyHandler);

  function touch() { markDirty(); renderSide(); draw(); }
  const nextName = (base, list) => { let n = list.length + 1; while (list.some((r) => r.name === `${base} ${n}`)) n++; return `${base} ${n}`; };
  function newRuleCommon() {
    return { id: uid(), enabled: true, classes: ["pessoa"], min_confidence: null, sensitivity: null, priority: null, popup: true, schedule: null };
  }
  function finishDraw() {
    const pts = draft || [];
    if (tool === "roi") {
      const [a, b] = pts;
      const r = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
      if (r[2] - r[0] < 0.03 || r[3] - r[1] < 0.03) toast("Área muito pequena: clique em dois cantos opostos");
      else { cfg.lpr.roi = r; cfg.lpr.enabled = true; cfg.enabled = true; }
    } else if (tool === "zona") {
      if (pts.length >= 3) {
        const z = { ...newRuleCommon(), name: nextName("Área", cfg.zones), points: pts, mode: "intrusao", dwell_seconds: 10, max_objects: 0 };
        cfg.zones.push(z); selId = z.id; cfg.enabled = true;
      } else toast("Uma área precisa de pelo menos 3 pontos");
    } else if (tool === "linha") {
      const l = { ...newRuleCommon(), name: nextName("Linha", cfg.lines), a: pts[0], b: pts[1], direction: "ambos", count: true, alert: false };
      cfg.lines.push(l); selId = l.id; cfg.enabled = true;
    }
    tool = null; draft = null; touch(); renderTools();
  }
  function removeSelected() {
    const x = selId && findRule(selId);
    if (!x) return;
    if (x.kind === "zona") cfg.zones = cfg.zones.filter((r) => r !== x.r); else cfg.lines = cfg.lines.filter((r) => r !== x.r);
    selId = null; touch();
  }
  function duplicateSelected() {
    const x = selId && findRule(selId);
    if (!x) return;
    const c = structuredClone(x.r);
    c.id = uid(); c.name = `${c.name} (cópia)`.slice(0, 60);
    const shift = (p) => [clamp01(p[0] + 0.03), clamp01(p[1] + 0.03)];     // deslocada um pouco para aparecer sobre a original
    if (x.kind === "zona") { c.points = c.points.map(shift); cfg.zones.push(c); } else { c.a = shift(c.a); c.b = shift(c.b); cfg.lines.push(c); }
    selId = c.id; touch();
  }

  // ------------------------------------------------------------------ barra de ferramentas do vídeo
  function renderTools() {
    const box = $("#ce-tools", el);
    box.innerHTML = "";
    if (!cam) return;
    const c = CATS.find((x) => x.id === cat);
    if (!licensed(c.mod)) { box.append(h(`<span class="muted">🔒 ${esc(c.label)} depende do módulo ${c.mod}, que não está licenciado para esta câmera.</span>`)); return; }
    const mk = (label, t, cls = "") => { const b = h(`<button class="auto ${cls}">${label}</button>`); b.addEventListener("click", () => { tool = t; draft = null; renderTools(); draw(); }); box.append(b); };
    if (tool) {
      const msg = { zona: draft?.length >= 3 ? "Clique no primeiro ponto, dê duplo clique ou Enter para fechar a área." : "Clique para marcar os cantos da área.",
        linha: "Clique no início e no fim da linha.", roi: "Clique em um canto e depois no canto oposto." }[tool];
      box.append(h(`<span class="ce-hint">${msg} <small>Backspace/botão direito: desfaz o último ponto · Esc: cancela</small></span>`));
      const b = h(`<button class="auto">Cancelar</button>`); b.addEventListener("click", () => { tool = null; draft = null; renderTools(); draw(); }); box.append(b);
      return;
    }
    if (cat === "cercas") mk("+ Área (cerca virtual)", "zona", "primary");
    else if (cat === "linhas") mk("+ Linha (cruzamento/contagem)", "linha", "primary");
    else if (cat === "placas") mk(cfg.lpr.roi ? "Redesenhar área de leitura" : "Desenhar área de leitura", "roi", "primary");
    if (cat === "cercas" || cat === "linhas") box.append(h(`<span class="muted ce-hint">Arraste os pontos para ajustar, o corpo para mover. Duplo clique na borda cria um ponto; Alt+clique apaga.</span>`));
    else if (cat === "rostos" || cat === "geral") box.append(h(`<span class="muted ce-hint">Os parâmetros ficam no painel à direita.</span>`));
  }

  // ------------------------------------------------------------------ painel de parâmetros
  const clsChecks = (list, on) => {
    const w = h(`<div class="checks">${CLASSES.map((c) => `<label class="inline"><input type="checkbox" value="${c}" ${list.includes(c) ? "checked" : ""}>${CLASS_NAMES[c]}</label>`).join("")}</div>`);
    w.addEventListener("change", () => on($$("input:checked", w).map((i) => i.value)));
    return w;
  };
  function bind(root, obj, key, conv = (v) => v, after) {
    const i = $(`[data-k="${key}"]`, root);
    if (!i) return;
    i.addEventListener(i.type === "checkbox" ? "change" : "input", () => {
      obj[key] = conv(i.type === "checkbox" ? i.checked : i.value);
      markDirty(); draw(); after?.();
    });
  }
  function scheduleBox(r) {
    const s = r.schedule || {};
    const w = h(`<div class="stack"><div class="row"><label>Ativa de<input type="time" data-s="start" value="${s.start || ""}"></label><label>até<input type="time" data-s="end" value="${s.end || ""}"></label></div>
      <div class="checks ce-days">${DAYS.map((d, i) => `<label class="inline"><input type="checkbox" data-d="${i}" ${!s.days || s.days.includes(i) ? "checked" : ""}>${d}</label>`).join("")}</div>
      <small class="muted">Sem horário e com todos os dias marcados, a regra vale sempre. Faixa que passa da meia-noite (ex.: 22:00 às 06:00) é aceita.</small></div>`);
    w.addEventListener("input", () => {
      const start = $("[data-s=start]", w).value, end = $("[data-s=end]", w).value;
      const days = $$("[data-d]", w).filter((i) => i.checked).map((i) => +i.dataset.d);
      const sch = {};
      if (start && end) { sch.start = start; sch.end = end; }
      if (days.length && days.length < 7) sch.days = days;
      r.schedule = Object.keys(sch).length ? sch : null;
      markDirty();
    });
    return w;
  }
  function sensBox(r) {
    const cur = r.min_confidence == null ? "padrao" : (Object.entries(SENS).find(([k, v]) => r.sensitivity === k && v === r.min_confidence)?.[0] || "custom");
    const w = h(`<div class="stack"><label>Sensibilidade<select data-x="sens">
        <option value="padrao" ${cur === "padrao" ? "selected" : ""}>Usar a confiança geral da câmera (${cfg.confidence})</option>
        ${Object.entries(SENS_NAMES).map(([k, v]) => `<option value="${k}" ${cur === k ? "selected" : ""}>${v} — confiança ${SENS[k]}</option>`).join("")}
        <option value="custom" ${cur === "custom" ? "selected" : ""}>Personalizada…</option></select></label>
      <label class="${cur === "custom" ? "" : "hidden"}" data-x="customwrap">Confiança mínima da regra (0,10 a 0,95)<input type="number" step="0.05" min="0.1" max="0.95" data-x="custom" value="${r.min_confidence ?? cfg.confidence}"></label>
      <small class="muted">A regra só dispara com objetos detectados acima desta confiança. Ela não pode ficar abaixo da confiança geral da câmera (${cfg.confidence}), que já filtra a detecção.</small></div>`);
    const sel = $("[data-x=sens]", w), wrap = $("[data-x=customwrap]", w), cin = $("[data-x=custom]", w);
    sel.addEventListener("change", () => {
      const v = sel.value;
      wrap.classList.toggle("hidden", v !== "custom");
      if (v === "padrao") { r.min_confidence = null; r.sensitivity = null; }
      else if (v === "custom") { r.min_confidence = num(cin.value, 0.5); r.sensitivity = null; }
      else { r.min_confidence = SENS[v]; r.sensitivity = v; }
      markDirty();
    });
    cin.addEventListener("input", () => { r.min_confidence = Math.min(0.95, Math.max(0.1, num(cin.value, 0.5))); r.sensitivity = null; markDirty(); });
    return w;
  }
  function ruleForm(x) {
    const { kind, r } = x;
    const isZone = kind === "zona";
    const f = h(`<div class="card rule selected stack">
      <div class="row"><label>Nome da regra<input data-k="name" maxlength="60" value="${esc(r.name)}"></label>
        <label class="inline ce-onoff"><input type="checkbox" data-k="enabled" ${r.enabled !== false ? "checked" : ""}> Ativa</label></div>
      <div class="muted ce-meta">Câmera: <b>${esc(cam.name)}</b> · ${isZone ? "Área" : "Linha"} com ${isZone ? r.points.length + " pontos" : "2 pontos"}</div>
      ${isZone ? `<label>Tipo de regra<select data-k="mode">${Object.entries(ZONE_TYPES).map(([k, v]) => `<option value="${k}" ${r.mode === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <div class="row"><label data-w="dwell" class="${r.mode === "permanencia" ? "" : "hidden"}">Segundos de permanência<input type="number" min="1" max="86400" data-k="dwell_seconds" value="${r.dwell_seconds ?? 10}"></label>
        <label data-w="max">${r.mode === "lotacao" ? "Lotação máxima" : "Lotação máxima (0 = sem limite)"}<input type="number" min="${r.mode === "lotacao" ? 1 : 0}" max="999" data-k="max_objects" value="${r.max_objects ?? 0}"></label></div>`
      : `<label>Sentido considerado<select data-k="direction">
          <option value="ambos" ${r.direction === "ambos" ? "selected" : ""}>Ambos</option><option value="entrada" ${r.direction === "entrada" ? "selected" : ""}>Só entrada (sentido da seta)</option>
          <option value="saida" ${r.direction === "saida" ? "selected" : ""}>Só saída</option></select></label>
        <div class="row"><label class="inline"><input type="checkbox" data-k="count" ${r.count ? "checked" : ""}> Contar fluxo</label>
        <label class="inline"><input type="checkbox" data-k="alert" ${r.alert ? "checked" : ""}> Gerar alerta ao cruzar</label></div>`}
      <div><div class="muted">Detectar</div><div data-w="cls"></div></div>
      <div data-w="sens"></div>
      <div><div class="muted">Horário e dias</div><div data-w="sch"></div></div>
      <div class="stack"><div class="muted">Ações ao disparar</div>
        <label>Prioridade do alerta<select data-k="priority">${Object.entries(PRIO).map(([k, v]) => `<option value="${k}" ${(r.priority || "") === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label class="inline"><input type="checkbox" data-k="popup" ${r.popup !== false ? "checked" : ""}> Exibir pop-up nas estações</label>
        <small class="muted">Todo disparo é registrado em Eventos com foto, para consulta e gravação. Sem pop-up, o evento continua registrado, só não interrompe o operador.</small></div>
      <div class="row ce-actions"><button class="auto" data-a="dup">Duplicar</button><button class="auto" data-a="copy">Copiar para outras câmeras…</button>
        ${isZone ? "" : '<button class="auto" data-a="inv">Inverter sentido</button>'}<button class="danger auto" data-a="del">Excluir</button></div></div>`);
    bind(f, r, "name", (v) => v, () => renderSideListOnly());
    bind(f, r, "enabled", Boolean, () => renderSideListOnly());
    bind(f, r, "priority", (v) => v || null);
    bind(f, r, "popup", Boolean);
    if (isZone) {
      bind(f, r, "mode", (v) => v, () => touch());
      bind(f, r, "dwell_seconds", (v) => Math.max(1, Math.round(num(v, 10))));
      bind(f, r, "max_objects", (v) => Math.max(0, Math.round(num(v, 0))));
    } else { bind(f, r, "direction"); bind(f, r, "count", Boolean); bind(f, r, "alert", Boolean); }
    $("[data-w=cls]", f).append(clsChecks(r.classes || [], (v) => { r.classes = v; markDirty(); }));
    $("[data-w=sens]", f).append(sensBox(r));
    $("[data-w=sch]", f).append(scheduleBox(r));
    $("[data-a=dup]", f).addEventListener("click", duplicateSelected);
    $("[data-a=del]", f).addEventListener("click", async () => { if (await ask(`Excluir a regra "${r.name}"? (vale ao salvar)`)) removeSelected(); });
    $("[data-a=inv]", f)?.addEventListener("click", () => { [r.a, r.b] = [r.b, r.a]; touch(); });
    $("[data-a=copy]", f).addEventListener("click", () => {
      if (dirty()) { toast("Salve a câmera antes de copiar as regras."); return; }
      copyModal(cam.id, [r.id]);
    });
    return f;
  }
  function renderSideListOnly() {
    const list = $("#ce-rlist", el);
    if (list) fillRuleList(list);
    draw();
  }
  function fillRuleList(box) {
    box.innerHTML = "";
    const kind = cat === "linhas" ? "linha" : "zona";
    const items = allRules().filter((x) => x.kind === kind);
    if (!items.length) { box.append(h(`<p class="muted" style="margin:0;font-size:13px">Nenhuma ${kind === "zona" ? "área" : "linha"} nesta câmera. Use o botão acima do vídeo para desenhar.</p>`)); return; }
    for (const x of items) {
      const b = h(`<button class="ce-rl ${x.r.id === selId ? "on" : ""} ${x.r.enabled === false ? "off" : ""}"><strong>${esc(x.r.name)}</strong>
        <small>${kind === "zona" ? ZONE_SHORT[x.r.mode] : "Linha"} · ${esc(scheduleText(x.r.schedule))}${x.r.enabled === false ? " · desligada" : ""}${live.counts[x.r.id] != null && x.r.enabled !== false ? ` · ${live.counts[x.r.id]} dentro` : ""}</small></button>`);
      b.addEventListener("click", () => { selId = x.r.id; renderSide(); draw(); });
      box.append(b);
    }
  }
  function lockCard(c) {
    return h(`<div class="card ce-lock"><h3>🔒 ${esc(c.label)}</h3><p class="muted">Este recurso depende do módulo <b>${esc(c.mod)}</b>, que não está licenciado para esta câmera (ou para a empresa dela). As regras já cadastradas ficam guardadas, mas só voltam a funcionar com a licença.</p>
      ${can("license.view") ? `<button class="auto" id="go-lic">Ver licenciamento</button>` : ""}</div>`);
  }
  function renderSide() {
    const side = $("#ce-side", el);
    side.innerHTML = "";
    if (!cam) return;
    const c = CATS.find((x) => x.id === cat);
    if (!licensed(c.mod)) {
      side.append(lockCard(c));
      $("#go-lic", side)?.addEventListener("click", () => openModule("licenciamento"));
      return;
    }
    if (cat === "cercas" || cat === "linhas") {
      const head = h(`<div class="card stack"><h3>${cat === "cercas" ? "Áreas desta câmera" : "Linhas desta câmera"}</h3><div id="ce-rlist" class="ce-rlist"></div></div>`);
      fillRuleList($("#ce-rlist", head));
      side.append(head);
      const sel = selId && findRule(selId);
      const want = cat === "cercas" ? "zona" : "linha";
      if (sel && sel.kind === want) side.append(ruleForm(sel));
    } else if (cat === "placas") side.append(...lprCards());
    else if (cat === "rostos") side.append(faceCard());
    else side.append(generalCard());
  }
  function generalCard() {
    const g = h(`<div class="card stack"><h3>Detecção geral</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.enabled ? "checked" : ""}> Analíticos ligados nesta câmera</label>
      <div class="row"><label>Análises por segundo<input type="number" min="1" max="15" data-k="fps" value="${cfg.fps}"></label>
      <label>Confiança geral mínima<input type="number" min="0.1" max="0.95" step="0.05" data-k="confidence" value="${cfg.confidence}"></label></div>
      <label title="Quando a IA do servidor chega no limite, as câmeras de prioridade alta continuam no ritmo pedido e as de prioridade baixa cedem primeiro">Prioridade quando a IA estiver no limite<select data-k="prioridade">
        ${[["alta", "Alta: portaria, perímetro, áreas críticas"], ["normal", "Normal"], ["baixa", "Baixa: áreas internas, pouco movimento"]].map(([v, t]) => `<option value="${v}" ${(cfg.prioridade || "normal") === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <div><div class="muted">Tipos de objeto detectados</div><div id="gcls"></div></div>
      <p class="muted" style="font-size:12px;margin:0">Cada regra tem a sua própria sensibilidade e seus tipos de objeto, dentro do que for detectado aqui.</p></div>`);
    bind(g, cfg, "enabled", Boolean); bind(g, cfg, "fps", (v) => Math.min(15, Math.max(1, Math.round(num(v, 5))))); bind(g, cfg, "confidence", (v) => num(v, 0.45)); bind(g, cfg, "prioridade");
    $("#gcls", g).append(clsChecks(cfg.classes, (v) => { cfg.classes = v; markDirty(); }));
    return g;
  }
  function enableParent(card) {
    $('[data-k="enabled"]', card).addEventListener("change", (e) => {
      if (e.target.checked && !cfg.enabled) { cfg.enabled = true; toast("Analíticos desta câmera ligados. Clique em Salvar para aplicar."); markDirty(); }
    });
  }
  function lprCards() {
    const lpr = h(`<div class="card stack"><h3>Leitura de placas (LPR)</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.lpr.enabled ? "checked" : ""}> Ler placas</label>
      <label>Onde procurar as placas<select data-k="mode"><option value="veiculos" ${cfg.lpr.mode === "veiculos" ? "selected" : ""}>Nos veículos detectados (câmera de visão geral)</option>
        <option value="quadro_inteiro" ${cfg.lpr.mode === "quadro_inteiro" ? "selected" : ""}>Na área de leitura / imagem inteira (portaria, câmera dedicada)</option></select></label>
      <label>Confiança mínima (0,6 recomendado)<input type="number" step="0.05" min="0.3" max="1" data-k="min_confidence" value="${cfg.lpr.min_confidence}"></label>
      <label>Leituras por segundo, no máximo (0 = acompanha a detecção)<input type="number" step="0.5" min="0" max="30" data-k="fps" value="${cfg.lpr.fps ?? 2}"></label>
      <label>Sentido desta câmera (entradas e saídas)<select data-k="direction"><option value="ambos" ${(cfg.lpr.direction || "ambos") === "ambos" ? "selected" : ""}>Ambos / não se aplica</option>
        <option value="entrada" ${cfg.lpr.direction === "entrada" ? "selected" : ""}>Entrada</option><option value="saida" ${cfg.lpr.direction === "saida" ? "selected" : ""}>Saída</option></select></label>
      <div class="row">${cfg.lpr.roi ? '<button class="auto" id="lpr-roi-del">Usar imagem inteira</button>' : ""}<button class="auto primary" id="lpr-test">Testar leitura agora</button></div>
      <p class="muted" style="font-size:12px;margin:0">As placas são lidas no <b>fluxo principal</b> (alta resolução). A placa precisa de ~100 px de largura. A área de leitura (ex.: faixa do portão) deixa a leitura mais precisa e leve: use o botão acima do vídeo.</p></div>`);
    bind(lpr, cfg.lpr, "enabled", Boolean); bind(lpr, cfg.lpr, "mode"); bind(lpr, cfg.lpr, "min_confidence", (v) => num(v, 0.6)); bind(lpr, cfg.lpr, "fps", (v) => Math.min(30, Math.max(0, num(v, 2)))); bind(lpr, cfg.lpr, "direction");
    enableParent(lpr);
    $("#lpr-roi-del", lpr)?.addEventListener("click", () => { cfg.lpr.roi = null; touch(); renderTools(); });
    $("#lpr-test", lpr).addEventListener("click", (e) => lprTest(e.target));
    return [lpr];
  }
  function faceCard() {
    const f = cfg.face;
    const face = h(`<div class="card stack"><h3>Reconhecimento facial</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${f.enabled ? "checked" : ""}> Reconhecer rostos nesta câmera</label>
      <label>Onde procurar rostos<select data-k="mode"><option value="pessoas" ${f.mode !== "direto" ? "selected" : ""}>Nas pessoas detectadas (visão geral; mais leve)</option>
        <option value="direto" ${f.mode === "direto" ? "selected" : ""}>Na imagem inteira (portaria, controle de acesso)</option></select></label>
      <div class="row"><label>Análises por segundo<input type="number" step="0.5" min="0.5" max="15" data-k="fps" value="${f.fps ?? ""}" placeholder="padrão do servidor"></label>
        <label>Rosto mínimo (px)<input type="number" min="24" max="400" data-k="min_face_px" value="${f.min_face_px ?? ""}" placeholder="padrão"></label></div>
      <label>Limiar próprio desta câmera (vazio = limiar calibrado do modelo)<input type="number" step="0.01" min="0.2" max="0.95" data-k="threshold" value="${f.threshold ?? ""}"></label>
      <fieldset class="fc-colls" id="face-colls"><legend>Coleções comparadas (nenhuma = as coleções que incluem esta câmera, ou todo o cadastro ativo)</legend><small class="muted">carregando…</small></fieldset>
      <label class="inline"><input type="checkbox" data-k="capture" ${f.capture !== false ? "checked" : ""}> Guardar a foto de todo rosto que passar (aba Capturas)</label>
      <label class="inline"><input type="checkbox" data-k="hd" ${f.hd !== false ? "checked" : ""}> Usar o fluxo principal, em alta resolução (rosto maior; usa mais processador)</label>
      <label class="inline"><input type="checkbox" data-k="alert_unknown" ${f.alert_unknown ? "checked" : ""}> Registrar ocorrência de rosto sem correspondência</label>
      <p class="muted" style="font-size:12px;margin:0">Correspondências são candidatas e passam por revisão humana. Ligar exige finalidade e base legal registradas (Reconhecimento Facial → LGPD) e câmera disponível na licença. A gravação não depende da análise facial.</p></div>`);
    const opt = (v) => (v === "" || v == null ? undefined : Number(v));
    bind(face, f, "enabled", Boolean); bind(face, f, "mode"); bind(face, f, "fps", opt); bind(face, f, "min_face_px", opt);
    bind(face, f, "threshold", opt); bind(face, f, "alert_unknown", Boolean);
    bind(face, f, "capture", Boolean); bind(face, f, "hd", Boolean);
    enableParent(face);
    const box = $("#face-colls", face);
    if (!can("face.database")) box.remove();
    else {
      api("/api/face/collections").then((cols) => {
        const sel = new Set(f.collections || []);
        $("small", box).remove();
        if (!cols.length) box.append(h(`<small class="muted">Nenhuma coleção criada.</small>`));
        for (const c of cols) {
          const l = h(`<label class="inline"><input type="checkbox" value="${c.id}" ${sel.has(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`);
          $("input", l).addEventListener("change", () => { f.collections = $$("input:checked", box).map((x) => Number(x.value)); markDirty(); });
          box.append(l);
        }
      }).catch(() => box.remove());
    }
    return face;
  }
  async function lprTest(btn) {
    if (dirty()) { try { await save(true); } catch { return; } }
    btn.disabled = true; const label = btn.textContent; btn.textContent = "Lendo…";
    try {
      const r = await api(`/api/cameras/${cam.id}/lpr/test`, { method: "POST" });
      const rows = r.plates.map((p) => `<tr><td><b class="plate-text">${esc(p.text)}</b></td><td>${Math.round(p.confidence * 100)}%</td>
        <td>${p.valid_br ? "sim" : "não"}</td><td>${p.width_px} px</td><td>${p.accepted ? '<span class="badge ok">seria registrada</span>' : '<span class="badge warn">ignorada</span>'}</td></tr>`).join("");
      openModal(`<h3>Teste de leitura de placas: ${esc(cam.name)}</h3>
        <p class="muted">Imagem do fluxo ${esc(r.source)} (${r.resolution[0]}×${r.resolution[1]}), lida em ${r.ms} ms${r.roi ? ", só na área de leitura" : ""}.</p>
        ${r.note ? `<p class="warn-text">${esc(r.note)}</p>` : ""}
        ${r.image ? `<img src="${r.image}" alt="Imagem analisada" style="width:100%;border-radius:6px;margin:6px 0">` : ""}
        ${r.plates.length ? `<table><thead><tr><th>Placa</th><th>Confiança</th><th>Padrão BR</th><th>Largura</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : ""}
        ${r.tips.map((t) => `<p class="muted" style="margin:6px 0">• ${esc(t)}</p>`).join("")}
        <div class="row" style="justify-content:flex-end"><button class="modal-close auto">Fechar</button></div>`);
    } catch (e) { showError(e); } finally { btn.disabled = false; btn.textContent = label; }
  }

  // ------------------------------------------------------------------ salvar, descartar, sincronizar
  async function save(quiet) {
    try {
      const saved = await api(`/api/cameras/${cam.id}/analytics`, { method: "PUT", body: cfg });
      const c = state.cameras.find((x) => x.id === cam.id);
      c.analytics = saved; cam = c;
      if (selId && !(saved.zones.concat(saved.lines)).some((r) => r.id === selId)) selId = null;
      adopt(saved); renderList(); loadRules();
      $("#ce-conflict", el).classList.add("hidden");
      if (!quiet) toast("Regras salvas e aplicadas em todas as estações");
    } catch (e) {
      showError(e);
      if (/outra pessoa/.test(e.message)) showConflict("Outra pessoa alterou esta câmera enquanto você editava.");
      throw e;
    }
  }
  $("#save", el).addEventListener("click", () => save().catch(() => {}));
  $("#ce-discard", el).addEventListener("click", async () => {
    if (!dirty()) return;
    if (!await ask("Descartar as alterações não salvas desta câmera?")) return;
    cfg = structuredClone(cfgBase()); savedJson = JSON.stringify(cfg);
    if (selId && !findRule(selId)) selId = null;
    tool = null; draft = null; markDirty(); renderTools(); renderSide(); draw();
  });
  function showConflict(msg) {
    const b = $("#ce-conflict", el);
    b.innerHTML = `<span>${esc(msg)}</span> <button class="auto" id="ce-reload">Recarregar (descarta as suas alterações)</button>`;
    b.classList.remove("hidden");
    $("#ce-reload", b).addEventListener("click", async () => { await loadCameras(); cam = state.cameras.find((c) => c.id === cam.id); adopt(cam.analytics); b.classList.add("hidden"); renderList(); });
  }
  const onRemote = async (ev) => {
    const d = ev.detail;
    try { await loadCameras(); } catch { return; }
    if (!cam) return;
    const fresh = state.cameras.find((c) => c.id === cam.id);
    renderList(); loadRules();
    if (d.camera_id !== cam.id || !fresh) return;
    if ((fresh.analytics.rev || 0) === (cam.analytics.rev || 0) && JSON.stringify(fresh.analytics) === JSON.stringify(cam.analytics)) return;   // foi esta estação
    if (!dirty()) { cam = fresh; adopt(fresh.analytics); toast(`Regras de ${cam.name} atualizadas${d.by ? ` por ${d.by}` : ""}`); }
    else showConflict(`As regras desta câmera foram alteradas${d.by ? ` por ${d.by}` : ""} em outra estação.`);
  };
  document.addEventListener("vms-analytics", onRemote);
  const beforeUnload = (e) => { if (dirty()) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", beforeUnload);

  // ------------------------------------------------------------------ exportar e importar
  $("#ce-export", el).addEventListener("click", () => {
    const q = new URLSearchParams({ camera_id: cam.id });
    if (state.company) q.set("empresa", state.company);
    const a = h(`<a href="/api/cercas/exportar?${q}" download></a>`);
    document.body.append(a); a.click(); a.remove();
  });
  $("#ce-import", el).addEventListener("click", () => { if (dirty()) { toast("Salve ou descarte as alterações antes de importar."); return; } $("#ce-file", el).click(); });
  $("#ce-file", el).addEventListener("change", async (e) => {
    const f = e.target.files[0]; e.target.value = "";
    if (!f) return;
    let doc;
    try { doc = JSON.parse(await f.text()); } catch { toast("O arquivo não é um JSON válido", "alta"); return; }
    if (doc?.formato !== "vision-ia-regras") { toast("Este arquivo não é uma exportação de regras do Vision IA", "alta"); return; }
    const z = doc.regras?.zonas?.length || 0, l = doc.regras?.linhas?.length || 0;
    const body = openModal(`<h3>Importar regras para ${esc(cam.name)}</h3>
      <p>O arquivo tem <b>${z}</b> área(s) e <b>${l}</b> linha(s) (origem: ${esc(doc.camera || "—")}). Tudo é conferido pelo servidor antes de valer.</p>
      <label class="inline"><input type="radio" name="modo" value="adicionar" checked> Acrescentar às regras atuais</label>
      <label class="inline"><input type="radio" name="modo" value="substituir"> Substituir todas as regras desta câmera</label>
      <div class="row" style="justify-content:flex-end;margin-top:10px"><button class="modal-close auto">Cancelar</button><button class="primary auto" id="imp-ok">Importar</button></div>`);
    $("#imp-ok", body).addEventListener("click", async () => {
      try {
        const r = await api("/api/cercas/importar", { method: "POST", body: { camera_id: cam.id, documento: doc, modo: $("[name=modo]:checked", body).value } });
        closeModal(); await loadCameras(); cam = state.cameras.find((c) => c.id === cam.id); adopt(cam.analytics);
        renderList(); loadRules(); toast(`${r.importadas} regra(s) importada(s)`);
      } catch (err) { showError(err); }
    });
  });

  // ------------------------------------------------------------------ copiar para outras câmeras
  function copyModal(fromId, ruleIds) {
    const others = state.cameras.filter((c) => c.id !== fromId);
    const body = openModal(`<h3>Copiar regras para outras câmeras</h3>
      <p class="muted" style="margin-top:0">${ruleIds.length} regra(s) de <b>${esc(camName(fromId))}</b>. As coordenadas são relativas à imagem; confira o enquadramento em cada câmera depois.</p>
      <input type="search" id="cp-q" placeholder="Buscar câmera…">
      <label class="inline"><input type="checkbox" id="cp-all"> Marcar todas as exibidas</label>
      <div class="ce-cplist" id="cp-list"></div>
      <label class="inline"><input type="checkbox" id="cp-replace"> Substituir as regras que a câmera já tem (senão, acrescenta)</label>
      <label class="inline"><input type="checkbox" id="cp-on"> Ligar os analíticos nas câmeras de destino</label>
      <div class="row" style="justify-content:flex-end;margin-top:10px"><button class="modal-close auto">Cancelar</button><button class="primary auto" id="cp-ok">Copiar</button></div>`);
    const chosen = new Set();
    const paint = () => {
      const q = $("#cp-q", body).value.trim().toLowerCase();
      const box = $("#cp-list", body); box.innerHTML = "";
      for (const c of others.filter((x) => !q || `${x.name} ${x.group_name || ""}`.toLowerCase().includes(q))) {
        const l = h(`<label class="inline"><input type="checkbox" ${chosen.has(c.id) ? "checked" : ""}> ${esc(c.name)} <small class="muted">${esc(c.group_name || "")} · ${c.analytics.enabled ? "analíticos ligados" : "analíticos desligados"}</small></label>`);
        $("input", l).addEventListener("change", (e) => (e.target.checked ? chosen.add(c.id) : chosen.delete(c.id)));
        box.append(l);
      }
    };
    $("#cp-q", body).addEventListener("input", paint);
    $("#cp-all", body).addEventListener("change", (e) => {
      const q = $("#cp-q", body).value.trim().toLowerCase();
      for (const c of others.filter((x) => !q || `${x.name} ${x.group_name || ""}`.toLowerCase().includes(q))) e.target.checked ? chosen.add(c.id) : chosen.delete(c.id);
      paint();
    });
    paint();
    $("#cp-ok", body).addEventListener("click", async () => {
      if (!chosen.size) { toast("Escolha pelo menos uma câmera de destino"); return; }
      try {
        const r = await api("/api/cercas/copiar", { method: "POST", body: { camera_id: fromId, rule_ids: ruleIds, targets: [...chosen], replace: $("#cp-replace", body).checked, enable_analytics: $("#cp-on", body).checked } });
        await loadCameras(); cam = state.cameras.find((c) => c.id === cam?.id) || cam; renderList(); loadRules();
        const off = r.copiadas.filter((x) => !x.analiticos_ligados).length;
        closeModal();
        toast(`Copiadas para ${r.copiadas.length} câmera(s)${r.falhas.length ? `; ${r.falhas.length} falhou: ${r.falhas[0].motivo}` : ""}${off ? `. ${off} destino(s) estão com analíticos desligados` : ""}`, r.falhas.length ? "alta" : "baixa");
      } catch (err) { showError(err); }
    });
  }

  // ------------------------------------------------------------------ parte de baixo: regras ativas e histórico
  $$(".ce-btabs button", el).forEach((b) => b.addEventListener("click", () => {
    bottom = b.dataset.b;
    $$(".ce-btabs button", el).forEach((x) => x.classList.toggle("on", x === b));
    renderBottom();
  }));
  function renderBottom() { if (bottom === "regras") loadRules(); else loadHistory(true); }

  let rulesSeq = 0, histSeq = 0;      // respostas fora de ordem (filtro novo, resposta velha) são descartadas
  async function loadRules() {
    if (bottom !== "regras") return;
    const seq = ++rulesSeq;
    const q = new URLSearchParams();
    if (rf.scope === "cam" && cam) q.set("camera_id", cam.id);
    for (const k of ["q", "tipo", "estado"]) if (rf[k]) q.set(k, rf[k]);
    let rows;
    try { rows = await api(`/api/cercas/regras?${q}`); } catch (e) { rows = []; }
    if (seq !== rulesSeq || bottom !== "regras") return;
    rulesRows = rows;
    picked = new Set([...picked].filter((k) => rulesRows.some((r) => `${r.camera_id}:${r.id}` === k)));
    paintRules();
  }
  const ruleKey = (r) => `${r.camera_id}:${r.id}`;
  function flowText(r) {
    if (r.kind === "zona") return `${r.events_24h} alerta(s)${r.inside_now != null && r.active ? ` · ${r.inside_now} dentro agora` : ""}`;
    const f = r.flow_24h || {};
    return `${f.entrada || 0} entradas · ${f.saida || 0} saídas${r.events_24h ? ` · ${r.events_24h} alerta(s)` : ""}`;
  }
  function paintRules() {
    const box = $("#ce-bottom", el);
    box.innerHTML = `<div class="ce-filters">
        <select id="rf-scope"><option value="all" ${rf.scope === "all" ? "selected" : ""}>Todas as câmeras</option><option value="cam" ${rf.scope === "cam" ? "selected" : ""}>Só a câmera aberta</option></select>
        <input type="search" id="rf-q" placeholder="Buscar regra ou câmera…" value="${esc(rf.q)}">
        <select id="rf-tipo"><option value="">Todos os tipos</option><option value="zona">Áreas</option>${Object.entries(ZONE_SHORT).filter(([k]) => k !== "linha").map(([k, v]) => `<option value="${k}" ${rf.tipo === k ? "selected" : ""}>${v}</option>`).join("")}<option value="linha" ${rf.tipo === "linha" ? "selected" : ""}>Linhas</option></select>
        <select id="rf-estado"><option value="">Ativas e inativas</option><option value="ativas" ${rf.estado === "ativas" ? "selected" : ""}>Só ativas</option><option value="inativas" ${rf.estado === "inativas" ? "selected" : ""}>Só inativas</option></select>
        <span class="grow"></span>
        <span class="muted" id="rf-sel">${picked.size ? `${picked.size} selecionada(s)` : ""}</span>
        <button class="auto" data-bt="ligar" ${picked.size ? "" : "disabled"}>Ligar</button><button class="auto" data-bt="desligar" ${picked.size ? "" : "disabled"}>Desligar</button>
        <button class="auto" data-bt="copiar" ${picked.size ? "" : "disabled"}>Copiar para…</button><button class="auto danger" data-bt="excluir" ${picked.size ? "" : "disabled"}>Excluir</button></div>
      <div class="table-wrap"><table class="ce-table"><thead><tr><th><input type="checkbox" id="rf-all" aria-label="Selecionar todas"></th><th>Regra</th><th>Câmera</th><th>Tipo</th><th>Horário</th><th>Últimas 24 h</th><th>Último disparo</th><th>Ativa</th><th></th></tr></thead><tbody></tbody></table></div>
      ${rulesRows.length ? "" : `<p class="muted" style="padding:8px">Nenhuma regra encontrada${rf.q || rf.tipo || rf.estado ? " com estes filtros" : ". Desenhe uma área ou linha no vídeo e salve"}.</p>`}`;
    const tb = $("tbody", box);
    for (const r of rulesRows) {
      const tr = h(`<tr class="${r.active ? "" : "off"}"><td><input type="checkbox" ${picked.has(ruleKey(r)) ? "checked" : ""} aria-label="Selecionar ${esc(r.name)}"></td>
        <td><strong>${esc(r.name)}</strong>${r.min_confidence ? ` <small class="muted">conf. ${r.min_confidence}</small>` : ""}</td>
        <td>${esc(r.camera)}<small class="muted"> · ${esc(r.grupo)}</small>${r.camera_enabled ? "" : ' <span class="badge warn" title="Os analíticos desta câmera estão desligados">câmera desligada</span>'}</td>
        <td>${esc(r.kind === "linha" ? "Linha" : ZONE_SHORT[r.type] || r.type)}</td><td>${esc(scheduleText(r.schedule))}</td>
        <td>${esc(flowText(r))}</td><td>${r.last_ts ? esc(fmtTime(r.last_ts)) : "—"}</td>
        <td><label class="switch"><input type="checkbox" ${r.enabled ? "checked" : ""} aria-label="Ativar ${esc(r.name)}"><span></span></label></td>
        <td class="ce-rowact"><button class="auto" data-a="ed">Editar</button><button class="auto" data-a="dp">Duplicar</button></td></tr>`);
      $("[type=checkbox]", tr).addEventListener("change", (e) => { e.target.checked ? picked.add(ruleKey(r)) : picked.delete(ruleKey(r)); paintRules(); });
      $(".switch input", tr).addEventListener("change", (e) => batchOp(e.target.checked ? "ligar" : "desligar", [r]));
      $("[data-a=ed]", tr).addEventListener("click", () => { selectCam(r.camera_id, r.id, r.kind === "linha" ? "linhas" : "cercas"); window.scrollTo?.({ top: 0, behavior: "smooth" }); });
      $("[data-a=dp]", tr).addEventListener("click", () => dupRow(r));
      tb.append(tr);
    }
    $("#rf-all", box).checked = rulesRows.length > 0 && picked.size === rulesRows.length;
    $("#rf-all", box).addEventListener("change", (e) => { picked = e.target.checked ? new Set(rulesRows.map(ruleKey)) : new Set(); paintRules(); });
    for (const [id, key] of [["rf-scope", "scope"], ["rf-tipo", "tipo"], ["rf-estado", "estado"]]) $(`#${id}`, box).addEventListener("change", (e) => { rf[key] = e.target.value; loadRules(); });
    let t = null;
    $("#rf-q", box).addEventListener("input", (e) => { rf.q = e.target.value; clearTimeout(t); t = setTimeout(loadRules, 300); });
    $$("[data-bt]", box).forEach((b) => b.addEventListener("click", () => {
      const sel = rulesRows.filter((r) => picked.has(ruleKey(r)));
      if (b.dataset.bt === "copiar") {
        if (new Set(sel.map((r) => r.camera_id)).size !== 1) { toast("Para copiar, selecione regras de uma única câmera."); return; }
        if (cam && sel[0].camera_id === cam.id && dirty()) { toast("Salve a câmera aberta antes de copiar."); return; }
        copyModal(sel[0].camera_id, sel.map((r) => r.id));
      } else batchOp(b.dataset.bt, sel);
    }));
  }
  async function batchOp(action, rows) {
    if (cam && dirty() && rows.some((r) => r.camera_id === cam.id)) { toast("Salve ou descarte as alterações da câmera aberta antes."); loadRules(); return; }
    if (action === "excluir" && !await ask(`Excluir ${rows.length} regra(s)? Esta ação não pode ser desfeita.`)) return;
    try {
      const r = await api("/api/cercas/lote", { method: "POST", body: { action, items: rows.map((x) => ({ camera_id: x.camera_id, id: x.id })) } });
      await loadCameras();
      if (cam) { cam = state.cameras.find((c) => c.id === cam.id) || cam; adopt(cam.analytics); if (selId && !findRule(selId)) selId = null; }
      picked = new Set(); renderList(); loadRules();
      toast(`${r.alteradas} regra(s) alterada(s)${r.puladas.length ? `; ${r.puladas.length} câmera(s) puladas: ${r.puladas[0].motivo}` : ""}`, r.puladas.length ? "alta" : "baixa");
    } catch (e) { showError(e); loadRules(); }
  }
  async function dupRow(r) {
    if (cam && dirty() && r.camera_id === cam.id) { toast("Salve ou descarte as alterações da câmera aberta antes."); return; }
    try {
      await api("/api/cercas/copiar", { method: "POST", body: { camera_id: r.camera_id, rule_ids: [r.id], targets: [r.camera_id] } });
      await loadCameras();
      if (cam) { cam = state.cameras.find((c) => c.id === cam.id) || cam; adopt(cam.analytics); }
      renderList(); loadRules(); toast("Regra duplicada");
    } catch (e) { showError(e); }
  }

  async function loadHistory(reset) {
    if (bottom !== "historico") return;
    const seq = ++histSeq;
    if (reset) histState = { items: [], total: 0 };
    const q = new URLSearchParams({ limit: 30, offset: histState.items.length, since: Date.now() / 1000 - hf.dias * 86400 });
    if (hf.scope === "cam" && cam) q.set("camera_id", cam.id);
    if (hf.regra) q.set("regra", hf.regra);
    if (hf.tipo) q.set("tipo", hf.tipo);
    try {
      const r = await api(`/api/cercas/historico?${q}`);
      if (seq !== histSeq || bottom !== "historico") return;
      histState.items = histState.items.concat(r.items); histState.total = r.total;
    } catch (e) { showError(e); }
    paintHistory();
  }
  function paintHistory() {
    const box = $("#ce-bottom", el);
    const rules = cam && hf.scope === "cam" ? allRules() : [];
    box.innerHTML = `<div class="ce-filters">
        <select id="hf-scope"><option value="cam" ${hf.scope === "cam" ? "selected" : ""}>Câmera aberta</option><option value="all" ${hf.scope === "all" ? "selected" : ""}>Todas as câmeras</option></select>
        <select id="hf-regra" ${hf.scope === "cam" ? "" : "disabled"}><option value="">Todas as regras</option>${rules.map((x) => `<option value="${esc(x.r.id)}" ${hf.regra === x.r.id ? "selected" : ""}>${esc(x.r.name)}</option>`).join("")}</select>
        <select id="hf-tipo"><option value="">Todos os tipos</option>${Object.entries(HIST_TYPES).map(([k, v]) => `<option value="${k}" ${hf.tipo === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <select id="hf-dias">${[[1, "Últimas 24 h"], [7, "Últimos 7 dias"], [30, "Últimos 30 dias"]].map(([d, l]) => `<option value="${d}" ${hf.dias === d ? "selected" : ""}>${l}</option>`).join("")}</select>
        <span class="grow"></span><span class="muted">${histState.total} disparo(s)</span></div>
      <div class="table-wrap"><table class="ce-table"><thead><tr><th>Foto</th><th>Quando</th><th>Regra</th><th>Câmera</th><th>O que aconteceu</th><th>Prioridade</th><th></th></tr></thead><tbody></tbody></table></div>
      ${histState.items.length ? "" : '<p class="muted" style="padding:8px">Nenhum disparo no período. Os registros aparecem aqui quando uma regra dispara de verdade.</p>'}
      ${histState.items.length < histState.total ? '<div style="text-align:center;padding:8px"><button class="auto" id="hf-more">Carregar mais</button></div>' : ""}`;
    const tb = $("tbody", box);
    for (const ev of histState.items) {
      const tr = h(`<tr><td>${ev.snapshot ? `<img class="ce-thumb" src="/media/snapshots/${esc(ev.snapshot)}" loading="lazy" alt="Foto do disparo">` : '<span class="muted">sem foto</span>'}</td>
        <td>${esc(fmtTime(ev.ts))}</td><td>${esc(ev.rule_name || "—")}</td><td>${esc(camName(ev.camera_id))}</td><td>${esc(ev.title)}</td>
        <td><span class="badge ${ev.priority === "alta" ? "danger" : ev.priority === "media" ? "warn" : "ok"}">${esc(PRIO[ev.priority] || ev.priority || "—")}</span></td>
        <td><button class="auto" data-a="rec" ${can("playback.view") ? "" : "disabled"} title="Abrir a gravação deste momento">▶ Gravação</button></td></tr>`);
      $(".ce-thumb", tr)?.addEventListener("click", () => openModal(`<img class="full" src="/media/snapshots/${esc(ev.snapshot)}" alt=""><p>${esc(ev.title)}<br><small class="muted">${esc(camName(ev.camera_id))} · ${esc(fmtTime(ev.ts))}</small></p><div class="row" style="justify-content:flex-end"><button class="modal-close auto">Fechar</button></div>`));
      $("[data-a=rec]", tr).addEventListener("click", () => openModule("gravacoes", new URLSearchParams({ camera: ev.camera_id, date: dayOf(ev.ts), ts: ev.ts - 10 }), true));
      tb.append(tr);
    }
    $("#hf-scope", box).addEventListener("change", (e) => { hf.scope = e.target.value; hf.regra = ""; loadHistory(true); });
    $("#hf-regra", box).addEventListener("change", (e) => { hf.regra = e.target.value; loadHistory(true); });
    $("#hf-tipo", box).addEventListener("change", (e) => { hf.tipo = e.target.value; loadHistory(true); });
    $("#hf-dias", box).addEventListener("change", (e) => { hf.dias = +e.target.value; loadHistory(true); });
    $("#hf-more", box)?.addEventListener("click", () => loadHistory(false));
  }
  const reloadForEvent = throttled(() => (el.closest(".tab-panel")?.classList.contains("hidden") ? null : bottom === "historico" ? loadHistory(true) : loadRules()), 3000);
  const onEvent = (ev) => { if (["intrusao", "permanencia", "lotacao", "linha"].includes(ev.detail?.type)) reloadForEvent(); };
  document.addEventListener("vms-event", onEvent);

  // ------------------------------------------------------------------ início
  renderCats();
  selectCam(params.get("camera") || state.cameras[0].id, params.get("regra"));
  renderBottom();
  return () => {
    timers.forEach(clearInterval);
    document.removeEventListener("keydown", keyHandler);
    document.removeEventListener("vms-analytics", onRemote);
    reloadForEvent.cancel(); document.removeEventListener("vms-event", onEvent);
    window.removeEventListener("beforeunload", beforeUnload);
  };
};
})();
