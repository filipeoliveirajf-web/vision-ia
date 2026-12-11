"use strict";
// Reprodução: gravações do Vision IA (neste computador) ou do próprio DVR/NVR.

routes["gravacoes"] = async (params) => {
  await loadCameras();
  const groups = {};
  for (const c of state.cameras) (groups[c.group_name || "Grupo Padrão"] ||= []).push(c);
  const camOpts = Object.keys(groups).sort((a, b) => a.localeCompare(b, "pt-BR")).map((g) =>
    `<optgroup label="${esc(g)}">${groups[g].map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</optgroup>`).join("");
  const el = h(`<div>
    <div class="toolbar"><h2>Reprodução</h2></div>
    <div class="card stack">
      <div class="row">
        <label>Câmera<select id="cam">${camOpts}</select></label>
        <label>Dia<input type="date" id="day"></label>
        <label>Gravações de<select id="src"></select></label>
      </div>
      <div><div id="tl" class="timeline"></div><div class="hours">${[0, 3, 6, 9, 12, 15, 18, 21, 24].map((x) => `<span>${x}h</span>`).join("")}</div></div>
      <p class="muted" id="info"></p>
      <video id="vid" controls playsinline></video>
      <div id="dvr-player" class="dvr-player hidden">
        <img id="dvr-img" alt="Gravação do DVR/NVR"><div class="dvr-time" id="dvr-time"></div>
        <div class="dvr-msg" id="dvr-msg">Clique na linha do tempo para assistir.</div>
      </div>
      <div class="toolbar hidden" id="dvr-ctrl" style="margin:0"><button id="dvr-pause">Pausar</button>
        <button id="dvr-back" title="Voltar 30 segundos">−30 s</button><button id="dvr-fwd" title="Avançar 30 segundos">+30 s</button></div>
      <div class="row">
        <label>Exportar de<input type="time" step="1" id="ex-from"></label>
        <label>até<input type="time" step="1" id="ex-to"></label>
        <label class="muted" style="font-size:12px;display:flex;align-items:center;gap:6px" title="Converte o vídeo para H.264, que abre em qualquer computador e no WhatsApp. Desmarcado, o arquivo sai no formato original da câmera."><input type="checkbox" id="ex-h264">Compatível (H.264)</label>
        <button id="ex">Exportar trecho (MP4)</button>
      </div>
      <p class="muted hidden" id="dvr-ex-note" style="margin:0;font-size:12px">Ao exportar do DVR/NVR, o aparelho envia o vídeo em tempo real: um trecho de 5 minutos leva cerca de 5 minutos (máximo 30 minutos).</p>
    </div></div>`);
  page().append(el);
  const cam = $("#cam", el), day = $("#day", el), src = $("#src", el), tl = $("#tl", el), vid = $("#vid", el);
  const dImg = $("#dvr-img", el), dMsg = $("#dvr-msg", el), dTime = $("#dvr-time", el);
  if (params.get("camera")) cam.value = params.get("camera");
  day.value = params.get("date") || today();
  let data = { segments: [], events: [] }, dayStart = 0, current = null;
  let ws = null, dvrTs = null, paused = false;

  const camera = () => state.cameras.find((c) => c.id === +cam.value);
  const isDvr = () => src.value === "dvr";

  function fillSources() {
    const c = camera();
    const dvr = !!c?.dvr;
    src.innerHTML = `<option value="local">Vision IA (este computador)</option>${dvr ? `<option value="dvr">Gravador: ${esc(c.dvr.name)} · canal ${c.dvr.channel}</option>` : ""}`;
    // Câmera de gravador que não grava no Vision IA: começa pelas gravações do aparelho
    if (dvr && (!c.record || params.get("src") === "dvr")) src.value = "dvr";
    src.disabled = !dvr;
  }

  function stopDvr() {
    if (ws) { ws.onclose = null; ws.close(); ws = null; }
    if (dImg.dataset.url) { URL.revokeObjectURL(dImg.dataset.url); delete dImg.dataset.url; }
  }

  function setCursor(ts) {
    const c = $(".cursor", tl);
    if (c) c.style.left = `${((ts - dayStart) / 86400) * 100}%`;
  }

  async function load() {
    stopDvr();
    vid.pause();
    const dvr = isDvr();
    vid.classList.toggle("hidden", dvr);
    $("#dvr-player", el).classList.toggle("hidden", !dvr);
    $("#dvr-ctrl", el).classList.toggle("hidden", !dvr);
    $("#dvr-ex-note", el).classList.toggle("hidden", !dvr);
    const [y, m, d] = day.value.split("-").map(Number);
    dayStart = new Date(y, m - 1, d).getTime() / 1000;
    tl.innerHTML = "";
    $("#info", el).textContent = dvr ? "Consultando as gravações no DVR/NVR…" : "";
    try {
      if (dvr) {
        const r = await api(`/api/cameras/${cam.value}/dvr/records?date=${day.value}`);
        const evts = await api(`/api/recordings?camera_id=${cam.value}&date=${day.value}`).then((x) => x.events).catch(() => []);
        data = { segments: r.segments.map((s) => ({ start_ts: s.start, end_ts: s.end })), events: evts, warning: r.warning };
      } else {
        data = await api(`/api/recordings?camera_id=${cam.value}&date=${day.value}`);
      }
    } catch (e) {
      data = { segments: [], events: [] };
      $("#info", el).textContent = `Não foi possível consultar: ${e.message}`;
      return;
    }
    for (const s of data.segments) {
      const l = ((s.start_ts - dayStart) / 86400) * 100;
      const w = Math.max(0.15, (((s.end_ts || s.start_ts) - s.start_ts) / 86400) * 100);
      tl.append(h(`<div class="seg ${dvr ? "dvr" : ""}" style="left:${l}%;width:${w}%" title="${fmtHour(s.start_ts)} – ${fmtHour(s.end_ts || s.start_ts)}"></div>`));
    }
    for (const e of data.events) {
      tl.append(h(`<div class="evt" title="${esc(fmtHour(e.ts) + " " + e.title)}" style="left:${((e.ts - dayStart) / 86400) * 100}%"></div>`));
    }
    tl.append(h(`<div class="cursor" style="left:0"></div>`));
    if (dvr && data.warning) {
      // A lista vem pela API HTTP do gravador; o vídeo vem pelo RTSP (pode funcionar mesmo assim)
      $("#info", el).textContent = `Não consegui listar as gravações do gravador (${data.warning}). Clique na linha do tempo no horário desejado para assistir mesmo assim.`;
      dMsg.textContent = "Clique na linha do tempo no horário que deseja assistir.";
    } else {
      $("#info", el).textContent = data.segments.length
        ? `${data.segments.length} trecho(s) gravado(s)${dvr ? " no DVR/NVR" : ""} e ${data.events.length} evento(s) neste dia. Clique na linha do tempo para assistir.`
        : `Sem gravações neste dia${dvr ? " no DVR/NVR (pela lista do aparelho). Se souber que há, clique no horário para tentar assistir" : ""}.`;
      dMsg.textContent = data.segments.length ? "Clique na linha do tempo para assistir." : dvr ? "Clique no horário para tentar assistir." : "Sem gravações neste dia.";
    }
    dMsg.classList.remove("hidden");
  }

  function setExport(ts) {
    $("#ex-from", el).value = new Date(ts * 1000).toTimeString().slice(0, 8);
    $("#ex-to", el).value = new Date((ts + 60) * 1000).toTimeString().slice(0, 8);
  }

  // ---------------- gravações do Vision IA
  function playLocal(ts) {
    const seg = data.segments.find((s) => ts >= s.start_ts && ts <= (s.end_ts || s.start_ts) + 1)
      || data.segments.find((s) => s.start_ts >= ts);
    if (!seg) { toast("Sem gravação nesse horário"); return; }
    const offset = Math.max(0, ts - seg.start_ts);
    vid.dataset.want = ts;          // horário pedido (se o formato falhar, a versão H.264 começa daqui)
    if (TL_COMPAT.has(+cam.value)) {
      // versão convertida para H.264 pelo servidor, a partir do instante pedido (chega em fluxo)
      vid.src = `/media/recordings/${seg.path}?h264=1&ss=${offset.toFixed(2)}`;
      current = seg.path;
      vid.onloadedmetadata = () => { vid.play().catch(() => {}); };
      vid.dataset.start = seg.start_ts + offset;
      setExport(ts);
      return;
    }
    if (current !== seg.path) { vid.src = `/media/recordings/${seg.path}`; current = seg.path; }
    vid.onloadedmetadata = () => { vid.currentTime = offset; vid.play().catch(() => {}); };
    if (vid.readyState >= 1) { vid.currentTime = offset; vid.play().catch(() => {}); }
    vid.dataset.start = seg.start_ts;
    setExport(ts);
  }
  // Formato que este computador não exibe (ex.: H.265): passa a pedir a versão H.264 desta câmera
  vid.addEventListener("error", () => {
    if (isDvr() || !vid.getAttribute("src") || vid.error?.code !== 4) return;
    const t = vid.currentTime > 0.5 ? +vid.dataset.start + vid.currentTime : +vid.dataset.want;
    if (tlNoH264()) { toast(TL_NO_CODEC); return; }
    if (TL_COMPAT.has(+cam.value)) { toast("Não foi possível exibir esta gravação nem convertida para H.264."); return; }
    tlSetCompat(+cam.value);
    toast("Este computador não exibe o formato original desta câmera (provavelmente H.265). Convertendo para H.264…");
    current = null;
    playLocal(t);
  });
  vid.addEventListener("timeupdate", () => setCursor(+vid.dataset.start + vid.currentTime));
  vid.addEventListener("ended", () => {
    const i = data.segments.findIndex((s) => s.path === current);
    if (data.segments[i + 1]) playLocal(data.segments[i + 1].start_ts);
  });

  // ---------------- gravações do DVR/NVR
  function playDvr(ts) {
    // Sem a lista do aparelho (ou fora dela), pede ao gravador a partir do horário clicado mesmo assim
    const seg = data.segments.find((s) => ts >= s.start_ts && ts < s.end_ts) || data.segments.find((s) => s.start_ts >= ts);
    if (seg) ts = Math.max(ts, seg.start_ts);
    else if (data.segments.length && !data.warning) { toast("Sem gravação nesse horário na lista do gravador; tentando assim mesmo…"); }
    stopDvr();
    paused = false;
    $("#dvr-pause", el).textContent = "Pausar";
    dvrTs = ts;
    setCursor(ts);
    setExport(ts);
    dMsg.textContent = "Conectando ao DVR/NVR…";
    dMsg.classList.remove("hidden");
    dTime.textContent = fmtTime(ts);
    const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/cameras/${cam.value}/dvr/play?start=${ts}`);
    sock.binaryType = "arraybuffer";
    ws = sock;
    sock.onmessage = (e) => {
      if (ws !== sock) return;
      if (typeof e.data === "string") {
        const m = JSON.parse(e.data);
        if (m.error) { dMsg.textContent = `Falha: ${m.error}`; dMsg.classList.remove("hidden"); }
        else if (m.end) { dMsg.textContent = "Fim da gravação."; dMsg.classList.remove("hidden"); }
        if (m.t) { dvrTs = m.t; setCursor(m.t); dTime.textContent = fmtTime(m.t); }
        return;
      }
      dMsg.classList.add("hidden");
      const url = URL.createObjectURL(new Blob([e.data], { type: "image/jpeg" }));
      const old = dImg.dataset.url;
      dImg.src = url;
      dImg.dataset.url = url;
      if (old) URL.revokeObjectURL(old);
    };
    sock.onclose = () => { if (ws === sock) ws = null; };
  }
  $("#dvr-pause", el).addEventListener("click", () => {
    if (!dvrTs) return;
    if (paused) { playDvr(dvrTs); return; }
    stopDvr();
    paused = true;
    $("#dvr-pause", el).textContent = "Continuar";
  });
  $("#dvr-back", el).addEventListener("click", () => { if (dvrTs) playDvr(dvrTs - 30); });
  $("#dvr-fwd", el).addEventListener("click", () => { if (dvrTs) playDvr(dvrTs + 30); });

  tl.addEventListener("click", (e) => {
    const r = tl.getBoundingClientRect();
    const ts = dayStart + ((e.clientX - r.left) / r.width) * 86400;
    if (isDvr()) playDvr(ts); else playLocal(ts);
  });
  cam.addEventListener("change", () => { fillSources(); load(); });
  day.addEventListener("change", load);
  src.addEventListener("change", load);

  $("#ex", el).addEventListener("click", async () => {
    const toTs = (v) => { const [hh, mm, ss] = v.split(":").map(Number); return dayStart + hh * 3600 + mm * 60 + (ss || 0); };
    const from = $("#ex-from", el).value, to = $("#ex-to", el).value;
    if (!from || !to) { toast("Informe o início e o fim"); return; }
    const btn = $("#ex", el);
    btn.disabled = true;
    try {
      toast(isDvr() ? "Baixando do DVR/NVR… (leva o tempo do próprio trecho)" : "Gerando arquivo…");
      const r = isDvr()
        ? await api(`/api/cameras/${cam.value}/dvr/export?start=${toTs(from)}&end=${toTs(to)}`)
        : await api("/api/recordings/export", { method: "POST", body: { camera_id: +cam.value, start: toTs(from), end: toTs(to), h264: $("#ex-h264", el).checked } });
      const blob = await r.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${safeFileName(camera()?.name)}_${day.value}_${from.replaceAll(":", "")}.mp4`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { showError(e); } finally { btn.disabled = false; }
  });

  // câmera cujo formato este computador não exibe: a exportação já sai compatível
  const syncH264 = () => { $("#ex-h264", el).checked = TL_COMPAT.has(+cam.value); };
  cam.addEventListener("change", syncH264);
  vid.addEventListener("error", syncH264);
  syncH264();
  fillSources();
  await load();
  if (params.get("ts")) (isDvr() ? playDvr : playLocal)(+params.get("ts"));
  return () => { stopDvr(); vid.pause(); vid.removeAttribute("src"); vid.load(); };
};
