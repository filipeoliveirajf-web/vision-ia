"use strict";
// Alertas: pop-up na tela (rostos e cercas virtuais), notificações no canto direito,
// som e notificação do Windows. Preferências salvas por computador.

// Tipos de alerta: [chave, nome, aviso no canto, pop-up, som]. Cada computador guarda a própria escolha.
const ALERT_GROUPS = [
  ["Placas", [
    ["placa_bloqueada", "Placa bloqueada", true, true, "sirene"],
    ["placa_suspeita", "Placa suspeita", true, false, "alarme"],
    ["placa_liberada", "Placa liberada", true, false, "suave"],
    ["placa_nao_autorizada", "Veículo não autorizado (regra ou cadastro vencido)", true, false, "bipe"],
    ["placa_sem_cadastro", "Placa sem cadastro", false, false, ""],
  ]],
  ["Rostos", [
    ["rosto_bloqueado", "Pessoa bloqueada", true, true, "sirene"],
    ["rosto_suspeito", "Pessoa suspeita", true, true, "alarme"],
    ["rosto_liberado", "Pessoa liberada", true, true, "suave"],
    ["rosto_desconhecido", "Rosto não cadastrado", true, true, "bipe"],
  ]],
  ["Cercas virtuais", [
    ["intrusao", "Intrusão em área", true, true, "sirene"],
    ["permanencia", "Permanência em área", true, true, "bipe"],
    ["linha", "Cruzamento de linha", true, true, "suave"],
    ["lotacao", "Lotação excedida", true, true, "bipe"],
  ]],
  ["Equipamentos", [
    ["camera_offline", "Câmera sem sinal", true, false, ""],
    ["sistema", "Gravação, disco, licença e servidor", true, false, "bipe"],
  ]],
];
const ALERT_KINDS = ALERT_GROUPS.flatMap(([, l]) => l);

// O tipo do alerta: as placas e os rostos seguem a lista do cadastro
function alertKind(ev) {
  const list = ev.data?.list;
  if (ev.type === "veiculo_divergencia") return "placa_nao_autorizada";
  if (ev.type?.startsWith("placa")) {
    return { bloqueada: "placa_bloqueada", monitorada: "placa_suspeita", permitida: "placa_liberada", visitante: "placa_liberada", vencida: "placa_nao_autorizada" }[list]
      || (ev.type === "placa" ? "placa_sem_cadastro" : ev.type === "placa_monitorada" ? "placa_suspeita" : ev.type);
  }
  if (ev.type?.startsWith("rosto")) {
    if (ev.type === "rosto_desconhecido") return ev.type;
    return { bloqueado: "rosto_bloqueado", suspeito: "rosto_suspeito" }[list] || (ev.type === "rosto_bloqueado" ? "rosto_suspeito" : "rosto_liberado");
  }
  return ALERT_KINDS.some(([k]) => k === ev.type) ? ev.type : "sistema";
}
const alertSev = (ev) => ({ critica: "alta" }[ev.priority] || ev.priority || SEVERITY[ev.type] || "baixa");

const alertPrefs = (() => {
  const kinds = Object.fromEntries(ALERT_KINDS.map(([k, , notify, popup, sound]) => [k, { notify, popup, sound }]));
  const old = loadLocal("vision.alerts") || {};
  const p = { v: 2, kinds, mute: false, volume: old.volume ?? 0.7, desktop: !!old.desktop };
  if (old.v === 2) {
    p.mute = !!old.mute;
    for (const k in kinds) Object.assign(kinds[k], old.kinds?.[k]);
    return p;
  }
  // escolhas feitas até a 2.0.9: mantém o que a pessoa mudou do padrão
  p.mute = old.soundMode === "nenhum" || old.sound === false;
  const before = ["rosto_bloqueado", "rosto_conhecido", "rosto_desconhecido", "intrusao", "permanencia", "linha", "lotacao"];
  const was = { rosto_suspeito: "rosto_bloqueado", rosto_liberado: "rosto_conhecido", placa_sem_cadastro: "placa" };
  const custom = old.popup && [...old.popup].sort().join() !== [...before].sort().join();
  for (const k in kinds) {
    if (custom && k !== "placa_sem_cadastro") kinds[k].popup = old.popup.includes(was[k] || k);
    if (old.notify === false) kinds[k].notify = false;
    if (old.soundMode === "popup" && !kinds[k].popup) kinds[k].sound = "";
  }
  return p;
})();
const saveAlertPrefs = () => saveLocal("vision.alerts", alertPrefs);
let alertMutedUntil = 0;

// ------------------------------------------------------------------ som de alerta (gerado, sem arquivo de áudio)
let audioCtx = null;
let lastSoundAt = 0;
const SOUND_GAP_MS = 2500; // evita som contínuo quando chegam muitos eventos seguidos

function audio() {
  try {
    audioCtx ||= new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
  } catch { audioCtx = null; }
  return audioCtx;
}
// O navegador só libera som depois de um clique ou tecla na página: libera no primeiro contato
["pointerdown", "keydown"].forEach((t) => document.addEventListener(t, () => audio(), { once: true, capture: true }));

function tone(ctx, start, freq, dur, type, vol, freqEnd) {
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.type = type;
  o.frequency.setValueAtTime(freq, start);
  if (freqEnd) o.frequency.linearRampToValueAtTime(freqEnd, start + dur);
  g.gain.setValueAtTime(0.0001, start);
  g.gain.exponentialRampToValueAtTime(Math.max(0.0002, vol), start + 0.02);
  g.gain.setValueAtTime(Math.max(0.0002, vol), start + dur - 0.04);
  g.gain.exponentialRampToValueAtTime(0.0001, start + dur);
  o.connect(g).connect(ctx.destination);
  o.start(start);
  o.stop(start + dur + 0.02);
}

// Sons à escolha, criados na hora: (contexto, início, volume)
const ALERT_SOUNDS = {
  sirene: ["Sirene", (c, t, v) => { for (let i = 0; i < 3; i++) tone(c, t + i * 0.32, 650, 0.3, "sawtooth", v * 0.6, 1250); }],
  sirene2: ["Sirene de dois tons", (c, t, v) => { for (let i = 0; i < 4; i++) tone(c, t + i * 0.28, i % 2 ? 620 : 830, 0.27, "square", v * 0.45); }],
  alarme: ["Alarme rápido", (c, t, v) => { for (let i = 0; i < 6; i++) tone(c, t + i * 0.13, 1320, 0.08, "square", v * 0.45); }],
  buzina: ["Buzina", (c, t, v) => { for (const d of [0, 0.36]) { tone(c, t + d, 311, 0.28, "sawtooth", v * 0.5); tone(c, t + d, 392, 0.28, "sawtooth", v * 0.4); } }],
  bipe: ["Bipe duplo", (c, t, v) => { tone(c, t, 880, 0.18, "square", v * 0.45); tone(c, t + 0.22, 880, 0.18, "square", v * 0.45); }],
  campainha: ["Campainha", (c, t, v) => { tone(c, t, 659, 0.45, "triangle", v); tone(c, t + 0.42, 523, 0.7, "triangle", v); }],
  sino: ["Sino", (c, t, v) => { tone(c, t, 1175, 0.9, "sine", v * 0.8); tone(c, t, 2350, 0.5, "sine", v * 0.3); }],
  suave: ["Aviso suave", (c, t, v) => { tone(c, t, 784, 0.16, "sine", v); tone(c, t + 0.17, 1047, 0.26, "sine", v); }],
};
const SEV_RANK = { baixa: 0, media: 1, alta: 2 };
let lastSoundRank = 0;

// Toca o som; um alerta mais grave toca mesmo logo depois de outro
function alertSound(name, sev = "baixa", force = false) {
  const s = ALERT_SOUNDS[name], rank = SEV_RANK[sev] ?? 0;
  if (!s || (!force && Date.now() - lastSoundAt < SOUND_GAP_MS && rank <= lastSoundRank)) return false;
  const ctx = audio();
  if (!ctx) return false;
  lastSoundAt = Date.now(); lastSoundRank = rank;
  alertSound.count = (alertSound.count || 0) + 1; alertSound.last = name;
  s[1](ctx, ctx.currentTime + 0.02, 0.35 * Math.max(0, Math.min(1, alertPrefs.volume)));
  return true;
}

function soundBlocked() { return !audioCtx || audioCtx.state !== "running"; }

// ------------------------------------------------------------------ avisos em tela cheia
// Com o mosaico em tela cheia o navegador só desenha o que está dentro dele: os avisos (pop-up de alerta,
// notificações, janela de atendimento e mensagens) acompanham o mosaico, senão o operador deixaria de vê-los.
const MODAL_EL = $("#modal"), TOASTS_EL = $("#toasts");
let notifsEl = null;
function overlayHost() {
  const f = document.fullscreenElement;
  return f && f !== document.documentElement && !["VIDEO", "IMG", "CANVAS"].includes(f.tagName) ? f : document.body;
}
document.addEventListener("fullscreenchange", () => {
  const host = overlayHost();
  for (const el of [MODAL_EL, TOASTS_EL, notifsEl, popup.el]) if (el && el.parentElement !== host) host.append(el);
});

// ------------------------------------------------------------------ notificações no canto direito
function notifyCorner(ev) {
  let box = notifsEl;
  if (!box) { box = notifsEl = h(`<div id="notifs" class="notifs" aria-live="polite"></div>`); overlayHost().append(box); }
  const sev = alertSev(ev);
  const n = h(`<div class="notif ${sev}" role="status">
    ${ev.snapshot ? `<img src="/media/snapshots/${ev.snapshot}" alt="">` : `<span class="notif-ico ico" data-icon="bell"></span>`}
    <div class="notif-text"><strong>${esc(ev.title)}</strong><small>${esc(camName(ev.camera_id))} · ${fmtHour(ev.ts)}</small></div>
    <button class="notif-x" title="Fechar" aria-label="Fechar">×</button></div>`);
  paintIcons(n);
  n.addEventListener("click", (e) => { if (!e.target.classList.contains("notif-x")) showEvent(ev); n.remove(); });
  $(".notif-x", n).addEventListener("click", (e) => { e.stopPropagation(); n.remove(); });
  box.prepend(n); // coluna invertida: o mais novo fica embaixo, no canto
  while (box.children.length > 4) box.lastElementChild.remove();
  setTimeout(() => { n.classList.add("out"); setTimeout(() => n.remove(), 400); }, sev === "alta" ? 15000 : 8000);
}

// ------------------------------------------------------------------ notificação do Windows
function notifyDesktop(ev) {
  if (!alertPrefs.desktop || !("Notification" in window) || Notification.permission !== "granted") return;
  if (!document.hidden && document.hasFocus()) return;
  try {
    const n = new Notification(ev.title, { body: `${camName(ev.camera_id)} · ${fmtHour(ev.ts)}`, icon: "/static/icon-192.png", tag: `ev-${ev.id}` });
    n.onclick = () => { window.focus(); showAlertPopup(ev, true); n.close(); };
  } catch { /* não suportado */ }
}

// ------------------------------------------------------------------ pop-up
const popup = { queue: [], idx: 0, el: null, unsub: null };

function showAlertPopup(ev, force = false) {
  if (!force && Date.now() < alertMutedUntil) return;
  popup.queue.push(ev);
  if (popup.queue.length > 50) popup.queue.shift();
  popup.idx = popup.queue.length - 1; // sempre mostra o mais recente
  renderPopup();
}

function closePopup() {
  popup.unsub?.();
  popup.unsub = null;
  popup.el?.remove();
  popup.el = null;
  popup.queue = [];
}

function renderPopup() {
  const ev = popup.queue[popup.idx];
  if (!ev) { closePopup(); return; }
  popup.unsub?.();
  popup.unsub = null;
  if (!popup.el) {
    popup.el = h(`<div class="apop-wrap" role="alertdialog" aria-modal="false" aria-label="Alerta"><div class="apop"></div></div>`);
    overlayHost().append(popup.el);
  }
  const sev = alertSev(ev);
  const d = ev.data || {};
  const details = [
    d.name && `Pessoa: <strong>${esc(d.name)}</strong>${d.list ? ` (${esc(FC_LISTS[d.list] || d.list)})` : ""}`,
    d.similarity !== undefined && d.name && `Semelhança: ${Math.round(d.similarity * 100)}%`,
    d.zone_name && `Área: <strong>${esc(d.zone_name)}</strong>`,
    d.line_name && `Linha: <strong>${esc(d.line_name)}</strong>${d.direction ? ` (${esc(d.direction)})` : ""}`,
    d.plate && `Placa: <strong>${esc(d.plate)}</strong>${d.owner ? ` · ${esc(d.owner)}` : ""}`,
    d.seconds && `Tempo parado: ${d.seconds}s`,
    d.count && d.limit && `Quantidade: ${d.count} (limite ${d.limit})`,
  ].filter(Boolean).join("<br>");
  const box = $(".apop", popup.el);
  box.className = `apop ${sev}`;
  box.innerHTML = `
    <div class="apop-head"><span class="apop-type">${esc(state.eventTypes[ev.type] || ev.type)}</span>
      <span class="apop-nav">${popup.queue.length > 1 ? `<button data-a="prev" title="Alerta anterior" ${popup.idx === 0 ? "disabled" : ""}>‹</button>${popup.idx + 1} de ${popup.queue.length}<button data-a="next" title="Próximo alerta" ${popup.idx === popup.queue.length - 1 ? "disabled" : ""}>›</button>` : ""}</span>
      <button class="apop-x" data-a="close" title="Fechar (Esc)" aria-label="Fechar">×</button></div>
    <div class="apop-media">${ev.snapshot ? `<img src="/media/snapshots/${ev.snapshot}" alt="Foto do alerta">` : `<div class="apop-noimg">Sem foto</div>`}<span class="apop-live hidden">AO VIVO</span></div>
    <div class="apop-body"><h3>${esc(ev.title)}</h3>
      <p class="muted">${esc(camName(ev.camera_id))} · ${fmtTime(ev.ts)}</p>
      ${details ? `<p>${details}</p>` : ""}</div>
    <div class="apop-actions">
      ${ev.id && sev === "alta" ? `<button data-a="ack" title="Marca o alerta como atendido (conta no tempo de resposta)">Reconhecer</button>` : ""}
      ${ev.camera_id ? `<button data-a="live">Ver ao vivo</button><button data-a="rec">Ver gravação</button>` : ""}
      <button data-a="mute" title="Não abrir pop-ups por 5 minutos">Silenciar 5 min</button>
      <button class="primary" data-a="close">${popup.queue.length > 1 ? "Fechar todos" : "Fechar"}</button>
    </div>`;
  $$("[data-a]", box).forEach((b) => b.addEventListener("click", () => popupAction(b.dataset.a, ev, box)));
}

function popupAction(a, ev, box) {
  if (a === "close") closePopup();
  if (a === "ack") {
    api(`/api/events/${ev.id}/ack`, { method: "POST" }).then(() => {
      ev.acknowledged = 1;
      document.dispatchEvent(new CustomEvent("vms-ack", { detail: ev }));
      toast("Alerta reconhecido");
      if (popup.queue.length > 1) { popup.queue.splice(popup.idx, 1); popup.idx = Math.min(popup.idx, popup.queue.length - 1); renderPopup(); } else closePopup();
    }).catch(showError);
  }
  if (a === "prev") { popup.idx = Math.max(0, popup.idx - 1); renderPopup(); }
  if (a === "next") { popup.idx = Math.min(popup.queue.length - 1, popup.idx + 1); renderPopup(); }
  if (a === "mute") { alertMutedUntil = Date.now() + 5 * 60000; closePopup(); toast("Pop-ups silenciados por 5 minutos"); }
  if (a === "rec") {
    closePopup();
    location.hash = `#/gravacoes?camera=${ev.camera_id}&date=${dayStr(new Date(ev.ts * 1000))}&ts=${ev.ts - 10}`;
  }
  if (a === "live") {
    const media = $(".apop-media", box);
    const btn = $("[data-a=live]", box);
    if (popup.unsub) { renderPopup(); return; } // volta para a foto
    let img = $("img", media);
    if (!img) { media.innerHTML = `<img alt="Ao vivo"><span class="apop-live">AO VIVO</span>`; img = $("img", media); }
    $(".apop-live", media).classList.remove("hidden");
    popup.unsub = liveHub.subscribe(img, ev.camera_id, true, 15, null, true);
    btn.textContent = "Ver foto do alerta";
  }
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && popup.el) closePopup(); });

// ------------------------------------------------------------------ recebimento dos eventos
document.addEventListener("vms-event", (e) => {
  const ev = e.detail;
  if (ev.type === "camera_online" || EXTRA_WINDOW) return; // janelas extras não repetem alertas
  const k = alertPrefs.kinds[alertKind(ev)];
  const muted = Date.now() < alertMutedUntil;     // "Silenciar 5 min" também cala o som
  if (k.notify) notifyCorner(ev);
  if (k.notify || k.popup) notifyDesktop(ev);
  if (k.popup && !ev.data?.silent && !muted) showAlertPopup(ev);
  if (k.sound && !alertPrefs.mute && !muted) alertSound(k.sound, alertSev(ev));
});

// ------------------------------------------------------------------ preferências (tela Sistema)
function alertSettingsCard() {
  const card = h(`<div class="card stack" id="alert-settings"><h3>Alertas e sons</h3>
    <p class="muted" style="margin:0">Vale para este computador. Escolha o que cada tipo de alerta faz.</p>
    <div class="row" style="align-items:center">
      <label class="inline"><input type="checkbox" id="as-on"> Som ligado</label>
      <label>Volume<input type="range" id="as-volume" min="0" max="1" step="0.05"></label>
    </div>
    <div class="table-wrap"><table class="as-table"><thead><tr><th>Alerta</th><th>Aviso no canto</th><th>Pop-up com foto</th><th>Som</th></tr></thead><tbody></tbody></table></div>
    <p class="muted" id="as-sound-msg" style="margin:0;font-size:12px"></p>
    <label class="inline"><input type="checkbox" id="as-desktop"> Notificação do Windows quando o Vision IA estiver minimizado</label>
    <div class="toolbar" style="margin:0"><button id="as-test" type="button">Testar alerta</button><button id="as-reset" type="button">Voltar ao padrão</button><span class="muted" id="as-msg" style="font-size:12px"></span></div></div>`);
  const body = $("tbody", card);
  const play = (name) => {
    alertSound(name, "alta", true);
    setTimeout(() => { $("#as-sound-msg", card).textContent = soundBlocked() ? "O navegador bloqueou o som. Clique em qualquer lugar da página e tente de novo." : ""; }, 300);
  };
  for (const [group, list] of ALERT_GROUPS) {
    body.append(h(`<tr class="as-group"><th colspan="4">${esc(group)}</th></tr>`));
    for (const [k, name] of list) {
      const p = alertPrefs.kinds[k];
      const tr = h(`<tr data-k="${k}"><td>${esc(name)}</td>
        <td><input type="checkbox" data-f="notify" aria-label="Aviso no canto" ${p.notify ? "checked" : ""}></td>
        <td><input type="checkbox" data-f="popup" aria-label="Pop-up com foto" ${p.popup ? "checked" : ""}></td>
        <td><span class="as-snd"><select aria-label="Som"><option value="">Sem som</option>${Object.entries(ALERT_SOUNDS).map(([id, [n]]) => `<option value="${id}" ${id === p.sound ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
          <button type="button" title="Ouvir" aria-label="Ouvir">▶</button></span></td></tr>`);
      $$("input", tr).forEach((i) => i.addEventListener("change", () => { p[i.dataset.f] = i.checked; saveAlertPrefs(); }));
      const sel = $("select", tr);
      sel.addEventListener("change", () => { p.sound = sel.value; saveAlertPrefs(); play(sel.value); });
      $("button", tr).addEventListener("click", () => play(sel.value));
      body.append(tr);
    }
  }
  $("#as-on", card).checked = !alertPrefs.mute;
  $("#as-on", card).addEventListener("change", (e) => { alertPrefs.mute = !e.target.checked; saveAlertPrefs(); });
  $("#as-volume", card).value = alertPrefs.volume;
  $("#as-volume", card).addEventListener("change", (e) => { alertPrefs.volume = +e.target.value; saveAlertPrefs(); play("suave"); });
  $("#as-reset", card).addEventListener("click", () => {
    for (const [k, , notify, popup, sound] of ALERT_KINDS) alertPrefs.kinds[k] = { notify, popup, sound };
    alertPrefs.mute = false; saveAlertPrefs();
    card.replaceWith(alertSettingsCard());
    toast("Alertas no padrão");
  });
  const desk = $("#as-desktop", card);
  desk.checked = alertPrefs.desktop && "Notification" in window && Notification.permission === "granted";
  if (!("Notification" in window)) {
    desk.disabled = true;
    $("#as-msg", card).textContent = "Notificação do Windows disponível só no próprio computador do Vision IA (endereço localhost).";
  }
  desk.addEventListener("change", async (e) => {
    if (e.target.checked && Notification.permission !== "granted") {
      const p = await Notification.requestPermission();
      if (p !== "granted") { e.target.checked = false; $("#as-msg", card).textContent = "Permissão negada pelo navegador."; return; }
    }
    alertPrefs.desktop = e.target.checked;
    saveAlertPrefs();
  });
  $("#as-test", card).addEventListener("click", () => {
    const cam = state.cameras[0];
    const ev = { id: 0, ts: Date.now() / 1000, camera_id: cam?.id ?? null, type: "intrusao", title: "Teste: pessoa entrou em Área de teste", data: { zone_name: "Área de teste" }, snapshot: null };
    const k = alertPrefs.kinds.intrusao;
    if (k.notify) notifyCorner(ev);
    showAlertPopup(ev, true);
    if (k.sound && !alertPrefs.mute) play(k.sound);
  });
  return card;
}

// O operador não tem a tela Sistema: abre os ajustes pelo painel de alertas
function openAlertSettings() {
  const card = alertSettingsCard();
  card.classList.remove("card");
  openModal("").append(card);
}

// Encerra de uma vez os alertas abertos (continuam no histórico)
async function closeAllAlerts(onDone) {
  try {
    const q = await api("/api/events-queue");
    if (!q.total) { toast("Nenhum alerta aberto."); return; }
    const choices = [["", q.total === 1 ? "Encerrar 1 alerta" : `Encerrar todos (${q.total})`, true]];
    if (q.offline && q.offline < q.total) choices.unshift(["camera_offline", `Só câmeras sem sinal (${q.offline})`]);
    const type = await askChoice("Encerrar os alertas abertos?\nEles saem da lista de todos os operadores e continuam no histórico de eventos.", choices);
    if (type === null) return;
    const r = await api("/api/events/close-all", { method: "POST", body: { until: q.now, type: type || null } });
    if (!type) closePopup();
    toast(r.closed === 1 ? "1 alerta encerrado" : `${r.closed} alertas encerrados`);
    onDone?.();
  } catch (e) { showError(e); }
}

const _sistemaRoute = routes["sistema"];
routes["sistema"] = async (params) => {
  const r = await _sistemaRoute(params);
  const grid = $(".grid-2", page());
  if (grid) grid.prepend(alertSettingsCard());
  return r;
};
