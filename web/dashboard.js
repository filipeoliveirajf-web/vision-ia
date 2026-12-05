"use strict";
// Painel principal (visão geral), Analytics, Relatórios e Usuários.
// Carregado por último: usa utilitários de app.js e shell.js (api, h, esc, liveHub, openModule...).

// Cores das séries (validadas para a superfície escura): pessoas, veículos, eventos
const SERIES = { pessoas: "#338ced", veiculos: "#e76624", eventos: "#00a888" };
const SEV_COLOR = { alta: "var(--danger)", media: "var(--warn)", baixa: "var(--accent)" };
const SEV_NAME = { alta: "Alerta", media: "Atenção", baixa: "Informativo" };
const VEHICLE_LABELS = ["carro", "moto", "onibus", "caminhao", "bicicleta"];

function fmtDur(s) {
  if (s == null) return "—";
  s = Math.round(s);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
}
function fmtNum(n) { return (n ?? 0).toLocaleString("pt-BR"); }
function hm(ts) { return new Date(ts * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }); }
function dayStr(d) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
function niceMax(v) {
  if (v <= 4) return 4;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return v;
}

// ------------------------------------------------------------------ gráfico de linhas (SVG) com dica ao passar o mouse
function lineChart(series, labels, { height = 220, tipLabel = (i) => labels[i], unit = "" } = {}) {
  const wrap = h(`<div style="position:relative"></div>`);
  const tip = h(`<div class="chart-tip hidden"></div>`);
  const render = () => {
    const W = Math.max(280, wrap.clientWidth || 600), H = height;
    const L = 36, R = 12, T = 10, B = 24, n = labels.length;
    const max = niceMax(Math.max(1, ...series.flatMap((s) => s.values)));
    const x = (i) => L + (n === 1 ? 0 : (i * (W - L - R)) / (n - 1));
    const y = (v) => T + (H - T - B) * (1 - v / max);
    let g = "";
    for (let k = 0; k <= 4; k++) {
      const v = (max * k) / 4, yy = y(v);
      g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}"/><text x="${L - 6}" y="${yy + 4}" text-anchor="end">${fmtNum(Math.round(v))}</text>`;
    }
    const step = n > 12 ? Math.ceil(n / 8) : 1;
    labels.forEach((lb, i) => {
      if (i % step && i !== n - 1) return;
      if (i !== n - 1 && n - 1 - i < step * 0.6) return; // evita sobrepor o último rótulo
      const anchor = n > 1 && i === n - 1 ? "end" : i === 0 && n > 1 ? "start" : "middle";
      g += `<text x="${x(i)}" y="${H - 6}" text-anchor="${anchor}">${esc(lb)}</text>`;
    });
    for (const s of series) {
      const pts = s.values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
      g += `<polygon points="${x(0)},${y(0)} ${pts} ${x(n - 1)},${y(0)}" fill="${s.color}" opacity=".08"/>`;
      g += `<polyline points="${pts}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    }
    g += `<line class="xh" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="#5f7090" stroke-dasharray="3 3" visibility="hidden"/>`;
    series.forEach((s, si) => { g += `<circle class="hd hd${si}" r="4.5" fill="${s.color}" stroke="var(--panel)" stroke-width="2" visibility="hidden"/>`; });
    g += `<rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent"/>`;
    wrap.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" style="height:${H}px" role="img" aria-label="${esc(series.map((s) => s.name).join(" e "))}">${g}</svg>`;
    wrap.append(tip);
    const svg = $("svg", wrap), hit = $(".hit", svg);
    hit.addEventListener("mousemove", (e) => {
      const r = svg.getBoundingClientRect();
      const px = ((e.clientX - r.left) / r.width) * W;
      const i = Math.max(0, Math.min(n - 1, Math.round(((px - L) / (W - L - R)) * (n - 1))));
      $(".xh", svg).setAttribute("x1", x(i)); $(".xh", svg).setAttribute("x2", x(i)); $(".xh", svg).setAttribute("visibility", "visible");
      series.forEach((s, si) => { const c = $(`.hd${si}`, svg); c.setAttribute("cx", x(i)); c.setAttribute("cy", y(s.values[i])); c.setAttribute("visibility", "visible"); });
      tip.innerHTML = `<b>${esc(tipLabel(i))}</b>${series.map((s) => `<div><i style="background:${s.color}"></i>${esc(s.name)} <b>${fmtNum(s.values[i])}${unit}</b></div>`).join("")}`;
      tip.classList.remove("hidden");
      const left = (x(i) / W) * r.width;
      tip.style.left = `${Math.min(r.width - tip.offsetWidth - 4, Math.max(4, left + 12))}px`;
      tip.style.top = "6px";
    });
    hit.addEventListener("mouseleave", () => {
      tip.classList.add("hidden");
      $$(".xh, .hd", svg).forEach((el) => el.setAttribute("visibility", "hidden"));
    });
  };
  const ro = new ResizeObserver(() => render());
  ro.observe(wrap);
  wrap.cleanup = () => ro.disconnect();
  const box = h(`<div></div>`);
  box.append(wrap);
  if (series.length > 1) box.append(h(`<div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}: ${fmtNum(s.values.reduce((a, b) => a + b, 0))}</span>`).join("")}</div>`));
  box.cleanup = wrap.cleanup;
  return box;
}

// Barras horizontais (uma cor só: tamanho = quantidade)
function hBars(items, color = SERIES.pessoas) {
  if (!items.length) return h(`<div class="empty">Sem dados no período.</div>`);
  const max = Math.max(1, ...items.map((i) => i.value));
  return h(`<div class="hbars">${items.map((i) => `<div class="hbar" title="${esc(i.label)}: ${fmtNum(i.value)}">
    <span class="hb-l">${esc(i.label)}</span><span class="hb-t"><i style="width:${(i.value / max) * 100}%;background:${color}"></i></span><b>${fmtNum(i.value)}</b></div>`).join("")}</div>`);
}

function kpi({ label, value, foot = "", icon: ic, color, go }) {
  const el = h(`<div class="kpi c-${color}" role="button" tabindex="0"><div class="kpi-label">${esc(label)}</div>
    <div class="kpi-ico"><span class="ico" data-icon="${ic}"></span></div>
    <div class="kpi-value">${value}</div><div class="kpi-foot">${foot}</div></div>`);
  if (go) {
    el.addEventListener("click", go);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  }
  return el;
}

function heatPanel(cams, heatIds, { tall = false } = {}) {
  const ordered = [...cams.filter((c) => heatIds.includes(c.id)), ...cams.filter((c) => !heatIds.includes(c.id))];
  const saved = loadLocal("vision.heat.cam");
  const el = h(`<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="flame"></span>Mapa de calor</h3>
    <div class="right"><select class="hm-cam" aria-label="Câmera do mapa de calor">${ordered.map((c) => `<option value="${c.id}" ${c.id === saved ? "selected" : ""}>${esc(c.name)}${heatIds.includes(c.id) ? "" : " (sem dados)"}</option>`).join("")}</select>
    <select class="hm-days" aria-label="Período"><option value="1">Hoje</option><option value="7">7 dias</option><option value="30">30 dias</option></select></div></div>
    <div class="hm-body"></div>
    <div class="heat-scale"><span>pouco movimento</span><span class="bar"></span><span>muito movimento</span></div></div>`);
  const body = $(".hm-body", el);
  const load = () => {
    if (!ordered.length) { body.innerHTML = `<div class="empty">Nenhuma câmera cadastrada.</div>`; return; }
    const id = +$(".hm-cam", el).value;
    saveLocal("vision.heat.cam", id);
    body.innerHTML = `<img class="heat-img" ${tall ? 'style="aspect-ratio:16/9"' : ""} alt="Mapa de calor de ${esc(camName(id))}" src="/api/cameras/${id}/heatmap.jpg?days=${$(".hm-days", el).value}&t=${Date.now()}">`;
    if (!heatIds.includes(id)) body.append(h(`<p class="muted" style="font-size:12px;margin:6px 0 0">Sem movimento registrado ainda. O mapa é montado pelos analíticos: ligue-os nesta câmera em <a href="#/analiticos">Cercas e analíticos</a>.</p>`));
  };
  $(".hm-cam", el).addEventListener("change", load);
  $(".hm-days", el).addEventListener("change", load);
  load();
  el.refresh = load;
  return el;
}

// Câmera ampliada (fluxo principal) em uma janela sobre o painel
function liveModal(cam) {
  const body = openModal(`<h3 style="display:flex;align-items:center;gap:8px"><span class="live-dot"></span>${esc(cam.name)}</h3>
    <div class="dvr-player"><img alt="${esc(cam.name)} ao vivo"><div class="dvr-msg">Conectando…</div></div>
    <div class="toolbar" style="margin:12px 0 0;justify-content:flex-end">
      <button id="lm-rec">Reprodução</button><button id="lm-mosaic">Abrir no mosaico</button><button class="primary modal-close" style="position:static;font-size:inherit;padding:7px 14px">Fechar</button></div>`);
  const img = $("img", body);
  const unsub = liveHub.subscribe(img, cam.id, true, 15, () => $(".dvr-msg", body)?.remove(), true);
  const watch = setInterval(() => { if (!document.body.contains(img)) { clearInterval(watch); unsub(); } }, 1000);
  $("#lm-rec", body).addEventListener("click", () => { closeModal(); openModule("gravacoes", new URLSearchParams({ camera: cam.id, date: today() }), true); });
  $("#lm-mosaic", body).addEventListener("click", () => { closeModal(); openModule("visualizacao"); });
}

// ------------------------------------------------------------------ Painel principal
routes["painel"] = async () => {
  await loadCameras();
  const el = h(`<div class="dash">
    <div class="kpis" id="d-kpis"></div>
    <div class="dash-row">
      <div class="panel"><div class="panel-head"><h3><span class="live-dot"></span>Câmeras ao vivo</h3>
        <div class="right"><span class="muted" style="font-size:12px" id="d-livecount"></span><button id="d-openlive">Abrir mosaico</button></div></div>
        <div class="dash-live" id="d-live"></div></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="alert"></span>Alertas inteligentes</h3>
        <div class="right"><button id="d-ackall" title="Reconhecer todos os alertas pendentes de hoje">Reconhecer todos</button></div></div>
        <div class="alert-list" id="d-alerts"></div></div>
    </div>
    <div class="dash-row three">
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="pulse"></span>Movimentação por hora (hoje)</h3>
        <div class="right"><button id="d-analytics">Ver analytics</button></div></div><div id="d-chart"></div></div>
      <div id="d-heat"></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="person"></span>Identificação hoje</h3></div><div class="ident" id="d-ident"></div></div>
    </div>
    <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="timeline"></span>Linha do tempo de eventos (hoje)</h3>
      <div class="right legend" style="margin:0">${["alta", "media", "baixa"].map((s) => `<span><i style="background:${SEV_COLOR[s]}"></i>${SEV_NAME[s]}</span>`).join("")}<button id="d-events">Todos os eventos</button></div></div>
      <div class="tl" id="d-tl"></div>
      <div class="tl-hours">${[0, 3, 6, 9, 12, 15, 18, 21, 24].map((x) => `<span>${String(x).padStart(2, "0")}h</span>`).join("")}</div>
      <div class="tl-list" id="d-tllist"></div></div>
  </div>`);
  page().append(el);
  $("#d-openlive", el).addEventListener("click", () => openModule("visualizacao"));
  $("#d-analytics", el).addEventListener("click", () => openModule("analytics"));
  $("#d-events", el).addEventListener("click", () => openModule("eventos", new URLSearchParams(), true));
  $("#d-ackall", el).addEventListener("click", async () => {
    try { await api("/api/events/ack-all", { method: "POST" }); toast("Alertas de hoje reconhecidos"); load(); } catch (e) { showError(e); }
  });

  let data = null, chart = null, heat = null, unsubs = [], visible = true;

  function renderKpis(d) {
    const box = $("#d-kpis", el);
    box.innerHTML = "";
    const c = d.cameras, e = d.events, a = d.alerts, id = d.identification;
    const diff = e.yesterday_same_time ? Math.round(((e.today - e.yesterday_same_time) / e.yesterday_same_time) * 100) : null;
    box.append(
      kpi({ label: "Câmeras ativas", value: `${c.online}<small> / ${c.enabled}</small>`, icon: "camera", color: "blue",
        foot: `${c.recording} gravando · ${c.analytics} com IA`, go: () => openModule("cameras") }),
      kpi({ label: "Eventos detectados hoje", value: fmtNum(e.today), icon: "bell", color: "cyan", go: () => openModule("eventos", new URLSearchParams(), true),
        foot: diff == null ? "sem eventos ontem neste horário" : `<span class="${diff > 0 ? "up" : "down"}">${diff > 0 ? "▲" : "▼"} ${Math.abs(diff)}%</span> vs. ontem no mesmo horário` }),
      kpi({ label: "Alertas pendentes", value: fmtNum(a.open), icon: "alert", color: "red",
        foot: `${fmtNum(a.today)} alertas hoje`, go: () => $("#d-alerts", el).scrollIntoView({ behavior: "smooth", block: "center" }) }),
      kpi({ label: "Tempo médio de resposta", value: fmtDur(a.avg_response_s), icon: "clock", color: "green",
        foot: a.responded ? `${fmtNum(a.responded)} alertas reconhecidos em 7 dias` : "reconheça os alertas para medir" }),
      kpi({ label: "Pessoas e veículos hoje", value: fmtNum(id.pessoas + id.veiculos), icon: "users", color: "violet",
        foot: `${fmtNum(id.pessoas)} pessoas · ${fmtNum(id.veiculos)} veículos · ${fmtNum(id.placas)} placas`, go: () => openModule("analytics") }),
    );
    paintIcons(box);
  }

  function renderLive(d) {
    unsubs.forEach((u) => u()); unsubs = [];
    const box = $("#d-live", el);
    box.innerHTML = "";
    const list = [...d.cameras.list].sort((a, b) => b.online - a.online).slice(0, 6);
    $("#d-livecount", el).textContent = d.cameras.list.length > 6 ? `6 de ${d.cameras.list.length}` : "";
    if (!list.length) { box.style.display = "block"; box.innerHTML = `<div class="empty">Nenhuma câmera ativa. Cadastre em <a href="#/cameras">Dispositivos</a>.</div>`; return; }
    box.style.display = "";
    box.style.gridTemplateColumns = `repeat(${list.length === 1 ? 1 : list.length <= 4 ? 2 : 3}, minmax(0, 1fr))`;
    for (const c of list) {
      const t = h(`<div class="dl-tile" title="${esc(c.name)}: ampliar"><img alt="${esc(c.name)}">
        ${c.online ? "" : '<div class="dl-off">sem sinal</div>'}<div class="dl-name"><span class="st-dot ${c.online ? "on" : ""}"></span>${esc(c.name)}</div></div>`);
      t.addEventListener("click", () => liveModal(c));
      box.append(t);
      if (visible) unsubs.push(liveHub.subscribe($("img", t), c.id, false, 2, () => $(".dl-off", t)?.remove()));
    }
  }

  function renderAlerts(d) {
    const box = $("#d-alerts", el);
    const list = d.timeline.filter((e) => ["alta", "media"].includes(SEVERITY[e.type]))
      .sort((a, b) => (a.acknowledged - b.acknowledged) || (b.ts - a.ts)).slice(0, 40);
    $("#d-ackall", el).disabled = !d.alerts.open;
    box.innerHTML = list.length ? "" : `<div class="empty">Nenhum alerta hoje.</div>`;
    for (const ev of list) {
      const sev = SEVERITY[ev.type];
      const it = h(`<div class="alert-item ${sev} ${ev.acknowledged ? "done" : ""}">
        ${ev.snapshot ? `<img src="/media/snapshots/${ev.snapshot}" alt="" loading="lazy">` : `<span class="noimg"><span class="ico" data-icon="alert"></span></span>`}
        <div style="min-width:0"><b>${esc(ev.title)}</b><small>${esc(camName(ev.camera_id))} · ${hm(ev.ts)} · ${esc(state.eventTypes[ev.type] || ev.type)}</small></div>
        ${sev === "alta" && !ev.acknowledged ? `<button class="ack">Reconhecer</button>` : ev.acknowledged ? `<span class="badge ok">ok</span>` : ""}</div>`);
      it.addEventListener("click", (e) => { if (!e.target.classList.contains("ack")) showEvent(ev); });
      $(".ack", it)?.addEventListener("click", async () => {
        try { await api(`/api/events/${ev.id}/ack`, { method: "POST" }); load(); } catch (err) { showError(err); }
      });
      box.append(it);
    }
    paintIcons(box);
  }

  function renderIdent(d) {
    const id = d.identification;
    const rows = [
      ["person", SERIES.pessoas, "Pessoas detectadas", "passagens acompanhadas pela IA", id.pessoas],
      ["car", SERIES.veiculos, "Veículos detectados", "carros, motos, ônibus e caminhões", id.veiculos],
      ["plate", "#8c9bb4", "Placas lidas", `${fmtNum(id.placas_bloqueadas)} bloqueada(s)`, id.placas],
      ["face", "#8c9bb4", "Rostos reconhecidos", `${fmtNum(id.rostos_desconhecidos)} desconhecido(s)`, id.rostos_conhecidos],
    ];
    const box = $("#d-ident", el);
    box.innerHTML = rows.map(([ic, color, label, sub, v]) => `<div class="ident-row"><span class="ii" style="background:color-mix(in srgb, ${color} 18%, transparent);color:${color}"><span class="ico" data-icon="${ic}"></span></span>
      <span class="il">${label}<small>${esc(sub)}</small></span><span class="iv">${fmtNum(v)}</span></div>`).join("")
      + `<p class="muted" style="font-size:11.5px;margin:2px 0 0">Contagem das câmeras com analíticos ligados (${d.cameras.analytics}).</p>`;
    paintIcons(box);
  }

  function renderTimeline(d) {
    const tl = $("#d-tl", el);
    const lane = { alta: 18, media: 46, baixa: 74 };
    tl.innerHTML = Object.values(lane).map((y) => `<div class="tl-lane" style="top:${y}%"></div>`).join("");
    for (const ev of d.timeline) {
      const sev = SEVERITY[ev.type] || "baixa";
      const m = h(`<div class="tl-ev" style="left:${((ev.ts - d.day_start) / 864).toFixed(3)}%;top:calc(${lane[sev]}% - 9px);background:${SEV_COLOR[sev]}" title="${hm(ev.ts)} · ${esc(ev.title)} · ${esc(camName(ev.camera_id))}"></div>`);
      m.addEventListener("click", () => showEvent(ev));
      tl.append(m);
    }
    tl.append(h(`<div class="tl-now" style="left:${((d.now - d.day_start) / 864).toFixed(3)}%" title="Agora"></div>`));
    const list = $("#d-tllist", el);
    list.innerHTML = d.timeline.length ? "" : `<div class="empty">Nenhum evento hoje.</div>`;
    for (const ev of d.timeline.slice(0, 50)) {
      const sev = SEVERITY[ev.type] || "baixa";
      const it = h(`<div class="tl-item"><time>${fmtHour(ev.ts)}</time><i style="background:${SEV_COLOR[sev]}" title="${SEV_NAME[sev]}"></i>
        <span>${esc(ev.title)} <small>· ${esc(state.eventTypes[ev.type] || ev.type)}</small></span><small>${esc(camName(ev.camera_id))}</small></div>`);
      it.addEventListener("click", () => showEvent(ev));
      list.append(it);
    }
  }

  async function load() {
    try { data = await api("/api/dashboard"); } catch (e) { return; }
    renderKpis(data);
    renderAlerts(data);
    renderIdent(data);
    renderTimeline(data);
    chart?.cleanup?.();
    const hours = [...Array(24).keys()];
    const upto = new Date().getHours();
    chart = lineChart([
      { name: "Pessoas", color: SERIES.pessoas, values: data.activity.pessoas.slice(0, upto + 1) },
      { name: "Veículos", color: SERIES.veiculos, values: data.activity.veiculos.slice(0, upto + 1) },
    ], hours.slice(0, upto + 1).map((x) => `${String(x).padStart(2, "0")}h`), { tipLabel: (i) => `${String(i).padStart(2, "0")}:00 às ${String(i).padStart(2, "0")}:59` });
    $("#d-chart", el).replaceChildren(chart);
    if (!heat) {
      heat = heatPanel(state.cameras.filter((c) => c.enabled), data.heat_cameras);
      $("#d-heat", el).replaceWith(heat);
      paintIcons(heat);
    }
    if (!unsubs.length) renderLive(data);
  }

  await load();
  let timer = setInterval(() => { if (visible) load(); }, 30000);
  let evTimer = null;
  // No máximo uma atualização a cada 2,5 s, mesmo com eventos chegando sem parar
  const onEv = () => { if (!evTimer) evTimer = setTimeout(() => { evTimer = null; if (visible) load(); }, 2500); };
  document.addEventListener("vms-event", onEv);
  document.addEventListener("vms-ack", onEv);
  return {
    cleanup: () => { clearInterval(timer); clearTimeout(evTimer); unsubs.forEach((u) => u()); chart?.cleanup?.(); document.removeEventListener("vms-event", onEv); document.removeEventListener("vms-ack", onEv); },
    onHide: () => { visible = false; unsubs.forEach((u) => u()); unsubs = []; },
    onShow: () => { visible = true; load().then(() => data && renderLive(data)); heat?.refresh(); },
  };
};

// ------------------------------------------------------------------ Analytics
routes["analytics"] = async () => {
  await loadCameras();
  const cams = state.cameras;
  const el = h(`<div class="dash">
    <div class="card row" style="align-items:end">
      <label>Dia<input type="date" id="a-day" value="${today()}" max="${today()}"></label>
      <label>Câmera<select id="a-cam"><option value="">Todas as câmeras</option>${cams.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <button class="auto" id="a-prev" title="Dia anterior">‹ Anterior</button><button class="auto" id="a-next" title="Próximo dia">Próximo ›</button>
    </div>
    <div class="kpis" id="a-kpis"></div>
    <div class="dash-row">
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="pulse"></span>Movimentação por hora</h3></div><div id="a-hour"></div></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="car"></span>Veículos por tipo</h3></div><div id="a-veh"></div></div>
    </div>
    <div class="dash-row">
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="chart"></span>Últimos 7 dias</h3></div><div id="a-week"></div></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="bell"></span>Eventos por tipo</h3></div><div id="a-types"></div></div>
    </div>
    <div class="dash-row">
      <div id="a-heat"></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="timeline"></span>Eventos por hora</h3></div><div id="a-evh"></div></div>
    </div>
    <p class="muted" style="font-size:12px;margin:0">Pessoas e veículos são contados uma vez por passagem (cada objeto acompanhado pela IA), nas câmeras com analíticos ligados.
      O mapa de calor mostra por onde as pessoas e veículos se movimentaram.</p>
  </div>`);
  page().append(el);
  let charts = [];
  const shift = (n) => {
    const d = new Date(`${$("#a-day", el).value}T12:00:00`);
    d.setDate(d.getDate() + n);
    if (dayStr(d) > today()) return;
    $("#a-day", el).value = dayStr(d);
    load();
  };
  $("#a-prev", el).addEventListener("click", () => shift(-1));
  $("#a-next", el).addEventListener("click", () => shift(1));
  $("#a-day", el).addEventListener("change", () => load());
  $("#a-cam", el).addEventListener("change", () => load());

  const hm24 = [...Array(24).keys()].map((x) => `${String(x).padStart(2, "0")}h`);
  async function load() {
    const p = new URLSearchParams({ day: $("#a-day", el).value || today() });
    if ($("#a-cam", el).value) p.set("camera_id", $("#a-cam", el).value);
    let d;
    try { d = await api(`/api/analytics?${p}`); } catch (e) { showError(e); return; }
    charts.forEach((c) => c.cleanup?.()); charts = [];
    const zero = Array(24).fill(0);
    const people = d.by_hour.pessoa || zero;
    const vehicles = zero.map((_, i) => VEHICLE_LABELS.reduce((a, lb) => a + ((d.by_hour[lb] || zero)[i]), 0));
    const tp = people.reduce((a, b) => a + b, 0), tv = vehicles.reduce((a, b) => a + b, 0);
    const both = people.map((v, i) => v + vehicles[i]);
    const peak = both.indexOf(Math.max(...both));
    const tev = d.events_by_hour.reduce((a, b) => a + b, 0);
    const box = $("#a-kpis", el);
    box.innerHTML = "";
    box.append(
      kpi({ label: "Pessoas", value: fmtNum(tp), icon: "person", color: "blue", foot: "passagens no dia" }),
      kpi({ label: "Veículos", value: fmtNum(tv), icon: "car", color: "cyan", foot: "passagens no dia" }),
      kpi({ label: "Horário de pico", value: tp + tv ? `${String(peak).padStart(2, "0")}h` : "—", icon: "clock", color: "violet", foot: tp + tv ? `${fmtNum(both[peak])} passagens nessa hora` : "sem movimento registrado" }),
      kpi({ label: "Eventos", value: fmtNum(tev), icon: "bell", color: "red", foot: `${Object.keys(d.events_by_type).length} tipos diferentes`, go: () => openModule("eventos", new URLSearchParams(), true) }),
    );
    paintIcons(box);
    const c1 = lineChart([{ name: "Pessoas", color: SERIES.pessoas, values: people }, { name: "Veículos", color: SERIES.veiculos, values: vehicles }], hm24,
      { tipLabel: (i) => `${String(i).padStart(2, "0")}:00 às ${String(i).padStart(2, "0")}:59` });
    $("#a-hour", el).replaceChildren(c1);
    const vt = VEHICLE_LABELS.map((lb) => ({ label: CLASS_NAMES[lb], value: (d.by_hour[lb] || zero).reduce((a, b) => a + b, 0) })).filter((x) => x.value).sort((a, b) => b.value - a.value);
    $("#a-veh", el).replaceChildren(hBars(vt, SERIES.veiculos));
    const wl = d.week.map((w) => new Date(`${w.day}T12:00:00`).toLocaleDateString("pt-BR", { weekday: "short", day: "2-digit" }));
    const c2 = lineChart([
      { name: "Pessoas", color: SERIES.pessoas, values: d.week.map((w) => w.labels.pessoa || 0) },
      { name: "Veículos", color: SERIES.veiculos, values: d.week.map((w) => VEHICLE_LABELS.reduce((a, lb) => a + (w.labels[lb] || 0), 0)) },
    ], wl, { height: 200 });
    $("#a-week", el).replaceChildren(c2);
    const types = Object.entries(d.events_by_type).map(([k, v]) => ({ label: state.eventTypes[k] || k, value: v })).sort((a, b) => b.value - a.value);
    $("#a-types", el).replaceChildren(hBars(types, SERIES.eventos));
    const c3 = lineChart([{ name: "Eventos", color: SERIES.eventos, values: d.events_by_hour }], hm24, { height: 200, tipLabel: (i) => `${String(i).padStart(2, "0")}:00 às ${String(i).padStart(2, "0")}:59` });
    $("#a-evh", el).replaceChildren(c3);
    charts = [c1, c2, c3];
  }
  const heatIds = await api("/api/heatmap/cameras?days=30").catch(() => []);
  const heat = heatPanel(cams.filter((c) => c.enabled), heatIds, { tall: true });
  $("#a-heat", el).replaceWith(heat);
  await load();
  return () => charts.forEach((c) => c.cleanup?.());
};

// ------------------------------------------------------------------ Relatórios
routes["relatorios"] = async () => {
  await loadCameras();
  const end = new Date(), start = new Date();
  start.setDate(start.getDate() - 6);
  const COLS = [
    ["eventos", "Eventos"], ["alertas", "Alertas"], ["reconhecidos", "Reconhecidos"], ["tempo_resposta_s", "Resposta média"],
    ["intrusoes", "Intrusões"], ["linha", "Linhas"], ["permanencia", "Permanência"], ["lotacao", "Lotação"],
    ["placas_distintas", "Placas"], ["placas_bloqueadas", "Bloqueadas"], ["rostos_conhecidos", "Rostos conhec."],
    ["rostos_desconhecidos", "Desconhecidos"], ["pessoas", "Pessoas"], ["veiculos", "Veículos"], ["entradas", "Entradas"],
    ["saidas", "Saídas"], ["quedas_camera", "Quedas de câmera"],
  ];
  const el = h(`<div class="dash">
    <form class="card row" id="r-form">
      <label>De<input type="date" name="start" value="${dayStr(start)}" max="${today()}" required></label>
      <label>Até<input type="date" name="end" value="${dayStr(end)}" max="${today()}" required></label>
      <div class="auto row" style="gap:6px">${[["7", "7 dias"], ["30", "30 dias"], ["90", "90 dias"]].map(([n, t]) => `<button type="button" class="auto" data-days="${n}">${t}</button>`).join("")}</div>
      <button class="primary auto">Gerar relatório</button>
      <button type="button" class="auto" id="r-csv">Exportar planilha (CSV)</button>
      <button type="button" class="auto" id="r-print">Imprimir</button>
    </form>
    <div class="kpis" id="r-kpis"></div>
    <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="report"></span>Indicadores por dia</h3></div>
      <div class="table-wrap"><table class="rep-table" id="r-table"></table></div></div>
    <div class="dash-row" style="grid-template-columns:1fr 1fr">
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="plate"></span>Placas mais vistas</h3></div><div id="r-plates"></div></div>
      <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="camera"></span>Câmeras com mais eventos</h3></div><div id="r-cams"></div></div>
    </div>
  </div>`);
  page().append(el);
  const form = $("#r-form", el);
  $$("[data-days]", el).forEach((b) => b.addEventListener("click", () => {
    const s = new Date(); s.setDate(s.getDate() - (+b.dataset.days - 1));
    form.start.value = dayStr(s); form.end.value = today(); load();
  }));
  form.addEventListener("submit", (e) => { e.preventDefault(); load(); });
  $("#r-csv", el).addEventListener("click", () => {
    const a = document.createElement("a");
    a.href = `/api/reports.csv?start=${form.start.value}&end=${form.end.value}`;
    a.download = `relatorio_${form.start.value}_${form.end.value}.csv`;
    a.click();
  });
  $("#r-print", el).addEventListener("click", () => window.print());
  async function load() {
    let r;
    try { r = await api(`/api/reports?start=${form.start.value}&end=${form.end.value}`); } catch (e) { showError(e); return; }
    const t = r.totals;
    const box = $("#r-kpis", el);
    box.innerHTML = "";
    box.append(
      kpi({ label: "Eventos no período", value: fmtNum(t.eventos), icon: "bell", color: "cyan", foot: `${fmtNum(t.alertas)} alertas · ${fmtNum(t.reconhecidos)} reconhecidos` }),
      kpi({ label: "Tempo médio de resposta", value: fmtDur(t.tempo_resposta_s), icon: "clock", color: "green", foot: "dos alertas reconhecidos" }),
      kpi({ label: "Pessoas e veículos", value: fmtNum(t.pessoas + t.veiculos), icon: "users", color: "violet", foot: `${fmtNum(t.pessoas)} pessoas · ${fmtNum(t.veiculos)} veículos` }),
      kpi({ label: "Placas lidas", value: fmtNum(t.placas_distintas), icon: "plate", color: "blue", foot: `${fmtNum(t.placas_bloqueadas)} bloqueada(s) detectada(s)` }),
      kpi({ label: "Fluxo (linhas)", value: fmtNum(t.entradas + t.saidas), icon: "chart", color: "red", foot: `${fmtNum(t.entradas)} entradas · ${fmtNum(t.saidas)} saídas` }),
    );
    paintIcons(box);
    const fmtCell = (k, v) => (k === "tempo_resposta_s" ? fmtDur(v) : fmtNum(v));
    $("#r-table", el).innerHTML = `<thead><tr><th>Dia</th>${COLS.map(([, n]) => `<th>${n}</th>`).join("")}</tr></thead>
      <tbody>${[...r.rows].reverse().map((row) => `<tr><td>${new Date(`${row.dia}T12:00:00`).toLocaleDateString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" })}</td>
        ${COLS.map(([k]) => `<td>${fmtCell(k, row[k])}</td>`).join("")}</tr>`).join("")}</tbody>
      <tfoot><tr><td>Total</td>${COLS.map(([k]) => `<td>${fmtCell(k, t[k])}</td>`).join("")}</tr></tfoot>`;
    $("#r-plates", el).replaceChildren(hBars(r.top_plates.map((p) => ({ label: `${p.plate} (${p.dias} dia${p.dias > 1 ? "s" : ""})`, value: p.n })), SERIES.pessoas));
    $("#r-cams", el).replaceChildren(hBars(r.top_cameras.map((c) => ({ label: camName(c.camera_id), value: c.n })), SERIES.eventos));
  }
  await load();
};

// ------------------------------------------------------------------ Usuários
routes["usuarios"] = async () => {
  const isAdmin = state.user.role === "admin";
  const el = h(`<div class="grid-2" style="max-width:1200px">
    ${isAdmin ? `<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="users"></span>Usuários e perfis de acesso</h3></div>
      <div id="u-list"></div>
      <h3 style="margin:18px 0 8px">Novo usuário</h3>
      <form id="uf" class="row"><label>Usuário<input name="username" required autocomplete="off"></label><label>Senha (mín. 8)<input name="password" type="password" required minlength="8" autocomplete="new-password"></label>
        <label>Perfil<select name="role"><option value="operador">Operador</option><option value="admin">Administrador</option></select></label><button class="primary">Criar</button></form>
      <p class="muted" style="font-size:12px;margin:10px 0 0"><b>Administrador:</b> cadastra câmeras, analíticos, usuários e configurações. <b>Operador:</b> acompanha câmeras, eventos, gravações e relatórios.</p></div>` : ""}
    <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="lock"></span>Minha senha</h3></div>
      <form id="pw" class="stack"><label>Senha atual<input type="password" name="current" required autocomplete="current-password"></label>
      <label>Nova senha (mín. 8)<input type="password" name="new" required minlength="8" autocomplete="new-password"></label><button class="primary">Alterar senha</button></form></div>
  </div>`);
  page().append(el);
  $("#pw", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/me/password", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Senha alterada"); e.target.reset(); } catch (err) { showError(err); }
  });
  if (!isAdmin) return;
  const users = await api("/api/users");
  const list = $("#u-list", el);
  for (const u of users) {
    const row = h(`<div class="user-row"><span class="avatar">${esc(u.username.slice(0, 1).toUpperCase())}</span>
      <span><b>${esc(u.username)}</b>${u.id === state.user.id ? ' <small class="muted">(você)</small>' : ""}</span>
      <span class="badge ${u.role === "admin" ? "warn" : ""}">${u.role === "admin" ? "Administrador" : "Operador"}</span>
      ${u.id !== state.user.id ? `<button class="danger del">Excluir</button>` : "<span></span>"}</div>`);
    $(".del", row)?.addEventListener("click", async () => {
      if (!confirm(`Excluir o usuário ${u.username}?`)) return;
      await api(`/api/users/${u.id}`, { method: "DELETE" }).catch(showError); route();
    });
    list.append(row);
  }
  $("#uf", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/users", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Usuário criado"); route(); } catch (err) { showError(err); }
  });
};
