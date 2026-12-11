"use strict";
// Dashboard 2.0 (rota "painel"): central de controle operacional. Carregado depois de dashboard.js e
// substitui o painel antigo. Todos os números vêm de /api/painel (banco e medições reais do servidor).

const PN_CARD = {
  cameras: { icon: "camera", color: "blue", label: "Câmeras ativas", go: () => openModule("cameras") },
  offline: { icon: "alert", color: "orange", label: "Câmeras offline", go: () => openModule("cameras") },
  eventos: { icon: "bell", color: "cyan", label: "Eventos detectados hoje", go: () => openModule("eventos", new URLSearchParams(), true) },
  alarmes: { icon: "alert", color: "red", label: "Alarmes pendentes", go: () => openModule("eventos", new URLSearchParams(), true) },
  movimentos: { icon: "person", color: "green", label: "Movimentações detectadas", go: () => openModule("analytics") },
  veiculos: { icon: "car", color: "violet", label: "Veículos identificados", go: () => openModule("placas") },
};
const PN_CAT_COLOR = { seguranca: "#f85149", lpr: "#e3a21a", face: "#e879f9", fluxo: "#22c3e6", dispositivo: "#5b9dff", sistema: "#8c9bb4" };
const PN_SERIES = [["movimento", "Movimento", "#3fb950"], ["alarmes", "Alarmes", "#f85149"], ["veiculos", "Veículos", "#a371f7"], ["eventos", "Eventos", "#5b9dff"]];
const PN_PERIOD_NAME = { 1: "hoje", 7: "últimos 7 dias", 30: "últimos 30 dias" };

function pnSpark(values, color) {
  if (!values || values.length < 2) return "";
  const w = 120, hh = 34, max = Math.max(1, ...values);
  const pts = values.map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(hh - 3 - (v / max) * (hh - 8)).toFixed(1)}`).join(" ");
  return `<svg class="pn-spark" viewBox="0 0 ${w} ${hh}" preserveAspectRatio="none" aria-hidden="true"><polygon points="0,${hh} ${pts} ${w},${hh}" fill="${color}" opacity=".14"/>
    <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
}

function pnGauge(label, pct, sub = "") {
  const v = pct == null ? 0 : Math.max(0, Math.min(100, pct)), r = 34, c = 2 * Math.PI * r;
  const color = pct == null ? "var(--border-2)" : v >= 90 ? "var(--danger)" : v >= 70 ? "var(--warn)" : "var(--ok)";
  return `<div class="pn-gauge"><svg viewBox="0 0 84 84" aria-hidden="true"><circle cx="42" cy="42" r="${r}" fill="none" stroke="var(--border)" stroke-width="8"/>
    <circle cx="42" cy="42" r="${r}" fill="none" stroke="${color}" stroke-width="8" stroke-linecap="round" stroke-dasharray="${(v / 100) * c} ${c}" transform="rotate(-90 42 42)"/>
    <text x="42" y="47" text-anchor="middle" class="pn-gv">${pct == null ? "—" : Math.round(v) + "%"}</text></svg>
    <b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}</div>`;
}

function pnDonut(dist) {
  if (!dist.total) return `<div class="empty">Nenhum evento no período.</div>`;
  const r = 52, c = 2 * Math.PI * r;
  let off = 0;
  const arcs = dist.items.map((i) => {
    const len = (i.n / dist.total) * c;
    const s = `<circle cx="70" cy="70" r="${r}" fill="none" stroke="${PN_CAT_COLOR[i.key] || "#8c9bb4"}" stroke-width="18" stroke-dasharray="${len} ${c - len}" stroke-dashoffset="${-off}" transform="rotate(-90 70 70)"><title>${esc(i.name)}: ${fmtNum(i.n)}</title></circle>`;
    off += len;
    return s;
  }).join("");
  return `<div class="pn-donut"><svg viewBox="0 0 140 140" role="img" aria-label="Distribuição dos eventos por categoria">${arcs}
    <text x="70" y="68" text-anchor="middle" class="pn-dt">${fmtNum(dist.total)}</text><text x="70" y="86" text-anchor="middle" class="pn-ds">Total</text></svg>
    <ul>${dist.items.map((i) => `<li><i style="background:${PN_CAT_COLOR[i.key] || "#8c9bb4"}"></i>${esc(i.name)}<b>${Math.round((i.n / dist.total) * 100)}%</b><small>${fmtNum(i.n)}</small></li>`).join("")}</ul></div>`;
}

routes["painel"] = async () => {
  await loadCameras();
  const el = h(`<div class="pn">
    <div class="pn-strip" id="pn-strip"></div>
    <div class="pn-kpis" id="pn-kpis"></div>
    <div class="pn-grid" id="pn-grid"></div>
  </div>`);
  page().append(el);

  let d = null, chart = null, unsubs = [], visible = true, timer = null, evTimer = null, days = 0, main = null;
  const lat = { ms: null, skew: null };

  async function measure() {
    try {
      const ms = [];
      let skew = 0;
      for (let i = 0; i < 3; i++) {
        const a = performance.now();
        const r = await api("/api/painel/ping");
        const b = performance.now();
        ms.push(b - a);
        skew = r.t - (Date.now() / 1000 - (b - a) / 2000);
      }
      ms.sort((x, y) => x - y);
      lat.ms = ms[1];
      lat.skew = skew;
    } catch { lat.ms = null; }
  }

  // ------------------------------------------------------------ faixa de estado
  function renderStrip() {
    const hl = d.health, st = hl.status;
    const txt = { ok: "Sistema operacional", atencao: "Atenção", critico: "Situação crítica" }[st];
    const ago = hl.sampled ? Math.max(0, Math.round(d.now - hl.sampled)) : null;
    $("#pn-strip", el).innerHTML = `<div class="pn-state ${st}"><span class="live-dot ${st === "ok" ? "" : "warn"}"></span>
      <div><b>${txt}</b><small>${hl.reasons.length ? esc(hl.reasons.join(" · ")) : "Tudo funcionando corretamente"}</small></div></div>
      <div class="pn-meta">${lat.ms != null ? `<span title="Tempo de resposta entre esta estação e o servidor">Latência <b>${Math.round(lat.ms)} ms</b></span>` : `<span class="down">Sem resposta do servidor</span>`}
        ${lat.skew != null && Math.abs(lat.skew) > 2 ? `<span class="warnt" title="Diferença entre o relógio desta estação e o do servidor">Relógio ${lat.skew > 0 ? "atrasado" : "adiantado"} ${Math.round(Math.abs(lat.skew))} s</span>` : ""}
        ${SERVER_NAME ? `<span>Servidor <b>${esc(SERVER_NAME)}</b></span>` : ""}<span>v${esc(hl.version)}</span>
        <span class="muted">${new Date(d.now * 1000).toLocaleTimeString("pt-BR")}${ago != null && ago > 30 ? ` · medições de ${ago}s atrás` : ""}</span>
        <button id="pn-refresh" title="Atualizar agora">↻</button>
        ${d.config && state.painelCanEdit ? `<button id="pn-custom">Personalizar</button>` : ""}</div>`;
    $("#pn-refresh", el)?.addEventListener("click", () => load());
    $("#pn-custom", el)?.addEventListener("click", customize);
  }

  // ------------------------------------------------------------ indicadores
  function renderKpis() {
    const box = $("#pn-kpis", el);
    box.innerHTML = "";
    for (const key of d.config.cards) {
      const def = PN_CARD[key], k = d.kpis[key];
      if (!def || !k) continue;
      const color = key === "offline" && !k.value ? "green" : def.color;
      let value = fmtNum(k.value), foot = "";
      if (key === "cameras") { value = `${k.value}<small> / ${k.of}</small>`; foot = `<span class="pn-ok"><i></i>Online ${k.pct}%</span> · ${esc(k.foot)}`; }
      else if (key === "offline") foot = k.value ? esc(k.names.join(", ") + (k.value > k.names.length ? "…" : "")) : "Todas as câmeras com sinal";
      else if (key === "alarmes") foot = `${fmtNum(k.total_today)} alarme(s) hoje`;
      else if (key === "movimentos") foot = k.ai_cameras ? `${k.ai_cameras} câmera(s) com IA` : "ligue a IA nas câmeras para medir";
      const delta = k.delta == null ? "" : `<span class="pn-delta ${key === "alarmes" || key === "offline" ? (k.delta > 0 ? "bad" : "good") : (k.delta >= 0 ? "good" : "flat")}">${k.delta >= 0 ? "▲" : "▼"} ${Math.abs(k.delta)}%</span>`;
      const card = h(`<div class="pn-kpi c-${color}" role="button" tabindex="0" title="${esc(def.label)}">
        <div class="pn-ki"><span class="ico" data-icon="${def.icon}"></span></div>
        <div class="pn-kv"><b>${value}</b><span>${esc(def.label)}</span></div>
        <div class="pn-kf">${delta}<small>${foot}</small></div>${pnSpark(k.spark, `var(--pn-${color})`)}</div>`);
      card.addEventListener("click", def.go);
      card.addEventListener("keydown", (e) => { if (e.key === "Enter") def.go(); });
      box.append(card);
    }
    paintIcons(box);
  }

  // ------------------------------------------------------------ painéis
  function panelChart() {
    const c = d.chart;
    const p = h(`<div class="panel pn-chart"><div class="panel-head"><h3><span class="ico" data-icon="chart"></span>Eventos — ${PN_PERIOD_NAME[d.days]}</h3>
      <div class="right"><div class="seg-tabs pn-periods">${[[1, "Hoje"], [7, "7 dias"], [30, "30 dias"]].map(([v, n]) => `<button data-d="${v}" class="${v === d.days ? "on" : ""}">${n}</button>`).join("")}</div></div></div>
      <div class="pn-legendline">${PN_SERIES.map(([k, n, col]) => `<span><i style="background:${col}"></i>${n}: <b>${fmtNum(c[k].reduce((a, b) => a + b, 0))}</b></span>`).join("")}</div>
      <div class="pn-chartbox"></div>
      ${d.kpis.movimentos.ai_cameras ? "" : `<p class="muted" style="font-size:12px;margin:6px 0 0">${esc(d.notes.movimento)}</p>`}</div>`);
    chart?.cleanup?.();
    chart = lineChart(PN_SERIES.map(([k, n, col]) => ({ name: n, color: col, values: c[k] })), c.labels,
      { height: 230, tipLabel: (i) => (c.granularity === "hora" ? `${c.labels[i]} às ${c.labels[i].slice(0, 2)}:59` : c.labels[i]) });
    $(".pn-chartbox", p).append(chart);
    $$(".pn-periods button", p).forEach((b) => b.addEventListener("click", () => { days = +b.dataset.d; saveLocal("vision.painel.dias", days); load(); }));
    paintIcons(p);
    return p;
  }
  function panelDist() {
    const p = h(`<div class="panel pn-dist"><div class="panel-head"><h3><span class="ico" data-icon="pulse"></span>Distribuição dos eventos</h3><div class="right"><small class="muted">${PN_PERIOD_NAME[d.days]}</small></div></div>${pnDonut(d.distribution)}</div>`);
    paintIcons(p);
    return p;
  }
  function panelFeatured() {
    const list = d.featured;
    const p = h(`<div class="panel pn-feat"><div class="panel-head"><h3><span class="live-dot"></span>Câmeras em destaque</h3>
      <div class="right"><button id="pn-mosaic">Abrir mosaico</button></div></div><div class="pn-featbody"></div></div>`);
    const body = $(".pn-featbody", p);
    $("#pn-mosaic", p).addEventListener("click", () => openModule("visualizacao"));
    if (!list.length) { body.innerHTML = `<div class="empty">Nenhuma câmera ativa. Cadastre em <a href="#/cameras">Câmeras</a>.</div>`; return p; }
    if (!list.some((c) => c.id === main)) main = list[0].id;
    const cur = list.find((c) => c.id === main);
    body.innerHTML = `<div class="pn-main"><img alt="${esc(cur.name)}" ${cur.online ? "" : 'class="off"'}>${cur.online ? "" : '<div class="pn-off">Sem sinal</div>'}
      <div class="pn-mname"><span class="st-dot ${cur.online ? "on" : ""}"></span><div><b>${esc(cur.name)}</b>${cur.location || cur.group ? `<small>${esc(cur.location || cur.group)}</small>` : ""}</div>
        <span class="badge ${cur.online ? "ok" : "danger"}">${cur.online ? "Online" : "Offline"}</span></div>
      <div class="pn-mact"><button data-a="rec">Reprodução</button><button data-a="big">Ampliar</button></div></div>
      <div class="pn-thumbs">${list.filter((c) => c.id !== main).slice(0, 6).map((c) => `<div class="pn-th" data-id="${c.id}" title="${esc(c.name)}"><img alt="${esc(c.name)}">${c.online ? "" : '<span class="pn-off sm">sem sinal</span>'}
        <div class="pn-tn"><span class="st-dot ${c.online ? "on" : ""}"></span>${esc(c.name)}</div></div>`).join("")}</div>`;
    if (visible) {
      if (cur.online) unsubs.push(liveHub.subscribe($(".pn-main img", body), cur.id, false, 8, () => $(".pn-main .pn-off", body)?.remove(), true));
      $$(".pn-th", body).forEach((t) => { const c = list.find((x) => x.id === +t.dataset.id); if (c.online) unsubs.push(liveHub.subscribe($("img", t), c.id, false, 1)); });
    }
    $$(".pn-th", body).forEach((t) => t.addEventListener("click", () => { main = +t.dataset.id; renderPanels(); }));
    $("[data-a=rec]", body).addEventListener("click", () => openModule("gravacoes", new URLSearchParams({ camera: cur.id, date: today() }), true));
    $("[data-a=big]", body).addEventListener("click", () => liveModal({ id: cur.id, name: cur.name }));
    return p;
  }
  function panelEvents() {
    const p = h(`<div class="panel pn-ev"><div class="panel-head"><h3><span class="ico" data-icon="bell"></span>Últimos eventos</h3>
      <div class="right"><a href="#/eventos" class="pn-all">Ver todos →</a></div></div><div class="pn-evlist"></div></div>`);
    const box = $(".pn-evlist", p);
    if (!d.latest.length) box.innerHTML = `<div class="empty">Nenhum evento registrado.</div>`;
    for (const ev of d.latest) {
      const pr = ev.priority || "baixa";
      const row = h(`<div class="pn-evrow ${pr}">
        ${ev.snapshot ? `<img src="/media/snapshots/${ev.snapshot}" alt="" loading="lazy">` : `<span class="noimg"><span class="ico" data-icon="${ev.category === "lpr" ? "plate" : ev.category === "face" ? "face" : "alert"}"></span></span>`}
        <div class="pn-evt"><b>${esc(ev.title)}</b><small>${esc(ev.type_name)}</small></div>
        <div class="pn-evc">${esc(ev.camera || "—")}</div>
        <div class="pn-evh"><time>${new Date(ev.ts * 1000).toLocaleTimeString("pt-BR")}</time><small>${new Date(ev.ts * 1000).toLocaleDateString("pt-BR")}</small></div>
        <span class="badge ${pr === "alta" || pr === "critica" ? "danger" : pr === "media" ? "warn" : ""}">${esc({ alta: "Alta", media: "Média", baixa: "Baixa", critica: "Crítica" }[pr] || pr)}</span>
        <div class="pn-eva"><button data-a="det" title="Ver detalhes do evento">Detalhes</button>${ev.camera_id ? `<button data-a="rec" ${ev.recorded ? "" : "disabled"} title="${ev.recorded ? "Abrir a gravação deste momento" : "Sem gravação neste momento"}">▶</button>` : ""}</div></div>`);
      $("[data-a=det]", row).addEventListener("click", () => showEvent({ ...ev, data: ev.data || {} }));
      $("[data-a=rec]", row)?.addEventListener("click", () => {
        location.hash = `#/gravacoes?camera=${ev.camera_id}&date=${dayStr(new Date(ev.ts * 1000))}&ts=${Math.floor(ev.ts) - 10}`;
      });
      box.append(row);
    }
    paintIcons(p);
    return p;
  }
  function panelHealth() {
    const hl = d.health;
    const p = h(`<div class="panel pn-health"><div class="panel-head"><h3><span class="ico" data-icon="server"></span>Saúde do sistema</h3>
      <div class="right"><span class="badge ${hl.status === "ok" ? "ok" : hl.status === "atencao" ? "warn" : "danger"}">${{ ok: "Operacional", atencao: "Atenção", critico: "Crítico" }[hl.status]}</span></div></div><div class="pn-hbody"></div></div>`);
    const b = $(".pn-hbody", p);
    const gb = (n) => (n == null ? "" : `${(n / 1073741824).toFixed(1)} GB`);
    if (hl.cpu === undefined) {      // perfil de operação: só o veredito e o que importa para o turno
      b.innerHTML = `<div class="pn-simple"><div class="pn-bigok ${hl.status}">${hl.status === "ok" ? "✓" : "!"}</div>
        <div><b>${hl.status === "ok" ? "Sistema operacional" : "Atenção ao sistema"}</b><small>${hl.reasons.length ? esc(hl.reasons.join(" · ")) : "Tudo funcionando corretamente!"}</small></div></div>
        <div class="pn-facts"><span>Gravando <b>${d.kpis.cameras.foot ? esc(d.kpis.cameras.foot.split(" ")[0]) : "—"}</b> câmera(s)</span>
        <span>Latência <b>${lat.ms != null ? Math.round(lat.ms) + " ms" : "—"}</b></span></div>`;
    } else {
      const g = hl.gpus?.[0], sv = hl.services;
      const ok = (v) => (v ? "ok" : "bad");
      b.innerHTML = `<div class="pn-gauges">${pnGauge("CPU", hl.cpu)}${pnGauge("Memória", hl.ram, `${gb(hl.ram_used)} de ${gb(hl.ram_total)}`)}${pnGauge("Disco", hl.disk, `${gb(hl.disk_free)} livres`)}
        ${g ? pnGauge("GPU", g.util, g.vram_total_mb ? `${Math.round(g.vram_used_mb)} / ${Math.round(g.vram_total_mb)} MB` : g.name) : ""}</div>
        <div class="pn-facts">
          <span>Temperatura <b>${hl.temp != null ? Math.round(hl.temp) + " °C" : "indisponível"}</b></span>
          <span>Processamento <b>${hl.fps != null ? Number(hl.fps).toFixed(1) + " fps" : "—"}</b></span>
          <span>Fila da IA <b>${hl.ai_queue ?? "—"}</b></span>
          <span>API <b>${hl.api_ms != null ? hl.api_ms + " ms" : "—"}</b></span>
          <span>Latência cliente ⇄ servidor <b>${lat.ms != null ? Math.round(lat.ms) + " ms" : "—"}</b></span>
          <span>Ativo há <b>${fmtDur(hl.uptime)}</b></span>
        </div>
        <div class="pn-svcs">
          <span class="${ok(sv.ffmpeg.installed)}"><i></i>FFmpeg · ${sv.ffmpeg.processes} processo(s)${sv.ffmpeg.cpu ? ` · ${sv.ffmpeg.cpu}% CPU` : ""}</span>
          <span class="${ok(!sv.ia.behind)}"><i></i>IA · ${sv.ia.cameras ?? 0} câmera(s) · ${sv.ia.done_fps ?? 0}/${sv.ia.wanted_fps ?? 0} fps${sv.ia.accelerator ? ` · ${esc(sv.ia.accelerator)}` : ""}</span>
          <span class="ok"><i></i>Banco de dados</span></div>`;
    }
    paintIcons(p);
    return p;
  }

  const MAKERS = { grafico: panelChart, distribuicao: panelDist, destaque: panelFeatured, eventos: panelEvents, saude: panelHealth };
  function renderPanels() {
    unsubs.forEach((u) => u()); unsubs = [];
    const grid = $("#pn-grid", el);
    grid.replaceChildren();
    for (const k of d.config.panels) { const p = MAKERS[k]?.(); if (p) { p.dataset.panel = k; grid.append(p); } }
    if (!d.config.panels.length) grid.innerHTML = `<div class="empty">Nenhum painel visível. Use “Personalizar”.</div>`;
  }

  // ------------------------------------------------------------ personalização (administrador)
  async function customize() {
    const cfg = await api("/api/painel/config");
    const cards = [...cfg.cards, ...Object.keys(cfg.all_cards).filter((k) => !cfg.cards.includes(k))];
    const panels = [...cfg.panels, ...Object.keys(cfg.all_panels).filter((k) => !cfg.panels.includes(k))];
    const on = { cards: new Set(cfg.cards), panels: new Set(cfg.panels), featured: new Set(cfg.featured) };
    const body = openModal(`<div class="modal-head"><h3>Personalizar o painel</h3><button class="modal-close">×</button></div>
      <p class="muted" style="margin-top:0">Vale para todas as estações conectadas a este servidor.</p>
      <div class="pn-cust"><div><h4>Indicadores (arraste ou use as setas)</h4><div id="pc-cards" class="pn-order"></div></div>
      <div><h4>Painéis</h4><div id="pc-panels" class="pn-order"></div></div></div>
      <div class="row"><label>Atualizar a cada<select id="pc-ref">${cfg.refresh_options.map((s) => `<option value="${s}" ${s === cfg.refresh ? "selected" : ""}>${s < 60 ? s + " s" : s / 60 + " min"}</option>`).join("")}</select></label>
      <label>Período padrão do gráfico<select id="pc-per">${[[1, "Hoje"], [7, "7 dias"], [30, "30 dias"]].map(([v, n]) => `<option value="${v}" ${v === cfg.period ? "selected" : ""}>${n}</option>`).join("")}</select></label></div>
      <h4>Câmeras favoritas (aparecem em “Câmeras em destaque”; a primeira é a principal)</h4>
      <div class="pn-favs" id="pc-favs">${d.cameras.filter((c) => c.enabled).map((c) => `<label><input type="checkbox" value="${c.id}" ${on.featured.has(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("") || '<span class="muted">Nenhuma câmera ativa.</span>'}</div>
      <div class="row" style="justify-content:flex-end;margin-top:12px"><button class="modal-close">Cancelar</button><button class="primary" id="pc-save">Salvar</button></div>`);
    const drawList = (id, order, names, set) => {
      const box = $(id, body);
      box.innerHTML = order.map((k) => `<div class="pn-oi" draggable="true" data-k="${k}"><label><input type="checkbox" ${set.has(k) ? "checked" : ""}> ${esc(names[k])}</label>
        <span><button data-m="-1" title="Subir">↑</button><button data-m="1" title="Descer">↓</button></span></div>`).join("");
      $$(".pn-oi", box).forEach((row) => {
        const k = row.dataset.k;
        $("input", row).addEventListener("change", (e) => (e.target.checked ? set.add(k) : set.delete(k)));
        $$("button", row).forEach((b) => b.addEventListener("click", () => {
          const i = order.indexOf(k), j = i + +b.dataset.m;
          if (j < 0 || j >= order.length) return;
          [order[i], order[j]] = [order[j], order[i]];
          drawList(id, order, names, set);
        }));
        row.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/pn", k));
        row.addEventListener("dragover", (e) => e.preventDefault());
        row.addEventListener("drop", (e) => {
          e.preventDefault();
          const from = e.dataTransfer.getData("text/pn"), i = order.indexOf(from), j = order.indexOf(k);
          if (i < 0 || i === j) return;
          order.splice(j, 0, order.splice(i, 1)[0]);
          drawList(id, order, names, set);
        });
      });
    };
    drawList("#pc-cards", cards, cfg.all_cards, on.cards);
    drawList("#pc-panels", panels, cfg.all_panels, on.panels);
    $("#pc-save", body).addEventListener("click", async () => {
      const featured = $$("#pc-favs input:checked", body).map((x) => +x.value);
      try {
        await api("/api/painel/config", { method: "PUT", body: {
          cards: cards.filter((k) => on.cards.has(k)), panels: panels.filter((k) => on.panels.has(k)),
          refresh: +$("#pc-ref", body).value, period: +$("#pc-per", body).value, featured } });
        closeModal();
        toast("Painel salvo para todas as estações");
        days = 0;
        main = null;
        load();
      } catch (e) { showError(e); }
    });
  }

  // ------------------------------------------------------------ atualização
  async function load() {
    try {
      const q = days ? `?days=${days}` : "";
      [d] = await Promise.all([api(`/api/painel${q}`), measure()]);
    } catch (e) { $("#pn-strip", el).innerHTML = `<div class="pn-state critico"><span class="live-dot warn"></span><div><b>Sem comunicação com o servidor</b><small>${esc(e.message)}</small></div></div>`; return; }
    state.painelCanEdit = can("settings.manage");
    renderStrip();
    renderKpis();
    renderPanels();
    schedule();
  }
  function schedule() {
    clearInterval(timer);
    timer = setInterval(() => { if (visible) load(); }, (d?.config.refresh || 30) * 1000);
  }

  days = +loadLocal("vision.painel.dias") || 0;
  await load();
  const onEv = () => { if (!evTimer) evTimer = setTimeout(() => { evTimer = null; if (visible) load(); }, 2500); };
  document.addEventListener("vms-event", onEv);
  document.addEventListener("vms-ack", onEv);
  return {
    cleanup: () => { clearInterval(timer); clearTimeout(evTimer); unsubs.forEach((u) => u()); chart?.cleanup?.(); document.removeEventListener("vms-event", onEv); document.removeEventListener("vms-ack", onEv); },
    onHide: () => { visible = false; unsubs.forEach((u) => u()); unsubs = []; },
    onShow: () => { visible = true; load(); },
  };
};
