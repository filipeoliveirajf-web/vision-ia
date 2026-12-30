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
function fmtTime(ts) { return new Date(ts * 1000).toLocaleString(LOCALE); }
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
function fmtHour(ts) { return new Date(ts * 1000).toLocaleTimeString(LOCALE); }
function fmtBytes(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return `${n.toFixed(1)} ${u[i]}`; }
function camName(id) { if (id == null) return "Sistema"; return state.cameras.find((c) => c.id === id)?.name ?? `Câmera ${id}`; }
function uid() { return Math.random().toString(36).slice(2, 8); }
function today() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }

// Permissões do perfil (o servidor confere de novo em cada chamada)
function can(perm) { return !!state.user?.perms?.includes(perm); }
function unlicensed(perm) { return !!state.user?.perms_unlicensed?.includes(perm); }
// Interface simples (tela do operador): só Monitoramento com os alertas, Eventos e Reprodução.
// Quem decide é o servidor, pelo perfil ou pelo cadastro do usuário (/api/me → interface).
function simpleUI() { return state.user?.interface === "simples"; }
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
    try { localStorage.setItem("vision.remember", JSON.stringify(!!f.get("remember"))); } catch { /* sem armazenamento local */ }
    state.loginPassword = f.get("password");   // só até entrar: a troca obrigatória não a pede de novo
    await boot();
    state.loginPassword = null;
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#login-forgot").addEventListener("click", (e) => {
  e.preventDefault();
  $("#login-info").innerHTML = "Peça ao administrador para redefinir sua senha em <b>Usuários → Definir senha</b>. " +
    "Se for o único administrador, no computador servidor abra o <b>Prompt de Comando</b> na pasta do Vision IA e rode " +
    "<code>VisionIA.exe --redefinir-senha seu_usuario</code>: será gerada uma senha temporária.";
});

async function boot() {
  try { state.user = await api("/api/me"); } catch { return; }
  $$(".app-name").forEach((el) => (el.textContent = state.user.app_name));
  if (typeof windowTitle === "function") windowTitle(state.user.app_name);
  else document.title = state.user.app_name;
  $("#user-name").textContent = state.user.username;
  // Empresa ao lado do perfil só quando o servidor atende várias empresas
  $("#user-role").textContent = state.user.role_name + (state.user.company && state.user.multiempresa ? ` · ${state.user.company.name}` : "");
  if (state.user.must_change) { forcePasswordChange(); return; }
  if (typeof setupCompanySwitch === "function") await setupCompanySwitch();
  if (typeof licenseBanner === "function") licenseBanner();
  $("#user-avatar").textContent = (state.user.username || "?").slice(0, 1).toUpperCase();
  $("#sidenav").innerHTML = ""; // o menu depende do perfil do usuário
  document.body.classList.toggle("ui-simples", simpleUI());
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
    if (p.kind === "face") document.dispatchEvent(new CustomEvent("vms-face", { detail: p }));
    if (p.kind === "analytics") document.dispatchEvent(new CustomEvent("vms-analytics", { detail: p }));
    if (p.kind === "count") document.dispatchEvent(new CustomEvent("vms-count", { detail: p }));
    if (p.kind === "notify") toast(`${p.title}: ${p.text}`, "media");
  };
}
function onEvent(ev) {
  document.dispatchEvent(new CustomEvent("vms-event", { detail: ev }));
}

// Dados do evento com nome de gente; o que só serve ao programa (identificadores, versões) não aparece
const EVENT_FIELDS = {
  plate: "Placa", list: "Lista", owner: "Responsável", direction: "Sentido", confidence: "Confiança da leitura", rule: "Regra", observacao: "Observação",
  name: "Pessoa", similarity: "Similaridade", threshold: "Limiar", collection: "Coleção", quality: "Qualidade da imagem", validation: "Validação",
  zone_name: "Área", line_name: "Linha", label: "Objeto", count: "Quantidade", limit: "Limite", seconds: "Tempo na área", color: "Cor", model: "Modelo",
  cpu: "Processador", percent: "Uso", cameras: "Câmeras", servico: "Serviço", reinicios: "Reinícios", erro: "Erro", detalhe: "Detalhe", divergencias: "Divergências",
  versao_restaurada: "Versão restaurada", versao_com_problema: "Versão com problema", aviso: "Aviso",
};
function eventDataRows(data) {
  const pct = new Set(["confidence", "similarity", "threshold", "quality"]);
  return Object.entries(data || {}).filter(([k, v]) => EVENT_FIELDS[k] && v !== null && v !== "" && (Array.isArray(v) || typeof v !== "object") && !(k === "model" && data.similarity != null))
    .map(([k, v]) => {
      const val = pct.has(k) && typeof v === "number" && v <= 1 ? `${Math.round(v * 100)}%` : k === "label" ? CLASS_NAMES[v] || v : k === "seconds" ? `${Math.round(v)} s`
        : k === "cpu" || k === "percent" ? `${Math.round(v)}%` : k === "direction" ? { in: "entrada", out: "saída" }[v] || v : Array.isArray(v) ? v.join(", ") : v;
      return `<tr><th>${EVENT_FIELDS[k]}</th><td>${esc(val)}</td></tr>`;
    }).join("");
}

function showEvent(ev) {
  const data = eventDataRows(ev.data);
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
    const name = await askText("Nome da pessoa:");
    if (!name) return;
    const list = await askText("Lista desta pessoa", "conhecido", [["conhecido", "Liberado"], ["suspeito", "Suspeito"], ["bloqueado", "Bloqueado"]]);
    if (!list) return;
    const fd = new FormData(); fd.append("name", name); fd.append("list", list);
    try { await api(`/api/persons/from-event/${ev.id}`, { method: "POST", body: fd }); toast("Pessoa cadastrada"); closeModal(); }
    catch (e) { showError(e); }
  });
  $("#ev-plate", body)?.addEventListener("click", async () => {
    const list = await askText("Lista desta placa", "permitida", [["permitida", "Liberada"], ["monitorada", "Suspeita"], ["bloqueada", "Bloqueada"]]);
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
      out.append(h(`<div class="card muted">Nenhuma contagem no período. Crie uma linha de contagem em <a href="#/analiticos">Cercas e analíticos</a>.</div>`));
      return;
    }
    for (const k of keys) {
      const r = byRule[k];
      const starts = [];
      for (let t = Math.floor(conf[0] / conf[2]) * conf[2]; t <= now; t += conf[2]) starts.push(t);
      const max = Math.max(1, ...starts.map((t) => (r.buckets[t]?.entrada || 0) + (r.buckets[t]?.saida || 0)));
      const bars = starts.map((t) => {
        const b = r.buckets[t] || { entrada: 0, saida: 0 };
        const label = conf[1] === "day" ? new Date(t * 1000).toLocaleDateString(LOCALE) : fmtHour(t).slice(0, 5);
        return `<div class="b" title="${label}: ${b.entrada} entradas, ${b.saida} saídas">
          <div class="in" style="height:${(b.entrada / max) * 160}px"></div><div class="out" style="height:${(b.saida / max) * 160}px"></div></div>`;
      }).join("");
      const labels = Object.entries(r.labels).map(([l, n]) => `${CLASS_NAMES[l] || l}: ${n}`).join(" · ");
      out.append(h(`<div class="card" style="margin-bottom:14px">
        <h3>${esc(ruleNames[k] || `${camName(+k.split(":")[0])} — linha removida`)}</h3>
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

// ------------------------------------------------------------------ Placas
const LISTS_V = { permitida: "Liberada", monitorada: "Suspeita", bloqueada: "Bloqueada", visitante: "Visitante" };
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
  const el = h(`<div class="page-stack">
    <div class="card stack" id="srv-card"><h3>Identificação do servidor</h3>
      <p class="muted" style="margin:0">Nos computadores dos operadores, instale o <b>Vision IA Cliente</b> e conecte por um destes endereços (ou clique em "Procurar na rede").</p>
      <div class="toolbar" style="margin:0;gap:8px;flex-wrap:wrap"><label style="min-width:240px">Nome do servidor<input id="srv-name" maxlength="60"></label><button id="srv-save" class="auto">Salvar nome</button><span class="muted" id="srv-msg"></span></div>
      <div><div class="muted" style="font-size:12px;margin-bottom:6px">Endereço para o Cliente</div><div class="srv-addr" id="srv-addr"></div></div>
    </div>
    <div class="card stack" id="ai-card"><h3>Desempenho da IA</h3>
      <div class="ai-head"><div class="ai-load"><div class="ai-load-top"><span>Carga da IA</span><b id="ai-pct">—</b></div><div class="ai-meter"><i id="ai-bar"></i></div><div class="muted" id="ai-state"></div></div></div>
      <div class="toolbar ai-opts" style="margin:0;gap:14px;flex-wrap:wrap">
        <label style="min-width:260px">Modelo de detecção<select id="ai-model"><option value="preciso">Preciso (YOLOX-S): melhor alcance</option><option value="rapido">Rápido (YOLOX-Tiny): 3 a 4x mais câmeras</option></select></label>
        <label class="inline" title="Quando a imagem não muda, a IA reaproveita o último resultado e confere de novo a cada 2 segundos"><input type="checkbox" id="ai-motion"> Economia por movimento (só analisa quando algo muda)</label>
        <label style="min-width:200px" title="Parte da capacidade medida que é dividida entre as câmeras. O resto fica de folga para a fila continuar curta e as análises saírem sem atraso">Carga máxima da IA<select id="ai-carga">${[50, 60, 70, 75, 80, 85, 90, 95].map((v) => `<option value="${v}">${v}%${v === 85 ? " (recomendado)" : ""}</option>`).join("")}</select></label>
        <span id="ai-gpu-opts" style="display:contents"></span>
        <button id="ai-save" class="auto">Salvar</button><span class="muted" id="ai-msg"></span></div>
      <div class="ai-cap stack" id="ai-cap"><div class="toolbar" style="margin:0;gap:10px;flex-wrap:wrap"><b>Capacidade medida neste servidor</b>
        <button id="ai-medir" class="auto" title="Roda o detector como está configurado (modelo, placas, sessões) por alguns segundos e mede quantas imagens por segundo ele aguenta">Medir capacidade</button><span class="muted" id="ai-cap-msg"></span></div>
        <div id="ai-cap-body" class="muted">Carregando…</div></div>
      <details class="tech"><summary>Detalhes técnicos da IA<small>acelerador, filas e ritmo de cada câmera</small></summary><div class="tech-body stack">
      <div class="ai-facts" id="ai-facts"></div>
      <div class="table-wrap"><table><thead><tr><th>Câmera</th><th>Vídeo</th><th>FPS do vídeo</th><th>Prioridade</th><th title="Feitas / ritmo efetivo dado pelo distribuidor / pedidas na câmera">Análises/s (feitas / efetivas / pedidas)</th><th title="Execuções do detector por segundo e, com a IA no limite, a cota desta câmera">Detector/s (cota)</th><th>Análise (ms)</th></tr></thead><tbody id="ai-cams"></tbody></table></div>
      <p class="muted" style="font-size:12px;margin:0" id="ai-foot"></p></div></details>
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
  page().append(el);
  const loadServer = async (first) => {
    if (!el.isConnected) return false;
    const sv = await api("/api/server");
    if (first) $("#srv-name", el).value = sv.server_name;
    $("#srv-addr", el).innerHTML = (sv.addresses.length ? sv.addresses : ["(sem rede)"]).map((ip) => `<code>${esc(ip)}:${sv.port}</code>`).join("");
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
    const ag = a.agenda || {};
    $("#ai-state", el).innerHTML = !a.cameras ? "Nenhuma câmera com analíticos ligados."
      : ag.limitado ? `<span class="st-off">IA no limite: o pedido das câmeras (${ag.demanda} imagens/s) passa da capacidade reservada (${ag.orcamento} de ${ag.capacidade}/s).</span> ${ag.cameras_limitadas} câmera(s) com o detector limitado, primeiro as de prioridade baixa; as análises continuam sem atraso. Para atender todas: modelo rápido, menos análises por segundo, outra placa de vídeo ou outro servidor.`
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
      ["Capacidade do detector", ag.capacidade ? `${ag.capacidade} imagens/s (${ag.origem === "ao_vivo" ? "medida ao vivo" : "medição"}) · distribui até ${Math.round(ag.carga_max * 100)}%` : "ainda sem carga para medir"],
      ["Pedido das câmeras", ag.capacidade ? `${ag.demanda} imagens/s de detector · reservado ${ag.orcamento}/s` : `${ag.demanda ?? 0} imagens/s de detector`],
      ["Economia por movimento", a.settings.motion_saver ? `${saved}% das análises sem precisar do detector` : "desligada"],
      ["Leitura de placas", pl ? `${accelName(pl.provider)} · ${pl.workers} leitor(es) · ${Math.round(pl.utilization * 100)}% de uso` : "—"],
      ["Processador", `${sys.cpu_count} núcleos · carga ${sys.load.map((x) => x.toFixed(1)).join(" / ")}`],
      ...(a.engines.processo ? [["Processo de IA", (() => {
        const pr = a.engines.processo;
        const nome = (x) => ({ ok: "em ordem", iniciando: "iniciando", carregando: "carregando modelos", reiniciando: "reiniciando", falhou: "com falha", parado: "parado" }[x] || x);
        const st = nome(pr.state);
        // Um processo por placa de vídeo: a situação de cada uma (a queda de uma não para as outras)
        const placas = (pr.processos || []).filter((x) => x.device != null)
          .map((x) => `placa ${x.device}: ${nome(x.state)}${x.restarts ? ` (${x.restarts} reinício(s))` : ""}${x.force_cpu ? " no processador" : ""}`);
        return `${placas.length > 1 ? placas.join(" · ") : st}${pr.rss_mb ? ` · ${pr.rss_mb} MB` : ""} · ${pr.restarts} reinício(s)${pr.force_cpu && placas.length <= 1 ? " · só processador (a placa de vídeo derrubou a IA)" : ""}`;
      })()]] : []),
    ].map(([k, v]) => `<div><span class="muted">${k}</span><b>${esc(String(v))}</b></div>`).join("");
    const cams = Object.values(sys.cameras);
    $("#ai-cams", el).innerHTML = cams.map((c) => {
      const r = c.analytics_fps;
      const ef = c.analytics_effective ?? c.analytics_target;
      const slow = r && c.online && r[0] < ef * 0.7;
      const lim = r && ef < c.analytics_target - 0.01;
      const prio = { alta: "alta", normal: "normal", baixa: "baixa" }[c.analytics_priority] || "normal";
      return `<tr><td>${esc(camName(c.id))}</td><td>${c.decoding ? "processando" : c.direct_viewers ? "vídeo direto (sem decodificar)" : "em espera"}</td><td>${c.fps}</td>
        <td>${r ? prio : ""}</td>
        <td>${r ? `<span class="${slow ? "st-off" : ""}">${r[0]}</span> / <span class="${lim ? "st-off" : ""}" title="${lim ? "Ritmo reduzido pelo distribuidor: IA no limite" : "Ritmo pedido atendido"}">${ef}</span> / ${c.analytics_target}` : '<span class="muted">desligados</span>'}</td>
        <td>${r ? `${r[1]}${c.analytics_quota != null ? ` <span class="st-off" title="IA no limite: cota de detector desta câmera (pela prioridade)">(${c.analytics_quota})</span>` : ""}` : ""}</td><td>${r ? c.analytics_ms : ""}</td></tr>`;
    }).join("");
    $("#ai-foot", el).textContent = `${cams.filter((c) => c.decoding).length} de ${cams.length} câmeras processando vídeo agora. As demais só gravam e repassam o vídeo direto a quem assiste; o servidor decodifica quando há analíticos ligados ou alguém assiste em imagens (JPEG).`;
  };
  loadAI(s);
  const aiSet = await api("/api/ai/settings");
  $("#ai-model", el).value = aiSet.model;
  $("#ai-motion", el).checked = aiSet.motion_saver;
  $("#ai-carga", el).value = String(aiSet.carga_max);
  if (aiSet.env_model) { $("#ai-model", el).disabled = true; $("#ai-model", el).title = "Definido por VMS_DETECTOR_MODEL no arquivo de configuração"; }
  // Placas de vídeo (NVIDIA, AMD ou Intel): aparece quando o acelerador aceita escolher a placa.
  // Os números são os do próprio acelerador (ordem do DirectML no Windows; do nvidia-smi com CUDA/TensorRT)
  const gpuOk = aiSet.available_gpus.length && ["CUDAExecutionProvider", "TensorrtExecutionProvider", "DmlExecutionProvider"].includes(aiSet.accelerator);
  if (gpuOk) {
    const sel = aiSet.gpus.length ? aiSet.gpus : (aiSet.devices_in_use?.length ? aiSet.devices_in_use : [0]);
    $("#ai-gpu-opts", el).innerHTML = `<fieldset class="ai-gpus" style="border:0;padding:0;margin:0"><legend class="muted" style="font-size:12px">Placas de vídeo da IA</legend>
      ${aiSet.available_gpus.map((g) => `<label class="inline" title="${g.mem_total_mb ? `${Math.round(g.mem_total_mb)} MB de memória` : ""}"><input type="checkbox" data-gpu="${g.index}" ${sel.includes(g.index) ? "checked" : ""}> ${g.index}: ${esc(g.name)}${g.mem_total_mb ? ` <small class="muted">(${(g.mem_total_mb / 1024).toFixed(1)} GB)</small>` : ""}</label>`).join("")}</fieldset>
      <label style="min-width:150px" title="Duas sessões por placa: enquanto uma roda, a outra prepara o próximo lote. Mais sessões usam mais memória de vídeo">Sessões por placa<select id="ai-sess">${[1, 2, 3, 4].map((v) => `<option value="${v}">${v}</option>`).join("")}</select></label>`;
    $("#ai-sess", el).value = String(aiSet.sessoes_por_placa);
    if (aiSet.env_gpus) $$("[data-gpu]", el).forEach((i) => { i.disabled = true; i.title = "Definido por VMS_AI_GPUS no arquivo de configuração"; });
    if (aiSet.env_workers) { $("#ai-sess", el).disabled = true; $("#ai-sess", el).title = "Definido por VMS_AI_WORKERS no arquivo de configuração"; }
  }
  if (!isAdmin) $$(".ai-opts select, .ai-opts input, .ai-opts button, #ai-medir", el).forEach((i) => (i.disabled = true));
  $("#ai-save", el).addEventListener("click", async () => {
    try {
      const body = { model: $("#ai-model", el).value, motion_saver: $("#ai-motion", el).checked, carga_max: Number($("#ai-carga", el).value) };
      if (gpuOk && !aiSet.env_gpus) {
        const g = $$("[data-gpu]", el).filter((i) => i.checked).map((i) => Number(i.dataset.gpu));
        if (!g.length) return showError(new Error("Escolha pelo menos uma placa de vídeo para a IA."));
        body.gpus = g;
      }
      if (gpuOk && !aiSet.env_workers) body.sessoes_por_placa = Number($("#ai-sess", el).value);
      await api("/api/ai/settings", { method: "PUT", body });
      $("#ai-msg", el).textContent = "Salvo. Vale já para as próximas análises.";
      loadCap();
    } catch (err) { showError(err); }
  });
  const fmtWhen = (t) => new Date(t * 1000).toLocaleString(LOCALE, { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const capHtml = (c) => {
    const m = c.medicao;
    const sizing = c.dimensionamento.some((x) => x.cameras) ? `<div class="table-wrap"><table><thead><tr><th>Análises/s por câmera</th><th>Câmeras sem economia</th><th>Câmeras com a economia por movimento atual (${Math.round((1 - c.razao_detector) * 100)}% sem detector)</th></tr></thead><tbody>
      ${c.dimensionamento.map((x) => `<tr><td>${x.fps}</td><td>até ${x.cameras}</td><td>até ${x.cameras_com_economia}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted" style="font-size:12px;margin:0">Considerando ${Math.round(c.carga_max * 100)}% da capacidade${c.ao_vivo ? " medida ao vivo" : " medida"}, só para a detecção de pessoas e veículos. Placas e rostos usam leitores próprios.</p>` : "";
    if (!m) return `<div>Ainda não medida para o modelo e as placas atuais.${c.ultima ? ` Última medição: ${esc(c.ultima.modelo)} em ${esc(accelName(c.ultima.provider))}, ${c.ultima.capacidade} imagens/s.` : ""} Clique em <b>Medir capacidade</b> (leva cerca de meio minuto; as câmeras continuam funcionando).</div>${sizing}`;
    const placas = Object.entries(m.por_placa || {}).map(([i, p]) => `placa ${i}: ${p.sessoes} sessão(ões), ${p.vram_por_sessao_mb} MB de memória de vídeo por sessão`).join(" · ");
    return `<div><b>${m.capacidade} imagens/s</b> com ${esc(m.modelo)} em ${esc(accelName(m.provider))}, ${m.sessoes} sessão(ões), melhor lote ${m.melhor_lote} · uma imagem sozinha: ${m.ms_uma_imagem} ms
      <span class="muted">· medido em ${fmtWhen(m.quando)}${m.cameras_ativas ? ` com ${m.cameras_ativas} câmera(s) analisando ao mesmo tempo (a capacidade livre é maior)` : " sem câmeras analisando"}</span></div>
      ${placas ? `<div class="muted">${esc(placas)}</div>` : ""}
      <div class="table-wrap"><table><thead><tr><th>Lote</th><th>Imagens/s</th><th>Tempo do lote (mediana)</th><th>Tempo do lote (95%)</th></tr></thead><tbody>
      ${m.lotes.map((l) => `<tr><td>${l.lote}${l.lote === m.melhor_lote ? " (melhor)" : ""}</td><td>${l.imagens_s}</td><td>${l.ms_lote} ms</td><td>${l.ms_lote_p95} ms</td></tr>`).join("")}</tbody></table></div>${sizing}`;
  };
  const loadCap = async () => {
    try {
      const c = await api("/api/ai/capacidade");
      $("#ai-cap-body", el).innerHTML = capHtml(c);
      $("#ai-cap-body", el).classList.remove("muted");
      if (c.em_andamento) $("#ai-cap-msg", el).textContent = "Medição em andamento…";
    } catch (err) { $("#ai-cap-body", el).textContent = "Não foi possível consultar a capacidade."; }
  };
  loadCap();
  $("#ai-medir", el).addEventListener("click", async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    $("#ai-cap-msg", el).textContent = "Medindo… (cerca de meio minuto)";
    try {
      await api("/api/ai/capacidade/medir", { method: "POST" });
      $("#ai-cap-msg", el).textContent = "Medição concluída.";
      await loadCap();
    } catch (err) { $("#ai-cap-msg", el).textContent = ""; showError(err); } finally { b.disabled = false; }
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
  if (!as.supported) $("#autostart", el).remove();       // só existe no Windows
  else if (!isAdmin) {
    $$("#autostart input, #autostart button", el).forEach((i) => (i.disabled = true));
    $("#as-msg", el).textContent = "Apenas administradores podem alterar.";
  }
  $("#as-save", el)?.addEventListener("click", async () => {
    try {
      const r = await api("/api/system/autostart", { method: "PUT", body: { enabled: $("#as-on", el).checked, fullscreen: $("#as-full", el).checked } });
      $("#as-msg", el).textContent = r.enabled ? `Ativado${r.fullscreen ? " (tela cheia)" : ""}. Vale a partir do próximo login no Windows.` : "Desativado.";
    } catch (err) { showError(err); }
  });
};

// ------------------------------------------------------------------ início

