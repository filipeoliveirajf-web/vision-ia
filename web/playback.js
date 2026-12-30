"use strict";
// Reprodução 2.0: várias câmeras sincronizadas, linha do tempo de 24 h com zoom, busca inteligente,
// momentos importantes e exportação de evidências. Tudo ligado ao armazenamento real do servidor
// (ou ao gravador DVR/NVR); nada aqui é simulado.

const PB_TYPES = [
  ["movimento", "Movimento"], ["pessoa", "Pessoas"], ["veiculo", "Veículos"], ["face", "Reconhecimento facial"],
  ["placa", "Leitura de placas (LPR)"], ["analitico", "Eventos de analíticos"], ["alarme", "Alarmes"],
];
const PB_COLOR = { movimento: "#3fb950", pessoa: "#22c3e6", veiculo: "#a371f7", face: "#e879f9", placa: "#e3a21a", analitico: "#5b9dff", alarme: "#f85149" };
const PB_SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16];
const pbHms = (ts) => new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour12: false });
const pbDt = (ts) => new Date(ts * 1000).toLocaleDateString(LOCALE) + " " + pbHms(ts);
const pbDay = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d).getTime() / 1000; };
const pbDayEnd = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d + 1).getTime() / 1000; };
const pbTime = (day, v) => { const [hh, mm, ss] = (v || "0:0:0").split(":").map(Number); return day + hh * 3600 + mm * 60 + (ss || 0); };
const pbTimeStr = (ts) => new Date(ts * 1000).toTimeString().slice(0, 8);

// ----------------------------------------------------------------------------- um quadro de reprodução
class PbCell {
  constructor(app, cam) {
    this.app = app;
    this.cam = cam;
    this.local = [];
    this.nvr = [];
    this.path = null;
    this.t0 = 0;
    this.compat = false;
    this.lastLoad = 0;
    this.frameDur = 0;
    this.failed = null;
    this.dvrTs = 0;
    this.ws = null;
    this.dvrReady = false;
    this.el = h(`<div class="pb-cell"><video playsinline muted preload="auto"></video><img class="pb-dvr hidden" alt="">
      <div class="pb-name">${esc(cam.name)}</div><div class="pb-stamp"></div><div class="pb-msg hidden"></div></div>`);
    this.v = $("video", this.el);
    this.img = $(".pb-dvr", this.el);
    this.stampEl = $(".pb-stamp", this.el);
    this.msgEl = $(".pb-msg", this.el);
    this.v.addEventListener("error", () => this.onError());
    this.v.addEventListener("playing", () => this.measureFps(), { once: true });
  }
  get dvr() { return this.app.src === "dvr"; }
  segs() { return this.dvr ? this.nvr : this.local; }
  at(ts) { return this.segs().find((s) => ts >= s.start && ts < s.end); }
  next(ts) { return this.segs().find((s) => s.start > ts); }
  msg(text, action) {
    this.msgEl.classList.toggle("hidden", !text);
    this.msgEl.innerHTML = text ? `<span>${esc(text)}</span>` : "";
    if (text && action) {
      const b = h(`<button class="small">${esc(action[0])}</button>`);
      b.addEventListener("click", (e) => { e.stopPropagation(); action[1](); });
      this.msgEl.append(b);
    }
  }
  measureFps() {
    // mede a duração real de um quadro (para o "quadro a quadro" andar exatamente um quadro)
    const v = this.v;
    if (!v.requestVideoFrameCallback) return;
    let last = null, n = 0;
    const cb = (_, meta) => {
      if (last != null) {
        const d = meta.mediaTime - last;
        if (d > 0.005 && d < 0.25) this.frameDur = this.frameDur ? Math.min(this.frameDur, d) : d;
      }
      last = meta.mediaTime;
      if (++n < 6) v.requestVideoFrameCallback(cb);
    };
    v.requestVideoFrameCallback(cb);
  }
  onError() {
    const v = this.v;
    if (this.dvr || !v.getAttribute("src") || v.error?.code !== 4) return;
    if (tlNoH264()) { this.failed = this.path; this.msg(TL_NO_CODEC); return; }
    if (this.compat) { this.failed = this.path; this.msg("Não foi possível exibir esta gravação nem convertida para H.264."); return; }
    tlSetCompat(this.cam.id);
    toast(`${this.cam.name}: este computador não exibe o formato original (provavelmente H.265). Convertendo para H.264…`);
    this.path = null;                       // o próximo ciclo recarrega já em modo compatível
  }
  // chamada a cada ciclo do relógio mestre
  show(ts, playing, rate) {
    this.stampEl.textContent = pbDt(ts);
    if (this.dvr) return this.showDvr(ts, playing);
    this.stopDvr();
    this.img.classList.add("hidden");
    const v = this.v, seg = this.at(ts);
    if (!seg) {
      v.pause();
      v.classList.add("pb-off");
      const nx = this.next(ts);
      this.hasVideo = false;
      this.msg(nx ? `Sem gravação neste horário · próxima às ${pbHms(nx.start)}` : this.local.length ? "Sem gravação neste horário" : "Sem gravações desta câmera neste dia",
        nx ? ["Ir para a próxima", () => this.app.seek(nx.start)] : null);
      return;
    }
    this.hasVideo = true;
    v.classList.remove("pb-off");
    if (this.failed === seg.path) return;
    this.msg("");
    const compat = TL_COMPAT.has(this.cam.id);
    if (this.path !== seg.path || this.compat !== compat) { this.load(seg, ts - seg.start, compat, playing); }
    else if (!v.ended) {
      const drift = ts - (this.t0 + v.currentTime);
      const lim = compat ? 3 : 0.6;
      if (Math.abs(drift) > lim && performance.now() - this.lastLoad > (compat ? 4000 : 250)) this.seek(ts, seg);
    }
    v.playbackRate = rate;
    if (playing && v.paused && v.readyState >= 2 && !v.ended) v.play().catch(() => {});
    if (!playing && !v.paused) v.pause();
  }
  load(seg, want, compat, playing) {
    const v = this.v;
    this.path = seg.path;
    this.compat = compat;
    this.lastLoad = performance.now();
    const ss = compat ? Math.max(0, want) : 0;
    this.t0 = seg.start + ss;
    v.src = `/media/recordings/${seg.path}${compat ? `?h264=1&ss=${ss.toFixed(2)}` : ""}`;
    v.onloadedmetadata = () => {
      if (!compat) { try { v.currentTime = Math.max(0, want); } catch { /* ainda sem duração */ } }
      if (playing || this.app.playing) v.play().catch(() => {});
    };
  }
  seek(ts, seg = this.at(ts)) {
    if (!seg) return;
    this.failed = null;
    this.lastLoad = performance.now();
    const v = this.v;
    const want = ts - this.t0;
    if (this.path !== seg.path) return this.load(seg, ts - seg.start, TL_COMPAT.has(this.cam.id), this.app.playing);
    if (this.compat) {
      // fluxo convertido em tempo real: não é "pesquisável", então qualquer salto recomeça a conversão do ponto pedido
      this.load(seg, ts - seg.start, true, this.app.playing);
    } else {
      try { v.currentTime = Math.max(0, want); } catch { /* ignora */ }
    }
  }
  clock() {
    // instante real que este quadro está exibindo; null = sem vídeo (o relógio anda sozinho); "hold" = carregando
    if (this.dvr) return this.ws ? (this.dvrReady ? this.dvrTs : "hold") : null;
    const v = this.v;
    if (!this.hasVideo || !this.path || v.ended || this.failed === this.path) return null;
    if (v.readyState < 3 && !v.paused) return "hold";
    if (v.readyState < 2) return "hold";
    return this.t0 + v.currentTime;
  }
  stepTo(ts) {
    this.stampEl.textContent = pbDt(ts);
    if (this.dvr) return;
    const seg = this.at(ts);
    if (seg) this.seek(ts, seg);
  }
  // ---------------- gravador (DVR/NVR): quadros JPEG por websocket
  showDvr(ts, playing) {
    this.v.pause();
    this.v.classList.add("pb-off");
    this.img.classList.remove("hidden");
    if (!this.nvrOk) { this.msg("Esta câmera não está vinculada a um gravador DVR/NVR."); return; }
    this.hasVideo = true;
    const inList = this.nvr.length ? this.at(ts) : null;
    if (this.nvr.length && !inList && !this.ws) {
      const nx = this.next(ts);
      this.msg(nx ? `Sem gravação neste horário no gravador · próxima às ${pbHms(nx.start)}` : "Sem gravação neste horário no gravador",
        nx ? ["Ir para a próxima", () => this.app.seek(nx.start)] : null);
      return;
    }
    if (playing) {
      if (!this.ws || Math.abs(this.dvrTs - ts) > 3 + 2.5 * (this.app.rate > 1 ? this.app.rate : 0)) this.connect(ts, false);
    } else if (this.ws) {
      this.stopDvr();                                  // pausado: mantém o último quadro
    } else if (Math.abs(this.dvrTs - ts) > 1 || !this.dvrTs) {
      this.connect(ts, true);                           // busca parada: mostra só um quadro do instante
    }
  }
  connect(ts, once) {
    this.stopDvr();
    this.dvrTs = ts;
    this.dvrReady = false;
    this.msg("Conectando ao DVR/NVR…");
    const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/cameras/${this.cam.id}/dvr/play?start=${Math.floor(ts)}&speed=${once ? 1 : this.app.rate}`);
    sock.binaryType = "arraybuffer";
    this.ws = sock;
    sock.onmessage = (e) => {
      if (this.ws !== sock) return;
      if (typeof e.data === "string") {
        const m = JSON.parse(e.data);
        if (m.error) this.msg(`Falha no gravador: ${m.error}`);
        else if (m.end) this.msg("Fim da gravação no gravador.");
        if (m.t) this.dvrTs = m.t;
        if (m.mode === "quadros" && !this.app.warnedSteps) {
          this.app.warnedSteps = true;
          toast("Este gravador não acelera o vídeo: a imagem avança aos saltos, na velocidade escolhida.");
        }
        return;
      }
      this.dvrReady = true;
      this.msg("");
      const url = URL.createObjectURL(new Blob([e.data], { type: "image/jpeg" }));
      const old = this.img.dataset.url;
      this.img.src = url;
      this.img.dataset.url = url;
      if (old) URL.revokeObjectURL(old);
      if (once) this.stopDvr();
    };
    sock.onclose = () => { if (this.ws === sock) this.ws = null; };
  }
  stopDvr() {
    if (this.ws) { this.ws.onclose = null; this.ws.close(); this.ws = null; }
    this.dvrReady = false;
  }
  destroy() {
    this.stopDvr();
    if (this.img.dataset.url) URL.revokeObjectURL(this.img.dataset.url);
    this.v.pause();
    this.v.removeAttribute("src");
    this.v.load();
  }
}

// ----------------------------------------------------------------------------- linha do tempo (canvas)
class PbTimeline {
  constructor(app, host) {
    this.app = app;
    this.L = 120;
    this.R = 10;
    this.RULER = 28;
    this.cv = h(`<canvas class="pb-cv"></canvas>`);
    this.tip = h(`<div class="pb-tip hidden"></div>`);
    host.append(this.cv, this.tip);
    this.drag = null;
    this.hoverX = null;
    this.cv.addEventListener("mousedown", (e) => this.down(e));
    this.cv.addEventListener("mousemove", (e) => this.hover(e));
    this.cv.addEventListener("mouseleave", () => { this.hoverX = null; this.tip.classList.add("hidden"); });
    this.cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      const ts = this.tsAt(this.localX(e));
      this.app.zoom(e.deltaY < 0 ? 0.75 : 1.33, ts);
    }, { passive: false });
    this.cv.addEventListener("dblclick", (e) => { if (e.offsetY < this.RULER) this.app.zoom(0.5, this.tsAt(this.localX(e))); });
  }
  localX(e) { return e.clientX - this.cv.getBoundingClientRect().left; }
  get W() { return this.cv.clientWidth; }
  xAt(ts) { const { a, b } = this.app.view; return this.L + ((ts - a) / (b - a)) * (this.W - this.L - this.R); }
  tsAt(x) { const { a, b } = this.app.view; return a + ((x - this.L) / (this.W - this.L - this.R)) * (b - a); }
  rowH() { const n = this.app.camIds.length; return n <= 4 ? 34 : n <= 8 ? 24 : 15; }
  resize() {
    const n = Math.max(1, this.app.camIds.length);
    const w = this.cv.parentElement.clientWidth, hh = this.RULER + n * this.rowH() + 8, dpr = window.devicePixelRatio || 1;
    this.cv.style.height = hh + "px";
    this.cv.width = Math.round(w * dpr);
    this.cv.height = Math.round(hh * dpr);
    this.dpr = dpr;
    this.draw();
  }
  down(e) {
    const x = this.localX(e), y = e.offsetY;
    if (y < this.RULER && x > this.L) {
      this.drag = { kind: "pan", x0: x, a: this.app.view.a, b: this.app.view.b };
    } else {
      const row = Math.floor((y - this.RULER) / this.rowH());
      if (row >= 0 && row < this.app.camIds.length) this.app.selectCam(this.app.camIds[row]);
      if (x < this.L) return;
      this.drag = { kind: "scrub" };
      this.app.scrubbing = true;
      this.app.setTs(this.tsAt(x));
    }
    const move = (ev) => {
      const xx = ev.clientX - this.cv.getBoundingClientRect().left;
      if (this.drag.kind === "pan") {
        const dt = ((this.drag.x0 - xx) / (this.W - this.L - this.R)) * (this.drag.b - this.drag.a);
        this.app.setView(this.drag.a + dt, this.drag.b + dt);
      } else this.app.setTs(this.tsAt(xx));
    };
    const up = (ev) => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      const d = this.drag;
      this.drag = null;
      if (d?.kind === "scrub") {
        this.app.scrubbing = false;
        this.app.seek(this.tsAt(ev.clientX - this.cv.getBoundingClientRect().left));
      }
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }
  hover(e) {
    const x = this.localX(e), y = e.offsetY;
    this.hoverX = x;
    if (x < this.L || this.drag) { this.tip.classList.add("hidden"); return; }
    const ts = this.tsAt(x);
    let txt = pbHms(ts);
    const row = Math.floor((y - this.RULER) / this.rowH());
    const cid = this.app.camIds[row];
    if (cid != null) {
      const d = this.app.data[cid];
      const near = (t) => Math.abs(this.xAt(t) - x) <= 5;
      const ev = d?.events?.find((v) => near(v.ts));
      const mk = d?.markers?.find((v) => near(v.ts));
      const mo = this.app.moments.find((m) => m.camera_id === cid && !m.event_id && near(m.ts));
      if (ev) txt += ` · ${ev.title}`;
      else if (mk) txt += ` · Marcador: ${mk.title}`;
      else if (mo) txt += ` · ${mo.title}`;
      else if (d?.motion?.some((m) => ts >= m.start && ts <= m.end)) txt += " · movimento";
      txt = `${camName(cid)} · ${txt}`;
    }
    this.tip.textContent = txt;
    this.tip.classList.remove("hidden");
    const hostW = this.cv.parentElement.clientWidth;
    this.tip.style.left = Math.min(x + 12, hostW - this.tip.offsetWidth - 4) + "px";
    this.tip.style.top = (y + 14) + "px";
  }
  draw() {
    const cv = this.cv, g = cv.getContext("2d"), W = this.W, app = this.app;
    if (!W) return;
    g.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    g.clearRect(0, 0, W, cv.height);
    const { a, b } = app.view, L = this.L, R = this.R, RU = this.RULER, rh = this.rowH(), n = app.camIds.length;
    const cs = getComputedStyle(document.documentElement);
    const col = (k, d) => (cs.getPropertyValue(k).trim() || d);
    const txt = col("--muted", "#8c9bb4"), bd = col("--border", "#22324f"), tx = col("--text", "#e4ebf6");
    g.font = "11px system-ui, sans-serif";
    g.textBaseline = "middle";
    // régua: o passo da marcação se adapta ao zoom (de horas até segundos)
    const span = b - a, pps = (W - L - R) / span;
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600];
    const step = steps.find((s) => s * pps >= 78) || 21600;
    g.strokeStyle = bd; g.fillStyle = txt; g.lineWidth = 1;
    g.beginPath();
    for (let t = app.dayStart + Math.ceil((a - app.dayStart) / step) * step; t <= b; t += step) {
      const x = Math.round(this.xAt(t)) + 0.5;
      g.moveTo(x, RU - 7); g.lineTo(x, RU + n * rh + 2);
      const d = new Date(t * 1000);
      const lab = step >= 60 ? d.toTimeString().slice(0, 5) : d.toTimeString().slice(0, 8);
      g.fillText(lab, x + 3, 9);
    }
    g.stroke();
    g.beginPath(); g.moveTo(L, RU - 0.5); g.lineTo(W - R, RU - 0.5); g.stroke();
    // faixas por câmera
    for (let i = 0; i < n; i++) {
      const cid = app.camIds[i], d = app.data[cid], y = RU + i * rh, sel = cid === app.selCam;
      g.fillStyle = sel ? "rgba(47,129,247,.12)" : "rgba(255,255,255,.025)";
      g.fillRect(0, y, W, rh - 2);
      g.fillStyle = sel ? tx : txt;
      g.fillText(camName(cid).slice(0, 17), 8, y + (rh - 2) / 2);
      if (!d) continue;
      const bh = rh - 8;
      g.save();
      g.beginPath(); g.rect(L, y, W - L - R, rh); g.clip();
      g.fillStyle = app.src === "dvr" ? "#22c3e6" : "#2f81f7";
      for (const s of (app.src === "dvr" ? d.nvr : d.local) || []) {
        const x1 = this.xAt(s.start), x2 = this.xAt(s.end);
        if (x2 < L || x1 > W) continue;
        g.globalAlpha = 0.85;
        g.fillRect(x1, y + 3, Math.max(1.5, x2 - x1), bh);
      }
      g.globalAlpha = 1;
      g.fillStyle = PB_COLOR.movimento;                              // movimento (verde) sobre a gravação
      for (const m of d.motion || []) {
        const x1 = this.xAt(m.start), x2 = this.xAt(m.end);
        g.fillRect(x1, y + 3 + bh * 0.55, Math.max(1.5, x2 - x1), bh * 0.45);
      }
      for (const m of app.moments) {                                  // pessoas/veículos achados pela busca
        if (m.camera_id !== cid || m.event_id || (m.type !== "pessoa" && m.type !== "veiculo")) continue;
        const x = this.xAt(m.ts);
        g.fillStyle = PB_COLOR[m.type];
        g.fillRect(x, y + 3 + bh * 0.2, Math.max(2, this.xAt(m.end || m.ts) - x), 3);
      }
      for (const ev of d.events || []) {                              // alarmes e eventos (vermelho)
        const x = Math.round(this.xAt(ev.ts));
        const hi = ev.priority === "alta" || ev.priority === "critica";
        g.fillStyle = PB_COLOR.alarme;
        g.globalAlpha = hi ? 1 : 0.6;
        g.fillRect(x - 1, y + (hi ? 1 : 5), 2, hi ? rh - 4 : bh - 4);
      }
      g.globalAlpha = 1;
      g.fillStyle = "#e879f9";                                        // marcadores
      for (const mk of d.markers || []) {
        const x = this.xAt(mk.ts);
        g.beginPath(); g.moveTo(x, y + 1); g.lineTo(x + 4, y + 1); g.lineTo(x, y + 8); g.closePath(); g.fill();
      }
      g.restore();
    }
    // trecho marcado para exportação
    if (app.markIn != null || app.markOut != null) {
      const x1 = this.xAt(app.markIn ?? app.markOut), x2 = this.xAt(app.markOut ?? app.markIn);
      g.fillStyle = "rgba(255,210,63,.18)";
      g.fillRect(x1, RU - 6, Math.max(2, x2 - x1), n * rh + 6);
      g.fillStyle = "#ffd23f";
      if (app.markIn != null) g.fillRect(x1, RU - 6, 2, n * rh + 6);
      if (app.markOut != null) g.fillRect(x2 - 2, RU - 6, 2, n * rh + 6);
    }
    // indicador de reprodução
    const px = this.xAt(app.ts);
    if (px >= L && px <= W - R) {
      g.fillStyle = "#fff";
      g.fillRect(Math.round(px) - 1, RU - 12, 2, n * rh + 12);
      g.beginPath(); g.moveTo(px - 6, 1); g.lineTo(px + 6, 1); g.lineTo(px, 12); g.closePath(); g.fill();
    }
    g.fillStyle = txt;
  }
}

// ----------------------------------------------------------------------------- tela
routes["gravacoes"] = async (params) => {
  await loadCameras();
  const cams = state.cameras;
  const el = h(`<div class="pb">
    <div class="pb-top">
      <div class="pb-f pb-fpick"><label>Câmeras</label><button id="pb-cams" class="pb-pick" title="Escolher uma ou várias câmeras"></button><div class="pb-pop hidden" id="pb-pop"></div></div>
      <div class="pb-f"><label>Data</label><input type="date" id="pb-day"></div>
      <div class="pb-f"><label>Horário (início – fim)</label><div class="pb-two"><input type="time" step="1" id="pb-from" value="00:00:00"><span>–</span><input type="time" step="1" id="pb-to" value="23:59:59"></div></div>
      <div class="pb-f"><label>Origem da gravação</label><select id="pb-src">
        <option value="local">Servidor Vision IA (armazenamento do servidor)</option><option value="dvr">DVR/NVR (gravador da câmera)</option></select></div>
      <button class="primary" id="pb-go">Pesquisar</button>
    </div>
    <div class="pb-main">
      <div class="pb-left">
        <div class="pb-stage" id="pb-stage"><div class="pb-grid" id="pb-grid"></div></div>
        <div class="pb-bar">
          <button id="pb-prevm" title="Momento anterior">⏮</button><button id="pb-m10" title="Voltar 10 segundos">−10 s</button>
          <button id="pb-fb" title="Quadro anterior">◂|</button>
          <button id="pb-play" class="primary pb-playbtn" title="Reproduzir / pausar (espaço)">▶</button>
          <button id="pb-ff" title="Próximo quadro">|▸</button><button id="pb-p10" title="Avançar 10 segundos">+10 s</button>
          <button id="pb-nextm" title="Próximo momento">⏭</button>
          <span class="pb-clock" id="pb-clock">--</span>
          <span class="pb-gap"></span>
          <button id="pb-snap" title="Capturar imagem do quadro selecionado (JPG)">📷 Captura</button>
          <button id="pb-exp" class="primary" title="Exportar evidência">Exportar</button>
          <button id="pb-hist" title="Histórico de exportações">Histórico</button>
          <button id="pb-fs" title="Tela cheia">⛶</button>
        </div>
        <div class="pb-tltool">
          <button id="pb-zo" title="Afastar">−</button><button id="pb-zi" title="Aproximar (ou use a roda do mouse)">+</button><button id="pb-z24">24 h</button>
          <button id="pb-pl" title="Voltar a janela">◀</button><button id="pb-pr" title="Avançar a janela">▶</button>
          <label class="pb-goto">Ir para <input type="time" step="1" id="pb-goto"></label>
          <button id="pb-in" title="Marcar início do trecho">[ Início</button><button id="pb-out" title="Marcar fim do trecho">Fim ]</button><button id="pb-clr" title="Limpar marcas">✕</button>
          <span class="pb-leg"><i style="background:#2f81f7"></i>Gravação<i style="background:#3fb950"></i>Movimento<i style="background:#f85149"></i>Alarmes/eventos<i style="background:#e879f9"></i>Marcadores</span>
        </div>
        <div class="pb-tl" id="pb-tl"></div>
        <div class="muted pb-info" id="pb-info"></div>
      </div>
      <aside class="pb-side">
        <h3>Busca inteligente</h3>
        <div class="pb-types" id="pb-types"></div>
        <label class="pb-chk"><input type="checkbox" id="pb-limit" checked> Só dentro do horário <b id="pb-limit-t"></b></label>
        <button class="primary" id="pb-find">Buscar momentos</button>
        <p class="muted" id="pb-find-note"></p>
        <h3>Velocidade</h3>
        <div class="pb-speeds" id="pb-speeds"></div>
        <h3>Áudio</h3>
        <div class="pb-audio"><button id="pb-mute" title="Ligar/desligar o som do quadro selecionado">🔇</button><input type="range" id="pb-vol" min="0" max="1" step="0.05" value="0.8"></div>
        <h3>Tela</h3>
        <div class="pb-layouts" id="pb-layouts"></div>
        <div class="pb-pages hidden" id="pb-pages"><button id="pb-pgp">‹</button><span id="pb-pg-t"></span><button id="pb-pgn">›</button></div>
      </aside>
    </div>
    <div class="pb-moments"><div class="pb-mhead"><b>Momentos importantes</b><span class="muted" id="pb-mcount"></span></div><div class="pb-mstrip" id="pb-mstrip"><span class="muted">Use “Buscar momentos” para listar os eventos reais gravados.</span></div></div>
  </div>`);
  page().append(el);

  const $e = (s) => $(s, el);
  const app = {
    camIds: [], selCam: null, data: {}, moments: [], src: "local", day: "", dayStart: 0, dayEnd: 0, view: { a: 0, b: 1 },
    ts: 0, playing: false, rate: 1, layout: 4, pageNo: 0, markIn: null, markOut: null, scrubbing: false, cells: [], sources: { local: [], dvr: [] },
    types: new Set(PB_TYPES.map((t) => t[0])), vol: 0.8, muted: true, userLayout: false,
  };
  el.pbApp = app;          // (usado pelos testes automatizados de interface)
  const timers = [];
  let timeline = null, loading = 0, lastTick = performance.now();

  // ---------------------------------------------------------------- câmeras
  const camLabel = () => {
    const n = app.camIds.length;
    return n === 0 ? "Escolher câmeras…" : n === 1 ? camName(app.camIds[0]) : `${n} câmeras selecionadas`;
  };
  function renderPicker(filter = "") {
    const pop = $e("#pb-pop");
    const groups = {};
    for (const c of cams) if (!filter || c.name.toLowerCase().includes(filter.toLowerCase())) (groups[c.group_name || "Grupo Padrão"] ||= []).push(c);
    const rec = (c) => (app.sources.local.includes(c.id) ? "" : ` <small class="muted">· sem gravação no servidor</small>`);
    pop.innerHTML = `<input type="search" placeholder="Buscar câmera…" id="pb-q" value="${esc(filter)}">
      <div class="pb-pop-act"><button class="small" id="pb-all">Todas (até 16)</button><button class="small" id="pb-none">Limpar</button></div>
      <div class="pb-pop-list">${Object.keys(groups).sort((x, y) => x.localeCompare(y, LOCALE)).map((g) => `<div class="pb-grp">${esc(g)}</div>` +
      groups[g].map((c) => `<label class="pb-opt"><input type="checkbox" value="${c.id}" ${app.camIds.includes(c.id) ? "checked" : ""}> <span>${esc(c.name)}${rec(c)}</span>
        <button class="small only" data-only="${c.id}" title="Somente esta câmera">só</button></label>`).join("")).join("") || `<p class="muted">Nenhuma câmera.</p>`}</div>`;
    const q = $("#pb-q", pop);
    q.addEventListener("input", () => { renderPicker(q.value); $("#pb-q", pop).focus(); });
    $$("input[type=checkbox]", pop).forEach((cb) => cb.addEventListener("change", () => {
      const id = +cb.value;
      if (cb.checked) { if (app.camIds.length >= 16) { cb.checked = false; toast("Máximo de 16 câmeras ao mesmo tempo"); return; } app.camIds.push(id); }
      else app.camIds = app.camIds.filter((x) => x !== id);
      $e("#pb-cams").textContent = camLabel();
    }));
    $$("[data-only]", pop).forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); app.camIds = [+b.dataset.only]; $e("#pb-cams").textContent = camLabel(); renderPicker(q.value); }));
    $("#pb-all", pop).addEventListener("click", () => { app.camIds = cams.slice(0, 16).map((c) => c.id); $e("#pb-cams").textContent = camLabel(); renderPicker(q.value); });
    $("#pb-none", pop).addEventListener("click", () => { app.camIds = []; $e("#pb-cams").textContent = camLabel(); renderPicker(q.value); });
  }
  $e("#pb-cams").addEventListener("click", (e) => { e.stopPropagation(); const p = $e("#pb-pop"); p.classList.toggle("hidden"); if (!p.classList.contains("hidden")) renderPicker(); });
  const closePop = (e) => { const p = $e("#pb-pop"); if (!p.contains(e.target) && e.target.id !== "pb-cams") p.classList.add("hidden"); };
  document.addEventListener("click", closePop);

  // ---------------------------------------------------------------- relógio mestre
  app.setTs = (ts) => {
    app.ts = Math.min(Math.max(ts, app.dayStart), app.dayEnd - 1);
    $e("#pb-clock").textContent = pbDt(app.ts);
    timeline?.draw();
  };
  app.setView = (a, b) => {
    const span = Math.min(Math.max(b - a, 20), app.dayEnd - app.dayStart);
    a = Math.min(Math.max(a, app.dayStart), app.dayEnd - span);
    app.view = { a, b: a + span };
    timeline?.draw();
  };
  app.zoom = (f, around) => {
    const { a, b } = app.view;
    const c = around ?? (a + b) / 2, k = (c - a) / (b - a);
    const span = Math.min(Math.max((b - a) * f, 20), app.dayEnd - app.dayStart);
    app.setView(c - k * span, c - k * span + span);
  };
  app.selectCam = (cid) => {
    if (app.selCam === cid) return;
    app.selCam = cid;
    applyAudio();
    $$(".pb-cell", el).forEach((c) => c.classList.toggle("sel", +c.dataset.cam === cid));
    timeline?.draw();
  };
  app.seek = (ts) => {
    app.setTs(ts);
    for (const c of app.cells) { c.failed = null; if (!c.dvr) c.seek(app.ts); else if (c.ws) c.connect(app.ts, false); }
    for (const c of app.cells) c.show(app.ts, app.playing, app.rate);
  };
  function refCell() { return app.cells.find((c) => c.cam.id === app.selCam) || app.cells[0]; }
  function tick() {
    const now = performance.now(), dt = Math.min(1, (now - lastTick) / 1000);
    lastTick = now;
    if (!app.cells.length || app.scrubbing) return;
    if (app.playing) {
      const ref = refCell(), t = ref?.clock();
      if (typeof t === "number") app.setTs(t);
      else if (t !== "hold") app.setTs(app.ts + dt * app.rate);       // sem gravação neste ponto: o relógio anda sozinho
      // lacuna sem gravação em todas as câmeras: pula para a próxima gravação
      if (!app.cells.some((c) => c.at(app.ts))) {
        const nx = app.cells.map((c) => c.next(app.ts)?.start).filter(Boolean).sort((x, y) => x - y)[0];
        if (nx) app.setTs(nx); else if (app.ts >= app.dayEnd - 2) { setPlaying(false); toast("Fim das gravações deste dia"); }
      }
    }
    for (const c of app.cells) c.show(app.ts, app.playing, app.rate);
    if (app.playing) timeline?.draw();
    markCurrentMoment();
  }
  function setPlaying(p) {
    if (!p && app.playing) { const t = refCell()?.clock(); if (typeof t === "number") app.setTs(t); }   // pausa exatamente no quadro exibido
    app.playing = p;
    $e("#pb-play").textContent = p ? "❚❚" : "▶";
    lastTick = performance.now();
    if (!p) app.cells.forEach((c) => { c.v.pause(); if (c.dvr) c.stopDvr(); });
    tick();
  }
  const frameDur = () => refCell()?.frameDur || 1 / 15;
  function stepFrame(dir) {
    if (app.src === "dvr") { toast("O gravador DVR/NVR não permite avançar quadro a quadro. Use −10 s / +10 s."); return; }
    setPlaying(false);
    app.setTs(app.ts + dir * frameDur());
    app.cells.forEach((c) => c.stepTo(app.ts));
  }

  // ---------------------------------------------------------------- grade
  function pageCount() { return Math.max(1, Math.ceil(app.camIds.length / app.layout)); }
  function buildGrid() {
    app.cells.forEach((c) => c.destroy());
    const grid = $e("#pb-grid");
    grid.innerHTML = "";
    app.pageNo = Math.min(app.pageNo, pageCount() - 1);
    const ids = app.camIds.slice(app.pageNo * app.layout, (app.pageNo + 1) * app.layout);
    const cols = Math.ceil(Math.sqrt(app.layout));
    grid.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
    grid.style.gridTemplateRows = `repeat(${cols}, 1fr)`;
    app.cells = ids.map((id) => {
      const cam = cams.find((c) => c.id === id);
      const c = new PbCell(app, cam);
      c.el.dataset.cam = id;
      c.el.addEventListener("click", () => app.selectCam(id));
      applyData(c);
      grid.append(c.el);
      return c;
    });
    if (!ids.length) grid.innerHTML = `<div class="pb-empty"><span>Escolha uma ou mais câmeras e clique em <b>Pesquisar</b>.</span></div>`;
    if (!ids.includes(app.selCam)) app.selCam = ids[0] ?? null;
    $$(".pb-cell", el).forEach((c) => c.classList.toggle("sel", +c.dataset.cam === app.selCam));
    $e("#pb-pages").classList.toggle("hidden", pageCount() < 2);
    $e("#pb-pg-t").textContent = `${app.pageNo + 1}/${pageCount()}`;
    $$("#pb-layouts button", el).forEach((b) => b.classList.toggle("on", +b.dataset.l === app.layout));
    applyAudio();
    timeline?.resize();
    tick();
  }
  function applyData(c) {
    const d = app.data[c.cam.id];
    c.local = d?.local || [];
    c.nvr = d?.nvr || [];
    c.nvrOk = !!d?.nvrAvail;
  }
  function applyAudio() {
    app.cells.forEach((c) => { c.v.muted = app.muted || c.cam.id !== app.selCam; c.v.volume = app.vol; });
    $e("#pb-mute").textContent = app.muted ? "🔇" : "🔊";
  }

  // ---------------------------------------------------------------- dados reais
  async function loadData(quiet) {
    const my = ++loading;
    const a = app.dayStart, b = app.dayEnd;
    const dvr = app.src === "dvr" ? "&dvr=true" : "";
    const res = await Promise.all(app.camIds.map((id) => api(`/api/cameras/${id}/timeline?start=${a}&end=${b}${dvr}`).then((t) => [id, t], (e) => [id, { error: e.message }])));
    if (my !== loading) return;
    const errs = [];
    for (const [id, t] of res) {
      if (t.error) { errs.push(`${camName(id)}: ${t.error}`); app.data[id] = { local: [], nvr: [], events: [], markers: [], motion: [] }; continue; }
      app.data[id] = {
        local: t.local.map((s) => ({ path: s.path, start: s.start, end: s.end })),
        nvr: (t.nvr?.segments || []).map((s) => ({ start: s.start, end: s.end })),
        nvrAvail: !!t.nvr?.available, nvrWarn: t.nvr?.warning,
        events: t.events || [], markers: t.markers || [], motion: t.motion || [],
      };
    }
    app.cells.forEach(applyData);
    timeline?.draw();
    const tot = app.camIds.reduce((n, id) => n + ((app.src === "dvr" ? app.data[id]?.nvr : app.data[id]?.local)?.length || 0), 0);
    const warn = app.src === "dvr" ? app.camIds.map((id) => app.data[id]?.nvrWarn).find(Boolean) : null;
    $e("#pb-info").textContent = errs.length ? `Não foi possível consultar: ${errs.join(" · ")}`
      : !app.camIds.length ? ""
      : warn ? `O gravador não listou as gravações (${warn}). Mesmo assim, é possível clicar na linha do tempo para tentar assistir.`
      : tot ? `${tot} trecho(s) gravado(s) em ${new Date(app.dayStart * 1000).toLocaleDateString(LOCALE)} · ${app.src === "dvr" ? "origem: DVR/NVR" : "origem: servidor Vision IA"}.`
      : `Não há gravações ${app.src === "dvr" ? "no DVR/NVR" : "no servidor"} para ${app.camIds.length > 1 ? "estas câmeras" : "esta câmera"} em ${new Date(app.dayStart * 1000).toLocaleDateString(LOCALE)}.`;
    if (!quiet) tick();
  }
  async function loadSources() {
    try { app.sources = await api(`/api/playback/sources?cameras=${cams.map((c) => c.id).join(",")}`); } catch { /* sem origem listada */ }
  }

  // ---------------------------------------------------------------- busca inteligente e momentos
  function renderTypes() {
    $e("#pb-types").innerHTML = PB_TYPES.map(([k, n]) => `<button class="pb-type ${app.types.has(k) ? "on" : ""}" data-k="${k}" style="--c:${PB_COLOR[k]}"><i></i>${n}<span class="n" data-n="${k}"></span></button>`).join("");
    $$(".pb-type", el).forEach((b) => b.addEventListener("click", () => {
      const k = b.dataset.k;
      app.types.has(k) ? app.types.delete(k) : app.types.add(k);
      b.classList.toggle("on", app.types.has(k));
    }));
  }
  const limitRange = () => $e("#pb-limit").checked
    ? [pbTime(app.dayStart, $e("#pb-from").value), pbTime(app.dayStart, $e("#pb-to").value || "23:59:59") + 1] : [app.dayStart, app.dayEnd];
  async function findMoments() {
    if (!app.camIds.length) { toast("Escolha ao menos uma câmera"); return; }
    if (!app.types.size) { toast("Marque ao menos um tipo de busca"); return; }
    const [a, b] = limitRange();
    $e("#pb-find").disabled = true;
    $e("#pb-find-note").textContent = "Buscando nos eventos armazenados…";
    try {
      const r = await api(`/api/playback/search?cameras=${app.camIds.join(",")}&start=${a}&end=${b}&types=${[...app.types].join(",")}&limit=300`);
      app.moments = r.moments.slice().sort((x, y) => x.ts - y.ts);
      $$("[data-n]", el).forEach((s) => { const n = r.counts?.[s.dataset.n]; s.textContent = n ? n : ""; });
      const noAct = (r.activity_cameras ?? null) !== null && app.camIds.some((id) => !(r.activity_cameras || []).includes(id));
      $e("#pb-find-note").textContent = app.moments.length
        ? `${r.total} ocorrência(s) encontrada(s)${r.total > app.moments.length ? ` (mostrando as ${app.moments.length} primeiras)` : ""}.`
        : "Nenhuma ocorrência armazenada com estes filtros.";
      if (noAct && [...app.types].some((t) => ["movimento", "pessoa", "veiculo"].includes(t)))
        $e("#pb-find-note").textContent += " Movimento, pessoas e veículos só existem para câmeras com análise de IA ligada.";
      renderMoments();
      timeline?.draw();
    } catch (e) { showError(e); $e("#pb-find-note").textContent = ""; } finally { $e("#pb-find").disabled = false; }
  }
  function renderMoments() {
    const box = $e("#pb-mstrip");
    $e("#pb-mcount").textContent = app.moments.length ? ` · ${app.moments.length}` : "";
    if (!app.moments.length) { box.innerHTML = `<span class="muted">Nenhum momento. Ajuste os filtros e clique em “Buscar momentos”.</span>`; return; }
    box.innerHTML = "";
    app.moments.forEach((m, i) => {
      const card = h(`<div class="pb-mom" data-i="${i}" style="--c:${PB_COLOR[m.type] || "#5b9dff"}">
        <div class="th"><img loading="lazy" alt="" src="${esc(m.thumb)}" onerror="this.style.visibility='hidden'">${m.recorded ? "" : `<span class="norec">sem gravação</span>`}</div>
        <div class="tt"><b>${esc(m.type_name || m.type)}</b><span class="cn">${esc(m.camera)}</span><span class="tm">${pbDt(m.ts)}</span></div></div>`);
      card.addEventListener("click", () => goMoment(m));
      box.append(card);
    });
  }
  function goMoment(m) {
    if (!app.camIds.includes(m.camera_id)) { app.camIds.push(m.camera_id); $e("#pb-cams").textContent = camLabel(); }
    const idx = app.camIds.indexOf(m.camera_id), pg = Math.floor(idx / app.layout);
    app.selCam = m.camera_id;
    const go = () => { app.zoomTo(m.ts); app.seek(Math.max(app.dayStart, m.ts - 3)); setPlaying(true); };
    if (!app.data[m.camera_id]) { loadData(true).then(() => { app.pageNo = pg; buildGrid(); go(); }); return; }
    if (pg !== app.pageNo) { app.pageNo = pg; buildGrid(); }
    go();
  }
  app.zoomTo = (ts) => { if (ts < app.view.a || ts > app.view.b) { const s = app.view.b - app.view.a; app.setView(ts - s / 2, ts + s / 2); } };
  function markCurrentMoment() {
    const cur = app.moments.findIndex((m) => m.camera_id === app.selCam && app.ts >= m.ts - 3 && app.ts <= Math.max(m.end || 0, m.ts) + 3);
    $$(".pb-mom", el).forEach((c) => c.classList.toggle("now", +c.dataset.i === cur));
  }
  function stepMoment(dir) {
    const list = app.moments;
    if (!list.length) { toast("Faça uma busca de momentos primeiro"); return; }
    const m = dir > 0 ? list.find((x) => x.ts > app.ts + 4) : [...list].reverse().find((x) => x.ts < app.ts - 4);
    if (!m) { toast(dir > 0 ? "Não há momentos adiante" : "Não há momentos anteriores"); return; }
    goMoment(m);
    $(`.pb-mom[data-i="${list.indexOf(m)}"]`, el)?.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
  }

  // ---------------------------------------------------------------- exportação e histórico
  const download = async (r, fallback) => {
    const cd = r.headers.get("content-disposition") || "";
    const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd)?.[1];
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name ? decodeURIComponent(name) : fallback;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  };
  async function snapshot() {
    const c = refCell();
    if (!c) { toast("Nenhuma câmera na tela"); return; }
    if (!can("snapshots.export")) { toast("Seu perfil não tem permissão para exportar imagens."); return; }
    if (!c.hasVideo) { toast("Esta câmera não tem gravação neste instante."); return; }
    try {
      const r = await api("/api/playback/export", { method: "POST", body: { cameras: [c.cam.id], start: app.ts, format: "jpg", stamp: true, source: app.src } });
      await download(r, `${safeFileName(c.cam.name)}_${pbTimeStr(app.ts).replaceAll(":", "")}.jpg`);
      toast(`Imagem salva · SHA-256 ${(r.headers.get("x-sha256") || "").slice(0, 12)}…`);
    } catch (e) { showError(e); }
  }
  function exportModal() {
    if (!can("recordings.export") && !can("snapshots.export")) { toast("Seu perfil não tem permissão de exportação."); return; }
    const a = app.markIn ?? app.ts, b = app.markOut ?? Math.min(app.dayEnd - 1, a + 60);
    const canVid = can("recordings.export"), canImg = can("snapshots.export");
    const ids = app.camIds.slice();
    const body = openModal(`<div class="modal-head"><h3>Exportar evidência</h3><button class="modal-close">×</button></div>
      <div class="stack pb-exp">
        <div class="row"><label>Início<input type="time" step="1" id="ex-a" value="${pbTimeStr(a)}"></label><label>Fim<input type="time" step="1" id="ex-b" value="${pbTimeStr(b)}"></label>
          <label>Formato<select id="ex-f">${canVid ? `<option value="mp4">Vídeo MP4</option>` : ""}${canImg ? `<option value="jpg">Imagem JPG (no início)</option>` : ""}</select></label></div>
        <div><b>Câmeras</b><div class="pb-exc">${ids.map((id) => `<label><input type="checkbox" value="${id}" checked> ${esc(camName(id))}</label>`).join("") || `<span class="muted">Nenhuma câmera selecionada.</span>`}</div></div>
        <label class="pb-chk"><input type="checkbox" id="ex-st" checked> Gravar data, hora e nome da câmera na imagem</label>
        <label class="pb-chk" id="ex-h-l"><input type="checkbox" id="ex-h" ${ids.some((i) => TL_COMPAT.has(i)) ? "checked" : ""}> Vídeo compatível (H.264) — abre em qualquer computador</label>
        <p class="muted" style="font-size:12px;margin:0">Máximo de 3 h por câmera (1 h quando são várias, que saem num arquivo ZIP com manifesto e SHA-256). Com data e hora gravadas, o vídeo é recodificado. A exportação fica registrada no histórico.${app.src === "dvr" ? " Do DVR/NVR o arquivo é baixado em tempo real (máx. 30 min)." : ""}</p>
        <div id="ex-res" class="muted"></div>
        <div class="row" style="justify-content:flex-end"><button class="modal-close">Fechar</button><button class="primary" id="ex-go">Exportar</button></div>
      </div>`);
    const fmt = $("#ex-f", body), upd = () => { $("#ex-h-l", body).classList.toggle("hidden", fmt.value !== "mp4"); $("#ex-b", body).disabled = fmt.value !== "mp4"; };
    fmt.addEventListener("change", upd); upd();
    $("#ex-go", body).addEventListener("click", async (e) => {
      const sel = $$(".pb-exc input:checked", body).map((x) => +x.value);
      if (!sel.length) { toast("Marque ao menos uma câmera"); return; }
      const s = pbTime(app.dayStart, $("#ex-a", body).value), f = pbTime(app.dayStart, $("#ex-b", body).value);
      if (fmt.value === "mp4" && f <= s) { toast("O fim precisa ser depois do início"); return; }
      e.target.disabled = true;
      $("#ex-res", body).textContent = "Gerando o arquivo… (pode levar alguns instantes)";
      try {
        const r = await api("/api/playback/export", { method: "POST", body: { cameras: sel, start: s, end: fmt.value === "mp4" ? f : 0, format: fmt.value, stamp: $("#ex-st", body).checked, h264: $("#ex-h", body).checked, source: app.src } });
        const sha = r.headers.get("x-sha256") || "";
        await download(r, `evidencia_${app.day}.${fmt.value === "jpg" && sel.length === 1 ? "jpg" : sel.length > 1 ? "zip" : "mp4"}`);
        $("#ex-res", body).innerHTML = `Arquivo gerado e salvo. Registro nº ${esc(r.headers.get("x-export-id") || "")}.<br>SHA-256: <code style="word-break:break-all">${esc(sha)}</code>`;
      } catch (err) { $("#ex-res", body).textContent = ""; showError(err); } finally { e.target.disabled = false; }
    });
  }
  async function historyModal() {
    try {
      const rows = await api("/api/playback/exports");
      const all = can("exports.history");
      openModal(`<div class="modal-head"><h3>Histórico de exportações ${all ? "(todos os usuários)" : "(suas)"}</h3><button class="modal-close">×</button></div>
        <div style="max-height:60vh;overflow:auto"><table class="pb-hist"><thead><tr><th>Quando</th><th>Usuário</th><th>Tipo</th><th>Câmeras</th><th>Trecho</th><th>Tamanho</th><th>SHA-256</th></tr></thead><tbody>
        ${rows.map((x) => `<tr><td>${pbDt(x.ts)}</td><td>${esc(x.username || "")}</td><td>${esc((x.kind || "").toUpperCase())}${x.stamped ? " · carimbo" : ""}${x.h264 ? " · H.264" : ""}${x.source === "dvr" ? " · DVR" : ""}</td>
        <td>${esc((x.camera_names || []).join(", "))}</td><td>${x.start_ts ? pbDt(x.start_ts) : ""}${x.end_ts && x.end_ts > x.start_ts ? " → " + pbHms(x.end_ts) : ""}</td>
        <td>${fmtBytes(x.size || 0)}</td><td><code title="${esc(x.sha256 || "")}">${esc((x.sha256 || "").slice(0, 12))}…</code></td></tr>`).join("") || `<tr><td colspan="7" class="muted">Nenhuma exportação registrada.</td></tr>`}
        </tbody></table></div>`);
    } catch (e) { showError(e); }
  }

  // ---------------------------------------------------------------- controles
  function mountControls() {
    $e("#pb-speeds").innerHTML = PB_SPEEDS.map((s) => `<button data-s="${s}" class="${s === 1 ? "on" : ""}">${s}x</button>`).join("");
    $$("#pb-speeds button", el).forEach((b) => b.addEventListener("click", () => {
      const s = +b.dataset.s;
      if (s === app.rate) return;
      app.rate = s;
      app.cells.forEach((c) => { if (c.dvr && c.ws) c.connect(app.ts, false); });      // pede de novo ao gravador, na nova velocidade
      $$("#pb-speeds button", el).forEach((x) => x.classList.toggle("on", x === b));
      if (s > 4 && app.cells.some((c) => c.compat)) toast("Em 8x/16x, vídeos H.265 convertidos para H.264 podem travar: a conversão é feita no servidor em tempo real.");
      app.cells.forEach((c) => (c.v.playbackRate = s));
    }));
    $e("#pb-layouts").innerHTML = [1, 4, 9, 16].map((n) => `<button data-l="${n}">${n === 1 ? "1 câmera" : n + " câmeras"}</button>`).join("");
    $$("#pb-layouts button", el).forEach((b) => b.addEventListener("click", () => { app.layout = +b.dataset.l; app.userLayout = true; app.pageNo = 0; buildGrid(); app.seek(app.ts); }));
    $e("#pb-pgp").addEventListener("click", () => { app.pageNo = (app.pageNo + pageCount() - 1) % pageCount(); buildGrid(); app.seek(app.ts); });
    $e("#pb-pgn").addEventListener("click", () => { app.pageNo = (app.pageNo + 1) % pageCount(); buildGrid(); app.seek(app.ts); });
    $e("#pb-play").addEventListener("click", () => { if (app.camIds.length) setPlaying(!app.playing); else toast("Escolha ao menos uma câmera"); });
    $e("#pb-m10").addEventListener("click", () => app.seek(app.ts - 10));
    $e("#pb-p10").addEventListener("click", () => app.seek(app.ts + 10));
    $e("#pb-fb").addEventListener("click", () => stepFrame(-1));
    $e("#pb-ff").addEventListener("click", () => stepFrame(1));
    $e("#pb-prevm").addEventListener("click", () => stepMoment(-1));
    $e("#pb-nextm").addEventListener("click", () => stepMoment(1));
    $e("#pb-snap").addEventListener("click", snapshot);
    $e("#pb-exp").addEventListener("click", exportModal);
    $e("#pb-hist").addEventListener("click", historyModal);
    $e("#pb-fs").addEventListener("click", () => { document.fullscreenElement ? document.exitFullscreen() : $e("#pb-stage").requestFullscreen?.(); });
    $e("#pb-mute").addEventListener("click", () => { app.muted = !app.muted; applyAudio(); });
    $e("#pb-vol").addEventListener("input", (e) => { app.vol = +e.target.value; if (app.vol > 0) app.muted = false; applyAudio(); });
    $e("#pb-zi").addEventListener("click", () => app.zoom(0.5));
    $e("#pb-zo").addEventListener("click", () => app.zoom(2));
    $e("#pb-z24").addEventListener("click", () => app.setView(app.dayStart, app.dayEnd));
    $e("#pb-pl").addEventListener("click", () => { const s = app.view.b - app.view.a; app.setView(app.view.a - s / 2, app.view.b - s / 2); });
    $e("#pb-pr").addEventListener("click", () => { const s = app.view.b - app.view.a; app.setView(app.view.a + s / 2, app.view.b + s / 2); });
    $e("#pb-goto").addEventListener("change", (e) => { if (e.target.value) { app.zoomTo(pbTime(app.dayStart, e.target.value)); app.seek(pbTime(app.dayStart, e.target.value)); } });
    $e("#pb-in").addEventListener("click", () => { app.markIn = app.ts; if (app.markOut != null && app.markOut <= app.markIn) app.markOut = null; timeline.draw(); });
    $e("#pb-out").addEventListener("click", () => { app.markOut = app.ts; if (app.markIn != null && app.markIn >= app.markOut) app.markIn = null; timeline.draw(); });
    $e("#pb-clr").addEventListener("click", () => { app.markIn = app.markOut = null; timeline.draw(); });
    $e("#pb-find").addEventListener("click", findMoments);
    $e("#pb-exp").classList.toggle("hidden", !can("recordings.export") && !can("snapshots.export"));
    $e("#pb-snap").classList.toggle("hidden", !can("snapshots.export"));
    $e("#pb-hist").classList.toggle("hidden", !can("recordings.export") && !can("snapshots.export") && !can("exports.history"));
    const upLim = () => { $e("#pb-limit-t").textContent = `${$e("#pb-from").value.slice(0, 8)} – ${$e("#pb-to").value.slice(0, 8)}`; };
    $e("#pb-from").addEventListener("change", upLim); $e("#pb-to").addEventListener("change", upLim); upLim();
  }
  const keys = (e) => {
    const play = $("#pb-play");
    if (/INPUT|SELECT|TEXTAREA/.test(e.target.tagName) || !play || play.closest(".tab-panel")?.classList.contains("hidden") || !$("#modal").classList.contains("hidden")) return;
    if (e.code === "Space") { e.preventDefault(); play.click(); }
    else if (e.code === "ArrowLeft") { e.preventDefault(); e.shiftKey ? stepFrame(-1) : app.seek(app.ts - 10); }
    else if (e.code === "ArrowRight") { e.preventDefault(); e.shiftKey ? stepFrame(1) : app.seek(app.ts + 10); }
  };
  document.addEventListener("keydown", keys);
  const onResize = () => timeline?.resize();
  window.addEventListener("resize", onResize);
  document.addEventListener("fullscreenchange", onResize);

  // ---------------------------------------------------------------- pesquisar
  async function search(keepTs) {
    app.src = $e("#pb-src").value;
    app.day = $e("#pb-day").value || today();
    app.dayStart = pbDay(app.day);
    app.dayEnd = pbDayEnd(app.day);
    if (!app.camIds.length) {                      // sem câmera (tela recém-aberta): só acerta o dia
      setPlaying(false);
      app.data = {}; app.moments = []; renderMoments();
      app.view = { a: app.dayStart, b: app.dayEnd };
      buildGrid();
      app.setTs(app.dayStart);
      $e("#pb-info").textContent = "";
      return;
    }
    if (!app.userLayout) app.layout = [1, 4, 9, 16].find((n) => n >= app.camIds.length) || 16;   // o mosaico cresce com as câmeras escolhidas
    setPlaying(false);
    app.data = {};
    app.moments = [];
    renderMoments();
    const a = pbTime(app.dayStart, $e("#pb-from").value), b = pbTime(app.dayStart, $e("#pb-to").value || "23:59:59") + 1;
    app.view = { a: app.dayStart, b: app.dayEnd };
    app.setView(Math.max(app.dayStart, a), Math.min(app.dayEnd, Math.max(b, a + 60)));
    app.setTs(keepTs ?? a);
    buildGrid();
    await loadData(true);
    app.seek(app.ts);
    findMoments();
  }
  $e("#pb-go").addEventListener("click", () => { if (!app.camIds.length) toast("Escolha ao menos uma câmera"); search(); });
  $e("#pb-src").addEventListener("change", () => search(app.ts));
  $e("#pb-day").addEventListener("change", () => search());

  // ---------------------------------------------------------------- início
  mountControls();
  renderTypes();
  $e("#pb-day").value = params.get("date") || today();
  if (params.get("src") === "dvr") $e("#pb-src").value = "dvr";
  const wanted = +params.get("camera");
  app.camIds = wanted && cams.some((c) => c.id === wanted) ? [wanted] : [];   // sem câmera até o operador escolher
  app.layout = 1;
  $e("#pb-cams").textContent = camLabel();
  timeline = new PbTimeline(app, $e("#pb-tl"));
  app.dayStart = pbDay($e("#pb-day").value);
  app.dayEnd = pbDayEnd($e("#pb-day").value);
  app.view = { a: app.dayStart, b: app.dayEnd };
  app.ts = app.dayStart;
  loadSources();
  const startTs = +params.get("ts") || null;
  await search(startTs ?? undefined);
  if (startTs) { app.zoomTo(startTs); app.seek(startTs); setPlaying(true); }
  timers.push(setInterval(tick, 250));
  timers.push(setInterval(() => { if (app.day === today() && app.camIds.length && !app.scrubbing) loadData(true); }, 30000));

  return () => {
    timers.forEach(clearInterval);
    document.removeEventListener("click", closePop);
    document.removeEventListener("keydown", keys);
    document.removeEventListener("fullscreenchange", onResize);
    window.removeEventListener("resize", onResize);
    app.cells.forEach((c) => c.destroy());
  };
};
