"use strict";
// Interface web do VMS: JavaScript puro, sem etapa de compilação.

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const page = () => renderTarget || state.active?.el || $("#page");

const state = { user: null, cameras: [], eventTypes: {}, es: null, liveLayout: 4 };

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
function dayStr(d) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
// Roda fn no máximo uma vez a cada `ms` e nunca em paralelo; chamadas no meio viram uma só no fim.
// Usado para recarregar telas quando chegam eventos em rajada (evita tempestade de requisições).
// Tela fora de vista (janela minimizada ou aba do sistema em segundo plano): não vale buscar dados
function offscreen(el) { return document.hidden || !!el?.closest?.(".tab-panel")?.classList.contains("hidden"); }
function throttled(fn, ms) {
  let last = 0, timer = null, running = false, again = false;
  const call = () => { if (!timer) timer = setTimeout(run, Math.max(0, last + ms - Date.now())); };
  async function run() {
    timer = null;
    if (running) { again = true; return; }
    running = true; last = Date.now();
    try { await fn(); } catch { /* a tela mostra o próprio erro */ } finally { running = false; if (again) { again = false; call(); } }
  }
  call.cancel = () => { clearTimeout(timer); timer = null; again = false; };
  return call;
}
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
  // Leituras não podem travar a tela para sempre se o servidor parar de responder
  const limit = opts.timeout ?? (!o.method || o.method === "GET" ? 30000 : 0);
  delete o.timeout;
  let r;
  if (limit && !o.signal) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), limit);
    o.signal = ctl.signal;
    try { r = await fetch(path, o); } catch (e) { throw e.name === "AbortError" ? new Error("O servidor demorou para responder. Tente de novo.") : e; } finally { clearTimeout(t); }
  } else r = await fetch(path, o);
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
  try {
    state.eventTypes = await api("/api/event-types");
    await loadCameras();
  } catch (e) {
    // Servidor reiniciando ou fora do ar: avisa e tenta de novo sozinho
    toast(`Não foi possível carregar os dados do servidor (${e.message}). Tentando de novo…`, "alta");
    setTimeout(boot, 5000);
    return;
  }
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
    if (p.kind === "analytics") document.dispatchEvent(new CustomEvent("vms-analytics", { detail: p }));
    if (p.kind === "count") document.dispatchEvent(new CustomEvent("vms-count", { detail: p }));
    if (p.kind === "notify") toast(`${p.title}: ${p.text}`, "media");
  };
}
function onEvent(ev) {
  document.dispatchEvent(new CustomEvent("vms-event", { detail: ev }));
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
    location.hash = `#/gravacoes?camera=${ev.camera_id}&date=${dayStr(d)}&ts=${ev.ts - 10}`;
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
  const onCount = throttled(() => (offscreen(el) ? null : load()), 3000);
  document.addEventListener("vms-count", onCount);
  await load();
  return () => { onCount.cancel(); document.removeEventListener("vms-count", onCount); };
};

// (O editor de Cercas e Analíticos fica em cercas.js)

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
    if (offscreen(el)) return;
    try { loadAI(await api("/api/system")); } catch { /* tenta de novo */ }
  }, 5000);
  const srvTimer = setInterval(async () => { if (offscreen(el)) return; if (!(await loadServer(false).catch(() => true))) clearInterval(srvTimer); }, 15000);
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

