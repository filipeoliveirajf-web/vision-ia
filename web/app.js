"use strict";
// Interface web do VMS: JavaScript puro, sem etapa de compilação.

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const page = () => $("#page");

const state = { user: null, cameras: [], eventTypes: {}, es: null, liveLayout: 4, feed: [] };

const CLASSES = ["pessoa", "carro", "moto", "onibus", "caminhao", "bicicleta"];
const CLASS_NAMES = { pessoa: "Pessoa", carro: "Carro", moto: "Moto", onibus: "Ônibus", caminhao: "Caminhão", bicicleta: "Bicicleta" };
const SEVERITY = {
  intrusao: "alta", placa_bloqueada: "alta", rosto_bloqueado: "alta", camera_offline: "alta", lotacao: "media",
  permanencia: "media", linha: "baixa", placa: "baixa", rosto_conhecido: "baixa", rosto_desconhecido: "media", camera_online: "baixa",
};

// ------------------------------------------------------------------ utilitários
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function fmtTime(ts) { return new Date(ts * 1000).toLocaleString("pt-BR"); }
function fmtHour(ts) { return new Date(ts * 1000).toLocaleTimeString("pt-BR"); }
function fmtBytes(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return `${n.toFixed(1)} ${u[i]}`; }
function camName(id) { return state.cameras.find((c) => c.id === id)?.name ?? `Câmera ${id}`; }
function uid() { return Math.random().toString(36).slice(2, 8); }
function today() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }

async function api(path, opts = {}) {
  const o = { ...opts, headers: { ...(opts.headers || {}) } };
  if (o.body && !(o.body instanceof FormData) && typeof o.body !== "string") {
    o.body = JSON.stringify(o.body);
    o.headers["content-type"] = "application/json";
  }
  const r = await fetch(path, o);
  if (r.status === 401) { showLogin(); throw new Error("Sessão expirada"); }
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(msg);
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
}

function toast(msg, sev = "baixa") {
  const el = h(`<div class="toast ${sev}">${esc(msg)}</div>`);
  const box = $("#toasts");
  box.append(el);
  while (box.children.length > 4) box.firstElementChild.remove();
  setTimeout(() => el.remove(), sev === "alta" ? 8000 : 4000);
}
function showError(e) { toast(e.message || String(e), "alta"); }

function openModal(html) {
  $("#modal-content").innerHTML = html;
  $("#modal").classList.remove("hidden");
  return $("#modal-content");
}
function closeModal() { $("#modal").classList.add("hidden"); $("#modal-content").innerHTML = ""; }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal" || e.target.classList.contains("modal-close")) closeModal(); });

// ------------------------------------------------------------------ login
function showLogin() {
  $("#shell").classList.add("hidden");
  $("#login").classList.remove("hidden");
  state.es?.close();
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api("/api/login", { method: "POST", body: { username: f.get("username"), password: f.get("password"), remember: !!f.get("remember") } });
    $("#login-error").textContent = "";
    boot();
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); showLogin(); });

async function boot() {
  try { state.user = await api("/api/me"); } catch { return; }
  $$(".app-name").forEach((el) => (el.textContent = state.user.app_name));
  document.title = state.user.app_name;
  $("#user-name").textContent = state.user.username;
  $("#login").classList.add("hidden");
  $("#shell").classList.remove("hidden");
  state.eventTypes = await api("/api/event-types");
  await loadCameras();
  connectEvents();
  route();
}

async function loadCameras() { state.cameras = await api("/api/cameras"); }

// ------------------------------------------------------------------ eventos em tempo real
function connectEvents() {
  state.es?.close();
  state.es = new EventSource("/api/events/stream");
  state.es.onmessage = (m) => {
    const p = JSON.parse(m.data);
    if (p.kind === "event") onEvent(p.event);
    if (p.kind === "count") document.dispatchEvent(new CustomEvent("vms-count", { detail: p }));
  };
}
function onEvent(ev) {
  state.feed.unshift(ev);
  state.feed.length = Math.min(state.feed.length, 100);
  const sev = SEVERITY[ev.type] || "baixa";
  if (sev === "alta") toast(`${camName(ev.camera_id)}: ${ev.title}`, "alta");
  document.dispatchEvent(new CustomEvent("vms-event", { detail: ev }));
}

function eventItem(ev) {
  const sev = SEVERITY[ev.type] || "baixa";
  const img = ev.snapshot ? `<img src="/media/snapshots/${ev.snapshot}" loading="lazy" alt="">` : `<img alt="">`;
  const el = h(`<div class="feed-item sev-${sev}">${img}<div><div>${esc(ev.title)}</div>
    <div class="t">${esc(camName(ev.camera_id))} · ${fmtHour(ev.ts)}</div></div></div>`);
  el.addEventListener("click", () => showEvent(ev));
  return el;
}

function showEvent(ev) {
  const data = Object.entries(ev.data || {}).map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join("");
  const faceTypes = ["rosto_desconhecido", "rosto_conhecido", "rosto_bloqueado"];
  const body = openModal(`
    <h3>${esc(ev.title)}</h3>
    <p class="muted">${esc(camName(ev.camera_id))} · ${fmtTime(ev.ts)} · ${esc(state.eventTypes[ev.type] || ev.type)}</p>
    ${ev.snapshot ? `<img class="full" src="/media/snapshots/${ev.snapshot}" alt="">` : ""}
    <table>${data}</table>
    <div class="toolbar" style="margin-top:12px">
      ${ev.camera_id ? `<button id="ev-rec">Ver gravação deste momento</button>` : ""}
      ${faceTypes.includes(ev.type) && state.user.role === "admin" ? `<button id="ev-enroll">Cadastrar esta pessoa</button>` : ""}
      ${ev.type.startsWith("placa") && state.user.role === "admin" ? `<button id="ev-plate">Cadastrar esta placa</button>` : ""}
    </div>`);
  $("#ev-rec", body)?.addEventListener("click", () => {
    closeModal();
    const d = new Date(ev.ts * 1000);
    location.hash = `#/gravacoes?camera=${ev.camera_id}&date=${d.toISOString().slice(0, 10)}&ts=${ev.ts - 10}`;
  });
  $("#ev-enroll", body)?.addEventListener("click", async () => {
    const name = prompt("Nome da pessoa:");
    if (!name) return;
    const list = confirm("Marcar como BLOQUEADA? (OK = bloqueada, Cancelar = conhecida)") ? "bloqueado" : "conhecido";
    const fd = new FormData(); fd.append("name", name); fd.append("list", list);
    try { await api(`/api/persons/from-event/${ev.id}`, { method: "POST", body: fd }); toast("Pessoa cadastrada"); closeModal(); }
    catch (e) { showError(e); }
  });
  $("#ev-plate", body)?.addEventListener("click", async () => {
    const list = prompt("Lista (permitida, bloqueada ou monitorada):", "permitida");
    if (!list) return;
    try { await api("/api/plates", { method: "POST", body: { plate: ev.data.plate, list } }); toast("Placa cadastrada"); closeModal(); }
    catch (e) { showError(e); }
  });
}

// ------------------------------------------------------------------ rotas
const routes = {};
let cleanup = null;
function route() {
  const [path, qs] = (location.hash.slice(2) || "ao-vivo").split("?");
  const params = new URLSearchParams(qs || "");
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === path));
  if (cleanup) { cleanup(); cleanup = null; }
  page().innerHTML = "";
  const fn = routes[path] || routes["ao-vivo"];
  Promise.resolve(fn(params)).then((c) => { if (typeof c === "function") cleanup = c; }).catch(showError);
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ Ao vivo
routes["ao-vivo"] = async () => {
  await loadCameras();
  const cams = state.cameras.filter((c) => c.enabled);
  const el = h(`<div>
    <div class="toolbar"><h2>Ao vivo</h2>
      <label class="inline">Mosaico <select id="layout">${[1, 4, 9, 16].map((n) => `<option ${n === state.liveLayout ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="inline"><input type="checkbox" id="ov" checked> Mostrar analíticos</label>
    </div>
    <div class="live-layout"><div id="grid" class="video-grid"></div>
      <div><h3>Eventos recentes</h3><div id="feed" class="feed"></div></div></div></div>`);
  page().append(el);
  const grid = $("#grid", el);

  function render() {
    const n = state.liveLayout;
    const cols = Math.ceil(Math.sqrt(n));
    grid.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
    grid.innerHTML = "";
    if (!cams.length) {
      grid.append(h(`<div class="card">Nenhuma câmera cadastrada. <a href="#/cameras">Cadastrar câmera</a></div>`));
      return;
    }
    const ov = $("#ov", el).checked ? 1 : 0;
    for (let i = 0; i < n; i++) {
      const c = cams[i];
      if (!c) { grid.append(h(`<div class="tile empty">—</div>`)); continue; }
      const online = c.status?.online;
      const tile = h(`<div class="tile" data-cam="${c.id}">
        <img src="/api/cameras/${c.id}/live?overlay=${ov}&fps=${n > 4 ? 5 : 10}" alt="${esc(c.name)}">
        <span class="label">${esc(c.name)}</span>
        <span class="state badge ${online ? "ok" : "danger"}" title="${esc(c.status?.live_error || "")}">${online ? "● ao vivo" : "sem sinal"}</span></div>`);
      tile.addEventListener("click", () => {
        openModal(`<h3>${esc(c.name)}</h3><img class="full" src="/api/cameras/${c.id}/live?overlay=${ov}&fps=15" alt="">`);
      });
      grid.append(tile);
    }
  }
  $("#layout", el).addEventListener("change", (e) => { state.liveLayout = +e.target.value; render(); });
  $("#ov", el).addEventListener("change", render);
  render();

  const feed = $("#feed", el);
  const recent = await api("/api/events?limit=30");
  recent.forEach((ev) => feed.append(eventItem(ev)));
  const onEv = (e) => {
    feed.prepend(eventItem(e.detail));
    while (feed.children.length > 50) feed.lastChild.remove();
    if (SEVERITY[e.detail.type] === "alta") {
      const t = $(`.tile[data-cam="${e.detail.camera_id}"]`, grid);
      if (t) { t.classList.add("alert"); setTimeout(() => t.classList.remove("alert"), 5000); }
    }
  };
  document.addEventListener("vms-event", onEv);
  return () => {
    document.removeEventListener("vms-event", onEv);
    $$("img", grid).forEach((i) => (i.src = "")); // encerra os fluxos de vídeo
    closeModal();
  };
};

// ------------------------------------------------------------------ Eventos
routes["eventos"] = async () => {
  await loadCameras();
  const typeOpts = Object.entries(state.eventTypes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  const el = h(`<div>
    <div class="toolbar"><h2>Eventos</h2></div>
    <form id="f" class="card row" style="margin-bottom:14px">
      <label>Câmera<select name="camera_id"><option value="">Todas</option>${camOpts}</select></label>
      <label>Tipo<select name="type"><option value="">Todos</option>${typeOpts}</select></label>
      <label>De<input type="datetime-local" name="since"></label>
      <label>Até<input type="datetime-local" name="until"></label>
      <label>Busca (placa, nome…)<input name="q"></label>
      <button class="primary">Filtrar</button>
    </form>
    <div class="card table-wrap"><table><thead><tr><th>Foto</th><th>Evento</th><th>Câmera</th><th>Data/hora</th></tr></thead><tbody id="tb"></tbody></table>
    <div class="toolbar" style="margin-top:10px"><button id="more">Carregar mais</button></div></div></div>`);
  page().append(el);
  let offset = 0;
  async function load(reset) {
    if (reset) { offset = 0; $("#tb", el).innerHTML = ""; }
    const f = new FormData($("#f", el));
    const p = new URLSearchParams({ limit: 50, offset });
    for (const k of ["camera_id", "type", "q"]) if (f.get(k)) p.set(k, f.get(k));
    for (const k of ["since", "until"]) if (f.get(k)) p.set(k, new Date(f.get(k)).getTime() / 1000);
    const rows = await api(`/api/events?${p}`);
    offset += rows.length;
    for (const ev of rows) {
      const sev = SEVERITY[ev.type] || "baixa";
      const tr = h(`<tr><td>${ev.snapshot ? `<img class="thumb" src="/media/snapshots/${ev.snapshot}" loading="lazy" alt="">` : ""}</td>
        <td><span class="badge ${sev === "alta" ? "danger" : sev === "media" ? "warn" : ""}">${esc(state.eventTypes[ev.type] || ev.type)}</span><br>${esc(ev.title)}</td>
        <td>${esc(camName(ev.camera_id))}</td><td>${fmtTime(ev.ts)}</td></tr>`);
      tr.style.cursor = "pointer";
      tr.addEventListener("click", () => showEvent(ev));
      $("#tb", el).append(tr);
    }
    $("#more", el).disabled = rows.length < 50;
  }
  $("#f", el).addEventListener("submit", (e) => { e.preventDefault(); load(true).catch(showError); });
  $("#more", el).addEventListener("click", () => load(false).catch(showError));
  await load(true);
};

// ------------------------------------------------------------------ Gravações
routes["gravacoes"] = async (params) => {
  await loadCameras();
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  const el = h(`<div>
    <div class="toolbar"><h2>Gravações</h2></div>
    <div class="card stack">
      <div class="row">
        <label>Câmera<select id="cam">${camOpts}</select></label>
        <label>Dia<input type="date" id="day"></label>
      </div>
      <div><div id="tl" class="timeline"></div><div class="hours">${[0, 3, 6, 9, 12, 15, 18, 21, 24].map((x) => `<span>${x}h</span>`).join("")}</div></div>
      <p class="muted" id="info">Clique na linha do tempo para assistir. Verde = gravado, vermelho = evento.</p>
      <video id="vid" controls playsinline></video>
      <div class="row">
        <label>Exportar de<input type="time" step="1" id="ex-from"></label>
        <label>até<input type="time" step="1" id="ex-to"></label>
        <button id="ex">Exportar trecho (MP4)</button>
      </div>
    </div></div>`);
  page().append(el);
  const cam = $("#cam", el), day = $("#day", el), tl = $("#tl", el), vid = $("#vid", el);
  if (params.get("camera")) cam.value = params.get("camera");
  day.value = params.get("date") || today();
  let data = { segments: [], events: [] }, dayStart = 0, current = null;

  async function load() {
    data = await api(`/api/recordings?camera_id=${cam.value}&date=${day.value}`);
    const [y, m, d] = day.value.split("-").map(Number);
    dayStart = new Date(y, m - 1, d).getTime() / 1000;
    tl.innerHTML = "";
    for (const s of data.segments) {
      const l = ((s.start_ts - dayStart) / 86400) * 100;
      const w = Math.max(0.15, (((s.end_ts || s.start_ts) - s.start_ts) / 86400) * 100);
      tl.append(h(`<div class="seg" style="left:${l}%;width:${w}%"></div>`));
    }
    for (const e of data.events) {
      const ev = h(`<div class="evt" title="${esc(fmtHour(e.ts) + " " + e.title)}" style="left:${((e.ts - dayStart) / 86400) * 100}%"></div>`);
      tl.append(ev);
    }
    tl.append(h(`<div class="cursor" style="left:0"></div>`));
    $("#info", el).textContent = data.segments.length
      ? `${data.segments.length} trecho(s) gravado(s) e ${data.events.length} evento(s) neste dia.`
      : "Sem gravações neste dia.";
  }
  function playAt(ts) {
    const seg = data.segments.find((s) => ts >= s.start_ts && ts <= (s.end_ts || s.start_ts) + 1)
      || data.segments.find((s) => s.start_ts >= ts);
    if (!seg) { toast("Sem gravação nesse horário"); return; }
    const offset = Math.max(0, ts - seg.start_ts);
    if (current !== seg.path) { vid.src = `/media/recordings/${seg.path}`; current = seg.path; }
    vid.onloadedmetadata = () => { vid.currentTime = offset; vid.play().catch(() => {}); };
    if (vid.readyState >= 1) { vid.currentTime = offset; vid.play().catch(() => {}); }
    vid.dataset.start = seg.start_ts;
    const t = new Date(ts * 1000);
    $("#ex-from", el).value = t.toTimeString().slice(0, 8);
    $("#ex-to", el).value = new Date((ts + 60) * 1000).toTimeString().slice(0, 8);
  }
  vid.addEventListener("timeupdate", () => {
    const ts = +vid.dataset.start + vid.currentTime;
    const c = $(".cursor", tl);
    if (c) c.style.left = `${((ts - dayStart) / 86400) * 100}%`;
  });
  vid.addEventListener("ended", () => {
    const i = data.segments.findIndex((s) => s.path === current);
    if (data.segments[i + 1]) playAt(data.segments[i + 1].start_ts);
  });
  tl.addEventListener("click", (e) => {
    const r = tl.getBoundingClientRect();
    playAt(dayStart + ((e.clientX - r.left) / r.width) * 86400);
  });
  cam.addEventListener("change", load);
  day.addEventListener("change", load);
  $("#ex", el).addEventListener("click", async () => {
    const toTs = (v) => { const [hh, mm, ss] = v.split(":").map(Number); return dayStart + hh * 3600 + mm * 60 + (ss || 0); };
    const from = $("#ex-from", el).value, to = $("#ex-to", el).value;
    if (!from || !to) { toast("Informe o início e o fim"); return; }
    try {
      toast("Gerando arquivo…");
      const r = await api("/api/recordings/export", { method: "POST", body: { camera_id: +cam.value, start: toTs(from), end: toTs(to) } });
      const blob = await r.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `camera${cam.value}_${day.value}_${from.replaceAll(":", "")}.mp4`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { showError(e); }
  });
  await load();
  if (params.get("ts")) playAt(+params.get("ts"));
  return () => { vid.pause(); vid.removeAttribute("src"); vid.load(); };
};

// ------------------------------------------------------------------ Contagem
routes["contagem"] = async () => {
  await loadCameras();
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  const el = h(`<div>
    <div class="toolbar"><h2>Contagem de fluxo</h2>
      <select id="cam" class="auto"><option value="">Todas as câmeras</option>${camOpts}</select>
      <select id="per" class="auto"><option value="hoje">Hoje (por hora)</option><option value="7d">Últimos 7 dias (por dia)</option><option value="1h">Última hora (por minuto)</option></select>
    </div>
    <div id="out"></div></div>`);
  page().append(el);

  async function load() {
    const per = $("#per", el).value;
    const now = Date.now() / 1000;
    const d0 = new Date(); d0.setHours(0, 0, 0, 0);
    const conf = { hoje: [d0.getTime() / 1000, "hour", 3600], "7d": [now - 7 * 86400, "day", 86400], "1h": [now - 3600, "minute", 60] }[per];
    const p = new URLSearchParams({ since: conf[0], group: conf[1] });
    if ($("#cam", el).value) p.set("camera_id", $("#cam", el).value);
    const rows = await api(`/api/counts?${p}`);
    const ruleNames = {};
    for (const c of state.cameras) for (const l of c.analytics.lines || []) ruleNames[`${c.id}:${l.id}`] = `${c.name} — ${l.name}`;
    const byRule = {};
    for (const r of rows) {
      const k = `${r.camera_id}:${r.rule_id}`;
      (byRule[k] ||= { entrada: 0, saida: 0, labels: {}, buckets: {} });
      byRule[k][r.direction] += r.n;
      byRule[k].labels[r.label] = (byRule[k].labels[r.label] || 0) + r.n;
      const b = (byRule[k].buckets[r.t] ||= { entrada: 0, saida: 0 });
      b[r.direction] += r.n;
    }
    const out = $("#out", el);
    out.innerHTML = "";
    const keys = Object.keys(byRule);
    if (!keys.length) {
      out.append(h(`<div class="card muted">Nenhuma contagem no período. Crie uma linha de contagem em <a href="#/analiticos">Analíticos</a>.</div>`));
      return;
    }
    for (const k of keys) {
      const r = byRule[k];
      const starts = [];
      for (let t = Math.floor(conf[0] / conf[2]) * conf[2]; t <= now; t += conf[2]) starts.push(t);
      const max = Math.max(1, ...starts.map((t) => (r.buckets[t]?.entrada || 0) + (r.buckets[t]?.saida || 0)));
      const bars = starts.map((t) => {
        const b = r.buckets[t] || { entrada: 0, saida: 0 };
        const label = conf[1] === "day" ? new Date(t * 1000).toLocaleDateString("pt-BR") : fmtHour(t).slice(0, 5);
        return `<div class="b" title="${label}: ${b.entrada} entradas, ${b.saida} saídas">
          <div class="in" style="height:${(b.entrada / max) * 160}px"></div><div class="out" style="height:${(b.saida / max) * 160}px"></div></div>`;
      }).join("");
      const labels = Object.entries(r.labels).map(([l, n]) => `${CLASS_NAMES[l] || l}: ${n}`).join(" · ");
      out.append(h(`<div class="card" style="margin-bottom:14px">
        <h3>${esc(ruleNames[k] || k)}</h3>
        <div class="stats">
          <div><div class="muted">Entradas</div><div class="stat" style="color:var(--ok)">${r.entrada}</div></div>
          <div><div class="muted">Saídas</div><div class="stat" style="color:var(--warn)">${r.saida}</div></div>
          <div><div class="muted">Total</div><div class="stat">${r.entrada + r.saida}</div></div>
        </div>
        <div class="bars">${bars}</div>
        <p class="muted">${esc(labels)} · <span style="color:var(--ok)">■</span> entradas <span style="color:var(--warn)">■</span> saídas</p></div>`));
    }
  }
  $("#cam", el).addEventListener("change", load);
  $("#per", el).addEventListener("change", load);
  let timer = null;
  const onCount = () => { clearTimeout(timer); timer = setTimeout(() => load().catch(() => {}), 1500); };
  document.addEventListener("vms-count", onCount);
  await load();
  return () => document.removeEventListener("vms-count", onCount);
};

// ------------------------------------------------------------------ Câmeras
const URL_TEMPLATES = [
  ["Intelbras / Dahua", "rtsp://usuario:senha@IP:554/cam/realmonitor?channel=1&subtype=0", "rtsp://usuario:senha@IP:554/cam/realmonitor?channel=1&subtype=1"],
  ["Hikvision", "rtsp://usuario:senha@IP:554/Streaming/Channels/101", "rtsp://usuario:senha@IP:554/Streaming/Channels/102"],
  ["Axis", "rtsp://usuario:senha@IP/axis-media/media.amp", ""],
  ["Uniview", "rtsp://usuario:senha@IP:554/unicast/c1/s0/live", "rtsp://usuario:senha@IP:554/unicast/c1/s1/live"],
  ["Genérica ONVIF", "rtsp://usuario:senha@IP:554/", ""],
];

routes["cameras"] = async () => {
  await loadCameras();
  const isAdmin = state.user.role === "admin";
  const el = h(`<div>
    <div class="toolbar"><h2>Câmeras</h2>${isAdmin ? `<button class="primary" id="add">Adicionar câmera</button>` : ""}</div>
    <div class="card table-wrap"><table><thead><tr><th>Nome</th><th>Situação</th><th>Resolução</th><th>Gravação</th><th>Analíticos</th><th></th></tr></thead><tbody id="tb"></tbody></table></div></div>`);
  page().append(el);
  for (const c of state.cameras) {
    const s = c.status || {};
    const a = c.analytics;
    const feats = [a.zones?.length && "cerca", a.lines?.length && "linha", a.lpr?.enabled && "placas", a.face?.enabled && "rostos"].filter(Boolean);
    const tr = h(`<tr>
      <td>${esc(c.name)}</td>
      <td>${!c.enabled ? `<span class="badge">desativada</span>` : s.online ? `<span class="badge ok">online · ${s.fps} fps</span>` : `<span class="badge danger">sem sinal</span>`}
        ${s.live_error && !s.online ? `<div class="muted" style="font-size:12px">${esc(s.live_error)}</div>` : ""}
        ${s.live_note ? `<div class="muted" style="font-size:12px">${esc(s.live_note)}</div>` : ""}</td>
      <td>${s.resolution?.[0] ? s.resolution.join("×") : "—"}</td>
      <td>${c.record ? (s.recording ? `<span class="badge ok">gravando</span>` : `<span class="badge warn" title="${esc(s.record_error || "")}">parada</span>`) : "desligada"}</td>
      <td>${a.enabled ? esc(feats.join(", ") || "detecção") : "desligados"}</td>
      <td>${isAdmin ? `<button class="edit">Editar</button> <button class="danger del">Excluir</button>` : ""}</td></tr>`);
    $(".edit", tr)?.addEventListener("click", () => cameraForm(c));
    $(".del", tr)?.addEventListener("click", async () => {
      if (!confirm(`Excluir a câmera "${c.name}"? As gravações já feitas continuam no disco até a retenção apagá-las.`)) return;
      await api(`/api/cameras/${c.id}`, { method: "DELETE" }).catch(showError);
      route();
    });
    $("#tb", el).append(tr);
  }
  $("#add", el)?.addEventListener("click", () => cameraForm(null));
};

function cameraForm(c) {
  const tpl = URL_TEMPLATES.map((t, i) => `<option value="${i}">${esc(t[0])}</option>`).join("");
  const body = openModal(`<h3>${c ? "Editar câmera" : "Nova câmera"}</h3>
    <form id="cf" class="stack">
      <label>Nome<input name="name" required value="${esc(c?.name || "")}"></label>
      <label>Modelo de endereço (preenche o formato da marca)<select id="tpl"><option value="">—</option>${tpl}</select></label>
      <label>Endereço do fluxo principal (gravação) — RTSP, HTTP ou arquivo<input name="main_url" required value="${esc(c?.main_url || "")}" placeholder="rtsp://usuario:senha@192.168.1.10:554/..."></label>
      <label>Endereço do fluxo secundário (opcional: usado no ao vivo e nos analíticos, economiza CPU)<input name="sub_url" value="${esc(c?.sub_url || "")}"></label>
      <div class="row">
        <label class="inline"><input type="checkbox" name="enabled" ${c?.enabled === 0 ? "" : "checked"}> Ativa</label>
        <label class="inline"><input type="checkbox" name="record" ${c?.record === 0 ? "" : "checked"}> Gravar continuamente</label>
      </div>
      <div class="toolbar"><button type="button" id="probe">Testar conexão</button><span id="probe-out" class="muted"></span></div>
      <div class="toolbar"><button class="primary">Salvar</button></div>
    </form>`);
  $("#tpl", body).addEventListener("change", (e) => {
    const t = URL_TEMPLATES[e.target.value];
    if (!t) return;
    body.querySelector("[name=main_url]").value = t[1];
    body.querySelector("[name=sub_url]").value = t[2];
  });
  $("#probe", body).addEventListener("click", async () => {
    const out = $("#probe-out", body);
    out.textContent = "Testando…";
    const test = async (label, url) => {
      if (!url) return "";
      try {
        const r = await api("/api/cameras/probe", { method: "POST", body: { url } });
        if (!r.ok) return `${label}: falhou (${r.error})`;
        const v = r.streams.find((s) => s.codec_type === "video");
        const warn = v && /hevc|h265/i.test(v.codec_name) ? " (H.265: a reprodução de gravações no navegador pode falhar; prefira H.264)" : "";
        return `${label}: OK, ${v ? `${v.codec_name} ${v.width}×${v.height}` : "sem vídeo"}${warn}`;
      } catch (e) { return `${label}: ${e.message}`; }
    };
    const main = await test("Principal", body.querySelector("[name=main_url]").value);
    const sub = await test("Secundário", body.querySelector("[name=sub_url]").value);
    out.innerHTML = [main, sub].filter(Boolean).map(esc).join("<br>");
  });
  $("#cf", body).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const payload = { name: f.get("name"), main_url: f.get("main_url"), sub_url: f.get("sub_url") || null, enabled: !!f.get("enabled"), record: !!f.get("record") };
    try {
      await api(c ? `/api/cameras/${c.id}` : "/api/cameras", { method: c ? "PUT" : "POST", body: payload });
      closeModal();
      toast("Câmera salva");
      route();
    } catch (err) { showError(err); }
  });
}

// ------------------------------------------------------------------ Analíticos (editor)
routes["analiticos"] = async (params) => {
  await loadCameras();
  if (!state.cameras.length) { page().append(h(`<div class="card">Cadastre uma câmera primeiro.</div>`)); return; }
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  const el = h(`<div>
    <div class="toolbar"><h2>Analíticos</h2><select id="cam" class="auto">${camOpts}</select>
      <button id="snap">Atualizar imagem</button><button class="primary" id="save">Salvar</button></div>
    <div class="editor">
      <div>
        <div class="toolbar">
          <button id="add-zone">+ Área (cerca virtual)</button>
          <button id="add-line">+ Linha (cruzamento/contagem)</button>
          <span class="muted" id="hint">Selecione uma ferramenta e clique na imagem.</span>
        </div>
        <div class="canvas-wrap"><canvas id="cv"></canvas></div>
      </div>
      <div class="stack" id="side"></div>
    </div></div>`);
  page().append(el);
  const cv = $("#cv", el), ctx = cv.getContext("2d");
  const img = new Image();
  let cam = null, cfg = null, tool = null, drawing = null, selected = null;

  function selectCam(id) {
    cam = state.cameras.find((c) => c.id === +id);
    cfg = structuredClone(cam.analytics);
    selected = null; tool = null; drawing = null;
    $("#cam", el).value = cam.id;
    loadSnap();
    renderSide();
  }
  function loadSnap() {
    img.onload = () => { cv.width = img.naturalWidth; cv.height = img.naturalHeight; draw(); };
    img.onerror = () => { cv.width = 1280; cv.height = 720; draw(); toast("Sem imagem da câmera no momento"); };
    img.src = `/api/cameras/${cam.id}/snapshot.jpg?t=${Date.now()}`;
  }
  function px(p) { return [p[0] * cv.width, p[1] * cv.height]; }
  function draw() {
    ctx.clearRect(0, 0, cv.width, cv.height);
    if (img.complete && img.naturalWidth) ctx.drawImage(img, 0, 0);
    const lw = Math.max(2, cv.width / 400);
    ctx.lineWidth = lw;
    ctx.font = `${Math.max(14, cv.width / 60)}px system-ui`;
    for (const z of cfg.zones) {
      if (z.points.length < 2) continue;
      ctx.beginPath();
      z.points.forEach((p, i) => (i ? ctx.lineTo(...px(p)) : ctx.moveTo(...px(p))));
      ctx.closePath();
      ctx.fillStyle = z.id === selected ? "rgba(47,129,247,.30)" : "rgba(248,81,73,.22)";
      ctx.strokeStyle = z.id === selected ? "#2f81f7" : "#f85149";
      ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.fillText(z.name, ...px(z.points[0]));
    }
    for (const l of cfg.lines) {
      const [ax, ay] = px(l.a), [bx, by] = px(l.b);
      ctx.strokeStyle = l.id === selected ? "#2f81f7" : "#d16bff";
      ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
      // Seta indicando o sentido de "entrada"
      const mx = (ax + bx) / 2, my = (ay + by) / 2, dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len, ny = dx / len, s = Math.max(20, cv.width / 40);
      ctx.beginPath(); ctx.moveTo(mx + nx * s, my + ny * s); ctx.lineTo(mx - nx * s, my - ny * s); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(mx - nx * s, my - ny * s);
      ctx.lineTo(mx - nx * s * 0.5 + dx / len * s * 0.4, my - ny * s * 0.5 + dy / len * s * 0.4);
      ctx.moveTo(mx - nx * s, my - ny * s);
      ctx.lineTo(mx - nx * s * 0.5 - dx / len * s * 0.4, my - ny * s * 0.5 - dy / len * s * 0.4); ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.fillText(`${l.name} (seta = entrada)`, ax, ay - 6);
    }
    if (drawing?.points?.length) {
      ctx.strokeStyle = "#2ea043"; ctx.beginPath();
      drawing.points.forEach((p, i) => (i ? ctx.lineTo(...px(p)) : ctx.moveTo(...px(p))));
      ctx.stroke();
      for (const p of drawing.points) { ctx.fillStyle = "#2ea043"; ctx.fillRect(px(p)[0] - 4, px(p)[1] - 4, 8, 8); }
    }
  }
  function pos(e) {
    const r = cv.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
  }
  cv.addEventListener("click", (e) => {
    if (!tool) return;
    drawing.points.push(pos(e));
    if (tool === "line" && drawing.points.length === 2) finish();
    draw();
  });
  cv.addEventListener("dblclick", (e) => { e.preventDefault(); if (tool === "zone") finish(); });
  function finish() {
    if (tool === "zone") {
      const pts = drawing.points.filter((p, i, a) => i === 0 || Math.hypot(p[0] - a[i - 1][0], p[1] - a[i - 1][1]) > 0.005);
      if (pts.length >= 3) {
        const z = { id: uid(), name: `Área ${cfg.zones.length + 1}`, points: pts, classes: ["pessoa"], mode: "intrusao", dwell_seconds: 10, max_objects: 0, schedule: null };
        cfg.zones.push(z); selected = z.id;
      } else toast("Uma área precisa de pelo menos 3 pontos");
    } else {
      const l = { id: uid(), name: `Linha ${cfg.lines.length + 1}`, a: drawing.points[0], b: drawing.points[1], classes: ["pessoa"], direction: "ambos", count: true, alert: false, schedule: null };
      cfg.lines.push(l); selected = l.id;
    }
    tool = null; drawing = null;
    $("#hint", el).textContent = "Selecione uma ferramenta e clique na imagem.";
    cfg.enabled = true;
    renderSide(); draw();
  }
  $("#add-zone", el).addEventListener("click", () => { tool = "zone"; drawing = { points: [] }; $("#hint", el).textContent = "Clique para marcar os cantos da área. Duplo clique para terminar."; });
  $("#add-line", el).addEventListener("click", () => { tool = "line"; drawing = { points: [] }; $("#hint", el).textContent = "Clique no início e no fim da linha."; });
  $("#cam", el).addEventListener("change", (e) => selectCam(e.target.value));
  $("#snap", el).addEventListener("click", loadSnap);
  $("#save", el).addEventListener("click", async () => {
    try {
      const saved = await api(`/api/cameras/${cam.id}/analytics`, { method: "PUT", body: cfg });
      cam.analytics = saved; cfg = structuredClone(saved);
      toast("Analíticos salvos e aplicados");
    } catch (e) { showError(e); }
  });

  function classChecks(list, onChange) {
    const w = h(`<div class="checks">${CLASSES.map((c) => `<label class="inline"><input type="checkbox" value="${c}" ${list.includes(c) ? "checked" : ""}>${CLASS_NAMES[c]}</label>`).join("")}</div>`);
    w.addEventListener("change", () => onChange($$("input:checked", w).map((i) => i.value)));
    return w;
  }
  function bind(root, obj, key, conv = (v) => v) {
    const i = $(`[data-k="${key}"]`, root);
    if (!i) return;
    i.addEventListener(i.type === "checkbox" ? "change" : "input", () => {
      obj[key] = conv(i.type === "checkbox" ? i.checked : i.value);
      draw();
    });
  }
  function scheduleFields(obj) {
    const s = obj.schedule || {};
    const w = h(`<div class="row"><label>Ativo de<input type="time" data-s="start" value="${s.start || ""}"></label><label>até<input type="time" data-s="end" value="${s.end || ""}"></label></div>`);
    w.addEventListener("input", () => {
      const start = $("[data-s=start]", w).value, end = $("[data-s=end]", w).value;
      obj.schedule = start && end ? { start, end } : null;
    });
    return w;
  }

  function renderSide() {
    const side = $("#side", el);
    side.innerHTML = "";
    const g = h(`<div class="card stack"><h3>Geral</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.enabled ? "checked" : ""}> Analíticos ligados nesta câmera</label>
      <div class="row"><label>Análises por segundo<input type="number" min="1" max="15" data-k="fps" value="${cfg.fps}"></label>
      <label>Confiança mínima<input type="number" min="0.1" max="0.95" step="0.05" data-k="confidence" value="${cfg.confidence}"></label></div>
      <div><div class="muted">Detectar</div><div id="gcls"></div></div></div>`);
    bind(g, cfg, "enabled"); bind(g, cfg, "fps", Number); bind(g, cfg, "confidence", Number);
    $("#gcls", g).append(classChecks(cfg.classes, (v) => (cfg.classes = v)));
    side.append(g);

    const lpr = h(`<div class="card stack"><h3>Leitura de placas (LPR)</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.lpr.enabled ? "checked" : ""}> Ler placas</label>
      <label>Modo<select data-k="mode"><option value="veiculos" ${cfg.lpr.mode === "veiculos" ? "selected" : ""}>Nos veículos detectados (câmera de visão geral)</option>
        <option value="quadro_inteiro" ${cfg.lpr.mode === "quadro_inteiro" ? "selected" : ""}>Na imagem inteira (câmera dedicada de portaria)</option></select></label>
      <label>Confiança mínima<input type="number" step="0.05" min="0.3" max="1" data-k="min_confidence" value="${cfg.lpr.min_confidence}"></label></div>`);
    bind(lpr, cfg.lpr, "enabled"); bind(lpr, cfg.lpr, "mode"); bind(lpr, cfg.lpr, "min_confidence", Number);
    side.append(lpr);

    const face = h(`<div class="card stack"><h3>Reconhecimento facial</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.face.enabled ? "checked" : ""}> Identificar rostos das pessoas cadastradas</label>
      <label>Semelhança mínima (maior = mais rigoroso)<input type="number" step="0.05" min="0.2" max="0.9" data-k="threshold" value="${cfg.face.threshold}"></label>
      <label class="inline"><input type="checkbox" data-k="alert_unknown" ${cfg.face.alert_unknown ? "checked" : ""}> Gerar evento para rosto desconhecido</label></div>`);
    bind(face, cfg.face, "enabled"); bind(face, cfg.face, "threshold", Number); bind(face, cfg.face, "alert_unknown");
    side.append(face);

    for (const z of cfg.zones) {
      const r = h(`<div class="card rule ${z.id === selected ? "selected" : ""}">
        <div class="row"><label>Área<input data-k="name" value="${esc(z.name)}"></label><button class="danger auto del">Remover</button></div>
        <label>Regra<select data-k="mode">
          <option value="intrusao" ${z.mode === "intrusao" ? "selected" : ""}>Intrusão (alerta ao entrar)</option>
          <option value="permanencia" ${z.mode === "permanencia" ? "selected" : ""}>Permanência (alerta se ficar parado)</option></select></label>
        <div class="row"><label>Segundos de permanência<input type="number" min="1" data-k="dwell_seconds" value="${z.dwell_seconds ?? 10}"></label>
        <label>Lotação máxima (0 = sem limite)<input type="number" min="0" data-k="max_objects" value="${z.max_objects ?? 0}"></label></div>
        <div class="cls"></div></div>`);
      bind(r, z, "name"); bind(r, z, "mode"); bind(r, z, "dwell_seconds", Number); bind(r, z, "max_objects", Number);
      $(".cls", r).append(classChecks(z.classes || [], (v) => (z.classes = v)));
      r.append(scheduleFields(z));
      $(".del", r).addEventListener("click", () => { cfg.zones = cfg.zones.filter((x) => x !== z); renderSide(); draw(); });
      r.addEventListener("click", () => { if (selected !== z.id) { selected = z.id; draw(); $$(".rule", side).forEach((x) => x.classList.remove("selected")); r.classList.add("selected"); } });
      side.append(r);
    }
    for (const l of cfg.lines) {
      const r = h(`<div class="card rule ${l.id === selected ? "selected" : ""}">
        <div class="row"><label>Linha<input data-k="name" value="${esc(l.name)}"></label><button class="danger auto del">Remover</button></div>
        <label>Sentido considerado<select data-k="direction">
          <option value="ambos" ${l.direction === "ambos" ? "selected" : ""}>Ambos</option>
          <option value="entrada" ${l.direction === "entrada" ? "selected" : ""}>Só entrada (sentido da seta)</option>
          <option value="saida" ${l.direction === "saida" ? "selected" : ""}>Só saída</option></select></label>
        <div class="row"><label class="inline"><input type="checkbox" data-k="count" ${l.count ? "checked" : ""}> Contar fluxo</label>
        <label class="inline"><input type="checkbox" data-k="alert" ${l.alert ? "checked" : ""}> Gerar alerta ao cruzar</label>
        <button class="auto inv">Inverter sentido</button></div>
        <div class="cls"></div></div>`);
      bind(r, l, "name"); bind(r, l, "direction"); bind(r, l, "count"); bind(r, l, "alert");
      $(".cls", r).append(classChecks(l.classes || [], (v) => (l.classes = v)));
      r.append(scheduleFields(l));
      $(".inv", r).addEventListener("click", () => { [l.a, l.b] = [l.b, l.a]; draw(); });
      $(".del", r).addEventListener("click", () => { cfg.lines = cfg.lines.filter((x) => x !== l); renderSide(); draw(); });
      r.addEventListener("click", () => { if (selected !== l.id) { selected = l.id; draw(); $$(".rule", side).forEach((x) => x.classList.remove("selected")); r.classList.add("selected"); } });
      side.append(r);
    }
  }
  selectCam(params.get("camera") || state.cameras[0].id);
};

// ------------------------------------------------------------------ Pessoas
const LISTS_P = { conhecido: "Conhecido", vip: "VIP", bloqueado: "Bloqueado" };
routes["pessoas"] = async () => {
  const isAdmin = state.user.role === "admin";
  const people = await api("/api/persons");
  const el = h(`<div>
    <div class="toolbar"><h2>Pessoas cadastradas</h2>${isAdmin ? `<button class="primary" id="add">Cadastrar pessoa</button>` : ""}</div>
    <p class="muted">Use fotos nítidas e de frente, de preferência 2 a 5 por pessoa. Rostos de câmeras também podem ser cadastrados a partir de um evento.</p>
    <div class="people" id="list"></div></div>`);
  page().append(el);
  if (!people.length) $("#list", el).append(h(`<div class="card muted">Ninguém cadastrado ainda.</div>`));
  for (const p of people) {
    const card = h(`<div class="card person">
      <div class="toolbar" style="margin:0"><strong>${esc(p.name)}</strong><span class="badge ${p.list === "bloqueado" ? "danger" : p.list === "vip" ? "warn" : "ok"}">${LISTS_P[p.list] || p.list}</span></div>
      <div class="photos">${p.photos.map((f) => `<img src="/media/faces/${f}" alt="">`).join("")}</div>
      ${p.notes ? `<p class="muted">${esc(p.notes)}</p>` : ""}
      ${isAdmin ? `<div class="toolbar" style="margin:0"><label class="auto"><span class="link" style="color:var(--accent);cursor:pointer">+ Foto</span><input type="file" accept="image/*" class="hidden ph"></label><button class="danger del">Excluir</button></div>` : ""}</div>`);
    $(".ph", card)?.addEventListener("change", async (e) => {
      const fd = new FormData(); fd.append("photo", e.target.files[0]);
      try { await api(`/api/persons/${p.id}/photos`, { method: "POST", body: fd }); toast("Foto adicionada"); route(); } catch (err) { showError(err); }
    });
    $(".del", card)?.addEventListener("click", async () => {
      if (!confirm(`Excluir ${p.name} e todas as fotos?`)) return;
      await api(`/api/persons/${p.id}`, { method: "DELETE" }).catch(showError); route();
    });
    $("#list", el).append(card);
  }
  $("#add", el)?.addEventListener("click", () => {
    const body = openModal(`<h3>Cadastrar pessoa</h3><form id="pf" class="stack">
      <label>Nome<input name="name" required></label>
      <label>Lista<select name="list">${Object.entries(LISTS_P).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
      <label>Observações<input name="notes"></label>
      <label>Fotos do rosto<input type="file" name="photos" accept="image/*" multiple required></label>
      <p class="muted">Dados biométricos são dados sensíveis pela LGPD: cadastre apenas com base legal (ex.: consentimento ou segurança) e informe as pessoas sobre o monitoramento.</p>
      <button class="primary">Salvar</button></form>`);
    $("#pf", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const r = await api("/api/persons", { method: "POST", body: new FormData(e.target) });
        if (r.errors?.length) toast(`Algumas fotos foram ignoradas: ${r.errors.join("; ")}`);
        closeModal(); route();
      } catch (err) { showError(err); }
    });
  });
};

// ------------------------------------------------------------------ Placas
const LISTS_V = { permitida: "Permitida", monitorada: "Monitorada", bloqueada: "Bloqueada" };
routes["placas"] = async () => {
  const isAdmin = state.user.role === "admin";
  const plates = await api("/api/plates");
  const el = h(`<div>
    <div class="toolbar"><h2>Placas cadastradas</h2></div>
    ${isAdmin ? `<form id="nf" class="card row" style="margin-bottom:14px">
      <label>Placa<input name="plate" required placeholder="ABC1D23" maxlength="8"></label>
      <label>Lista<select name="list">${Object.entries(LISTS_V).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
      <label>Responsável<input name="owner"></label>
      <label>Observações<input name="notes"></label>
      <button class="primary">Adicionar</button></form>` : ""}
    <div class="card table-wrap"><table><thead><tr><th>Placa</th><th>Lista</th><th>Responsável</th><th>Observações</th><th></th></tr></thead><tbody id="tb"></tbody></table></div>
    <p class="muted">Placa bloqueada gera alerta imediato. Todas as leituras aparecem em Eventos (busque pela placa).</p></div>`);
  page().append(el);
  for (const p of plates) {
    const tr = h(`<tr><td><strong>${esc(p.plate)}</strong></td><td><span class="badge ${p.list === "bloqueada" ? "danger" : p.list === "monitorada" ? "warn" : "ok"}">${LISTS_V[p.list] || p.list}</span></td>
      <td>${esc(p.owner || "")}</td><td>${esc(p.notes || "")}</td><td>${isAdmin ? `<button class="danger del">Excluir</button>` : ""}</td></tr>`);
    $(".del", tr)?.addEventListener("click", async () => { await api(`/api/plates/${p.id}`, { method: "DELETE" }).catch(showError); route(); });
    $("#tb", el).append(tr);
  }
  $("#nf", el)?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/plates", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); route(); } catch (err) { showError(err); }
  });
};

// ------------------------------------------------------------------ Sistema
routes["sistema"] = async () => {
  const s = await api("/api/system");
  const isAdmin = state.user.role === "admin";
  const st = s.storage;
  const el = h(`<div>
    <div class="toolbar"><h2>Sistema</h2></div>
    <div class="grid-2">
      <div class="card stack"><h3>Desempenho</h3>
        <div>Processadores: ${s.cpu_count} · carga: ${s.load.map((x) => x.toFixed(2)).join(" / ")}</div>
        <div>Aceleração da IA: ${esc(s.ai_providers.join(", "))}</div>
        <div>Modelo de detecção: ${esc(s.detector_model)} · reconhecimento facial: ${esc(s.face_model)}</div>
        <table><thead><tr><th>Câmera</th><th>FPS</th><th>Análise (ms)</th></tr></thead><tbody>
        ${Object.values(s.cameras).map((c) => `<tr><td>${esc(camName(c.id))}</td><td>${c.fps}</td><td>${c.analytics_ms}</td></tr>`).join("")}</tbody></table></div>
      <div class="card stack"><h3>Armazenamento</h3>
        <div>Gravações: ${fmtBytes(st.recordings_bytes)}</div>
        <div>Disco: ${fmtBytes(st.disk_free)} livres de ${fmtBytes(st.disk_total)}</div>
        <div>Retenção: ${st.retention_days} dias${st.max_storage_gb ? ` ou ${st.max_storage_gb} GB` : ""}</div></div>
      <div class="card stack" id="autostart"><h3>Abrir ao iniciar o Windows</h3>
        <p class="muted">Abre a janela do Vision IA sozinha quando alguém entra no Windows, no computador onde o Vision IA está instalado.</p>
        <label class="inline"><input type="checkbox" id="as-on"> Abrir automaticamente</label>
        <label class="inline"><input type="checkbox" id="as-full"> Em tela cheia (monitor de vigilância)</label>
        <div class="toolbar" style="margin:0"><button class="primary" id="as-save">Salvar</button><span class="muted" id="as-msg"></span></div></div>
      <div class="card stack"><h3>Minha senha</h3>
        <form id="pw" class="stack"><label>Senha atual<input type="password" name="current" required></label>
        <label>Nova senha (mín. 8)<input type="password" name="new" required minlength="8"></label><button class="primary">Alterar</button></form></div>
      ${isAdmin ? `<div class="card stack"><h3>Usuários</h3><table><tbody id="users"></tbody></table>
        <form id="uf" class="row"><label>Usuário<input name="username" required></label><label>Senha<input name="password" type="password" required minlength="8"></label>
        <label>Perfil<select name="role"><option value="operador">Operador</option><option value="admin">Administrador</option></select></label><button>Criar</button></form></div>` : ""}
    </div></div>`);
  page().append(el);
  const as = await api("/api/system/autostart");
  $("#as-on", el).checked = as.enabled;
  $("#as-full", el).checked = as.fullscreen;
  if (!as.supported || !isAdmin) {
    $$("#autostart input, #autostart button", el).forEach((i) => (i.disabled = true));
    $("#as-msg", el).textContent = !as.supported ? "Disponível apenas no Windows." : "Apenas administradores podem alterar.";
  }
  $("#as-save", el).addEventListener("click", async () => {
    try {
      const r = await api("/api/system/autostart", { method: "PUT", body: { enabled: $("#as-on", el).checked, fullscreen: $("#as-full", el).checked } });
      $("#as-msg", el).textContent = r.enabled ? `Ativado${r.fullscreen ? " (tela cheia)" : ""}. Vale a partir do próximo login no Windows.` : "Desativado.";
    } catch (err) { showError(err); }
  });
  $("#pw", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/me/password", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Senha alterada"); e.target.reset(); } catch (err) { showError(err); }
  });
  if (isAdmin) {
    const users = await api("/api/users");
    for (const u of users) {
      const tr = h(`<tr><td>${esc(u.username)}</td><td>${u.role === "admin" ? "Administrador" : "Operador"}</td><td>${u.id !== state.user.id ? `<button class="danger del">Excluir</button>` : ""}</td></tr>`);
      $(".del", tr)?.addEventListener("click", async () => { await api(`/api/users/${u.id}`, { method: "DELETE" }).catch(showError); route(); });
      $("#users", el).append(tr);
    }
    $("#uf", el).addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("/api/users", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); route(); } catch (err) { showError(err); }
    });
  }
};

// ------------------------------------------------------------------ início
api("/api/info").then((i) => { $$(".app-name").forEach((el) => (el.textContent = i.app_name)); document.title = i.app_name; }).catch(() => {});
fetch("/api/me").then((r) => (r.ok ? boot() : showLogin()));
