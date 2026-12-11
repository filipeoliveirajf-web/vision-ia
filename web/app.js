"use strict";
// Interface web do VMS: JavaScript puro, sem etapa de compilação.

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const page = () => renderTarget || state.active?.el || $("#page");

const state = { user: null, cameras: [], eventTypes: {}, es: null, liveLayout: 4, feed: [] };

const CLASSES = ["pessoa", "carro", "moto", "onibus", "caminhao", "bicicleta"];
const CLASS_NAMES = { pessoa: "Pessoa", carro: "Carro", moto: "Moto", onibus: "Ônibus", caminhao: "Caminhão", bicicleta: "Bicicleta" };
const SEVERITY = {
  intrusao: "alta", placa_bloqueada: "alta", rosto_bloqueado: "alta", camera_offline: "alta", lotacao: "media",
  permanencia: "media", linha: "baixa", placa: "baixa", rosto_conhecido: "baixa", rosto_desconhecido: "media", camera_online: "baixa",
  placa_monitorada: "media", placa_nao_autorizada: "alta", gravacao_falha: "alta", disco_cheio: "alta",
  servidor_sobrecarga: "media", processamento_atraso: "media", licenca_vencendo: "media",
};

// ------------------------------------------------------------------ utilitários
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function fmtTime(ts) { return new Date(ts * 1000).toLocaleString("pt-BR"); }
function fmtHour(ts) { return new Date(ts * 1000).toLocaleTimeString("pt-BR"); }
function fmtBytes(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return `${n.toFixed(1)} ${u[i]}`; }
function camName(id) { if (id == null) return "Sistema"; return state.cameras.find((c) => c.id === id)?.name ?? `Câmera ${id}`; }
function uid() { return Math.random().toString(36).slice(2, 8); }
function today() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }

// Permissões do perfil (o servidor confere de novo em cada chamada)
function can(perm) { return !!state.user?.perms?.includes(perm); }
function unlicensed(perm) { return !!state.user?.perms_unlicensed?.includes(perm); }
function companyParam() { return state.company ? `empresa=${state.company}` : ""; }

async function api(path, opts = {}) {
  const o = { ...opts, headers: { ...(opts.headers || {}) } };
  if (state.company) o.headers["x-empresa"] = String(state.company);
  if (o.body && !(o.body instanceof FormData) && typeof o.body !== "string") {
    o.body = JSON.stringify(o.body);
    o.headers["content-type"] = "application/json";
  }
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith("/api/login")) { showLogin(); throw new Error("Sessão expirada"); }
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
  if (typeof closeAllTabs === "function") closeAllTabs();
  $("#shell").classList.add("hidden");
  $("#login").classList.remove("hidden");
  state.es?.close();
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    const r = await api("/api/login", { method: "POST", body: { username: f.get("username"), password: f.get("password"), remember: !!f.get("remember"), code: f.get("code") || "" } });
    if (r.mfa_required) {
      $("#login-code-wrap").classList.remove("hidden");
      $("#login-error").textContent = "";
      $("#login-info").textContent = "Digite o código de 6 dígitos do aplicativo autenticador (ou um código de recuperação).";
      $("#login-code").focus();
      return;
    }
    $("#login-error").textContent = "";
    $("#login-info").textContent = "";
    $("#login-code-wrap").classList.add("hidden");
    e.target.code.value = "";
    boot();
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#login-forgot").addEventListener("click", (e) => {
  e.preventDefault();
  $("#login-info").innerHTML = "Peça ao administrador para redefinir sua senha em <b>Usuários → Redefinir senha</b>. " +
    "Se for o único administrador, no computador servidor abra o <b>Prompt de Comando</b> na pasta do Vision IA e rode " +
    "<code>VisionIA.exe --redefinir-senha seu_usuario</code>: será gerada uma senha temporária.";
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); showLogin(); });

async function boot() {
  try { state.user = await api("/api/me"); } catch { return; }
  $$(".app-name").forEach((el) => (el.textContent = state.user.app_name));
  if (typeof windowTitle === "function") windowTitle(state.user.app_name);
  else document.title = state.user.app_name;
  $("#user-name").textContent = state.user.username;
  $("#user-role").textContent = state.user.role_name + (state.user.company ? ` · ${state.user.company.name}` : "");
  if (state.user.must_change) { forcePasswordChange(); return; }
  if (typeof setupCompanySwitch === "function") await setupCompanySwitch();
  if (typeof licenseBanner === "function") licenseBanner();
  $("#user-avatar").textContent = (state.user.username || "?").slice(0, 1).toUpperCase();
  $("#sidenav").innerHTML = ""; // o menu depende do perfil do usuário
  $("#login").classList.add("hidden");
  $("#shell").classList.remove("hidden");
  state.eventTypes = await api("/api/event-types");
  await loadCameras();
  connectEvents();
  initTabs();
}

async function loadCameras() { state.cameras = await api("/api/cameras"); }

// ------------------------------------------------------------------ eventos em tempo real
function connectEvents() {
  state.es?.close();
  state.es = new EventSource("/api/events/stream" + (state.company ? `?${companyParam()}` : ""));
  state.es.onmessage = (m) => {
    const p = JSON.parse(m.data);
    if (p.kind === "event") onEvent(p.event);
    if (p.kind === "vehicle") document.dispatchEvent(new CustomEvent("vms-vehicle", { detail: p.sighting }));
    if (p.kind === "count") document.dispatchEvent(new CustomEvent("vms-count", { detail: p }));
    if (p.kind === "notify") toast(`${p.title}: ${p.text}`, "media");
  };
}
function onEvent(ev) {
  state.feed.unshift(ev);
  state.feed.length = Math.min(state.feed.length, 100);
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
      ${SEVERITY[ev.type] === "alta" ? (ev.acknowledged ? `<span class="badge ok">Alerta reconhecido</span>` : `<button class="primary" id="ev-ack">Reconhecer alerta</button>`) : ""}
      ${ev.camera_id ? `<button id="ev-rec">Ver gravação deste momento</button>` : ""}
      ${faceTypes.includes(ev.type) && can("face.manage") ? `<button id="ev-enroll">Cadastrar esta pessoa</button>` : ""}
      ${ev.type.startsWith("placa") && can("lpr.manage") ? `<button id="ev-plate">Cadastrar esta placa</button>` : ""}
      ${can("events.handle") ? `<button id="ev-center">Atender na central de eventos</button>` : ""}
    </div>`);
  $("#ev-ack", body)?.addEventListener("click", async (e) => {
    try {
      await api(`/api/events/${ev.id}/ack`, { method: "POST" });
      ev.acknowledged = 1;
      e.target.replaceWith(h(`<span class="badge ok">Alerta reconhecido</span>`));
      document.dispatchEvent(new CustomEvent("vms-ack", { detail: ev }));
    } catch (err) { showError(err); }
  });
  $("#ev-center", body)?.addEventListener("click", () => { closeModal(); openEventCenter(ev.id); });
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

// ------------------------------------------------------------------ Analíticos (editor)
routes["analiticos"] = async (params) => {
  await loadCameras();
  if (!state.cameras.length) { page().append(h(`<div class="card">Cadastre uma câmera primeiro.</div>`)); return; }
  const camOpts = state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  const el = h(`<div class="an-layout">
    <aside class="card an-list">
      <input type="search" id="an-q" placeholder="Buscar câmera ou grupo…" aria-label="Buscar câmera">
      <div class="seg-tabs three"><button data-f="all" class="on">Todas</button><button data-f="on">Ligados</button><button data-f="off">Desligados</button></div>
      <div id="an-items" class="an-items"></div>
      <p class="muted" style="font-size:12px;margin:0">O interruptor liga ou desliga os analíticos da câmera na hora. Clique no nome para editar áreas e linhas.</p>
    </aside>
    <div>
    <div class="toolbar"><h2 id="an-title">Analíticos</h2><select id="cam" class="hidden">${camOpts}</select>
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
    </div></div></div>`);
  page().append(el);
  const cv = $("#cv", el), ctx = cv.getContext("2d");

  // ---------------- lista de câmeras com busca e liga/desliga
  let listFilter = "all";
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
        <button class="an-name" title="Editar analíticos de ${esc(c.name)}"><strong>${esc(c.name)}</strong>
          <small>${esc(c.group_name || "Grupo Padrão")} · ${c.analytics.enabled ? esc(featText(c.analytics)) : "desligados"}</small></button>
        <label class="switch" title="Ligar/desligar analíticos"><input type="checkbox" ${c.analytics.enabled ? "checked" : ""} aria-label="Analíticos de ${esc(c.name)}"><span></span></label></div>`);
      $(".an-name", it).addEventListener("click", () => selectCam(c.id));
      $("input", it).addEventListener("change", async (e) => {
        const on = e.target.checked;
        try {
          const base = cam && c.id === cam.id ? cfg : c.analytics;
          const saved = await api(`/api/cameras/${c.id}/analytics`, { method: "PUT", body: { ...base, enabled: on } });
          c.analytics = saved;
          if (cam && c.id === cam.id) { cfg = structuredClone(saved); renderSide(); draw(); }
          toast(`Analíticos ${on ? "ligados" : "desligados"}: ${c.name}`);
          renderList();
        } catch (err) { e.target.checked = !on; showError(err); }
      });
      box.append(it);
    }
  }
  $("#an-q", el).addEventListener("input", renderList);
  $$(".an-list .seg-tabs button", el).forEach((b) => b.addEventListener("click", () => {
    listFilter = b.dataset.f;
    $$(".an-list .seg-tabs button", el).forEach((x) => x.classList.toggle("on", x === b));
    renderList();
  }));
  const img = new Image();
  let cam = null, cfg = null, tool = null, drawing = null, selected = null;

  function selectCam(id) {
    cam = state.cameras.find((c) => c.id === +id);
    cfg = structuredClone(cam.analytics);
    selected = null; tool = null; drawing = null;
    $("#cam", el).value = cam.id;
    $("#an-title", el).textContent = `Analíticos: ${cam.name}`;
    loadSnap();
    renderSide();
    renderList();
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
    const roi = cfg.lpr?.enabled && cfg.lpr.roi;
    if (roi) {
      const [rx1, ry1] = px([roi[0], roi[1]]), [rx2, ry2] = px([roi[2], roi[3]]);
      ctx.save(); ctx.setLineDash([lw * 4, lw * 3]); ctx.strokeStyle = "#f2c200";
      ctx.strokeRect(rx1, ry1, rx2 - rx1, ry2 - ry1); ctx.restore();
      ctx.fillStyle = "#f2c200"; ctx.fillText("Área de leitura de placas", rx1 + 4, ry1 + Math.max(16, cv.width / 55));
    }
    if (drawing?.points?.length && tool === "roi") {
      const a = px(drawing.points[0]);
      for (const p of drawing.points) { ctx.fillStyle = "#f2c200"; ctx.fillRect(px(p)[0] - 5, px(p)[1] - 5, 10, 10); }
      ctx.fillStyle = "#f2c200"; ctx.fillText("Agora clique no canto oposto", a[0] + 8, a[1] - 8);
    } else if (drawing?.points?.length) {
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
    if ((tool === "line" || tool === "roi") && drawing.points.length === 2) finish();
    draw();
  });
  cv.addEventListener("dblclick", (e) => { e.preventDefault(); if (tool === "zone") finish(); });
  function finish() {
    if (tool === "roi") {
      const [a, b] = drawing.points;
      const r = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
      if (r[2] - r[0] < 0.03 || r[3] - r[1] < 0.03) toast("Área muito pequena: clique em dois cantos opostos");
      else { cfg.lpr.roi = r; cfg.lpr.enabled = true; }
    } else if (tool === "zone") {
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
      cam.analytics = saved; cfg = structuredClone(saved); renderList();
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

  async function lprTest(btn) {
    btn.disabled = true; const label = btn.textContent; btn.textContent = "Lendo…";
    try {
      // Aplica a área e a confiança atuais antes do teste
      const saved = await api(`/api/cameras/${cam.id}/analytics`, { method: "PUT", body: cfg });
      cam.analytics = saved; cfg = structuredClone(saved); renderList();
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
    } catch (e) { showError(e); }
    finally { btn.disabled = false; btn.textContent = label; renderSide(); draw(); }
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
      <label>Onde procurar as placas<select data-k="mode"><option value="veiculos" ${cfg.lpr.mode === "veiculos" ? "selected" : ""}>Nos veículos detectados (câmera de visão geral)</option>
        <option value="quadro_inteiro" ${cfg.lpr.mode === "quadro_inteiro" ? "selected" : ""}>Na área de leitura / imagem inteira (portaria, câmera dedicada)</option></select></label>
      <label>Confiança mínima (0,6 recomendado)<input type="number" step="0.05" min="0.3" max="1" data-k="min_confidence" value="${cfg.lpr.min_confidence}"></label>
      <label>Sentido desta câmera (entradas e saídas)<select data-k="direction"><option value="ambos" ${(cfg.lpr.direction || "ambos") === "ambos" ? "selected" : ""}>Ambos / não se aplica</option>
        <option value="entrada" ${cfg.lpr.direction === "entrada" ? "selected" : ""}>Entrada</option><option value="saida" ${cfg.lpr.direction === "saida" ? "selected" : ""}>Saída</option></select></label>
      <div class="row"><button class="auto" id="lpr-roi">${cfg.lpr.roi ? "Redesenhar área de leitura" : "Desenhar área de leitura"}</button>
        ${cfg.lpr.roi ? '<button class="auto" id="lpr-roi-del">Usar imagem inteira</button>' : ""}
        <button class="auto primary" id="lpr-test">Testar leitura agora</button></div>
      <p class="muted" style="font-size:12px;margin:0">As placas são lidas no <b>fluxo principal</b> (alta resolução), mesmo que a detecção use o fluxo extra.
        Para boa leitura a placa deve ter ~100 px de largura na imagem. A área de leitura (ex.: faixa do portão) deixa a leitura mais precisa e leve.</p></div>`);
    bind(lpr, cfg.lpr, "enabled"); bind(lpr, cfg.lpr, "mode"); bind(lpr, cfg.lpr, "min_confidence", Number); bind(lpr, cfg.lpr, "direction");
    $("#lpr-roi", lpr).addEventListener("click", () => {
      tool = "roi"; drawing = { points: [] };
      $("#hint", el).textContent = "Área de leitura: clique em um canto e depois no canto oposto do retângulo.";
    });
    $("#lpr-roi-del", lpr)?.addEventListener("click", () => { cfg.lpr.roi = null; renderSide(); draw(); });
    $("#lpr-test", lpr).addEventListener("click", (e) => lprTest(e.target));
    side.append(lpr);

    const face = h(`<div class="card stack"><h3>Reconhecimento facial</h3>
      <label class="inline"><input type="checkbox" data-k="enabled" ${cfg.face.enabled ? "checked" : ""}> Identificar rostos das pessoas cadastradas</label>
      <label>Semelhança mínima (maior = mais rigoroso)<input type="number" step="0.05" min="0.2" max="0.9" data-k="threshold" value="${cfg.face.threshold}"></label>
      <label class="inline"><input type="checkbox" data-k="alert_unknown" ${cfg.face.alert_unknown ? "checked" : ""}> Gerar evento para rosto desconhecido</label></div>`);
    bind(face, cfg.face, "enabled"); bind(face, cfg.face, "threshold", Number); bind(face, cfg.face, "alert_unknown");
    side.append(face);
    // Ligar placas ou rostos liga também os analíticos da câmera (sem isso nada é processado)
    for (const card of [lpr, face]) {
      $('[data-k="enabled"]', card).addEventListener("change", (e) => {
        if (e.target.checked && !cfg.enabled) {
          cfg.enabled = true;
          $('[data-k="enabled"]', g).checked = true;
          toast("Analíticos desta câmera ligados. Clique em Salvar para aplicar.");
        }
      });
    }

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
  const isAdmin = can("face.manage");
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
      ${isAdmin ? `<div class="toolbar" style="margin:0"><label class="auto"><span class="link" style="color:var(--accent);cursor:pointer">+ Foto</span><input type="file" accept="image/*" class="hidden ph"></label><a href="/api/persons/${p.id}/export" title="Exportar os dados do titular (LGPD)">Dados do titular</a><button class="danger del">Excluir</button></div>` : ""}</div>`);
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
  const isAdmin = can("lpr.manage");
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
  const isAdmin = can("settings.manage");
  const st = s.storage;
  const el = h(`<div>
    <div class="toolbar"><h2>Configurações do sistema</h2><button class="auto" id="go-users">Usuários e senha</button></div>
    <div class="card stack" id="srv-card"><h3>Servidor e estações (Vision IA Cliente)</h3>
      <p class="muted" style="margin:0">Este computador é o <b>Vision IA Servidor</b>: grava, analisa e guarda tudo. Nos computadores dos operadores, instale o <b>Vision IA Cliente</b> e conecte por um destes endereços (ou clique em "Procurar na rede" no Cliente).</p>
      <div class="toolbar" style="margin:0;gap:8px;flex-wrap:wrap"><label style="min-width:240px">Nome do servidor<input id="srv-name" maxlength="60"></label><button id="srv-save" class="auto">Salvar nome</button><span class="muted" id="srv-msg"></span></div>
      <div><div class="muted" style="font-size:12px;margin-bottom:6px">Endereço para o Cliente</div><div class="srv-addr" id="srv-addr"></div></div>
      <div class="table-wrap"><table><thead><tr><th>Estação</th><th>Usuário</th><th>Endereço IP</th><th>Programa</th><th>Conectado desde</th><th>Situação</th></tr></thead><tbody id="srv-st"></tbody></table></div>
    </div>
    <div class="card stack" id="ai-card"><h3>Desempenho da IA</h3>
      <div class="ai-head"><div class="ai-load"><div class="ai-load-top"><span>Carga da IA</span><b id="ai-pct">—</b></div><div class="ai-meter"><i id="ai-bar"></i></div><div class="muted" id="ai-state"></div></div>
        <div class="ai-facts" id="ai-facts"></div></div>
      <div class="toolbar ai-opts" style="margin:0;gap:14px;flex-wrap:wrap">
        <label style="min-width:260px">Modelo de detecção<select id="ai-model"><option value="preciso">Preciso (YOLOX-S): melhor alcance</option><option value="rapido">Rápido (YOLOX-Tiny): 3 a 4x mais câmeras</option></select></label>
        <label class="inline" title="Quando a imagem não muda, a IA reaproveita o último resultado e confere de novo a cada 2 segundos"><input type="checkbox" id="ai-motion"> Economia por movimento (só analisa quando algo muda)</label>
        <button id="ai-save" class="auto">Salvar</button><span class="muted" id="ai-msg"></span></div>
      <div class="table-wrap"><table><thead><tr><th>Câmera</th><th>Vídeo</th><th>FPS do vídeo</th><th>Análises/s (feitas / pedidas)</th><th>Detector/s</th><th>Análise (ms)</th></tr></thead><tbody id="ai-cams"></tbody></table></div>
      <p class="muted" style="font-size:12px;margin:0" id="ai-foot"></p>
    </div>
    <div class="grid-2">
      <div class="card stack"><h3>Armazenamento</h3>
        <div>Gravações: ${fmtBytes(st.recordings_bytes)}</div>
        <div>Disco: ${fmtBytes(st.disk_free)} livres de ${fmtBytes(st.disk_total)}</div>
        <div>Retenção: ${st.retention_days} dias${st.max_storage_gb ? ` ou ${st.max_storage_gb} GB` : ""}</div>
        <div class="muted" style="font-size:12px">Disco quase cheio (menos de ${fmtBytes(st.min_free_bytes)} livres): as gravações mais antigas são apagadas sozinhas, como num DVR/NVR.</div></div>
      <div class="card stack" id="autostart"><h3>Abrir ao iniciar o Windows</h3>
        <p class="muted">Abre a janela do Vision IA sozinha quando alguém entra no Windows, no computador onde o Vision IA está instalado.</p>
        <label class="inline"><input type="checkbox" id="as-on"> Abrir automaticamente</label>
        <label class="inline"><input type="checkbox" id="as-full"> Em tela cheia (monitor de vigilância)</label>
        <div class="toolbar" style="margin:0"><button class="primary" id="as-save">Salvar</button><span class="muted" id="as-msg"></span></div></div>
    </div></div>`);
  $("#go-users", el).addEventListener("click", () => openModule("usuarios"));
  page().append(el);
  const fmtTime = (t) => new Date(t * 1000).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const loadServer = async (first) => {
    if (!el.isConnected) return false;
    const sv = await api("/api/server");
    if (first) $("#srv-name", el).value = sv.server_name;
    $("#srv-addr", el).innerHTML = (sv.addresses.length ? sv.addresses : ["(sem rede)"]).map((ip) => `<code>${esc(ip)}:${sv.port}</code>`).join("");
    $("#srv-st", el).innerHTML = sv.stations.length ? sv.stations.map((st) => `<tr>
      <td>${esc(st.station || (st.local ? "Este computador" : "—"))}${st.window ? ` <span class="muted">(${esc(st.window)})</span>` : ""}</td>
      <td>${esc(st.user)}</td><td>${esc(st.ip)}</td><td>${esc(st.client)}</td><td>${fmtTime(st.since)}</td>
      <td>${st.online ? '<span class="st-on">● conectado</span>' : `<span class="st-off">desconectado às ${fmtTime(st.last).split(" ").pop()}</span>`}</td></tr>`).join("")
      : `<tr><td colspan="6" class="muted">Nenhuma estação conectada ainda.</td></tr>`;
    return true;
  };
  await loadServer(true);
  const accelName = (p) => ({ DmlExecutionProvider: "Placa de vídeo (DirectML)", CUDAExecutionProvider: "Placa de vídeo NVIDIA (CUDA)",
    TensorrtExecutionProvider: "Placa de vídeo NVIDIA (TensorRT)", OpenVINOExecutionProvider: "Intel OpenVINO",
    CoreMLExecutionProvider: "Apple CoreML", CPUExecutionProvider: "Processador" }[p] || p);
  const loadAI = (sys) => {
    const a = sys.ai, d = a.engines.detector, pl = a.engines.plates;
    const pct = d ? Math.round(d.utilization * 100) : 0;
    $("#ai-pct", el).textContent = d ? `${pct}%` : "parada";
    const bar = $("#ai-bar", el);
    bar.style.width = `${d ? Math.max(2, pct) : 0}%`;
    bar.className = pct >= 90 ? "hi" : pct >= 70 ? "mid" : "";
    $("#ai-state", el).innerHTML = !a.cameras ? "Nenhuma câmera com analíticos ligados."
      : a.behind ? `<span class="st-off">No limite: ${a.behind} câmera(s) recebendo menos análises do que o pedido.</span> Use o modelo rápido, reduza as análises por segundo ou divida as câmeras entre servidores.`
      : pct >= 85 ? "Perto do limite, mas todas as câmeras estão sendo analisadas no ritmo pedido."
      : '<span class="st-on">● Com folga: todas as câmeras estão sendo analisadas no ritmo pedido.</span>';
    const saved = a.done_fps ? Math.max(0, Math.round((1 - a.detect_fps / a.done_fps) * 100)) : 0;
    const p = a.plan;
    $("#ai-facts", el).innerHTML = [
      ["Acelerador", `${accelName(d?.provider || p.accelerator)}${p.devices.length > 1 ? ` · ${p.devices.length} placas` : ""}`],
      ["Sessões em paralelo", `${p.workers} · lote de até ${d ? d.max_batch : p.max_batch}${d && !d.batched ? " (modelo sem lote)" : ""}`],
      ["Câmeras com analíticos", `${a.cameras}${a.lpr_cameras ? ` · ${a.lpr_cameras} com placas` : ""}${a.face_cameras ? ` · ${a.face_cameras} com rostos` : ""}`],
      ["Análises por segundo", `${a.done_fps} de ${a.wanted_fps} pedidas`],
      ["Detector", d ? `${d.per_second}/s · ${d.avg_ms} ms por lote · espera ${d.wait_ms} ms` : "—"],
      ["Economia por movimento", a.settings.motion_saver ? `${saved}% das análises sem precisar do detector` : "desligada"],
      ["Leitura de placas", pl ? `${accelName(pl.provider)} · ${pl.workers} leitor(es) · ${Math.round(pl.utilization * 100)}% de uso` : "—"],
      ["Processador", `${sys.cpu_count} núcleos · carga ${sys.load.map((x) => x.toFixed(1)).join(" / ")}`],
    ].map(([k, v]) => `<div><span class="muted">${k}</span><b>${esc(String(v))}</b></div>`).join("");
    const cams = Object.values(sys.cameras);
    $("#ai-cams", el).innerHTML = cams.map((c) => {
      const r = c.analytics_fps;
      const slow = r && c.online && r[0] < c.analytics_target * 0.7;
      return `<tr><td>${esc(camName(c.id))}</td><td>${c.decoding ? "processando" : "em espera"}</td><td>${c.fps}</td>
        <td>${r ? `<span class="${slow ? "st-off" : ""}">${r[0]} / ${c.analytics_target}</span>` : '<span class="muted">desligados</span>'}</td>
        <td>${r ? r[1] : ""}</td><td>${r ? c.analytics_ms : ""}</td></tr>`;
    }).join("");
    $("#ai-foot", el).textContent = `${cams.filter((c) => c.decoding).length} de ${cams.length} câmeras processando vídeo agora. As demais ficam em espera (só gravam) até alguém assistir ou ligar os analíticos.`;
  };
  loadAI(s);
  const aiSet = await api("/api/ai/settings");
  $("#ai-model", el).value = aiSet.model;
  $("#ai-motion", el).checked = aiSet.motion_saver;
  if (aiSet.env_model) { $("#ai-model", el).disabled = true; $("#ai-model", el).title = "Definido por VMS_DETECTOR_MODEL no arquivo de configuração"; }
  if (!isAdmin) $$(".ai-opts select, .ai-opts input, .ai-opts button", el).forEach((i) => (i.disabled = true));
  $("#ai-save", el).addEventListener("click", async () => {
    try {
      await api("/api/ai/settings", { method: "PUT", body: { model: $("#ai-model", el).value, motion_saver: $("#ai-motion", el).checked } });
      $("#ai-msg", el).textContent = "Salvo. Vale já para as próximas análises.";
    } catch (err) { showError(err); }
  });
  const aiTimer = setInterval(async () => {
    if (!el.isConnected) return clearInterval(aiTimer);
    try { loadAI(await api("/api/system")); } catch { /* tenta de novo */ }
  }, 5000);
  const srvTimer = setInterval(async () => { if (!(await loadServer(false).catch(() => true))) clearInterval(srvTimer); }, 15000);
  if (!isAdmin) { $("#srv-name", el).disabled = true; $("#srv-save", el).disabled = true; }
  $("#srv-save", el).addEventListener("click", async () => {
    try {
      const r = await api("/api/server", { method: "PUT", body: { name: $("#srv-name", el).value } });
      $("#srv-name", el).value = r.name;
      $("#srv-msg", el).textContent = "Nome salvo. Os clientes passam a mostrar o novo nome.";
      const ts = $("#top-server span:last-child");
      if (ts) ts.textContent = r.name;
      if (typeof windowTitle === "function") { SERVER_NAME = r.name; windowTitle(state.user.app_name); }
    } catch (err) { showError(err); }
  });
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
};

// ------------------------------------------------------------------ início

