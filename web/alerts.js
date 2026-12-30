"use strict";
// Alertas: pop-up na tela (rostos e cercas virtuais), notificações no canto direito,
// som e notificação do Windows. Preferências salvas por computador.

const POPUP_GROUPS = [
  ["Rostos", ["rosto_bloqueado", "rosto_conhecido", "rosto_desconhecido"]],
  ["Cercas virtuais", ["intrusao", "permanencia", "linha", "lotacao"]],
  ["Placas", ["placa_bloqueada", "placa"]],
  ["Câmeras", ["camera_offline"]],
];
const ALERT_DEFAULTS = {
  popup: ["rosto_bloqueado", "rosto_conhecido", "rosto_desconhecido", "intrusao", "permanencia", "linha", "lotacao"],
  notify: true,
  soundMode: "todos", // "todos" (pop-ups e notificações), "popup" ou "nenhum"
  volume: 0.7,
  desktop: false,
};
const alertPrefs = Object.assign({}, ALERT_DEFAULTS, loadLocal("vision.alerts") || {});
if ("sound" in alertPrefs) { // preferência da versão anterior
  if (alertPrefs.sound === false) alertPrefs.soundMode = "nenhum";
  delete alertPrefs.sound;
}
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

function alertSound(sev, force = false) {
  if (!force && Date.now() - lastSoundAt < SOUND_GAP_MS) return false;
  const ctx = audio();
  if (!ctx) return false;
  lastSoundAt = Date.now();
  alertSound.count = (alertSound.count || 0) + 1;
  const vol = 0.35 * Math.max(0, Math.min(1, alertPrefs.volume));
  const t = ctx.currentTime + 0.02;
  if (sev === "alta") {
    // sirene: três subidas rápidas
    for (let i = 0; i < 3; i++) tone(ctx, t + i * 0.32, 650, 0.3, "sawtooth", vol * 0.6, 1250);
  } else if (sev === "media") {
    tone(ctx, t, 880, 0.18, "square", vol * 0.45);
    tone(ctx, t + 0.22, 880, 0.18, "square", vol * 0.45);
  } else {
    tone(ctx, t, 784, 0.16, "sine", vol);
    tone(ctx, t + 0.17, 1047, 0.26, "sine", vol);
  }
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
  const sev = SEVERITY[ev.type] || "baixa";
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
  const sev = SEVERITY[ev.type] || "baixa";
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
  const sev = SEVERITY[ev.type] || "baixa";
  const wantsPopup = alertPrefs.popup.includes(ev.type) && !ev.data?.silent;
  const muted = Date.now() < alertMutedUntil;
  if (alertPrefs.notify) notifyCorner(ev);
  notifyDesktop(ev);
  if (wantsPopup && !muted) showAlertPopup(ev);
  // Som: em todos os alertas/notificações ou só nos pop-ups (o "Silenciar 5 min" também cala o som)
  const soundOn = alertPrefs.soundMode === "todos" ? (alertPrefs.notify || wantsPopup || alertPrefs.desktop)
    : alertPrefs.soundMode === "popup" ? wantsPopup : false;
  if (soundOn && !muted) alertSound(sev);
});

// ------------------------------------------------------------------ preferências (tela Sistema)
function alertSettingsCard() {
  const card = h(`<div class="card stack" id="alert-settings"><h3>Alertas na tela</h3>
    <p class="muted" style="margin:0">Vale para este computador. Escolha quais eventos abrem um pop-up com a foto:</p>
    <div class="stack" id="as-types" style="gap:6px"></div>
    <label class="inline"><input type="checkbox" id="as-notify"> Mostrar notificações no canto direito (todos os eventos)</label>
    <div class="row" style="align-items:center">
      <label>Som de alerta<select id="as-sound">
        <option value="todos">Em todos os alertas e notificações</option>
        <option value="popup">Só quando abrir um pop-up</option>
        <option value="nenhum">Desligado</option></select></label>
      <label>Volume<input type="range" id="as-volume" min="0" max="1" step="0.05"></label>
      <button class="auto" id="as-test-sound" type="button" style="align-self:end">Ouvir sons</button>
    </div>
    <p class="muted" id="as-sound-msg" style="margin:0;font-size:12px"></p>
    <label class="inline"><input type="checkbox" id="as-desktop"> Notificação do Windows quando o Vision IA estiver minimizado</label>
    <div class="toolbar" style="margin:0"><button id="as-test">Testar alerta</button><span class="muted" id="as-msg" style="font-size:12px"></span></div></div>`);
  const types = $("#as-types", card);
  for (const [group, list] of POPUP_GROUPS) {
    const row = h(`<div><div class="muted" style="font-size:12px">${esc(group)}</div><div class="checks"></div></div>`);
    for (const t of list) {
      const lb = h(`<label class="inline"><input type="checkbox" value="${t}" ${alertPrefs.popup.includes(t) ? "checked" : ""}> ${esc(state.eventTypes[t] || t)}</label>`);
      $("input", lb).addEventListener("change", (e) => {
        alertPrefs.popup = alertPrefs.popup.filter((x) => x !== t).concat(e.target.checked ? [t] : []);
        saveAlertPrefs();
      });
      $(".checks", row).append(lb);
    }
    types.append(row);
  }
  $("#as-notify", card).checked = alertPrefs.notify;
  $("#as-notify", card).addEventListener("change", (e) => { alertPrefs.notify = e.target.checked; saveAlertPrefs(); });
  $("#as-sound", card).value = alertPrefs.soundMode;
  $("#as-sound", card).addEventListener("change", (e) => { alertPrefs.soundMode = e.target.value; saveAlertPrefs(); });
  $("#as-volume", card).value = alertPrefs.volume;
  $("#as-volume", card).addEventListener("change", (e) => { alertPrefs.volume = +e.target.value; saveAlertPrefs(); alertSound("baixa", true); });
  $("#as-test-sound", card).addEventListener("click", () => {
    // os três toques: grave (sirene), atenção e informativo
    alertSound("alta", true);
    setTimeout(() => alertSound("media", true), 1300);
    setTimeout(() => alertSound("baixa", true), 2000);
    setTimeout(() => { $("#as-sound-msg", card).textContent = soundBlocked() ? "O navegador bloqueou o som. Clique em qualquer lugar da página e tente de novo." : "Sirene: alertas graves · bipe duplo: atenção · aviso: informativo."; }, 300);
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
    if (alertPrefs.notify) notifyCorner(ev);
    showAlertPopup(ev, true);
    if (alertPrefs.soundMode !== "nenhum") alertSound("alta", true);
  });
  return card;
}

const _sistemaRoute = routes["sistema"];
routes["sistema"] = async (params) => {
  const r = await _sistemaRoute(params);
  const grid = $(".grid-2", page());
  if (grid) grid.prepend(alertSettingsCard());
  return r;
};
