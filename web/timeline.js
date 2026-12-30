"use strict";
// Linha do tempo dentro do quadro do mosaico: reprodução das gravações (Vision IA e DVR/NVR) sem sair do
// Monitoramento, com marcadores. Cada quadro tem o seu controlador, independente dos outros.
// Carregado depois de app.js e antes de shell.js (que cria os controladores).

const TL_SPANS = [600, 3600, 21600, 86400];               // janelas visíveis: 10 min, 1 h, 6 h, 24 h
const TL_SPEEDS = [0.5, 1, 2, 4, 8];
const TL_COLORS = { bg: "#0b1424", norec: "#2b1822", local: "#2f81f7", dvr: "#8b5cf6", alta: "#f85149", media: "#e3a21a",
  baixa: "#7d8fb0", marker: "#ffd23f", cursor: "#ffffff", live: "#f85149", now: "#3fb950", text: "#8a97ad" };
let TL_CATS = null;

const tlPad = (n) => String(n).padStart(2, "0");
const tlDay = (ts) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${tlPad(d.getMonth() + 1)}-${tlPad(d.getDate())}`; };
const tlDayStart = (key) => { const [y, m, d] = key.split("-").map(Number); return new Date(y, m - 1, d).getTime() / 1000; };
const tlDayEnd = (key) => { const [y, m, d] = key.split("-").map(Number); return new Date(y, m - 1, d + 1).getTime() / 1000; };
const tlClock = (ts) => { const d = new Date(ts * 1000); return `${tlPad(d.getHours())}:${tlPad(d.getMinutes())}:${tlPad(d.getSeconds())}`; };
const tlFull = (ts) => { const d = new Date(ts * 1000); return `${tlPad(d.getDate())}/${tlPad(d.getMonth() + 1)}/${d.getFullYear()} ${tlClock(ts)}`; };

const TL_SVG = {
  play: '<path d="M8 5.5v13l11-6.5z" fill="currentColor" stroke="none"/>',
  pause: '<rect x="6.5" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none"/><rect x="13.5" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none"/>',
  back: '<path d="M12 5.2a7.2 7.2 0 1 1-6.6 4.4"/><path d="M4.6 4.6v5.2h5.2"/><text x="12" y="15.2" font-size="7.4" font-weight="700" text-anchor="middle" fill="currentColor" stroke="none" font-family="Segoe UI,Arial,sans-serif">10</text>',
  fwd: '<path d="M12 5.2a7.2 7.2 0 1 0 6.6 4.4"/><path d="M19.4 4.6v5.2h-5.2"/><text x="12" y="15.2" font-size="7.4" font-weight="700" text-anchor="middle" fill="currentColor" stroke="none" font-family="Segoe UI,Arial,sans-serif">10</text>',
  mark: '<path d="M7 3.5h10v17l-5-3.8-5 3.8z"/>',
  full: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  min: '<path d="M6 9l6 6 6-6"/>',
  max: '<path d="M6 15l6-6 6 6"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
};
const tlIcon = (n) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${TL_SVG[n]}</svg>`;

// Câmeras cujas gravações este computador não consegue exibir no formato original (ex.: H.265).
// Para elas o servidor converte para H.264 durante a reprodução. Fica guardado neste computador.
// (este arquivo carrega antes do shell.js: usa o armazenamento local direto)
const TL_COMPAT = new Set((() => { try { return JSON.parse(localStorage.getItem("vision.tl.h264") || "[]"); } catch { return []; } })());
function tlSetCompat(id) { TL_COMPAT.add(id); try { localStorage.setItem("vision.tl.h264", JSON.stringify([...TL_COMPAT])); } catch { /* sem armazenamento */ } }
function tlNoH264() { try { return !document.createElement("video").canPlayType('video/mp4; codecs="avc1.640028"'); } catch { return false; } }
const TL_NO_CODEC = "Este Windows não tem o decodificador de vídeo H.264 (acontece nas edições \"N\" do Windows). Instale o \"Pacote de Recursos de Mídia\" (Media Feature Pack) da Microsoft e abra o Vision IA de novo.";

class TileTimeline {
  // host: { stopLive(), startLive() } — o quadro entrega/retoma a transmissão ao vivo
  constructor(cam, host) {
    this.cam = cam;
    this.host = host;
    this.mode = "live";             // live | play
    this.source = "local";          // local (gravações do Vision IA) | dvr (gravador)
    this.ts = Date.now() / 1000;
    this.speed = 1;
    this.playing = false;
    this.span = 86400;              // abre sempre com o dia inteiro, a partir das 0h; o zoom aproxima
    this.min = !!loadLocal("vision.tl.min");
    this.days = new Map();
    this.loading = new Map();
    this.skew = 0;                  // diferença entre o relógio do servidor e o deste computador
    this.camOnline = !!cam.status?.online;
    this.nvrAvailable = !!cam.dvr;
    this.gen = 0;                   // cada novo pedido de reprodução invalida os anteriores
    this.errs = 0;
    this.winStart = tlDayStart(tlDay(this.now()));
    this.tile = null;
    this._local = null;
    this._nvr = null;
  }

  now() { return Date.now() / 1000 + this.skew; }

  get compat() { return TL_COMPAT.has(this.cam.id); }

  // ------------------------------------------------------------------ montagem no quadro
  attach(tile) {
    this.tile = tile;
    tile.classList.add("tl-on");
    tile.classList.toggle("tl-play", this.mode === "play");
    const panel = h(`<div class="tl-panel ${this.min ? "min" : ""}">
      <div class="tl-bar">
        <span class="tl-badge"><i></i><b></b></span>
        <button data-a="live" class="tl-golive" title="Voltar para a transmissão ao vivo">Voltar ao vivo</button>
        <span class="tl-ctl">
          <button data-a="back" title="Voltar 10 segundos (seta esquerda)" aria-label="Voltar 10 segundos">${tlIcon("back")}</button>
          <button data-a="play" class="tl-playbtn" title="Reproduzir ou pausar (barra de espaço)" aria-label="Reproduzir ou pausar"></button>
          <button data-a="fwd" title="Avançar 10 segundos (seta direita)" aria-label="Avançar 10 segundos">${tlIcon("fwd")}</button>
        </span>
        <span class="tl-time" title="Horário da imagem exibida"></span>
        <span class="tl-when"><input type="date" class="tl-date" aria-label="Data"><input type="time" step="1" class="tl-clk" aria-label="Horário"></span>
        <select class="tl-speed" title="Velocidade de reprodução" aria-label="Velocidade">${TL_SPEEDS.map((s) => `<option value="${s}">${String(s).replace(".", ",")}x</option>`).join("")}</select>
        <span class="tl-grow"></span>
        <button data-a="src" class="tl-src hidden" title="Trocar a origem das gravações"></button>
        <button data-a="mark" class="tl-mark" title="Adicionar marcador neste momento">${tlIcon("mark")}<span>Marcador</span></button>
        <span class="tl-zoom"><button data-a="zout" title="Mostrar mais tempo na linha do tempo (roda do mouse)" aria-label="Diminuir zoom">−</button><button data-a="zin" title="Mostrar menos tempo, com mais detalhe" aria-label="Aumentar zoom">+</button></span>
        <button data-a="fs" class="tl-fs" title="Tela cheia neste quadro" aria-label="Tela cheia">${tlIcon("full")}</button>
        <button data-a="min" class="tl-minbtn" title="Minimizar a linha do tempo" aria-label="Minimizar"></button>
        <button data-a="close" title="Fechar a linha do tempo (volta ao vivo)" aria-label="Fechar a linha do tempo">${tlIcon("close")}</button>
      </div>
      <div class="tl-trackbox"><canvas class="tl-cv" tabindex="0" aria-label="Linha do tempo: arraste para escolher o horário"></canvas><div class="tl-tip hidden"></div></div>
    </div>`);
    const msg = h(`<div class="tl-msg hidden"><span></span><button class="tl-msg-btn hidden"></button></div>`);
    const spin = h(`<div class="tl-spin hidden" aria-hidden="true"></div>`);
    this.vids = [0, 1].map(() => {
      const v = document.createElement("video");
      v.className = "tl-v";
      v.muted = true;
      v.playsInline = true;
      v.preload = "auto";
      v.disablePictureInPicture = true;
      this._bindVideo(v);
      return v;
    });
    this.cur = 0;
    this.dimg = h(`<img class="tl-dvr" alt="">`);
    tile.append(...this.vids, this.dimg, msg, spin, panel);
    this.panel = panel; this.msgEl = msg; this.spinEl = spin;
    this.cv = $(".tl-cv", panel);
    this.tip = $(".tl-tip", panel);
    for (const el of [panel, msg]) {
      // os controles não podem ampliar o quadro (duplo clique); arrastar na linha do tempo não pode mover o quadro
      el.addEventListener("dblclick", (e) => e.stopPropagation());
      el.addEventListener("pointerdown", () => {
        const t = this.tile;
        if (!t) return;
        t.draggable = false;
        document.addEventListener("pointerup", () => { t.draggable = true; }, { once: true });
      });
    }
    $$("button[data-a]", panel).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); this.action(b.dataset.a); }));
    $(".tl-speed", panel).addEventListener("change", (e) => { const s = +e.target.value; e.target.blur(); this.setSpeed(s); });
    $(".tl-date", panel).addEventListener("change", () => { $(".tl-clk", panel).value = "00:00:00"; this.goToInputs(); });   // outro dia: desde as 0h
    $(".tl-clk", panel).addEventListener("change", () => this.goToInputs());
    this._bindTrack();
    this.ro = new ResizeObserver(() => this._resize());
    this.ro.observe(tile);
    this.ro.observe($(".tl-trackbox", panel));
    this._onFs = () => { this.ui(); setTimeout(() => this._resize(), 50); };
    document.addEventListener("fullscreenchange", this._onFs);
    this.timer = setInterval(() => this.tick(), 250);
    this.refreshTimer = setInterval(() => this.refresh().catch(() => {}), 30000);
    this._resize();
    this.ui();
    // primeira abertura: começa a reproduzir o dia de hoje desde as 0h; se a câmera não grava aqui mas tem gravador,
    // usa o gravador
    this.ensureRange(this.winStart, this.now() + 60).then(() => {
      if (!this.tile || this.opened) return;
      if (!this.localSegs().length && this.nvrAvailable) this.source = "dvr";
      return this.seek(tlDayStart(tlDay(this.now())), { play: true, fromLive: true });
    }).then(() => { this.ui(); this.draw(); }).catch((e) => this.showMsg(e.message, { auto: 6000 }));
    // reabertura depois de reorganizar o mosaico: continua de onde estava
    if (this.mode === "play") this.start(this.ts, this.playing);
  }

  // Tira o controlador do quadro (o mosaico foi redesenhado ou a aba ficou oculta); o estado é mantido
  detach() {
    this.gen++;
    clearTimeout(this.gapTimer);
    clearInterval(this.timer);
    clearInterval(this.refreshTimer);
    this.timer = this.refreshTimer = null;
    this.ro?.disconnect();
    document.removeEventListener("fullscreenchange", this._onFs);
    this.stopMedia();
    this.tile?.classList.remove("tl-on", "tl-play");
    this.panel?.remove(); this.msgEl?.remove(); this.spinEl?.remove();
    this.vids?.forEach((v) => v.remove());
    this.dimg?.remove();
    this.tile = this.panel = this.cv = null;
    this.vids = null;
  }

  // Fecha de vez: volta ao vivo e libera tudo
  destroy() {
    const wasPlay = this.mode === "play";
    const tile = this.tile;
    this.detach();
    this.mode = "live";
    this.days.clear();
    if (wasPlay && tile) this.host.startLive?.(tile);
  }

  // ------------------------------------------------------------------ dados (sob demanda, por dia)
  async ensureRange(from, to) {
    const keys = [];
    for (let t = from; t <= to + 1 && keys.length < 4; t += 43200) { const k = tlDay(t); if (!keys.includes(k)) keys.push(k); }
    const k2 = tlDay(to);
    if (!keys.includes(k2) && keys.length < 4) keys.push(k2);
    await Promise.all(keys.map((k) => this.ensureDay(k)));
  }

  ensureDay(key, force = false) {
    const wantNvr = this.source === "dvr";
    const d = this.days.get(key);
    const isToday = key === tlDay(this.now());
    const fresh = d && Date.now() - d.fetched < 30000;
    if (d && !force && (!isToday || fresh) && (!wantNvr || d.nvrLoaded)) return Promise.resolve(d);
    const id = `${key}:${wantNvr}`;
    if (this.loading.has(id)) return this.loading.get(id);
    const p = this.fetchDay(key, wantNvr).finally(() => this.loading.delete(id));
    this.loading.set(id, p);
    return p;
  }

  async fetchDay(key, nvr) {
    const cam = this.cam;
    const r = await api(`/api/cameras/${cam.id}/timeline?start=${tlDayStart(key)}&end=${tlDayEnd(key)}&dvr=${nvr ? 1 : 0}`);
    const old = this.days.get(key) || {};
    const d = {
      local: r.local, events: r.events, markers: r.markers,
      nvr: nvr ? (r.nvr.segments || []) : (old.nvr || []),
      nvrLoaded: nvr || !!old.nvrLoaded,
      nvrWarning: nvr ? r.nvr.warning : old.nvrWarning,
      fetched: Date.now(),
    };
    this.days.set(key, d);
    this.skew = r.now - Date.now() / 1000;
    this.camOnline = r.camera.online;
    this.nvrAvailable = r.nvr.available;
    this._local = this._nvr = null;
    return d;
  }

  async refresh() {
    if (!this.tile || document.hidden) return;
    const keys = [...this.days.keys()].filter((k) => tlDayEnd(k) > this.now() - 86400);
    await Promise.all(keys.map((k) => this.ensureDay(k, k === tlDay(this.now()) && (this.source !== "dvr" || Date.now() - (this.days.get(k)?.fetched || 0) > 60000))));
    this.ui();
    this.draw();
  }

  localSegs() {
    if (this._local) return this._local;
    const by = new Map();
    for (const d of this.days.values()) for (const s of d.local) by.set(s.path, s);
    return (this._local = [...by.values()].sort((a, b) => a.start - b.start));
  }

  nvrSegs() {
    if (this._nvr) return this._nvr;
    const by = new Map();
    for (const d of this.days.values()) for (const s of d.nvr || []) by.set(`${s.start}`, s);
    return (this._nvr = [...by.values()].sort((a, b) => a.start - b.start));
  }

  segs() { return this.source === "dvr" ? this.nvrSegs() : this.localSegs(); }

  // ------------------------------------------------------------------ ações dos botões
  action(a) {
    if (a === "play") this.togglePlay();
    else if (a === "back") this.jump(-10);
    else if (a === "fwd") this.jump(10);
    else if (a === "live") this.goLive();
    else if (a === "mark") this.markerDialog();
    else if (a === "zin") this.zoom(-1);
    else if (a === "zout") this.zoom(1);
    else if (a === "fs") this.fullscreen();
    else if (a === "min") this.setMin(!this.min);
    else if (a === "src") this.toggleSource();
    else if (a === "close") this.host.close?.();
  }

  setMin(on) {
    this.min = on;
    saveLocal("vision.tl.min", on);
    this.panel.classList.toggle("min", on);
    this.ui();
    setTimeout(() => this._resize(), 30);
  }

  fullscreen() {
    if (document.fullscreenElement === this.tile) document.exitFullscreen?.();
    else this.tile.requestFullscreen?.().catch(() => {});
  }

  setSpeed(s) {
    if (s === this.speed) return;
    this.speed = s;
    if (this.source === "dvr" && this.mode === "play" && this.playing) this.playDvr(this.ts, true, this.gen);   // pede de novo ao gravador, na nova velocidade
    for (const v of this.vids || []) { v.defaultPlaybackRate = s; v.playbackRate = s; }
    this.ui();
  }

  zoom(dir) {
    const i = TL_SPANS.indexOf(this.span);
    const n = Math.max(0, Math.min(TL_SPANS.length - 1, i + dir));
    if (n === i) return;
    this.zoomTo(TL_SPANS[n], this.mode === "live" ? this.now() : this.ts);
  }

  zoomTo(span, anchor) {
    const rel = Math.min(1, Math.max(0, (anchor - this.winStart) / this.span));
    this.span = span;
    this.winStart = span === 86400 ? tlDayStart(tlDay(anchor)) : anchor - rel * span;
    this.afterWindowMove();
  }

  afterWindowMove() {
    this.draw();
    this.ensureRange(this.winStart, this.winStart + this.span).then(() => this.draw()).catch(() => {});
  }

  toggleSource() {
    if (!this.nvrAvailable) return;
    const at = this.mode === "live" ? null : this.ts;
    this.source = this.source === "local" ? "dvr" : "local";
    this.stopMedia();
    this._local = this._nvr = null;
    this.ensureRange(this.winStart, this.winStart + this.span).then(() => {
      this.ui(); this.draw();
      if (at != null) this.seek(at, { play: this.playing });
    }).catch((e) => this.showMsg(e.message, { auto: 6000 }));
    this.ui();
  }

  togglePlay() {
    if (this.mode === "live") { this.seek(this.now() - 1, { play: false, fromLive: true }); return; }
    if (this.playing) this.pause(); else this.resume();
  }

  pause() {
    this.playing = false;
    this.vids.forEach((v) => v.pause());
    if (this.source === "dvr") this.closeWs();
    this.ui();
  }

  resume() {
    if (this.mode !== "play") return;
    this.playing = true;
    this.errs = 0;
    if (this.source === "dvr") { this.playDvr(this.ts, true, this.gen); return; }
    const v = this.vids[this.cur];
    if (v.classList.contains("on") && v.readyState >= 2) v.play().catch(() => {}); else this.start(this.ts, true);
    this.ui();
  }

  jump(delta) {
    const base = this.mode === "live" ? this.now() : this.ts;
    const t = base + delta;
    if (this.mode === "live" && delta > 0) return;
    if (t >= this.now() - 2) { this.goLive(); return; }
    this.seek(t, { play: this.mode === "live" ? true : this.playing, fromLive: this.mode === "live" });
  }

  goToInputs() {
    const d = $(".tl-date", this.panel).value, c = $(".tl-clk", this.panel).value;
    if (!d || !c) return;
    const [y, m, dd] = d.split("-").map(Number);
    const [hh, mm, ss] = c.split(":").map(Number);
    const t = new Date(y, m - 1, dd, hh, mm, ss || 0).getTime() / 1000;
    if (t > this.now()) { toast("Esse horário ainda não chegou"); this.ui(); return; }
    this.winStart = this.span === 86400 ? tlDayStart(d) : t - this.span * 0.5;
    this.seek(t, { play: true, fromLive: this.mode === "live" });
  }

  // ------------------------------------------------------------------ reprodução
  goLive() {
    this.gen++;
    clearTimeout(this.gapTimer);
    this.stopMedia();
    this.hideMsg();
    this.mode = "live";
    this.playing = false;
    this.preloaded = null;
    this.tile?.classList.remove("tl-play");
    this.host.startLive?.(this.tile);
    this.ts = this.now();
    this.follow(true);
    this.ui();
    this.draw();
  }

  async seek(ts, opts = {}) {
    const play = opts.play !== false;
    this.opened = true;
    clearTimeout(this.gapTimer);
    if (ts >= this.now() - 2) { this.goLive(); return; }
    const g = ++this.gen;
    if (this.mode === "live") {
      this.host.stopLive?.(this.tile);
      this.mode = "play";
      this.tile.classList.add("tl-play");
      this.fromLive = !!opts.fromLive;
    }
    this.ts = ts;
    this.playing = play;
    this.errs = 0;
    this.hideMsg();
    this.follow();
    this.ui();
    try {
      await this.ensureRange(ts - 600, ts + 600);
    } catch (e) {
      if (g === this.gen) this.showMsg(`Não foi possível consultar as gravações: ${e.message}`);
      return;
    }
    if (g !== this.gen) return;
    this.draw();
    await this.start(ts, play, g);
  }

  start(ts, play, g = this.gen) {
    return this.source === "dvr" ? this.playDvr(ts, play, g) : this.playLocal(ts, play, g);
  }

  async playLocal(ts, play, g, retried = false) {
    this.closeWs();
    this.dimg.classList.remove("on");
    let segs = this.localSegs();
    const now = this.now();
    let seg = segs.find((s) => ts >= s.start && ts < s.end);
    if (!seg && !retried && ts > now - 180) {      // trecho recém-criado: confere de novo no servidor antes de concluir que não há gravação
      try { await this.ensureDay(tlDay(ts), true); } catch { /* segue com o que tem */ }
      if (g !== this.gen) return;
      return this.playLocal(ts, play, g, true);
    }
    if (!seg) {
      const next = segs.find((s) => s.start > ts);
      if (!next) { if (ts >= now - 30) { this.goLive(); return; } this.noRecording(ts); return; }
      this.ts = next.start;
      this.showMsg(`Sem gravação das ${tlClock(ts)} às ${tlClock(next.start)}. Indo para a próxima gravação…`);
      this.gapTimer = setTimeout(() => { if (g === this.gen) { this.hideMsg(); this.playLocal(next.start, play, g); } }, 1500);
      this.ui();
      return;
    }
    this.hideMsg();
    const offset = Math.max(0, ts - seg.start);
    const active = this.vids[this.cur];
    // mesma gravação já carregada: só reposiciona (sem baixar de novo)
    if (!this.compat && active.dataset.path === seg.path && active.classList.contains("on") && active.readyState >= 1) {
      this.curSeg = seg;
      active.currentTime = offset;
      this.ts = ts;
      this._applyRate(active);
      if (play) active.play().catch(() => {}); else active.pause();
      this.ui();
      return;
    }
    const other = this.vids[1 - this.cur];
    this.busy(true);
    this.preloaded = null;
    try {
      await this.loadVideo(other, seg, offset, g);
    } catch (e) {
      if (g === this.gen) {
        if (e?.message === "codec" && !this.compat) { this.useCompat(ts, play); return; }
        this.videoFailed(other, e);
      }
      return;
    } finally { this.busy(false); }
    if (g !== this.gen) return;
    this.reveal(other);
    this.curSeg = seg;
    this.ts = ts;
    this._applyRate(other);
    if (play) other.play().catch(() => {}); else other.pause();
    this.errs = 0;
    this.ui();
  }

  // Carrega só o trecho pedido (o navegador baixa por faixas de bytes) e posiciona no instante exato
  loadVideo(vid, seg, offset, g) {
    return new Promise((resolve, reject) => {
      const finish = (err) => {
        clearTimeout(timer);
        vid.removeEventListener("loadedmetadata", onMeta);
        vid.removeEventListener("seeked", onReady);
        vid.removeEventListener("loadeddata", onReady);
        vid.removeEventListener("error", onErr);
        err ? reject(err) : resolve();
      };
      const compat = this.compat;
      const wantSeek = !compat && offset > 0.05;
      const onMeta = () => { if (wantSeek) vid.currentTime = offset; };
      const onReady = () => { if (!wantSeek || vid.readyState >= 2) finish(); };
      const onErr = () => finish(new Error(vid.error?.code === 4 ? "codec" : "erro"));
      const timer = setTimeout(() => finish(new Error("tempo esgotado")), compat ? 60000 : 30000);
      vid.pause();
      vid.dataset.path = seg.path;
      vid.dataset.start = String(compat ? seg.start + offset : seg.start);
      vid.addEventListener("loadedmetadata", onMeta);
      vid.addEventListener(wantSeek ? "seeked" : "loadeddata", onReady);
      vid.addEventListener("error", onErr);
      vid.defaultPlaybackRate = this.speed;
      vid.src = compat ? `/media/recordings/${seg.path}?h264=1&ss=${offset.toFixed(2)}` : `/media/recordings/${seg.path}`;
      vid.load();
    });
  }

  reveal(vid) {
    this.vids.forEach((v) => { v.classList.toggle("on", v === vid); if (v !== vid) v.pause(); });
    this.cur = this.vids.indexOf(vid);
  }

  _applyRate(v) { v.defaultPlaybackRate = this.speed; v.playbackRate = this.speed; }

  _bindVideo(v) {
    const act = () => this.vids && this.vids[this.cur] === v;
    v.addEventListener("timeupdate", () => {
      if (!act() || this.mode !== "play") return;
      this.ts = +v.dataset.start + v.currentTime;
      this.preload();
    });
    v.addEventListener("ended", () => { if (act() && this.mode === "play") this.onEnded(); });
    v.addEventListener("waiting", () => { if (act()) this.busy(true); });
    v.addEventListener("playing", () => { if (act()) { this.busy(false); this.errs = 0; this.ui(); } });
    v.addEventListener("pause", () => { if (act()) this.ui(); });
    v.addEventListener("error", () => { if (act() && v.getAttribute("src")) this.videoFailed(v); });
  }

  // Buffer: nos últimos segundos do trecho, deixa o próximo já carregado no segundo player
  preload() {
    const seg = this.curSeg;
    if (!seg || this.source !== "local" || this.preloading || this.preloaded) return;
    if (seg.end - this.ts > 25) return;
    const next = this.localSegs().find((s) => s.path !== seg.path && s.start >= seg.end - 4 && s.start <= seg.end + 4);
    if (!next) return;
    const other = this.vids[1 - this.cur], g = this.gen;
    this.preloading = true;
    this.loadVideo(other, next, 0, g).then(() => { if (g === this.gen) this.preloaded = next; })
      .catch(() => {}).finally(() => { this.preloading = false; });
  }

  async onEnded() {
    const seg = this.curSeg;
    const nxt = this.preloaded;
    if (nxt && seg && nxt.path !== seg.path) {
      const o = this.vids[1 - this.cur];
      if (o.dataset.path === nxt.path) {
        this.preloaded = null;
        this.reveal(o);
        this.curSeg = nxt;
        this._applyRate(o);
        o.play().catch(() => {});
        return;
      }
    }
    const g = this.gen;
    try { await this.refresh(); } catch { /* usa o que já tem */ }
    if (g !== this.gen || this.mode !== "play") return;
    const t = this.ts + 0.05;
    const grown = this.localSegs().find((s) => s.start <= t && s.end > t + 1.5);   // o trecho em gravação cresceu
    if (grown) { this.playLocal(t, this.playing, g); return; }
    if (this.now() - t < 15) { this.goLive(); return; }
    this.playLocal(t, this.playing, g);
  }

  // O formato original não abriu neste computador: daqui em diante pede ao servidor a versão em H.264
  useCompat(ts, play) {
    if (tlNoH264()) { this.playing = false; this.showMsg(TL_NO_CODEC, { action: ["Voltar ao vivo", () => this.goLive()] }); this.ui(); return; }
    tlSetCompat(this.cam.id);
    this.preloaded = null;
    const g = ++this.gen;
    this.showMsg("Este computador não exibe o formato original desta câmera (provavelmente H.265). Convertendo para H.264…");
    setTimeout(() => { if (g === this.gen) { this.hideMsg(); this.playLocal(ts, play, g); } }, 400);
  }

  videoFailed(vid, e) {
    if (this.mode !== "play" || this.source !== "local") return;
    const codec = vid.error?.code === 4 || e?.message === "codec";
    if (codec && !this.compat) { this.useCompat(this.ts, this.playing); return; }
    if (!codec && this.errs < 2) {     // reconexão automática: tenta de novo a partir do ponto em que estava
      this.errs++;
      const g = ++this.gen, t = this.ts;
      this.showMsg("Falha ao carregar a gravação. Tentando de novo…");
      setTimeout(() => { if (g === this.gen) { this.hideMsg(); this.playLocal(t, this.playing, g); } }, 1200 * this.errs);
      return;
    }
    this.playing = false;
    this.showMsg(codec && tlNoH264() ? TL_NO_CODEC : codec ? "Não foi possível exibir esta gravação nem convertida para H.264. Tente a origem Gravador."
      : "Não foi possível reproduzir esta gravação.", { action: ["Voltar ao vivo", () => this.goLive()] });
    this.ui();
  }

  noRecording(ts) {
    this.stopMedia();
    this.playing = false;
    if (this.fromLive) {
      this.fromLive = false;
      toast(this.nvrAvailable && this.source === "local" ? "Sem gravações deste quadro no Vision IA. Use o botão de origem para ver as do gravador." : "Esta câmera ainda não tem gravações de hoje. Para ver outro dia, escolha a data.");
      this.goLive();
      return;
    }
    this.showMsg(`Sem gravação a partir das ${tlClock(ts)}.`, { action: ["Voltar ao vivo", () => this.goLive()] });
    this.ui();
  }

  // ---- gravador (DVR/NVR): vídeo por WebSocket, uma imagem por vez
  closeWs() {
    if (this.ws) { this.ws.onclose = this.ws.onmessage = null; this.ws.close(); this.ws = null; }
    clearTimeout(this.wsRetry);
  }

  playDvr(ts, play, g) {
    this.vids.forEach((v) => { v.pause(); v.classList.remove("on"); });
    this.dimg.classList.add("on");
    this.closeWs();
    this.ts = ts;
    // a lista do gravador é conhecida e não há nada neste horário: vai para a próxima gravação
    const next = this.dvrGap(ts);
    if (next === false) { this.noRecording(ts); return; }
    if (next) {
      this.ts = next;
      this.playing = play;
      this.showMsg(`Sem gravação das ${tlClock(ts)} às ${tlClock(next)}. Indo para a próxima gravação…`);
      this.gapTimer = setTimeout(() => { if (g === this.gen) { this.hideMsg(); this.playDvr(next, play, g); } }, 1500);
      this.ui();
      return;
    }
    if (!play) { this.playing = false; this.showMsg("Pausado. Aperte play para continuar a partir daqui."); this.ui(); return; }
    this.playing = true;
    this.showMsg("Conectando ao gravador…");
    const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/cameras/${this.cam.id}/dvr/play?start=${ts}&speed=${this.speed}`);
    sock.binaryType = "arraybuffer";
    this.ws = sock;
    let ended = false;
    sock.onmessage = (e) => {
      if (g !== this.gen || this.ws !== sock) return;
      if (typeof e.data === "string") {
        const m = JSON.parse(e.data);
        if (m.t) { this.ts = m.t; }
        if (m.mode === "quadros" && !this.warnedSteps) {
          this.warnedSteps = true;
          toast("Este gravador não acelera o vídeo: a imagem avança aos saltos, na velocidade escolhida.");
        }
        if (m.error) { ended = true; this.showMsg(`Falha: ${m.error}`, { action: ["Voltar ao vivo", () => this.goLive()] }); }
        else if (m.end) { ended = true; this.showMsg("Fim da gravação do gravador.", { action: ["Voltar ao vivo", () => this.goLive()] }); }
        return;
      }
      this.hideMsg();
      this.errs = 0;
      const url = URL.createObjectURL(new Blob([e.data], { type: "image/jpeg" }));
      const old = this.dimg.dataset.url;
      this.dimg.src = url;
      this.dimg.dataset.url = url;
      if (old) URL.revokeObjectURL(old);
    };
    sock.onclose = () => {
      if (g !== this.gen || this.ws !== sock) return;
      this.ws = null;
      if (ended || !this.playing || this.mode !== "play") return;
      if (this.errs++ < 3) {          // reconexão automática, a partir do último horário recebido
        this.showMsg("Conexão com o gravador interrompida. Reconectando…");
        this.wsRetry = setTimeout(() => { if (g === this.gen) this.playDvr(this.ts, true, g); }, 1500 * this.errs);
      } else {
        this.playing = false;
        this.showMsg("Conexão com o gravador perdida.", { action: ["Tentar de novo", () => { this.errs = 0; this.resume(); }] });
        this.ui();
      }
    };
    this.ui();
  }

  // false = o dia não tem mais gravações; número = início da próxima; null = há gravação aqui (ou a lista é desconhecida)
  dvrGap(ts) {
    const d = this.days.get(tlDay(ts));
    if (!d?.nvrLoaded || d.nvrWarning) return null;
    const segs = this.nvrSegs();
    if (segs.some((s) => ts >= s.start - 1 && ts < s.end)) return null;
    const next = segs.find((s) => s.start > ts);
    if (next) return next.start;
    return ts > this.now() - 3600 ? null : false;      // o arquivo aberto pelo gravador só entra na lista ao fechar
  }

  stopMedia() {
    this.closeWs();
    clearTimeout(this.gapTimer);
    for (const v of this.vids || []) {
      v.pause();
      v.classList.remove("on");
      if (v.getAttribute("src")) { v.removeAttribute("src"); v.load(); }   // libera a conexão e a memória
      delete v.dataset.path;
    }
    if (this.dimg) {
      this.dimg.classList.remove("on");
      if (this.dimg.dataset.url) { URL.revokeObjectURL(this.dimg.dataset.url); delete this.dimg.dataset.url; }
      this.dimg.removeAttribute("src");
    }
    this.curSeg = this.preloaded = null;
    this.preloading = false;
  }

  // ------------------------------------------------------------------ mensagens
  showMsg(text, o = {}) {
    if (!this.msgEl) return;
    $("span", this.msgEl).textContent = text;
    const b = $(".tl-msg-btn", this.msgEl);
    b.classList.toggle("hidden", !o.action);
    b.onclick = o.action ? (e) => { e.stopPropagation(); this.hideMsg(); o.action[1](); } : null;
    if (o.action) b.textContent = o.action[0];
    this.msgEl.classList.remove("hidden");
    clearTimeout(this.msgTimer);
    if (o.auto) this.msgTimer = setTimeout(() => this.hideMsg(), o.auto);
  }
  hideMsg() { this.msgEl?.classList.add("hidden"); clearTimeout(this.msgTimer); }
  busy(on) { this.spinEl?.classList.toggle("hidden", !on); }

  // ------------------------------------------------------------------ painel
  tick() {
    if (!this.tile || document.hidden) return;
    if (this.mode === "live") this.ts = this.now();
    else if (this.playing && this.source === "local") {
      const v = this.vids[this.cur];
      if (v.classList.contains("on") && !v.paused) this.ts = +v.dataset.start + v.currentTime;
    } else if (this.playing && this.ws && this.dvrGap(this.ts)) this.playDvr(this.ts, true, this.gen);
    this.follow();
    this.ui(true);
    this.draw();
  }

  // A janela da linha do tempo acompanha o horário exibido
  follow(center = false) {
    const t = this.ts;
    if (this.drag) return;
    if (this.span === 86400) {         // dia inteiro: a barra vai sempre das 0h às 24h
      const day = tlDayStart(tlDay(t));
      if (day !== this.winStart && (center || t < this.winStart || t >= this.winStart + this.span)) {
        this.winStart = day;
        this.ensureRange(day, day + this.span - 60).catch(() => {});
      }
      return;
    }
    const hi = this.winStart + this.span * 0.93;
    if (center || t < this.winStart || t > hi) {
      this.winStart = t - this.span * (this.mode === "live" ? 0.8 : 0.3);
      const maxStart = this.now() + this.span * 0.08 - this.span;
      if (this.winStart > maxStart) this.winStart = maxStart;
      this.ensureRange(this.winStart, this.winStart + this.span).catch(() => {});
    }
  }

  ui(light = false) {
    const p = this.panel;
    if (!p) return;
    const live = this.mode === "live";
    const badge = $(".tl-badge", p);
    const off = live && !this.camOnline;
    badge.className = `tl-badge ${live ? (off ? "off" : "live") : "rec"}`;
    $("b", badge).textContent = live ? (off ? "SEM SINAL" : "AO VIVO") : (this.source === "dvr" ? "GRAVADOR" : "GRAVAÇÃO");
    $(".tl-golive", p).classList.toggle("hidden", live);
    $(".tl-time", p).textContent = tlFull(this.ts);
    const pb = $(".tl-playbtn", p);
    const icon = live ? "pause" : this.playing ? "pause" : "play";
    if (pb.dataset.i !== icon) { pb.innerHTML = tlIcon(icon); pb.dataset.i = icon; }
    pb.title = live ? "Pausar (congela neste momento e passa a usar a gravação)" : this.playing ? "Pausar (barra de espaço)" : "Reproduzir (barra de espaço)";
    $("[data-a=fwd]", p).disabled = live;
    const sp = $(".tl-speed", p);
    if (document.activeElement !== sp) sp.value = String(live ? 1 : this.speed);   // com a lista aberta, não mexe na escolha
    sp.disabled = live;
    sp.title = live ? "Ao vivo só na velocidade normal. Escolha um horário para mudar a velocidade" : "Velocidade de reprodução";
    const minb = $(".tl-minbtn", p);
    if (minb.dataset.m !== String(this.min)) { minb.innerHTML = tlIcon(this.min ? "max" : "min"); minb.dataset.m = String(this.min); }
    minb.title = this.min ? "Mostrar a linha do tempo" : "Minimizar a linha do tempo";
    const src = $(".tl-src", p);
    const both = this.nvrAvailable && (this.cam.record || this.localSegs().length);
    src.classList.toggle("hidden", !this.nvrAvailable || !both);
    src.textContent = this.source === "dvr" ? "Origem: Gravador" : "Origem: Vision IA";
    if (!light || !p.contains(document.activeElement) || document.activeElement.tagName === "BUTTON") {
      const d = new Date(this.ts * 1000);
      const date = $(".tl-date", p), clk = $(".tl-clk", p);
      if (document.activeElement !== date) date.value = tlDay(this.ts);
      if (document.activeElement !== clk) clk.value = `${tlPad(d.getHours())}:${tlPad(d.getMinutes())}:${tlPad(d.getSeconds())}`;
      date.max = tlDay(this.now());
    }
    this.tile.dataset.tlmin = this.min ? "1" : "0";
  }

  _resize() {
    if (!this.tile || !this.cv) return;
    const w = this.tile.clientWidth, hgt = this.tile.clientHeight;
    this.tile.dataset.tlsize = w < 560 || hgt < 250 ? "s" : w < 1000 ? "m" : "l";
    this.tile.dataset.tlxs = w < 440 || (w >= 560 && w < 800) ? "1" : "0";     // sem espaço para tudo
    const box = $(".tl-trackbox", this.panel);
    const dpr = window.devicePixelRatio || 1;
    const cw = Math.max(40, box.clientWidth), ch = Math.max(18, box.clientHeight);
    this.dpr = dpr;
    if (this.cv.width !== Math.round(cw * dpr) || this.cv.height !== Math.round(ch * dpr)) {
      this.cv.width = Math.round(cw * dpr);
      this.cv.height = Math.round(ch * dpr);
      this.cv.style.width = `${cw}px`;
      this.cv.style.height = `${ch}px`;
    }
    this.draw();
  }

  // ------------------------------------------------------------------ desenho da linha do tempo
  xToTs(x) { return this.winStart + (x / (this.cv.width / this.dpr)) * this.span; }

  draw() {
    const cv = this.cv;
    if (!cv || !cv.width || this.min) return;
    const ctx = cv.getContext("2d");
    const dpr = this.dpr, W = cv.width / dpr, H = cv.height / dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = TL_COLORS.bg;
    ctx.fillRect(0, 0, W, H);
    const a = this.winStart, b = a + this.span, now = this.now();
    const X = (t) => ((t - a) / this.span) * W;
    // em cima, uma linha fina para eventos e marcadores; embaixo, a barra com os horários dentro
    const bandY = 7, bandH = H - bandY, laneY = 3.5, textY = bandY + bandH / 2 + 0.5;
    const cur = this.drag?.mode === "scrub" ? this.drag.ts : this.mode === "live" ? now : this.ts, curX = X(cur);
    const useDvr = this.source === "dvr";
    // períodos sem gravação (dias já carregados, até agora)
    for (const [key, d] of this.days) {
      if (useDvr && !d.nvrLoaded) continue;
      const s = tlDayStart(key), e = Math.min(tlDayEnd(key), now);
      if (e <= a || s >= b || e <= s) continue;
      ctx.fillStyle = TL_COLORS.norec;
      ctx.fillRect(X(Math.max(s, a)), bandY, X(Math.min(e, b)) - X(Math.max(s, a)), bandH);
    }
    // gravações disponíveis
    ctx.fillStyle = useDvr ? TL_COLORS.dvr : TL_COLORS.local;
    for (const s of this.segs()) {
      if (s.end < a || s.start > b) continue;
      const x0 = X(Math.max(s.start, a)), x1 = X(Math.min(s.end, b));
      ctx.fillRect(x0, bandY, Math.max(1.5, x1 - x0), bandH);
    }
    // régua de horários
    const step = [10, 30, 60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600].find((s) => (s / this.span) * W >= 74) || 21600;
    const off = -new Date(a * 1000).getTimezoneOffset() * 60;
    ctx.font = "10.5px 'Segoe UI', Arial, sans-serif";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#fff";
    ctx.strokeStyle = "rgba(255,255,255,.4)";
    ctx.shadowColor = "rgba(0,0,0,.75)"; ctx.shadowBlur = 2;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let t = Math.ceil((a + off) / step) * step - off; t < b; t += step) {
      const x = Math.round(X(t)) + 0.5;
      ctx.moveTo(x, bandY); ctx.lineTo(x, bandY + 2.5); ctx.moveTo(x, H - 2.5); ctx.lineTo(x, H);
      const d = new Date(t * 1000);
      const lbl = step >= 60 ? `${tlPad(d.getHours())}:${tlPad(d.getMinutes())}` : `${tlPad(d.getMinutes())}:${tlPad(d.getSeconds())}`;
      const midnight = d.getHours() === 0 && d.getMinutes() === 0 && step >= 60;
      const text = midnight ? `${tlPad(d.getDate())}/${tlPad(d.getMonth() + 1)}` : lbl;
      const half = ctx.measureText(text).width / 2;
      // o horário que ficaria embaixo do cursor não é escrito
      if (x > half + 2 && x < W - half - 2 && Math.abs(x - curX) > half + 4) ctx.fillText(text, x - half, textY);
    }
    ctx.stroke();
    ctx.shadowBlur = 0; ctx.shadowColor = "transparent";
    // eventos e marcadores
    this.hits = [];
    for (const d of this.days.values()) {
      for (const e of d.events) {
        if (e.ts < a || e.ts > b) continue;
        const x = X(e.ts);
        ctx.fillStyle = TL_COLORS[e.priority] || TL_COLORS.baixa;
        ctx.beginPath(); ctx.arc(x, laneY, e.priority === "alta" ? 3.2 : 2.4, 0, Math.PI * 2); ctx.fill();
        this.hits.push({ x, ts: e.ts, kind: "event", title: e.title });
      }
    }
    for (const d of this.days.values()) {
      for (const m of d.markers) {
        if (m.ts < a || m.ts > b) continue;
        const x = X(m.ts);
        ctx.fillStyle = TL_COLORS.marker;
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x + 5, 3); ctx.lineTo(x, 6); ctx.closePath(); ctx.fill();
        ctx.fillRect(x - 0.5, 0, 1.4, H);
        this.hits.push({ x, ts: m.ts, kind: "marker", title: `Marcador: ${m.title}` });
      }
    }
    // agora
    if (now >= a && now <= b) { ctx.fillStyle = TL_COLORS.now; ctx.fillRect(Math.round(X(now)), bandY, 1, bandH); }
    // horário exibido
    if (cur >= a - 1 && cur <= b + 1) {
      const x = Math.round(curX);
      ctx.fillStyle = this.mode === "live" && !this.drag ? TL_COLORS.live : TL_COLORS.cursor;
      ctx.fillRect(x - 1, 0, 2, H);
      ctx.beginPath(); ctx.moveTo(x - 5, 0); ctx.lineTo(x + 5, 0); ctx.lineTo(x, 6); ctx.closePath(); ctx.fill();
      if (this.drag?.mode === "scrub") {
        const label = tlClock(cur);
        const tw = ctx.measureText(label).width + 10;
        const lx = Math.min(W - tw - 2, Math.max(2, x - tw / 2));
        ctx.fillStyle = "rgba(0,0,0,.85)";
        ctx.fillRect(lx, bandY, tw, bandH);
        ctx.fillStyle = "#fff";
        ctx.fillText(label, lx + 5, textY);
      }
    }
  }

  // ------------------------------------------------------------------ interação com a linha do tempo
  _bindTrack() {
    const cv = this.cv;
    const pos = (e) => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top, r.width]; };
    cv.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      if (e.button !== 0) return;
      const [x, y, w] = pos(e);
      cv.setPointerCapture(e.pointerId);
      cv.focus({ preventScroll: true });
      this.drag = { x0: x, y0: y, moved: false, mode: y < 12 ? "pan" : "scrub", win0: this.winStart, w, ts: this.xToTs(x) };
      this.draw();
    });
    cv.addEventListener("pointermove", (e) => {
      const [x, , w] = pos(e);
      const d = this.drag;
      if (d) {
        if (Math.abs(x - d.x0) > 3) d.moved = true;
        if (d.mode === "pan") { this.winStart = d.win0 - ((x - d.x0) / w) * this.span; this.draw(); }
        else { d.ts = Math.min(this.now(), this.xToTs(Math.max(0, Math.min(w, x)))); this.draw(); }
      }
      this.showTip(x, w);
    });
    const end = (e) => {
      const d = this.drag;
      if (!d) return;
      this.drag = null;
      const [x] = pos(e);
      if (d.mode === "pan") { this.afterWindowMove(); return; }
      if (!d.moved) {
        const hit = this.hitAt(x);
        if (hit) { this.seek(hit.kind === "event" ? hit.ts - 5 : hit.ts, { play: true, fromLive: this.mode === "live" }); return; }
      }
      this.seek(Math.min(d.ts, this.now()), { play: this.mode === "live" ? true : this.playing, fromLive: this.mode === "live" });
    };
    cv.addEventListener("pointerup", end);
    cv.addEventListener("pointercancel", () => { this.drag = null; this.draw(); });
    cv.addEventListener("pointerleave", () => this.tip.classList.add("hidden"));
    cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const [x, , w] = pos(e);
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        this.winStart += ((e.deltaX || e.deltaY) / 400) * this.span * 0.5;
        this.afterWindowMove();
        return;
      }
      const i = TL_SPANS.indexOf(this.span);
      const n = Math.max(0, Math.min(TL_SPANS.length - 1, i + (e.deltaY > 0 ? 1 : -1)));
      if (n !== i) this.zoomTo(TL_SPANS[n], this.winStart + (x / w) * this.span);
    }, { passive: false });
    cv.addEventListener("keydown", (e) => {
      const k = e.key;
      if (k === "ArrowLeft") this.jump(e.shiftKey ? -60 : -10);
      else if (k === "ArrowRight") this.jump(e.shiftKey ? 60 : 10);
      else if (k === " ") this.togglePlay();
      else if (k === "+" || k === "=") this.zoom(-1);
      else if (k === "-") this.zoom(1);
      else return;
      e.preventDefault();
      e.stopPropagation();
    });
  }

  hitAt(x) {
    let best = null, bd = 7;
    for (const h of this.hits || []) { const d = Math.abs(h.x - x); if (d <= bd) { bd = d; best = h; } }
    return best;
  }

  showTip(x, w) {
    const hit = this.hitAt(x);
    const ts = this.winStart + (x / w) * this.span;
    this.tip.textContent = hit ? `${tlClock(hit.ts)} · ${hit.title}` : (ts > this.now() ? "Futuro" : tlFull(ts));
    this.tip.style.left = `${Math.min(Math.max(0, x - 50), Math.max(0, w - 150))}px`;
    this.tip.classList.remove("hidden");
  }

  // ------------------------------------------------------------------ marcadores
  async markerDialog() {
    if (!TL_CATS) { try { TL_CATS = await api("/api/markers/categories"); } catch (e) { showError(e); return; } }
    const live = this.mode === "live";
    const ts = live ? this.now() : this.ts;
    const wasPlaying = this.playing && !live;
    if (wasPlaying) this.pause();
    const src = this.source === "dvr" && !live ? "dvr" : "local";
    const body = openModal(`<h3>Adicionar marcador</h3>
      <p class="muted" style="margin:0 0 8px">${esc(this.cam.name)} · <b>${tlFull(ts)}</b>${src === "dvr" ? " · gravação do gravador" : ""}</p>
      <form class="stack" id="mk-form" autocomplete="off">
        <label>Título<input name="title" maxlength="120" required placeholder="Ex.: Pessoa pulando o muro" autofocus></label>
        <label>Categoria da ocorrência<select name="category">${TL_CATS.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
        <label>Descrição<textarea name="description" rows="4" maxlength="2000" placeholder="O que aconteceu (opcional)"></textarea></label>
        ${src === "local" ? `<label class="inline"><input type="checkbox" name="keep" checked> Manter esta gravação (não apagar na limpeza automática)</label>` : ""}
        <div class="toolbar" style="margin:0"><button class="primary" type="submit">Salvar marcador</button><button type="button" id="mk-cancel">Cancelar</button></div>
      </form>`);
    let done = false;
    const resume = () => { if (done) return; done = true; obs.disconnect(); if (wasPlaying && this.tile && this.mode === "play") this.resume(); };
    const obs = new MutationObserver(() => { if ($("#modal").classList.contains("hidden")) resume(); });
    obs.observe($("#modal"), { attributes: true, attributeFilter: ["class"] });
    $("#mk-cancel", body).addEventListener("click", () => closeModal());
    $("#mk-form", body).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      try {
        const m = await api("/api/markers", { method: "POST", body: {
          camera_id: this.cam.id, ts, title: f.title.value, description: f.description.value, category: f.category.value,
          source: src, keep: src === "local" ? f.keep.checked : false } });
        const d = this.days.get(tlDay(ts));
        if (d) d.markers.push({ id: m.id, ts: m.ts, title: m.title, category: m.category, username: m.username });
        toast("Marcador salvo");
        document.dispatchEvent(new CustomEvent("vms-marker", { detail: m }));
        closeModal();
        this.draw();
      } catch (err) { showError(err); }
    });
    setTimeout(() => $("input[name=title]", body)?.focus(), 30);
  }

  // Abre direto num horário (usado pelos marcadores)
  async openAt(ts, source = "local") {
    if (source === "dvr" && this.nvrAvailable) this.source = "dvr";
    else if (this.source === "dvr" && source === "local") this.source = "local";
    this.opened = true;
    this.winStart = this.span === 86400 ? tlDayStart(tlDay(ts)) : ts - this.span * 0.5;
    try { await this.ensureRange(ts - 600, ts + 600); } catch (e) { showError(e); }
    if (this.tile) this.seek(ts, { play: true, fromLive: false });
  }
}
