"use strict";
// Estrutura da interface: ícones, abas, painel inicial e Visualização (mosaicos, favoritos, tour, PTZ).
// Carregado depois de app.js, que define utilitários (api, h, esc, toast...) e as demais telas.

// ------------------------------------------------------------------ ícones (desenho próprio, traço)
const ICONS = {
  download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3.2"/>',
  bookmark: '<path d="M6.5 3.5h11v17l-5.5-4-5.5 4z"/>',
  play: '<circle cx="12" cy="12" r="9.5"/><path d="M10 8.2v7.6l6-3.8z" fill="currentColor"/>',
  bell: '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  chart: '<path d="M4 20V4M4 20h16"/><rect x="7" y="12" width="3" height="5"/><rect x="12" y="8" width="3" height="9"/><rect x="17" y="5" width="3" height="12"/>',
  plate: '<rect x="2.5" y="7" width="19" height="10" rx="2"/><path d="M6 10.5h3M6 13.5h3M11.5 10.5h2.5v3h-2.5zM16.5 10.5h1.5M16.5 13.5h1.5"/>',
  face: '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3"/><circle cx="9.5" cy="10" r=".9" fill="currentColor"/><circle cx="14.5" cy="10" r=".9" fill="currentColor"/><path d="M9 14.5c1.6 1.5 4.4 1.5 6 0"/>',
  camoff: '<rect x="2.5" y="6" width="13" height="9" rx="2"/><path d="M15.5 9l5-2.5v8l-5-2.5"/><path d="M3 3l18 18"/>',
  camera: '<rect x="2.5" y="6" width="13" height="9" rx="2"/><path d="M15.5 9l5-2.5v8l-5-2.5"/><path d="M7 15v3M4 18h6"/>',
  zone: '<path d="M4 7l6-3 10 4-2 10-11 2z" stroke-dasharray="2.5 2"/><circle cx="12" cy="11" r="2.4"/>',
  gear: '<path d="M18.86 10.61 L21.52 10.76 L21.52 13.24 L18.86 13.39 L17.83 15.87 L19.61 17.85 L17.85 19.61 L15.87 17.83 L13.39 18.86 L13.24 21.52 L10.76 21.52 L10.61 18.86 L8.13 17.83 L6.15 19.61 L4.39 17.85 L6.17 15.87 L5.14 13.39 L2.48 13.24 L2.48 10.76 L5.14 10.61 L6.17 8.13 L4.39 6.15 L6.15 4.39 L8.13 6.17 L10.61 5.14 L10.76 2.48 L13.24 2.48 L13.39 5.14 L15.87 6.17 L17.85 4.39 L19.61 6.15 L17.83 8.13Z"/><circle cx="12" cy="12" r="3"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.2-4.2 4.3-6 8-6s6.8 1.8 8 6"/>',
  help: '<circle cx="12" cy="12" r="9.5"/><path d="M9.3 9.3a2.8 2.8 0 1 1 3.9 2.6c-.8.4-1.2 1-1.2 1.9v.4"/><circle cx="12" cy="17.2" r=".8" fill="currentColor"/>',
  info: '<circle cx="12" cy="12" r="9.5"/><path d="M12 11v6"/><circle cx="12" cy="7.6" r=".9" fill="currentColor"/>',
  home: '<path d="M3 11l9-7 9 7"/><path d="M5.5 9.5V20h13V9.5"/>',
  folder: '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="4.5" rx="1.5"/><rect x="13.5" y="11" width="7" height="9.5" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/>',
  pulse: '<path d="M3 12h4l2.5-6 4 12 2.5-6H21"/>',
  report: '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4"/><path d="M9 17v-3M12 17v-6M15 17v-4"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.9-3.6 3.4-5.5 6.5-5.5s5.6 1.9 6.5 5.5"/><path d="M15.5 4.8a3.3 3.3 0 0 1 0 6.4M18 14.8c1.8.7 3 2.4 3.5 5.2"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  film: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  building: '<path d="M4 21V5l8-2v18M12 8l8 2v11M2 21h20"/><path d="M7 8h2M7 12h2M7 16h2M15 13h2M15 17h2"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3M14 9l2 2"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="4" cy="6" r="1" fill="currentColor"/><circle cx="4" cy="12" r="1" fill="currentColor"/><circle cx="4" cy="18" r="1" fill="currentColor"/>',
  expand: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  power: '<path d="M12 3v8"/><path d="M6.6 6.6a8 8 0 1 0 10.8 0"/>',
  logoff: '<path d="M10 4H5.5A1.5 1.5 0 0 0 4 5.5v13A1.5 1.5 0 0 0 5.5 20H10"/><path d="M15 8l4.5 4-4.5 4M19 12H9.5"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/>',
  alert: '<path d="M12 3.5L2.5 20h19z"/><path d="M12 10v4.5"/><circle cx="12" cy="17.3" r=".8" fill="currentColor"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
  car: '<path d="M4 16v-4l2-5h12l2 5v4"/><path d="M3 16h18v3h-3v-1.5H6V19H3z"/><circle cx="7.5" cy="13.5" r="1"/><circle cx="16.5" cy="13.5" r="1"/>',
  person: '<circle cx="12" cy="5.5" r="2.5"/><path d="M8 21l1.2-7L7 13l1.5-4.5h7L17 13l-2.2 1 1.2 7"/>',
  flame: '<path d="M12 21c-4 0-6.5-2.6-6.5-6.2 0-3.4 2.4-5.4 4-8 .4 2 1.4 3.2 2.8 3.8.2-2.6 1.4-4.8 3.2-6.6.2 3 3 5.2 3 9.6 0 4.1-2.7 7.4-6.5 7.4z"/>',
  timeline: '<path d="M3 12h18"/><circle cx="7" cy="12" r="2"/><circle cx="14" cy="12" r="2"/><path d="M7 6v4M14 14v4M19 8v8"/>',
};
function icon(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}
function paintIcons(root = document) {
  $$("[data-icon]", root).forEach((el) => { if (!el.dataset.painted) { el.innerHTML = icon(el.dataset.icon); el.dataset.painted = "1"; } });
}
// Nome de arquivo válido em qualquer sistema (sem acentos)
function safeFileName(s) { return (s || "camera").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[\\/:*?"<>|\s]+/g, "_").replace(/^[._]+|[._]+$/g, "") || "camera"; }
function loadLocal(key) { try { return JSON.parse(localStorage.getItem(key) || "null"); } catch { return null; } }
function saveLocal(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* sem armazenamento local */ } }

// ------------------------------------------------------------------ vídeo ao vivo por uma única conexão
// O navegador abre no máximo 6 conexões com o servidor; um MJPEG por quadro travaria mosaicos grandes.
const liveHub = {
  ws: null,
  targets: new Map(), // "cam:overlay" -> Set de {img, fps, onFrame}
  metas: new Map(),   // câmera -> Set de funções que recebem o desenho dos analíticos (ao vivo direto)
  pending: false,
  // chave: câmera, analíticos desenhados (1 bit), alta qualidade/fluxo principal (2º bit) e miniatura (3º bit:
  // feita do quadro-chave, sem o servidor decodificar o vídeo; atualiza a cada quadro-chave, ~2 s)
  key: (cam, ov, hd, thumb) => `${cam}:${(ov ? 1 : 0) | (hd ? 2 : 0) | (thumb ? 4 : 0)}`,
  subscribe(img, cam, overlay, fps, onFrame, hd = false, thumb = false) {
    const k = this.key(cam, overlay && !thumb, hd && !thumb, thumb);
    const t = { img, fps, onFrame, thumb };
    if (!this.targets.has(k)) this.targets.set(k, new Set());
    this.targets.get(k).add(t);
    this.sync();
    return () => {
      const set = this.targets.get(k);
      if (set) { set.delete(t); if (!set.size) this.targets.delete(k); }
      if (img.dataset.url) { URL.revokeObjectURL(img.dataset.url); delete img.dataset.url; }
      this.sync();
    };
  },
  // Ao vivo direto: só as caixas, cercas e linhas dos analíticos (o vídeo vem por outra conexão)
  subscribeMeta(cam, cb) {
    if (!this.metas.has(cam)) this.metas.set(cam, new Set());
    this.metas.get(cam).add(cb);
    this.sync();
    return () => {
      const set = this.metas.get(cam);
      if (set) { set.delete(cb); if (!set.size) this.metas.delete(cam); }
      this.sync();
    };
  },
  // Imagem parada há alguns segundos: avisa "Reconectando…" em vez de deixar a imagem congelada
  watch() {
    if (this.watching) return;
    this.watching = setInterval(() => {
      const now = Date.now();
      for (const set of this.targets.values()) for (const t of set) {
        if (t.last && !t.stalled && now - t.last > (t.thumb ? 20000 : 7000)) { t.stalled = true; t.img.parentElement?.classList.add("live-stalled"); }
      }
    }, 2000);
  },
  sync() {
    this.watch();
    if (this.pending) return;
    this.pending = true;
    queueMicrotask(() => {
      this.pending = false;
      if (!this.targets.size && !this.metas.size) { if (this.ws) { this.ws.onclose = null; this.ws.close(); this.ws = null; } return; }
      if (!this.ws) { this.connect(); return; }
      if (this.ws.readyState === WebSocket.OPEN) this.send();
    });
  },
  send() {
    const subs = [...this.targets.entries()].map(([k, set]) => {
      const [cam, flags] = k.split(":").map(Number);
      return { cam, overlay: !!(flags & 1), hd: !!(flags & 2), thumb: !!(flags & 4), fps: Math.max(...[...set].map((t) => t.fps)) };
    });
    for (const cam of this.metas.keys()) subs.push({ cam, meta: true });
    this.ws.send(JSON.stringify({ subs }));
  },
  connect() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/live/ws`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => this.send();
    ws.onmessage = (e) => {
      if (typeof e.data === "string") { // desenho dos analíticos (ao vivo direto)
        let m; try { m = JSON.parse(e.data); } catch { return; }
        for (const cb of this.metas.get(m.cam) || []) cb(m);
        return;
      }
      const dv = new DataView(e.data);
      const flags = dv.getUint8(4);
      const set = this.targets.get(this.key(dv.getUint32(0), flags & 1, flags & 2, flags & 4));
      if (!set) return;
      const blob = new Blob([new Uint8Array(e.data, 5)], { type: "image/jpeg" });
      for (const t of set) {
        t.last = Date.now();
        if (t.stalled) { t.stalled = false; t.img.parentElement?.classList.remove("live-stalled"); }
        const old = t.img.dataset.url;
        const url = URL.createObjectURL(blob);
        t.img.src = url;
        t.img.dataset.url = url;
        if (old) URL.revokeObjectURL(old);
        t.onFrame?.();
      }
    };
    ws.onclose = (e) => {
      this.ws = null;
      if (e.code === 4401) { api("/api/me").catch(() => {}); return; } // sessão encerrada: a tela de login aparece
      const want = () => this.targets.size || this.metas.size;
      if (want()) setTimeout(() => { if (!this.ws && want()) this.connect(); }, 2000);
    };
  },
};

// ------------------------------------------------------------------ ao vivo direto (vídeo sem recodificar)
// O servidor repassa o vídeo H.264/H.265 da câmera como chega (MPEG-TS por WebSocket) e o navegador
// decodifica (mpegts.js + Media Source). O servidor não decodifica nem gera JPEG para quem assiste,
// o que libera processador para os analíticos. Se o navegador não tocar o codec (ex.: H.265 sem
// suporte no computador), o quadro volta sozinho para as imagens JPEG.
const liveDirect = {
  failed: new Map(), // "cam:hd" -> quando o navegador não conseguiu tocar (usa JPEG por 10 min)
  enabled: () => loadLocal("vision.liveMode") !== "jpeg",
  supported: () => !!(window.mpegts && window.MediaSource && mpegts.getFeatureList?.().mseLivePlayback),
  can(cam, hd) {
    if (!this.enabled() || !this.supported()) return false;
    const f = this.failed.get(`${cam.id}:${hd ? 1 : 0}`);
    if (f && Date.now() - f < 600000) return false;
    const codec = hd ? cam.status?.codec_hd : cam.status?.codec_sd;
    if (codec === "hevc") return MediaSource.isTypeSupported('video/mp4; codecs="hvc1.1.6.L120.90"');
    return !codec || codec === "h264";
  },
  markFailed(camId, hd) { this.failed.set(`${camId}:${hd ? 1 : 0}`, Date.now()); },
  // Mostra o vídeo no lugar de `img`; devolve a função que para. onFail: o navegador não toca este vídeo.
  start(img, camId, hd, overlay, onFrame, onFail) {
    const box = img.parentElement;
    const video = document.createElement("video");
    video.className = "vlive";
    video.muted = true; video.playsInline = true; video.disablePictureInPicture = true; video.autoplay = true;
    const canvas = overlay ? h(`<canvas class="vov"></canvas>`) : null;
    img.after(...(canvas ? [video, canvas] : [video]));
    img.style.display = "none";
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/cameras/${camId}/live/ts${hd ? "?hd=1" : ""}`;
    let player = null, stopped = false, playing = false, retries = 0, wait = null, lastT = -1, lastMove = Date.now(), got = false, meta = null;
    const close = () => {
      if (!player) return;
      try { player.pause(); player.unload(); player.detachMediaElement(); player.destroy(); } catch { /* já encerrado */ }
      player = null;
    };
    const retry = () => { // sem dados (câmera fora do ar, servidor reiniciando): tenta de novo com calma
      if (stopped || wait) return;
      close();
      retries++;
      wait = setTimeout(() => { wait = null; if (!stopped) open(); }, Math.min(10000, 1500 * retries));
    };
    const fail = () => { if (stopped) return; stop(); onFail?.(); };
    const open = () => {
      lastMove = Date.now(); got = false;
      player = mpegts.createPlayer({ type: "mpegts", isLive: true, url }, {
        enableWorker: true, enableStashBuffer: false, lazyLoad: false,
        autoCleanupSourceBuffer: true, autoCleanupMaxBackwardDuration: 8, autoCleanupMinBackwardDuration: 4,
        liveBufferLatencyChasing: true, liveBufferLatencyMaxLatency: 1.5, liveBufferLatencyMinRemain: 0.3,
      });
      player.on(mpegts.Events.ERROR, (type, detail) => {
        // Erro de mídia (codec que o navegador não decodifica): volta para JPEG. Rede: tenta de novo.
        if (type === mpegts.ErrorTypes.MEDIA_ERROR && !playing) fail(); else retry();
      });
      player.attachMediaElement(video);
      player.load();
      video.play()?.catch(() => {});
    };
    // (o erro que aparece ao desligar o player para reconectar não conta: player já é null)
    video.addEventListener("error", () => { if (!player) return; if (!playing) fail(); else retry(); });
    const timer = setInterval(() => {
      if (video.currentTime !== lastT && video.readyState >= 2) {
        lastT = video.currentTime; lastMove = Date.now(); got = true;
        if (!playing) { playing = true; retries = 0; }
        box?.classList.remove("live-stalled");
        onFrame?.();
      // Antes da primeira imagem espera mais: câmeras com H.264+/H.265+ mandam um quadro-chave a cada 10 s ou mais, e
      // reconectar recomeçava a espera do zero ("conectando e caindo" sem fim). O servidor manda o vídeo assim que houver.
      } else if (Date.now() - lastMove > (got ? 8000 : 30000)) {
        if (playing) box?.classList.add("live-stalled");
        retry();
      }
      // Ficou para trás do vivo (aba em segundo plano, rede lenta): pula para o fim
      const b = video.buffered;
      if (b.length && b.end(b.length - 1) - video.currentTime > 3) video.currentTime = b.end(b.length - 1) - 0.3;
      if (video.paused && playing) video.play()?.catch(() => {});
    }, 1000);
    const draw = () => { if (canvas && meta) drawOverlay(canvas, video, meta); };
    const unmeta = overlay ? liveHub.subscribeMeta(camId, (m) => { meta = m; requestAnimationFrame(draw); }) : null;
    const ro = canvas && window.ResizeObserver ? new ResizeObserver(() => requestAnimationFrame(draw)) : null;
    ro?.observe(box);
    const stop = () => {
      if (stopped) return;
      stopped = true;
      clearInterval(timer); clearTimeout(wait);
      close(); unmeta?.(); ro?.disconnect();
      video.remove(); canvas?.remove();
      img.style.display = "";
      box?.classList.remove("live-stalled");
    };
    open();
    return stop;
  },
};

// Desenha caixas, cercas e linhas dos analíticos sobre o vídeo (o mesmo que o servidor desenha no JPEG)
// Imagem preenchendo o quadro (sem faixas pretas). Quando isso deformaria demais (câmera em pé, linha do tempo aberta num
// quadro baixo), a imagem mantém a proporção dela.
const fillTiles = () => loadLocal("vision.fill") !== false;
function fitTile(m) {
  const w = m.naturalWidth || m.videoWidth, hh = m.naturalHeight || m.videoHeight;
  if (!w || !hh || !m.clientWidth || !m.clientHeight) return;
  const r = (w / hh) / (m.clientWidth / m.clientHeight);
  m.classList.toggle("keep", r > 1.7 || r < 1 / 1.7);
}

const PLAIN_LABELS = new Set(["Pessoa", "Carro", "Moto", "Ônibus", "Caminhão", "Bicicleta"]);
function drawOverlay(canvas, video, m) {
  const dpr = window.devicePixelRatio || 1;
  const cw = canvas.clientWidth, ch = canvas.clientHeight;
  if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
    canvas.width = Math.round(cw * dpr); canvas.height = Math.round(ch * dpr);
  }
  const g = canvas.getContext("2d");
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, canvas.width, canvas.height);
  if (!m.on || !video.videoWidth) return;
  // Área em que a imagem aparece: o quadro inteiro ou só a parte dela, mantendo a proporção (object-fit)
  const fill = fillTiles() && !video.classList.contains("keep");
  const sc = Math.min(cw / video.videoWidth, ch / video.videoHeight);
  const W = fill ? cw : video.videoWidth * sc, H = fill ? ch : video.videoHeight * sc, ox = (cw - W) / 2, oy = (ch - H) / 2;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.font = "12px system-ui, sans-serif";
  g.lineWidth = 2;
  const X = (fx) => ox + fx * W, Y = (fy) => oy + fy * H;
  // texto sobre uma faixa escura, sempre dentro do quadro
  const label = (text, x, y, color) => {
    const w = g.measureText(text).width + 8;
    x = Math.max(ox, Math.min(x, ox + W - w)); y = Math.max(oy + 16, Math.min(y, oy + H - 3));
    g.fillStyle = "rgba(6,12,24,.72)"; g.fillRect(x, y - 13, w, 17);
    g.fillStyle = color; g.fillText(text, x + 4, y);
  };
  for (const z of m.z || []) {
    g.beginPath();
    z.p.forEach(([px, py], i) => (i ? g.lineTo(X(px), Y(py)) : g.moveTo(X(px), Y(py))));
    g.closePath();
    g.fillStyle = "rgba(255,0,0,0.15)"; g.fill();
    g.strokeStyle = "#ff0000"; g.stroke();
    label(`${z.n}: ${t(`${z.c} agora`)}`, X(z.p[0][0]), Y(z.p[0][1]), "#ffffff");
  }
  for (const l of m.l || []) {
    g.beginPath(); g.moveTo(X(l.a[0]), Y(l.a[1])); g.lineTo(X(l.b[0]), Y(l.b[1]));
    g.strokeStyle = "#ff00ff"; g.stroke();
    label(l.c ? `${l.n}: ${t(`${l.c[0]} entraram · ${l.c[1]} saíram hoje`)}` : l.n, X(l.a[0]), Y(l.a[1]), "#ff9dff");
  }
  // quantidade no local agora (quem passou só é somado pela linha de contagem)
  const n = m.p || {}, now = [];
  if (n.pessoa != null) now.push(t(n.pessoa === 1 ? "1 pessoa" : `${n.pessoa} pessoas`));
  if (n.veiculo) now.push(t(n.veiculo === 1 ? "1 veículo" : `${n.veiculo} veículos`));
  if (now.length) {
    const small = cw < 300;
    const text = `${small ? "" : `${t("No local agora")}: `}${now.join(" · ")}`;
    g.font = `600 ${small ? 11 : 14}px system-ui, sans-serif`;
    const w = g.measureText(text).width + 16, hh = small ? 19 : 25;
    g.fillStyle = "rgba(6,12,24,.8)"; g.fillRect(6, ch - hh - 6, w, hh);
    g.fillStyle = "#fff"; g.fillText(text, 14, ch - 6 - hh / 2 + (small ? 4 : 5));
    g.font = "12px system-ui, sans-serif";
  }
  if (!m.w || !m.h) return;
  for (const [x1, y1, x2, y2, color, text] of m.b || []) {
    const a = X(x1 / m.w), b = Y(y1 / m.h);
    g.strokeStyle = color; g.strokeRect(a, b, X(x2 / m.w) - a, Y(y2 / m.h) - b);
    // quadro pequeno: só o que identifica (placa, nome), sem repetir "Pessoa" em cada um
    if (text && (cw >= 300 || !PLAIN_LABELS.has(text))) label(t(text), a, b - 6, color === "#ff0000" ? "#ff9d9d" : color);
  }
}

// ------------------------------------------------------------------ multitelas
// Janelas extras abrem com ?janela=N e mostram só o mosaico; cada uma guarda o próprio mosaico.
const EXTRA_WINDOW = (() => { const n = +new URLSearchParams(location.search).get("janela"); return n > 1 ? n : 0; })();
const extraWindows = {}; // janelas abertas a partir desta (número -> referência)

function savedWindows() { return loadLocal("vision.windows") || {}; }
function rememberWindow(n, geo) { const w = savedWindows(); w[n] = geo; saveLocal("vision.windows", w); }
function forgetWindows() { saveLocal("vision.windows", {}); }

function nextWindowNumber() {
  for (let n = 2; n < 50; n++) if (!extraWindows[n] || extraWindows[n].closed) return n;
  return 50;
}

function openExtraWindow(n, geo) {
  n = n || nextWindowNumber();
  const g = geo || { x: (window.screenX || 0) + 60 * (n - 1), y: (window.screenY || 0) + 40 * (n - 1), w: 1280, h: 760 };
  const feats = `popup=yes,left=${Math.round(g.x)},top=${Math.round(g.y)},width=${Math.round(g.w)},height=${Math.round(g.h)}`;
  const w = window.open(`/?janela=${n}#/visualizacao`, `vision-monitor-${n}`, feats);
  if (!w) { toast("O navegador bloqueou a nova janela. Permita pop-ups para o Vision IA.", "alta"); return; }
  extraWindows[n] = w;
  rememberWindow(n, g);
}

async function chooseMonitorAndOpen() {
  // API de posicionamento de janelas (Edge/Chrome): lista os monitores, com permissão do usuário
  if (!("getScreenDetails" in window)) { openExtraWindow(); return; }
  let details;
  try { details = await window.getScreenDetails(); } catch { openExtraWindow(); return; }
  const screens = details.screens || [];
  if (screens.length <= 1) { openExtraWindow(); return; }
  const body = openModal(`<h3>Abrir nova janela em qual monitor?</h3><div class="stack" id="mon-list"></div>
    <p class="muted" style="font-size:12px">Depois de aberta, use o botão Tela cheia na nova janela.</p>`);
  screens.forEach((sc, i) => {
    const b = h(`<button style="text-align:left">Monitor ${i + 1}${sc.isPrimary ? " (principal)" : ""} — ${sc.width}×${sc.height}${sc.label ? ` · ${esc(sc.label)}` : ""}</button>`);
    b.addEventListener("click", () => {
      closeModal();
      openExtraWindow(null, { x: sc.availLeft, y: sc.availTop, w: sc.availWidth, h: sc.availHeight });
    });
    $("#mon-list", body).append(b);
  });
}

if (EXTRA_WINDOW) {
  document.body.classList.add("extra-window");
  document.title = `Vision IA — Monitor ${EXTRA_WINDOW}`;
  // guarda posição e tamanho para reabrir no mesmo lugar
  const geo = () => rememberWindow(EXTRA_WINDOW, { x: window.screenX, y: window.screenY, w: window.outerWidth, h: window.outerHeight });
  setInterval(geo, 5000);
  window.addEventListener("beforeunload", geo);
}

// ------------------------------------------------------------------ módulos e abas
const MODULES = {
  painel: { title: "Painel geral", icon: "grid", fixed: true, sub: "Visão geral da operação", perm: "dashboard.view" },
  visualizacao: { title: "Monitoramento", icon: "eye", full: true, sub: "Mosaicos, PTZ e status das câmeras", perm: "live.view" },
  gravacoes: { title: "Gravações", icon: "play", fresh: true, sub: "Reprodução das gravações locais e do DVR/NVR", perm: "playback.view" },
  marcadores: { title: "Marcadores", icon: "bookmark", sub: "Momentos marcados nas gravações", perm: "playback.view" },
  cameras: { title: "Câmeras", icon: "camera", sub: "Cadastro de câmeras, DVRs e NVRs", perm: "cameras.view" },
  gravadores: { title: "Gravadores", icon: "film", sub: "DVRs e NVRs importados", perm: "cameras.view" },
  dispositivos: { title: "Saúde das câmeras", icon: "pulse", sub: "Latência e disponibilidade de cada câmera", perm: "cameras.view" },
  analiticos: { title: "Cercas e analíticos", icon: "zone", sub: "Áreas, linhas, placas e rostos por câmera", perm: "analytics.manage" },
  eventos: { title: "Eventos", icon: "bell", sub: "Central de atendimento e histórico", perm: "events.view" },
  pessoas: { title: "Reconhecimento Facial", short: "Faces", icon: "face", sub: "Monitoramento, revisão, cadastro, busca e LGPD", perm: "face.view", lic: "FACE" },
  placas: { title: "Placas", short: "Placas", icon: "plate", sub: "Placas, listas, regras, entradas e saídas", perm: "lpr.view", lic: "LPR" },
  veiculos: { title: "Veículos", icon: "car", sub: "Marca, modelo, cor e categoria dos veículos", perm: "vehicles.view", lic: "LPR" },
  veiculos_admin: { title: "Ajustes de veículos", icon: "car", sub: "Modelos de IA e opções do reconhecimento de veículos", perm: "settings.manage", lic: "LPR" },
  contagem: { title: "Fluxo", icon: "chart", sub: "Contagem por hora, dia, semana e mês", perm: "flow.view", lic: "FLOW" },
  heatmap: { title: "Mapa de calor", icon: "zone", sub: "Circulação, permanência e comparação", perm: "heatmap.view", lic: "HEATMAP" },
  analytics: { title: "Movimentação", icon: "pulse", sub: "Pessoas e veículos por hora", perm: "dashboard.view" },
  relatorios: { title: "Relatórios", icon: "report", sub: "Indicadores e exportação PDF, Excel e CSV", perm: "reports.view" },
  servidores: { title: "Servidor", icon: "server", sub: "Uso do computador, estações conectadas e alertas", perm: "servers.view" },
  manutencao: { title: "Manutenção", icon: "download", sub: "Atualização offline, reversão, backup e pacote de suporte", perm: "settings.manage" },
  empresas: { title: "Clientes", icon: "building", sub: "Contratos, câmeras e módulos de cada cliente", perm: "companies.manage" },
  unidades: { title: "Unidades", icon: "home", sub: "Locais e prédios das câmeras", perm: "cameras.manage" },
  usuarios: { title: "Usuários", icon: "users", sub: "Perfis, permissões e sessões", perm: "users.view" },
  licenciamento: { title: "Licença", icon: "key", sub: "Licença, módulos e limites", perm: "license.view" },
  auditoria: { title: "Auditoria", icon: "list", sub: "Quem fez o quê e quando", perm: "audit.view" },
  sistema: { title: "Configurações", icon: "gear", sub: "Nome do servidor, IA, alertas na tela e armazenamento", perm: "dashboard.view" },
  conta: { title: "Minha conta", icon: "lock", sub: "Senha, verificação em duas etapas e sessões" },
  ajuda: { title: "Ajuda", icon: "help", sub: "Guia rápido" },
  sobre: { title: "Sobre o Vision IA", icon: "info", action: () => showAbout() },
};
const ALIASES = { inicio: "painel", "ao-vivo": "visualizacao", "reconhecimento-facial": "pessoas", reconhecimento_facial: "pessoas", cameras_ao_vivo: "visualizacao", monitoramento: "visualizacao", dashboard: "painel" };
// Menu lateral único (mostra só o que o perfil pode usar; módulo sem licença aparece bloqueado).
// Telas parecidas formam uma família: o menu mostra uma entrada e a tela tem abas para as outras.
const FAMILIES = {
  gravacoes: ["gravacoes", "marcadores"],
  contagem: ["contagem", "heatmap", "analytics"],
  veiculos: ["veiculos", "veiculos_admin"],
  cameras: ["cameras", "gravadores", "dispositivos"],
  usuarios: ["usuarios", "auditoria"],
  servidores: ["servidores", "manutencao", "sistema"],
};
const FAMILY_LABEL = { contagem: "Fluxo e circulação", cameras: "Câmeras", usuarios: "Usuários e auditoria", servidores: "Servidor" };
const familyOf = (name) => Object.keys(FAMILIES).find((f) => FAMILIES[f].includes(name)) || null;
const NAV = [
  [null, ["painel"]],
  ["Monitoramento", ["visualizacao", "gravacoes", "eventos"]],
  ["Inteligência", ["pessoas", "placas", "veiculos", "contagem", "relatorios"]],
  ["Câmeras", ["cameras", "analiticos"]],
  ["Administração", ["usuarios", "unidades", "empresas", "licenciamento", "servidores"]],
  ["Suporte", ["conta", "ajuda", "sobre"]],
];
// Interface simples (operador): o menu inteiro são estas telas; "Minha conta" abre pelo nome, no alto.
// Placas e Faces só aparecem com a permissão e a licença do módulo (sem elas, somem do menu).
const SIMPLE_NAV = [[null, ["visualizacao", "eventos", "gravacoes", "marcadores", "placas", "pessoas"]]];
const SIMPLE_MODULES = new Set([...SIMPLE_NAV[0][1], "conta"]);
// Tela de entrada: na interface simples, a primeira que o perfil pode abrir
function homeModule() {
  if (simpleUI()) return SIMPLE_NAV[0][1].find((n) => can(MODULES[n].perm)) || "conta";
  return "painel";
}
const fallbackModule = () => (simpleUI() ? homeModule() : can("dashboard.view") ? "painel" : "conta");
// Servidor de um local só (padrão): sem a gestão de clientes; as unidades ficam numa tela própria
const multiCompany = () => !!state.user?.multiempresa;
const navFor = () => (simpleUI() ? SIMPLE_NAV : NAV);
// Entrada do menu de uma família: a primeira tela da família que o perfil pode abrir
function familyEntry(name) {
  const fam = FAMILIES[name];
  if (!fam || simpleUI()) return name;
  return fam.find((n) => moduleState(n) !== "hidden" && !(n === "cameras" && !can("cameras.manage"))) || name;
}
// Visível: sem permissão exigida, com permissão, ou com permissão mas sem licença (bloqueado)
function moduleState(name) {
  const m = MODULES[name];
  if (simpleUI() && !SIMPLE_MODULES.has(name)) return "hidden";
  if (name === "empresas" && !multiCompany()) return "hidden";   // a tela Clientes já inclui as unidades
  if (name === "unidades" && multiCompany()) return "hidden";
  if (!m || !m.perm) return "ok";
  if (can(m.perm)) return "ok";
  if (unlicensed(m.perm)) return simpleUI() ? "hidden" : "locked";   // o operador não vê cadeado: some do menu
  return "hidden";
}

state.tabs = [];
state.active = null;
state.unread = 0;
let renderTarget = null;
let renderChain = Promise.resolve();

function renderTab(tab) {
  tab.stale = false;
  renderChain = renderChain.then(async () => {
    if (tab.closed) return;
    try { tab.cleanup?.(); } catch { /* ignora */ }
    tab.cleanup = tab.onHide = tab.onShow = null;
    tab.el.innerHTML = "";
    renderTarget = tab.el;
    const famStrip = familyStrip(tab);
    if (famStrip) { tab.el.append(famStrip); renderTarget = h(`<div class="fam-body"></div>`); tab.el.append(renderTarget); }
    try {
      const r = tab.locked ? lockedModule(tab.name) : await routes[tab.name](tab.params);
      if (typeof r === "function") tab.cleanup = r;
      else if (r) Object.assign(tab, { cleanup: r.cleanup, onHide: r.onHide, onShow: r.onShow });
    } catch (e) {
      showError(e);
    } finally {
      renderTarget = null;
    }
    // Aba fechada enquanto carregava: libera timers/ouvintes que a tela acabou de criar
    if (tab.closed) { try { tab.cleanup?.(); } catch { /* ignora */ } tab.cleanup = null; return; }
    paintIcons(tab.el);
  });
  return renderChain;
}

// Tela que não guarda o que estava aberto (fresh): ao sair, para os vídeos e esvazia; ao voltar, começa do início
function resetTab(tab) {
  tab.params = new URLSearchParams();
  tab.stale = true;
  renderChain = renderChain.then(() => {
    if (!tab.stale || tab.closed) return;
    try { tab.cleanup?.(); } catch { /* ignora */ }
    tab.cleanup = tab.onHide = tab.onShow = null;
    tab.el.innerHTML = "";
  });
}

// Abas da família (ex.: Câmeras · Gravadores · Saúde das câmeras): trocam a tela dentro da mesma aba
function familyStrip(tab) {
  const fam = familyOf(tab.name);
  if (!fam || simpleUI()) return null;
  const items = FAMILIES[fam].filter((n) => moduleState(n) !== "hidden" && !(n === "cameras" && !can("cameras.manage")));
  if (items.length < 2) return null;
  const nav = h(`<nav class="fc-nav fam-nav" aria-label="${esc(FAMILY_LABEL[fam] || MODULES[fam].title)}"></nav>`);
  for (const n of items) {
    const b = h(`<button class="${n === tab.name ? "on" : ""}" ${moduleState(n) === "locked" ? 'title="Módulo não licenciado"' : ""}>${esc(MODULES[n].title)}${moduleState(n) === "locked" ? " 🔒" : ""}</button>`);
    b.addEventListener("click", () => { if (n !== tab.name) switchInTab(tab, n); });
    nav.append(b);
  }
  return nav;
}
function switchInTab(tab, name) {
  const other = state.tabs.find((t) => t.name === name);
  if (other) { activate(other); return; }
  tab.name = name;
  tab.params = new URLSearchParams();
  tab.locked = moduleState(name) === "locked";
  renderTab(tab);
  activate(tab);
}

function openModule(name, params = new URLSearchParams(), forceRender = false) {
  name = ALIASES[name] || name;
  if (!MODULES[name] || (!routes[name] && !MODULES[name].action)) name = "painel";
  if (moduleState(name) === "hidden") name = fallbackModule();
  closeMenu();
  if (MODULES[name].action) { MODULES[name].action(); return; }
  let tab = state.tabs.find((t) => t.name === name);
  const hasParams = [...params.keys()].length > 0;
  if (!tab) {
    tab = { name, params, el: h(`<section class="tab-panel ${MODULES[name].full ? "full" : ""} hidden"></section>`) };
    if (moduleState(name) === "locked") tab.locked = true;
    $("#page").append(tab.el);
    state.tabs.push(tab);
    renderTab(tab);
  } else if (hasParams || forceRender) {
    tab.params = params;
    renderTab(tab);
  }
  activate(tab);
}

function activate(tab) {
  const prev = state.active;
  if (prev && prev !== tab) {
    prev.el.classList.add("hidden");
    try { prev.onHide?.(); } catch { /* ignora */ }
    if (MODULES[prev.name].fresh) resetTab(prev);
  }
  if (tab.stale) renderTab(tab);
  state.active = tab;
  tab.el.classList.remove("hidden");
  if (prev && prev !== tab) { try { tab.onShow?.(); } catch { /* ignora */ } }
  const qs = tab.params.toString();
  const hash = `#/${tab.name}${qs ? "?" + qs : ""}`;
  if (location.hash !== hash) history.replaceState(null, "", hash);
  const m = MODULES[tab.name];
  $("#page-title").textContent = m.title;
  $("#page-sub").textContent = tab.name === "painel" ? greeting() : (m.sub || "");
  if (tab.name === "eventos") { state.unread = 0; updateBadge(); }
  renderTabs();
  renderNav();
}

// ------------------------------------------------------------------ menu lateral
function greeting() {
  const hr = new Date().getHours();
  const g = hr < 12 ? "Bom dia" : hr < 18 ? "Boa tarde" : "Boa noite";
  return `${g}, ${state.user?.username || ""} · ${new Date().toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" })}`;
}
function renderNav() {
  const nav = $("#sidenav");
  if (!nav) return;
  if (!nav.childElementCount) {
    for (const [title, items] of navFor()) {
      // Num local só, o grupo "Comercial" fica apenas com a licença
      if (title) nav.append(h(`<div class="nav-sec">${esc(title)}</div>`));
      const visible = items.map(familyEntry).filter((n) => moduleState(n) !== "hidden" && !(n === "cameras" && !can("cameras.manage")));
      if (!visible.length) { nav.lastElementChild?.classList.contains("nav-sec") && title && nav.lastElementChild.remove(); continue; }
      for (const name of visible) {
        const m = MODULES[name];
        const fam = familyOf(name);
        const label = (!simpleUI() && fam && FAMILY_LABEL[fam]) || (simpleUI() && m.short ? m.short : m.title);
        const locked = moduleState(name) === "locked";
        const b = h(`<button class="nav-item ${locked ? "locked" : ""}" data-mod="${name}" data-fam="${(!simpleUI() && fam) || name}" title="${esc(label)}${locked ? " (não licenciado)" : ""}"><span class="ico" data-icon="${m.icon}"></span><span>${esc(label)}</span>${locked ? '<span class="nav-lock" title="Módulo não licenciado">🔒</span>' : ""}${name === "eventos" ? '<span class="nav-badge hidden" id="nav-badge"></span>' : ""}</button>`);
        b.addEventListener("click", () => openModule(name, new URLSearchParams(), name === "painel"));
        nav.append(b);
      }
    }
    paintIcons(nav);
  }
  const act = state.active ? ((!simpleUI() && familyOf(state.active.name)) || state.active.name) : null;   // no menu simples cada tela tem a sua entrada
  $$(".nav-item", nav).forEach((b) => b.classList.toggle("on", b.dataset.fam === act));
}
function closeMenu() { $("#shell")?.classList.remove("menu-open"); }
function tickClock() {
  const c = $("#top-clock");
  if (!c) return;
  const d = new Date();
  c.innerHTML = `<b>${d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" })}</b>${d.toLocaleDateString(LOCALE, { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" })}`;
}

function closeTab(tab) {
  if (!tab) return;
  if (MODULES[tab.name].fixed || (simpleUI() && tab.name === homeModule())) return;
  tab.closed = true;
  try { tab.cleanup?.(); } catch { /* ignora */ }
  tab.el.remove();
  const i = state.tabs.indexOf(tab);
  state.tabs.splice(i, 1);
  if (state.active === tab) { state.active = null; activate(state.tabs[Math.max(0, i - 1)]); } else renderTabs();
}

function closeAllTabs() {
  for (const t of state.tabs) { t.closed = true; try { t.cleanup?.(); } catch { /* ignora */ } t.el.remove(); }
  state.tabs = [];
  state.active = null;
  $("#tabs").innerHTML = "";
}

function renderTabs() {
  const box = $("#tabs");
  box.innerHTML = "";
  for (const t of state.tabs) {
    const m = MODULES[t.name];
    const el = h(`<div class="tab ${t === state.active ? "active" : ""}" role="tab" title="${esc(m.title)}"><span class="ico" data-icon="${m.icon}"></span><span>${esc(m.title)}</span>${m.fixed ? "" : '<button class="tab-close" title="Fechar aba" aria-label="Fechar aba">×</button>'}</div>`);
    el.addEventListener("click", (e) => { if (e.target.classList.contains("tab-close")) { e.stopPropagation(); closeTab(t); } else activate(t); });
    el.addEventListener("auxclick", (e) => { if (e.button === 1) closeTab(t); });
    box.append(el);
  }
  paintIcons(box);
}

// Usado pelas telas para se redesenhar depois de uma alteração
function route() { if (state.active) renderTab(state.active); }

function routeFromHash() {
  const [path, qs] = (location.hash.slice(2) || "painel").split("?");
  openModule(path || "painel", new URLSearchParams(qs || ""), true);
}
window.addEventListener("hashchange", routeFromHash);

function initTabs() {
  if (EXTRA_WINDOW) { // janela extra: só a Visualização
    const mon = $(".brand-monitor");
    if (mon) { mon.textContent = `Monitor ${EXTRA_WINDOW}`; mon.classList.remove("hidden"); }
    if (!state.tabs.length) openModule("visualizacao");
    return;
  }
  // Lê o endereço antes de abrir o Painel (que reescreve o endereço)
  const first = homeModule();
  const [path, qs] = (location.hash.slice(2) || first).split("?");
  if (!state.tabs.length) openModule(first);
  if (path && path !== first) openModule(path, new URLSearchParams(qs || ""), true);
  else activate(state.tabs[0]);
}

function updateBadge() {
  for (const b of [$("#event-badge"), $("#nav-badge")]) {
    if (!b) continue;
    b.textContent = state.unread > 99 ? "99+" : String(state.unread);
    b.classList.toggle("hidden", !state.unread);
  }
}
document.addEventListener("vms-event", () => {
  if (state.active?.name !== "eventos") { state.unread++; updateBadge(); }
});

async function showAbout() {
  let s = {};
  try { s = await api("/api/system"); } catch { /* ignora */ }
  openModal(`<div class="about-logo"><img src="/static/img/logo.png" alt="${esc(s.app_name || "Vision IA")}"></div>
    <p>Versão <strong>${esc(s.version || "")}</strong></p>
    <p class="muted">Os componentes de terceiros e suas licenças estão listados no arquivo LICENCAS.txt da instalação.</p>`);
}

// ------------------------------------------------------------------ Ajuda
routes["ajuda"] = async () => {
  page().append(h(`<div class="help">
    <div class="card"><h3>Adicionar uma câmera</h3><ol>
      <li>Abra <strong>Câmeras</strong> → <strong>Procurar câmeras na rede</strong>, ou <strong>Adicionar câmera</strong> para digitar o endereço.</li>
      <li>Em <em>Modelo de endereço</em>, escolha a marca e troque usuário, senha e IP.</li>
      <li>Câmeras ligadas a um gravador: use <strong>Adicionar DVR/NVR</strong>, que traz todos os canais.</li>
      <li>Clique em <strong>Testar conexão</strong> e depois em <strong>Salvar</strong>.</li></ol></div>
    <div class="card"><h3>Montar mosaicos</h3><ul>
      <li>Em <strong>Monitoramento</strong>, escolha o formato do mosaico na barra inferior (há formatos com uma câmera grande e várias pequenas).</li>
      <li>Arraste uma câmera da lista para o quadro, ou selecione o quadro e dê duplo clique na câmera.</li>
      <li>Arraste um quadro sobre outro para trocá-los de lugar. Duplo clique no quadro amplia ou restaura.</li>
      <li>Em <strong>Favoritos</strong>, salve o mosaico montado. Na aba <strong>Tour</strong>, os favoritos se alternam sozinhos.</li></ul></div>
    <div class="card"><h3>PTZ (câmeras móveis)</h3><ul>
      <li>Selecione o quadro da câmera e use as setas e o zoom do painel PTZ. Segure o botão para mover; solte para parar.</li>
      <li>O PTZ usa o padrão ONVIF: ative o ONVIF na câmera e confira a <em>porta ONVIF</em> no cadastro (Intelbras: normalmente 80).</li>
      <li>Usuário e senha do PTZ são os mesmos do endereço RTSP.</li></ul></div>
    <div class="card"><h3>Leitura de placas</h3><ul>
      <li>Em <strong>Cercas e analíticos</strong>, escolha a câmera, marque <strong>Ler placas</strong> e clique em <strong>Salvar</strong>.</li>
      <li>As placas são lidas no fluxo principal (alta resolução). A placa deve ter cerca de 100 pixels de largura na imagem: use zoom óptico apontado para o portão.</li>
      <li>Câmera dedicada de portaria: escolha <em>Na área de leitura</em> e desenhe o retângulo sobre a faixa onde os carros param.</li>
      <li>Use <strong>Testar leitura agora</strong> com um veículo na frente da câmera para conferir o resultado na hora.</li></ul></div>
    <div class="card"><h3>Painel geral</h3><ul>
      <li>Mostra câmeras com imagem, eventos do dia, alarmes pendentes e a saúde do servidor. Clique num indicador para abrir a tela dele.</li>
      <li>Movimentação e veículos só aparecem para câmeras com analíticos ligados.</li>
      <li>Administradores escolhem o que aparece em <strong>Personalizar</strong>.</li></ul></div>
    <div class="card"><h3>Problemas comuns</h3><ul>
      <li><strong>Sem sinal:</strong> o motivo aparece em <strong>Câmeras → Saúde das câmeras</strong>, abaixo do status da câmera.</li>
      <li><strong>Gravação não reproduz:</strong> configure a câmera em H.264 (a reprodução de H.265 depende do navegador).</li>
      <li><strong>O sistema não abre:</strong> use o atalho <em>Diagnóstico do Vision IA</em> no menu Iniciar do Windows.</li></ul></div>
  </div>`));
};

// ------------------------------------------------------------------ Visualização
const LAYOUTS = (() => {
  const g = (n) => ({ c: n, r: n, t: Array.from({ length: n * n }, (_, i) => [i % n, Math.floor(i / n), 1, 1]) });
  const one = (x, y) => [x, y, 1, 1];
  return {
    1: g(1),
    4: g(2),
    6: { c: 3, r: 3, t: [[0, 0, 2, 2], one(2, 0), one(2, 1), one(0, 2), one(1, 2), one(2, 2)] },
    8: { c: 4, r: 4, t: [[0, 0, 3, 3], one(3, 0), one(3, 1), one(3, 2), one(0, 3), one(1, 3), one(2, 3), one(3, 3)] },
    9: g(3),
    10: { c: 4, r: 4, t: [[0, 0, 2, 2], [2, 0, 2, 2], one(0, 2), one(1, 2), one(2, 2), one(3, 2), one(0, 3), one(1, 3), one(2, 3), one(3, 3)] },
    13: { c: 4, r: 4, t: [[1, 1, 2, 2], one(0, 0), one(1, 0), one(2, 0), one(3, 0), one(0, 1), one(3, 1), one(0, 2), one(3, 2), one(0, 3), one(1, 3), one(2, 3), one(3, 3)] },
    16: g(4),
    25: g(5),
    36: g(6),
  };
})();
const LAYOUT_ORDER = ["1", "4", "6", "8", "9", "10", "13", "16", "25", "36"];

function layoutIcon(key) {
  const L = LAYOUTS[key];
  const cw = 22 / L.c, ch = 18 / L.r;
  return `<svg viewBox="0 0 22 18" aria-hidden="true">${L.t.map(([x, y, w, hh]) =>
    `<rect x="${x * cw + 0.6}" y="${y * ch + 0.6}" width="${w * cw - 1.2}" height="${hh * ch - 1.2}" rx="0.8" fill="${w > 1 ? "#1f6feb" : "#7d93b5"}"/>`).join("")}</svg>`;
}

// ------------------------------------------------------------------ painel de alertas (interface simples)
// Lista os eventos abertos (fila de atendimento) ao lado do mosaico: o operador vê a câmera e o alerta na
// mesma tela, abre o atendimento com um clique e chama a câmera do alerta para o mosaico.
function alertRail(viewer, { showCam }) {
  const box = $("#alert-rail", viewer), list = $("#ar-list", box), count = $("#ar-count", box), sub = $("#ar-sub", box);
  const setOpen = (open) => {
    viewer.classList.toggle("rail-closed", !open);
    saveLocal("vision.alertas.painel", open);
    window.dispatchEvent(new Event("resize")); // o mosaico recalcula o tamanho dos quadros
  };
  if (loadLocal("vision.alertas.painel") === false) viewer.classList.add("rail-closed");
  $("#ar-toggle", box).addEventListener("click", () => setOpen(viewer.classList.contains("rail-closed")));
  $("#ar-all", box).addEventListener("click", () => openModule("eventos", new URLSearchParams(), true));
  const when = (ts) => (dayStr(new Date(ts * 1000)) === today() ? fmtHour(ts) : fmtTime(ts));
  let known = null; // alertas já mostrados: os que chegam depois entram destacados
  const load = async () => {
    let q;
    try { q = await api("/api/events-queue"); } catch { return; } // servidor ocupado: fica o que já está na tela
    const rows = q.open.slice(0, 60);
    const scroll = list.scrollTop; // a lista é refeita: mantém onde o operador estava lendo
    $("#ar-close", box)?.toggleAttribute("disabled", !q.open.length);
    count.textContent = q.open.length > 99 ? "99+" : String(q.open.length);
    count.classList.toggle("hidden", !q.open.length);
    count.classList.toggle("alta", !!(q.counts.alta || q.counts.critica));
    sub.textContent = !q.open.length ? "nenhum aberto" : q.open.length === 1 ? "1 aguardando atendimento" : `${q.total} aguardando atendimento`;
    list.innerHTML = rows.length ? "" : `<p class="ar-empty"><span class="ico" data-icon="bell"></span>Nenhum alerta aberto.<small>Os novos alertas aparecem aqui na hora.</small></p>`;
    for (const ev of rows) {
      const cam = ev.camera_id && state.cameras.some((c) => c.id === ev.camera_id);
      const it = h(`<div class="ar-item p-${esc(ev.priority || "baixa")} ${known && !known.has(ev.id) ? "novo" : ""}" role="button" tabindex="0" title="Abrir o atendimento">
        ${ev.snapshot ? `<img loading="lazy" src="/media/snapshots/${esc(ev.snapshot)}" alt="">` : `<span class="ar-ico"><span class="ico" data-icon="bell"></span></span>`}
        <div class="ar-text"><b>${esc(ev.title)}</b><small>${esc(ev.camera_id ? camName(ev.camera_id) : "Sistema")} · ${when(ev.ts)}</small>
          <div class="ar-meta">${prioBadge(ev.priority)}${ev.status && ev.status !== "novo" ? statusBadge(ev.status) : ""}${ev.assigned_to ? `<span class="badge">${esc(ev.assigned_to)}</span>` : ""}
            ${cam ? `<button class="ar-cam" title="Mostrar esta câmera no mosaico" aria-label="Mostrar esta câmera no mosaico"><span class="ico" data-icon="eye"></span></button>` : ""}</div></div></div>`);
      const open = () => openEventCenter(ev.id, load);
      it.addEventListener("click", (e) => { if (e.target.closest(".ar-cam")) { showCam(ev.camera_id); return; } open(); });
      it.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === it) open(); });
      list.append(it);
    }
    if (q.open.length > rows.length) list.append(h(`<p class="ar-more">Mais ${q.total - rows.length} na tela Eventos.</p>`));
    known = new Set(q.open.map((r) => r.id));
    list.scrollTop = scroll;
    paintIcons(box);
  };
  const refresh = throttled(() => (state.active?.name === "visualizacao" ? load() : null), 2500);
  $("#ar-cfg", box).addEventListener("click", openAlertSettings);
  $("#ar-close", box)?.addEventListener("click", () => closeAllAlerts(load));
  const onAck = () => refresh();
  document.addEventListener("vms-ack", onAck);
  const timer = setInterval(refresh, 30000); // atendimento feito por outro operador
  load();
  return { refresh, stop: () => { clearInterval(timer); refresh.cancel(); document.removeEventListener("vms-ack", onAck); } };
}

routes["visualizacao"] = async (params) => {
  await loadCameras();
  await loadCustomLayouts();
  // O mosaico de cada janela fica no servidor, por usuário (segue o operador em qualquer estação). A cópia local,
  // também por usuário, é a reserva se o servidor não responder; a chave antiga (sem usuário) só é lida uma vez.
  const winNo = EXTRA_WINDOW || 1;
  const viewKey = EXTRA_WINDOW ? `vision.view.${EXTRA_WINDOW}` : "vision.view";
  const localKey = `${viewKey}.u${state.user?.id || 0}`;
  let fromServer = true;
  let saved = await api(`/api/me/mosaico/${winNo}`).then((r) => r?.data || null).catch(() => { fromServer = false; return null; });
  if (!saved) saved = loadLocal(localKey) || loadLocal(viewKey);
  const v = {
    layout: saved && LAYOUTS[saved.layout] ? String(saved.layout) : "4",
    cells: saved && Array.isArray(saved.cells) ? saved.cells : [],
    overlay: !saved || saved.overlay !== false,
    quality: saved && saved.quality && typeof saved.quality === "object" ? saved.quality : {},
    sel: 0,
    max: null,
  };
  if (!saved && EXTRA_WINDOW) { v.layout = "4"; v.cells = []; }
  else if (!saved) { // primeira vez: distribui as câmeras ativas
    const ids = state.cameras.filter((c) => c.enabled).map((c) => c.id);
    v.layout = ids.length <= 1 ? "1" : ids.length <= 4 ? "4" : ids.length <= 9 ? "9" : "16";
    v.cells = ids.slice(0, LAYOUTS[v.layout].t.length);
  }
  const snapshot = () => ({ layout: v.layout, cells: v.cells, overlay: v.overlay, quality: v.quality });
  let saveTimer = null;
  const pushMosaic = (keepalive = false) => {
    clearTimeout(saveTimer);
    saveTimer = null;
    api(`/api/me/mosaico/${winNo}`, { method: "PUT", body: snapshot(), keepalive }).catch(() => { /* fica a cópia local */ });
  };
  const save = () => {
    saveLocal(localKey, snapshot());
    clearTimeout(saveTimer);
    saveTimer = setTimeout(pushMosaic, 800);
  };
  // Fechar a janela logo depois de mexer no mosaico não perde a mudança
  const flushMosaic = () => { if (saveTimer) pushMosaic(true); };
  window.addEventListener("pagehide", flushMosaic);
  // Primeira vez deste usuário no servidor: guarda o mosaico montado agora
  if (fromServer) save();

  // Interface simples (operador): os alertas abertos ficam ao lado do mosaico, sem telas de configuração
  const simple = simpleUI();
  const withRail = simple && !EXTRA_WINDOW && can("events.view");
  const el = h(`<div class="viewer ${withRail ? "has-rail" : ""}">
    <aside class="side">
      <section class="sect"><button class="sect-head">Dispositivos</button><div class="sect-body">
        <input type="search" id="tree-q" placeholder="Buscar câmera" aria-label="Buscar câmera">
        <div class="tree" id="tree"></div>
        <p class="muted" style="font-size:12px;margin:0">Arraste a câmera para um quadro, ou selecione o quadro e dê duplo clique na câmera.</p>
      </div></section>
      <section class="sect"><button class="sect-head">Favoritos</button><div class="sect-body">
        <div class="seg-tabs"><button id="fav-tab-list" class="on">Mosaicos</button><button id="fav-tab-tour">Tour</button></div>
        <div id="fav-list-box" class="stack" style="gap:6px"><button id="fav-save">Salvar mosaico atual</button><div class="fav-list" id="fav-list"></div></div>
        <div id="fav-tour-box" class="stack hidden" style="gap:6px">
          <p class="muted" style="font-size:12px;margin:0">Alterna automaticamente entre os mosaicos favoritos.</p>
          <label>Trocar a cada<select id="tour-int"><option value="10">10 segundos</option><option value="20" selected>20 segundos</option><option value="30">30 segundos</option><option value="60">1 minuto</option><option value="300">5 minutos</option></select></label>
          <button id="tour-btn" class="primary">Iniciar tour</button>
        </div>
      </div></section>
      <section class="sect"><button class="sect-head">PTZ</button><div class="sect-body"><div class="ptz" id="ptz"></div></div></section>
      ${can("playback.view") && !simple ? `<section class="sect closed"><button class="sect-head">Marcadores</button><div class="sect-body"><div class="mini-events" id="mini-mk"></div><button id="mk-all" class="link-btn">Ver todos os marcadores</button></div></section>` : ""}
      ${withRail ? "" : `<section class="sect"><button class="sect-head">Eventos ao vivo</button><div class="sect-body"><div class="mini-events" id="mini-ev"></div></div></section>`}
    </aside>
    <div class="stage" id="stage"><div class="vgrid" id="vgrid"></div><div class="stage-bar" id="bar"></div></div>
    ${withRail ? `<aside class="alert-rail" id="alert-rail" aria-label="Alertas abertos">
      <div class="ar-head"><button class="ar-toggle" id="ar-toggle" title="Recolher ou abrir o painel de alertas" aria-label="Recolher ou abrir o painel de alertas"><span class="ico" data-icon="bell"></span><span class="ar-count hidden" id="ar-count"></span></button>
        <div class="ar-title"><h3>Alertas</h3><small id="ar-sub">aguardando atendimento</small></div>
        <button class="ar-gear" id="ar-cfg" title="Alertas e sons" aria-label="Alertas e sons"><span class="ico" data-icon="gear"></span></button></div>
      <div class="ar-list" id="ar-list" aria-live="polite"></div>
      <div class="ar-all">${can("events.handle") ? `<button id="ar-close" title="Tira todos os alertas abertos da lista de uma vez">Encerrar todos</button>` : ""}<button id="ar-all">Ver todos os eventos</button></div>
    </aside>` : ""}
  </div>`);
  page().append(el);
  const grid = $("#vgrid", el), tree = $("#tree", el), bar = $("#bar", el), ptzBox = $("#ptz", el);
  grid.classList.toggle("fill", fillTiles());
  for (const ev of ["load", "loadedmetadata", "resize"]) grid.addEventListener(ev, (e) => fitTile(e.target), true);
  new ResizeObserver(() => $$(".vtile img, .vtile video", grid).forEach(fitTile)).observe(grid);   // a janela mudou
  $$(".sect-head", el).forEach((b) => b.addEventListener("click", () => b.parentElement.classList.toggle("closed")));

  // ---------------- lista de câmeras
  function renderTree() {
    const q = $("#tree-q", el).value.trim().toLowerCase();
    const groups = {};
    for (const c of state.cameras) {
      if (q && !c.name.toLowerCase().includes(q)) continue;
      (groups[c.group_name || "Grupo Padrão"] ||= []).push(c);
    }
    tree.innerHTML = "";
    if (!state.cameras.length) {
      tree.append(h(`<p class="muted" style="font-size:12px;margin:0">Nenhuma câmera${can("cameras.manage") && !simple ? `. <a href="#/cameras">Adicionar</a>` : " liberada para o seu usuário."}</p>`));
      return;
    }
    for (const g of Object.keys(groups).sort((a, b) => a.localeCompare(b, LOCALE))) {
      const ge = h(`<div><div class="tree-group"><span class="ico" data-icon="folder"></span>${esc(g)} <span class="muted">(${groups[g].length})</span></div><div class="tree-items"></div></div>`);
      $(".tree-group", ge).addEventListener("click", () => $(".tree-items", ge).classList.toggle("hidden"));
      for (const c of groups[g]) {
        const on = c.enabled && c.status?.online;
        const it = h(`<div class="tree-cam ${v.cells.includes(c.id) ? "in-use" : ""}" draggable="true" title="${esc(c.name)}${c.status?.live_error ? " — " + esc(c.status.live_error) : ""}">
          <span class="ico" data-icon="camera"></span><span translate="no">${esc(c.name)}</span><span class="st ${on ? "on" : ""}"></span></div>`);
        it.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/vision-cam", String(c.id)); e.dataTransfer.effectAllowed = "copyMove"; });
        it.addEventListener("dblclick", () => placeCam(c.id));
        $(".tree-items", ge).append(it);
      }
      tree.append(ge);
    }
    paintIcons(tree);
  }
  $("#tree-q", el).addEventListener("input", renderTree);

  function placeCam(id, at = v.sel) {
    const L = LAYOUTS[v.layout];
    v.sel = at;
    v.cells[v.sel] = id;
    // próximo quadro vazio vira o selecionado
    for (let i = 1; i <= L.t.length; i++) {
      const j = (v.sel + i) % L.t.length;
      if (!v.cells[j]) { v.sel = j; break; }
    }
    v.max = null;
    save();
    renderGrid();
  }

  // ---------------- grade de vídeo
  let unsubs = [];
  function stopStreams() {
    unsubs.forEach((u) => u());
    unsubs = [];
  }
  // Linha do tempo de cada quadro (por posição): o estado sobrevive à reorganização do mosaico
  const tls = {};
  const dropTl = (idx) => { tls[idx]?.detach(); delete tls[idx]; };
  const hostFor = (idx) => ({
    startLive: (t) => t?._startLive?.(),
    stopLive: (t) => t?._stopLive?.(),
    close: () => { const t = tls[idx]; if (!t) return; delete tls[idx]; t.destroy(); },
  });
  function openTimeline(idx, cam) {
    const tile = $(`.vtile[data-idx="${idx}"]`, grid);
    if (!tile || !cam) return null;
    if (tls[idx]) return tls[idx];
    const tl = new TileTimeline(cam, hostFor(idx));
    tls[idx] = tl;
    tl.attach(tile);
    $("[data-a=tl]", tile)?.classList.add("on");
    return tl;
  }
  function renderGrid() {
    stopStreams();
    for (const t of Object.values(tls)) t.detach();
    for (const k of Object.keys(tls)) if (tls[k].cam.id !== v.cells[k]) delete tls[k];
    grid.innerHTML = "";
    const L = v.max !== null ? LAYOUTS[1] : LAYOUTS[v.layout];
    grid.style.gridTemplateColumns = `repeat(${L.c}, minmax(0, 1fr))`;
    grid.style.gridTemplateRows = `repeat(${L.r}, minmax(0, 1fr))`;
    L.t.forEach(([x, y, w, hh], i) => {
      const idx = v.max !== null ? v.max : i;
      const cam = state.cameras.find((c) => c.id === v.cells[idx]);
      const tile = h(`<div class="vtile ${idx === v.sel ? "sel" : ""}" data-idx="${idx}" data-cam="${cam ? cam.id : ""}"></div>`);
      tile.style.gridColumn = `${x + 1} / span ${w}`;
      tile.style.gridRow = `${y + 1} / span ${hh}`;
      if (cam) {
        const fps = w > 1 || L.t.length <= 4 ? 12 : L.t.length > 9 ? 5 : 8;
        tile.innerHTML = `<img alt=""><span class="vlabel" translate="no">${esc(cam.name)}</span>
          <div class="vtools">${can("playback.view") ? `<button data-a="tl" title="Linha do tempo: reproduzir gravações neste quadro">Linha do tempo</button>` : ""}<button data-a="hd">SD</button><button data-a="snap" title="Salvar foto">Foto</button><button data-a="max" title="Ampliar ou restaurar (duplo clique)">⤢</button><button data-a="close" title="Fechar câmera neste quadro">✕</button></div>
          ${!cam.enabled ? `<div class="voff">Câmera desativada</div>` : !cam.status?.online ? `<div class="voff">${icon("camoff")}<b>Sem sinal</b>${cam.status?.live_error ? `<span>${esc(cam.status.live_error)}</span>` : ""}<small>Tentando reconectar…</small></div>` : `<div class="voff wait">Conectando…</div>`}`;
        tile.draggable = true;
        const img = $("img", tile);
        // Qualidade: escolha do quadro (botão HD/SD) ou da câmera; no automático, HD nos quadros grandes
        const big = v.max !== null || (w * hh) / (L.c * L.r) >= 0.25;
        const pref = v.quality[idx] || (cam.live_stream === "main" ? "hd" : cam.live_stream === "sub" ? "sd" : big ? "hd" : "sd");
        const hd = pref === "hd";
        $("[data-a=hd]", tile).textContent = hd ? "HD" : "SD";
        $("[data-a=hd]", tile).title = hd ? "Fluxo principal (alta qualidade). Clique para usar o fluxo extra" : "Fluxo extra (leve). Clique para usar o fluxo principal em alta qualidade";
        // transmissão ao vivo do quadro (a linha do tempo pausa e retoma sem mexer nos outros quadros)
        let unsub = null;
        tile._startLive = () => {
          if (unsub || !cam.enabled) return;
          const ready = () => $(".voff", tile)?.remove();
          if (liveDirect.can(cam, hd)) {
            // Vídeo direto da câmera (sem JPEG); se o navegador não tocar, volta para as imagens
            unsub = liveDirect.start(img, cam.id, hd, v.overlay, ready, () => {
              unsub = null;
              liveDirect.markFailed(cam.id, hd);
              tile._startLive();
            });
          } else {
            unsub = liveHub.subscribe(img, cam.id, v.overlay, hd ? Math.max(fps, 15) : fps, ready, hd);
          }
        };
        tile._stopLive = () => { unsub?.(); unsub = null; };
        unsubs.push(() => tile._stopLive());
        if (tls[idx]) { $("[data-a=tl]", tile)?.classList.add("on"); if (tls[idx].mode !== "play") tile._startLive(); }
        else tile._startLive();
        $$(".vtools button", tile).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); tileAction(b.dataset.a, idx, cam); }));
        tile.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/vision-tile", String(idx)); e.dataTransfer.effectAllowed = "move"; });
      } else {
        tile.innerHTML = `<div class="vempty">${idx === v.sel ? "Quadro selecionado<br>Arraste uma câmera da lista" : ""}</div>`;
      }
      if (cam && can("playback.view")) {
      }
      tile.addEventListener("click", () => select(idx));
      tile.addEventListener("dblclick", () => { if (cam || v.max !== null) { v.max = v.max === null ? idx : null; renderGrid(); } });
      if (cam && tls[idx]) tls[idx].attach(tile);
      tile.addEventListener("dragover", (e) => { e.preventDefault(); tile.classList.add("drop"); });
      tile.addEventListener("dragleave", () => tile.classList.remove("drop"));
      tile.addEventListener("drop", (e) => {
        e.preventDefault();
        tile.classList.remove("drop");
        const camId = e.dataTransfer.getData("text/vision-cam");
        const from = e.dataTransfer.getData("text/vision-tile");
        if (camId) { placeCam(+camId, idx); return; }   // o próximo clique duplo não troca a câmera recém-colocada
        else if (from !== "" && +from !== idx) {
          [v.cells[idx], v.cells[+from]] = [v.cells[+from] ?? null, v.cells[idx] ?? null];
          [tls[idx], tls[+from]] = [tls[+from], tls[idx]];
          for (const k of [idx, +from]) if (!tls[k]) delete tls[k];
          v.sel = idx;
        }
        else return;
        save();
        renderGrid();
      });
      grid.append(tile);
    });
    renderTree();
    renderBar();
    updatePtz();
  }

  function select(idx) {
    if (v.sel === idx) return;
    v.sel = idx;
    $$(".vtile", grid).forEach((t) => {
      t.classList.toggle("sel", +t.dataset.idx === idx);
      const empty = $(".vempty", t);
      if (empty) empty.innerHTML = +t.dataset.idx === idx ? "Quadro selecionado<br>Arraste uma câmera da lista" : "";
    });
    updatePtz();
  }

  async function tileAction(a, idx, cam) {
    if (a === "tl") {
      if (tls[idx]) { hostFor(idx).close(); $(`.vtile[data-idx="${idx}"] [data-a=tl]`, grid)?.classList.remove("on"); }
      else openTimeline(idx, cam);
      return;
    }
    if (a === "close") { dropTl(idx); v.cells[idx] = null; if (v.max === idx) v.max = null; save(); renderGrid(); }
    if (a === "max") { v.max = v.max === null ? idx : null; renderGrid(); }
    if (a === "hd") { v.quality[idx] = $(`.vtile[data-idx="${idx}"] [data-a=hd]`, grid)?.textContent === "HD" ? "sd" : "hd"; save(); renderGrid(); }
    if (a === "snap") {
      try {
        const r = await api(`/api/cameras/${cam.id}/snapshot.jpg`);
        const blob = await r.blob();
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = `${safeFileName(cam.name)}_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.jpg`;
        link.click();
        URL.revokeObjectURL(link.href);
      } catch (e) { showError(e); }
    }
  }

  // ---------------- barra inferior (formatos de mosaico)
  function renderBar() {
    bar.innerHTML = "";
    for (const k of [...LAYOUT_ORDER, ...CUSTOM_ORDER]) {
      const L = LAYOUTS[k];
      const label = L.custom ? `${L.name} (${L.t.length} câmeras)` : `Mosaico de ${k} ${k === "1" ? "câmera" : "câmeras"}`;
      const b = h(`<button class="lay-btn ${L.custom ? "custom" : ""} ${k === v.layout && v.max === null ? "on" : ""}" title="${esc(label)}" aria-label="${esc(L.custom ? L.name : `Mosaico de ${k}`)}">${layoutIcon(k)}</button>`);
      b.addEventListener("click", () => { v.layout = k; v.max = null; if (v.sel >= LAYOUTS[k].t.length) v.sel = 0; save(); renderGrid(); });
      bar.append(b);
    }
    // Para o operador o botão leva o nome escrito: um "+" sozinho entre os formatos passa despercebido
    const design = simple ? h(`<button title="Desenhar meu mosaico">Criar mosaico</button>`)
      : h(`<button class="lay-btn" title="Desenhar meu mosaico" aria-label="Desenhar meu mosaico">+</button>`);
    design.addEventListener("click", () => openLayoutDesigner((key) => {
      if (key) { v.layout = key; v.max = null; v.sel = 0; save(); }
      else if (!LAYOUTS[v.layout]) { v.layout = "4"; save(); }
      renderGrid();
    }));
    bar.append(design);
    bar.append(h(`<span class="sep"></span>`));
    const ov = h(`<label class="inline"><input type="checkbox" ${v.overlay ? "checked" : ""}> Mostrar analíticos</label>`);
    $("input", ov).addEventListener("change", (e) => { v.overlay = e.target.checked; save(); renderGrid(); });
    bar.append(ov);
    const fl = h(`<label class="inline" title="A imagem ocupa o quadro inteiro, sem faixas pretas. Desmarque para ver na proporção original da câmera."><input type="checkbox" ${fillTiles() ? "checked" : ""}> Preencher quadros</label>`);
    $("input", fl).addEventListener("change", (e) => { saveLocal("vision.fill", e.target.checked); grid.classList.toggle("fill", e.target.checked); });
    bar.append(fl);
    if (liveDirect.supported() && !simple) {
      const dm = h(`<label class="inline" title="O vídeo da câmera vai direto para esta tela, sem o servidor converter em imagens: menos carga no servidor e imagem mais fluida. Desmarque se este computador tiver dificuldade para mostrar muitas câmeras."><input type="checkbox" ${liveDirect.enabled() ? "checked" : ""}> Vídeo direto</label>`);
      $("input", dm).addEventListener("change", (e) => { saveLocal("vision.liveMode", e.target.checked ? "auto" : "jpeg"); liveDirect.failed.clear(); renderGrid(); });
      bar.append(dm);
    }
    const saved = Object.keys(savedWindows()).filter((n) => !extraWindows[n] || extraWindows[n].closed);
    const right = h(`<div class="right">
      ${EXTRA_WINDOW ? "" : `<button id="new-win" title="Abre outra janela com mosaico próprio para arrastar a outro monitor">Nova janela</button>`}
      ${!EXTRA_WINDOW && saved.length ? `<button id="reopen-win" title="Reabre as janelas extras nas posições salvas">Reabrir janelas (${saved.length})</button><button id="forget-win" title="Esquecer as janelas salvas">✕</button>` : ""}
      <button id="clear-grid">Limpar mosaico</button><button id="full-grid">Tela cheia</button></div>`);
    $("#new-win", right)?.addEventListener("click", chooseMonitorAndOpen);
    $("#reopen-win", right)?.addEventListener("click", () => {
      const all = savedWindows();
      saved.forEach((n) => openExtraWindow(+n, all[n]));
      renderBar();
    });
    $("#forget-win", right)?.addEventListener("click", async () => { if (await ask("Esquecer as janelas extras salvas?")) { forgetWindows(); renderBar(); } });
    $("#clear-grid", right).addEventListener("click", async () => { if (await ask("Remover todas as câmeras do mosaico?")) { v.cells = []; v.max = null; save(); renderGrid(); } });
    $("#full-grid", right).addEventListener("click", () => { const s = $("#stage", el); (document.fullscreenElement ? document.exitFullscreen() : s.requestFullscreen?.())?.catch?.(() => {}); });
    bar.append(right);
  }

  // ---------------- favoritos e tour
  let views = [];
  let currentFav = null;
  let tourTimer = null;
  let tourIdx = 0;
  const favList = $("#fav-list", el);
  async function loadFavs() { views = await api("/api/views"); renderFavs(); }
  function renderFavs() {
    favList.innerHTML = "";
    if (!views.length) favList.append(h(`<p class="muted" style="font-size:12px;margin:2px 0">Nenhum mosaico salvo.</p>`));
    for (const fv of views) {
      const it = h(`<div class="fav ${fv.id === currentFav ? "on" : ""}"><span title="${esc(fv.name)}">${esc(fv.name)}</span><button title="Excluir favorito" aria-label="Excluir">✕</button></div>`);
      $("span", it).addEventListener("click", () => applyFav(fv));
      $("button", it).addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!await ask(`Excluir o favorito "${fv.name}"?`)) return;
        try { await api(`/api/views/${fv.id}`, { method: "DELETE" }); await loadFavs(); } catch (err) { showError(err); }
      });
      favList.append(it);
    }
  }
  function applyFav(fv) {
    v.layout = LAYOUTS[fv.data.layout] ? String(fv.data.layout) : "4";
    v.cells = Array.isArray(fv.data.cells) ? [...fv.data.cells] : [];
    v.max = null;
    v.sel = 0;
    currentFav = fv.id;
    save();
    renderGrid();
    renderFavs();
  }
  $("#fav-save", el).addEventListener("click", async () => {
    const cur = views.find((x) => x.id === currentFav);
    const name = await askText("Nome do mosaico (um nome já existente será substituído):", cur ? cur.name : "");
    if (!name) return;
    try {
      const r = await api("/api/views", { method: "POST", body: { name, data: { layout: v.layout, cells: v.cells } } });
      currentFav = r.id;
      await loadFavs();
      toast("Mosaico salvo nos favoritos");
    } catch (e) { showError(e); }
  });
  $("#fav-tab-list", el).addEventListener("click", () => switchFavTab(false));
  $("#fav-tab-tour", el).addEventListener("click", () => switchFavTab(true));
  function switchFavTab(tour) {
    $("#fav-tab-list", el).classList.toggle("on", !tour);
    $("#fav-tab-tour", el).classList.toggle("on", tour);
    $("#fav-list-box", el).classList.toggle("hidden", tour);
    $("#fav-tour-box", el).classList.toggle("hidden", !tour);
  }
  function stepTour() { if (views.length) { applyFav(views[tourIdx % views.length]); tourIdx++; } }
  function startTour() {
    if (views.length < 2) { toast("Salve pelo menos 2 mosaicos favoritos para usar o tour"); return; }
    tourIdx = Math.max(0, views.findIndex((x) => x.id === currentFav) + 1);
    stepTour();
    tourTimer = setInterval(stepTour, +$("#tour-int", el).value * 1000);
    $("#tour-btn", el).textContent = "Parar tour";
    $("#tour-btn", el).classList.replace("primary", "danger");
  }
  function stopTour() {
    clearInterval(tourTimer);
    tourTimer = null;
    $("#tour-btn", el).textContent = "Iniciar tour";
    $("#tour-btn", el).classList.replace("danger", "primary");
  }
  $("#tour-btn", el).addEventListener("click", () => (tourTimer ? stopTour() : startTour()));

  // ---------------- PTZ
  const ptzState = {};
  let ptzCamId = undefined;
  let ptzQueue = Promise.resolve();
  let ptzMoving = false;
  function ptzSend(path, body) {
    const id = ptzCamId;
    ptzQueue = ptzQueue.then(() => api(`/api/cameras/${id}/ptz/${path}`, { method: "POST", body }).catch(showError));
    return ptzQueue;
  }
  function updatePtz() {
    const camId = v.cells[v.max !== null ? v.max : v.sel] ?? null;
    if (camId === ptzCamId && ptzBox.childElementCount) return;
    ptzCamId = camId;
    const cam = state.cameras.find((c) => c.id === camId);
    ptzBox.innerHTML = `<div class="ptz-title">${cam ? `<span translate="no">${esc(cam.name)}</span>` : "Selecione um quadro com câmera"}</div>
      <div class="ptz-pad">
        <button data-d="-1,1" style="left:17px;top:17px" title="Cima e esquerda">◤</button>
        <button data-d="0,1" style="left:58px;top:5px" title="Cima">▲</button>
        <button data-d="1,1" style="right:17px;top:17px" title="Cima e direita">◥</button>
        <button data-d="-1,0" style="left:5px;top:58px" title="Esquerda">◀</button>
        <button class="c" data-stop title="Parar">■</button>
        <button data-d="1,0" style="right:5px;top:58px" title="Direita">▶</button>
        <button data-d="-1,-1" style="left:17px;bottom:17px" title="Baixo e esquerda">◣</button>
        <button data-d="0,-1" style="left:58px;bottom:5px" title="Baixo">▼</button>
        <button data-d="1,-1" style="right:17px;bottom:17px" title="Baixo e direita">◢</button>
      </div>
      <div class="ptz-row"><span class="muted" style="font-size:12px">Zoom</span><button data-z="-1" title="Afastar">−</button><button data-z="1" title="Aproximar">+</button></div>
      <div class="ptz-row"><span class="muted" style="font-size:12px">Foco</span><button data-f="-1" title="Foco perto">−</button><button data-f="1" title="Foco longe">+</button>
        <span class="muted" style="font-size:12px;margin-left:6px">Íris</span><button data-i="-1" title="Fechar íris">−</button><button data-i="1" title="Abrir íris">+</button></div>
      <div class="ptz-row"><label class="inline" style="font-size:12px">Velocidade <input type="range" id="ptz-speed" min="1" max="10" value="5" aria-label="Velocidade"></label></div>
      <div class="ptz-row"><select id="ptz-preset" aria-label="Presets"><option value="">Presets…</option></select><button id="ptz-go" title="Ir para o preset">Ir</button>${can("ptz.manage") ? `<button id="ptz-save" title="Salvar a posição atual como preset">Salvar</button>` : ""}</div>
      <div class="ptz-title" id="ptz-msg"></div>`;
    const controls = $$("button, select, input", ptzBox);
    const setEnabled = (on) => controls.forEach((c) => (c.disabled = !on));
    const msg = $("#ptz-msg", ptzBox);
    setEnabled(false);
    if (!cam) return;
    if (!can("ptz.control") && !can("ptz.manage")) { msg.textContent = "Seu perfil não tem permissão para mover câmeras."; return; }
    const speed = () => +$("#ptz-speed", ptzBox).value / 10;
    const hold = (btn, start) => {
      btn.addEventListener("pointerdown", (e) => { e.preventDefault(); btn.setPointerCapture?.(e.pointerId); ptzMoving = true; start(); });
      const end = () => { if (ptzMoving) { ptzMoving = false; ptzSend("stop"); } };
      btn.addEventListener("pointerup", end);
      btn.addEventListener("pointercancel", end);
      btn.addEventListener("lostpointercapture", end);
    };
    $$("[data-d]", ptzBox).forEach((b) => { const [p, t] = b.dataset.d.split(",").map(Number); hold(b, () => ptzSend("move", { pan: p * speed(), tilt: t * speed() })); });
    $$("[data-z]", ptzBox).forEach((b) => hold(b, () => ptzSend("move", { zoom: +b.dataset.z * speed() })));
    $$("[data-f]", ptzBox).forEach((b) => hold(b, () => ptzSend("move", { focus: +b.dataset.f * speed() })));
    $$("[data-i]", ptzBox).forEach((b) => hold(b, () => ptzSend("move", { iris: +b.dataset.i * speed() })));
    $("[data-stop]", ptzBox).addEventListener("click", () => ptzSend("stop"));
    $("#ptz-go", ptzBox).addEventListener("click", () => { const t = $("#ptz-preset", ptzBox).value; if (t) ptzSend(`presets/${encodeURIComponent(t)}/goto`); });
    $("#ptz-save", ptzBox)?.addEventListener("click", async () => {
      const name = await askText("Nome do preset (posição atual da câmera):");
      if (!name) return;
      try { await api(`/api/cameras/${cam.id}/ptz/presets`, { method: "POST", body: { name } }); toast("Preset salvo"); loadPresets(); } catch (e) { showError(e); }
    });
    async function loadPresets() {
      try {
        const list = await api(`/api/cameras/${cam.id}/ptz/presets`);
        const sel = $("#ptz-preset", ptzBox);
        sel.innerHTML = `<option value="">${list.length ? "Presets…" : "Sem presets"}</option>` + list.map((p) => `<option value="${esc(p.token)}">${esc(p.name)}</option>`).join("");
      } catch { /* sem presets */ }
    }
    const apply = (info) => {
      if (ptzCamId !== cam.id) return;
      if (info.supported) {
        setEnabled(true);
        const feats = info.features || [];
        $$("[data-f], [data-i]", ptzBox).forEach((b) => (b.disabled = !feats.includes(b.dataset.f !== undefined ? "focus" : "iris")));
        msg.textContent = info.method ? `Controle via ${info.method}` : "";
        loadPresets();
        // câmera com PTZ: garante que os controles (inclusive zoom e foco) fiquem visíveis na lateral
        const sect = ptzBox.closest(".sect");
        sect?.classList.remove("closed");
        sect?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      else msg.textContent = info.error || "PTZ indisponível";
    };
    if (ptzState[cam.id]) { apply(ptzState[cam.id]); return; }
    msg.textContent = "Verificando PTZ…";
    api(`/api/cameras/${cam.id}/ptz`).then((info) => { ptzState[cam.id] = info; apply(info); }).catch((e) => { msg.textContent = e.message; });
  }

  // ---------------- eventos ao vivo
  const mini = $("#mini-ev", el);
  function addMini(ev, prepend = true) {
    if (!mini) return;
    const sev = SEVERITY[ev.type] || "baixa";
    const it = h(`<div class="mini-ev ${sev}"><i></i><div>${esc(ev.title)}<small>${esc(camName(ev.camera_id))} · ${fmtHour(ev.ts)}</small></div></div>`);
    it.addEventListener("click", () => showEvent(ev));
    if (prepend) mini.prepend(it); else mini.append(it);
    while (mini.children.length > 30) mini.lastChild.remove();
  }
  if (mini) (await api("/api/events?limit=15")).forEach((ev) => addMini(ev, false));
  const rail = withRail ? alertRail(el, { showCam: (id) => focusCam(id) }) : null;
  const onEv = (e) => {
    addMini(e.detail);
    rail?.refresh();
    if (SEVERITY[e.detail.type] === "alta") {
      $$(`.vtile[data-cam="${e.detail.camera_id}"]`, grid).forEach((t) => { t.classList.add("alert"); setTimeout(() => t.classList.remove("alert"), 5000); });
    }
  };
  document.addEventListener("vms-event", onEv);

  // Atualiza a situação das câmeras na lista periodicamente
  const statusTimer = setInterval(async () => {
    if (document.hidden) return;
    try { await loadCameras(); renderTree(); } catch { /* ignora */ }
  }, 15000);

  // ---------------- marcadores (lista lateral e abertura direto no quadro)
  const mkBox = $("#mini-mk", el);
  async function loadMarkers() {
    if (!mkBox) return;
    const ids = [...new Set(v.cells.filter(Boolean))];
    try {
      const r = ids.length ? await api(`/api/markers?cameras=${ids.join(",")}&limit=15`) : { rows: [] };
      mkBox.innerHTML = r.rows.length ? "" : `<p class="muted" style="font-size:12px;margin:2px 0">Nenhum marcador nas câmeras deste mosaico.</p>`;
      for (const m of r.rows) {
        const it = h(`<div class="mini-ev baixa mk"><i></i><div>${esc(m.title)}<small>${esc(m.camera_name)} · ${tlFull(m.ts)}</small></div></div>`);
        it.addEventListener("click", () => openMarker(m));
        mkBox.append(it);
      }
    } catch { /* sem marcadores */ }
  }
  $("#mk-all", el)?.addEventListener("click", () => openModule("marcadores"));
  const onMk = () => loadMarkers();
  document.addEventListener("vms-marker", onMk);

  // Mostra a câmera do alerta: seleciona o quadro dela ou a coloca no quadro selecionado
  function focusCam(id) {
    if (!state.cameras.some((c) => c.id === id)) { toast("Você não tem acesso a esta câmera"); return; }
    const shown = LAYOUTS[v.layout].t.length;
    let idx = v.cells.indexOf(id);
    if (idx < 0 || idx >= shown) {
      idx = v.cells[v.sel] ? -1 : v.sel;
      if (idx < 0) for (let i = 0; i < shown; i++) if (!v.cells[i]) { idx = i; break; }
      if (idx < 0) idx = v.sel;
      dropTl(idx);
      v.cells[idx] = id;
    }
    v.sel = idx;
    if (v.max !== null) v.max = idx;
    save();
    renderGrid();
    $$(".vtile", grid).forEach((t) => {
      const on = +t.dataset.idx === idx;
      t.classList.toggle("sel", on);
      if (on) { t.classList.add("alert"); setTimeout(() => t.classList.remove("alert"), 3000); }
    });
  }

  // Abre a câmera do marcador neste mosaico e inicia a reprodução no horário salvo
  async function openMarker(m) {
    const cam = state.cameras.find((c) => c.id === m.camera_id);
    if (!cam) { toast("Você não tem acesso a esta câmera"); return; }
    let idx = v.cells.indexOf(cam.id);
    const L = LAYOUTS[v.layout];
    if (idx < 0) {
      idx = v.cells[v.sel] ? -1 : v.sel;
      if (idx < 0) for (let i = 0; i < L.t.length; i++) if (!v.cells[i]) { idx = i; break; }
      if (idx < 0) idx = v.sel;
      dropTl(idx);
      v.cells[idx] = cam.id;
    }
    v.sel = idx;
    if (v.max !== null) v.max = idx;
    save();
    renderGrid();
    const tl = openTimeline(idx, cam);
    $$(".vtile", grid).forEach((t) => t.classList.toggle("sel", +t.dataset.idx === idx));
    if (tl) await tl.openAt(m.ts, m.source);
  }
  state.viewerApi = { openMarker };

  await loadFavs().catch(() => {});
  renderGrid();
  loadMarkers();
  if (params && params.get && params.get("marker")) {
    try { await openMarker(await api(`/api/markers/${encodeURIComponent(params.get("marker"))}`)); } catch (e) { showError(e); }
  }

  return {
    cleanup: () => {
      flushMosaic(); window.removeEventListener("pagehide", flushMosaic);
      stopStreams(); stopTour(); clearInterval(statusTimer); rail?.stop();
      document.removeEventListener("vms-event", onEv); document.removeEventListener("vms-marker", onMk);
      for (const k of Object.keys(tls)) dropTl(k);
      if (state.viewerApi?.openMarker === openMarker) state.viewerApi = null;
    },
    onHide: () => { stopStreams(); for (const t of Object.values(tls)) t.detach(); if (tourTimer) { stopTour(); v.resumeTour = true; } },
    onShow: () => { renderGrid(); rail?.refresh(); if (v.resumeTour) { v.resumeTour = false; startTour(); } },
  };
};

// ------------------------------------------------------------------ barra superior
$("#brand").addEventListener("click", () => { if (!EXTRA_WINDOW) openModule(homeModule(), new URLSearchParams(), !simpleUI()); });
$("#new-tab").addEventListener("click", () => openModule(homeModule()));
$("#top-events").addEventListener("click", () => { state.unread = 0; updateBadge(); openModule("eventos", new URLSearchParams(), true); });
$("#top-settings").addEventListener("click", () => openModule("sistema"));
$("#top-stats").addEventListener("click", () => openModule("analytics"));
$("#top-full").addEventListener("click", () => {
  if (document.fullscreenElement) document.exitFullscreen?.(); else document.documentElement.requestFullscreen?.().catch(() => {});
});
$("#menu-btn").addEventListener("click", () => $("#shell").classList.toggle("menu-open"));
$("#side-scrim").addEventListener("click", closeMenu);
$("#side-collapse").addEventListener("click", () => {
  const c = $("#shell").classList.toggle("collapsed");
  $("#side-collapse").textContent = c ? "»" : "«";
  saveLocal("vision.menu.collapsed", c);
});
if (loadLocal("vision.menu.collapsed")) { $("#shell").classList.add("collapsed"); $("#side-collapse").textContent = "»"; }
tickClock();
setInterval(tickClock, 15000);
paintIcons(document);

// ------------------------------------------------------------------ sair: logoff e fechar o programa
// As janelas extras usam a mesma sessão: fecham junto (cada uma guarda o seu mosaico ao fechar)
const windowsBus = "BroadcastChannel" in window ? new BroadcastChannel("vision-janelas") : null;
if (EXTRA_WINDOW && windowsBus) windowsBus.onmessage = (e) => { if (e.data === "fechar") window.close(); };
async function endSession(revoke) {
  windowsBus?.postMessage("fechar");
  closeAllTabs();                                   // para os vídeos e grava o mosaico montado
  await new Promise((r) => setTimeout(r, 400));
  if (revoke) { try { await api("/api/logout", { method: "POST", timeout: 4000 }); } catch { /* sem servidor ou já saiu */ } }
}
// Logoff: volta à tela de entrada, sem nada da conta anterior
$("#logout").addEventListener("click", async () => {
  await endSession(true);
  history.replaceState(null, "", location.pathname + location.search);
  location.reload();
});
// Desligar: fecha o programa inteiro (só no Vision IA Cliente; o navegador não deixa uma página se fechar).
// O servidor é um serviço do Windows e continua gravando. A conta só continua aberta com "Manter conectado".
$$("#top-off, #login-off").forEach((b) => {
  b.classList.toggle("hidden", !inProgram());
  b.addEventListener("click", async () => {
    if (!canCloseProgram()) { toast(CLOSE_OLD_PROGRAM, "alta"); return; }
    if (!await ask("Fechar o Vision IA neste computador?\nTodas as janelas do programa serão fechadas. As câmeras continuam gravando no servidor.")) return;
    if (state.user) await endSession(!loadLocal("vision.remember"));
    closeProgram();
  });
});

// ------------------------------------------------------------------ início
api("/api/info").then((i) => {
  $$(".app-name").forEach((el) => (el.textContent = i.app_name));
  $("#side-version").textContent = `versão ${i.version}`;
  SERVER_NAME = i.server_name || "";
  windowTitle(i.app_name);
  const ts = $("#top-server");
  if (ts && i.server_name) {
    ts.innerHTML = `<span class="ico" data-icon="server"></span><span>${esc(i.server_name)}</span>`;
    ts.title = `Conectado ao servidor ${i.server_name}`;
    paintIcons(ts);
    ts.classList.remove("hidden");
  }
}).catch(() => {});

// Título da janela com o nome do servidor (o Cliente pode ter vários servidores abertos)
let SERVER_NAME = "";
function windowTitle(app) {
  const srv = SERVER_NAME ? ` — ${SERVER_NAME}` : "";
  document.title = EXTRA_WINDOW ? `${app}${srv} — Monitor ${EXTRA_WINDOW}` : `${app}${srv}`;
}

// ------------------------------------------------------------------ estação (Vision IA Cliente)
// O Cliente abre o servidor com ?estacao=NOME-DO-COMPUTADOR; o servidor lista quem está conectado.
const STATION = (() => {
  const q = new URLSearchParams(location.search).get("estacao");
  if (q) saveLocal("vision.station", q);
  return q || loadLocal("vision.station") || "";
})();
function pingServer() {
  if (!state.user) return;
  fetch("/api/clients/ping", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ station: STATION, window: EXTRA_WINDOW ? `Monitor ${EXTRA_WINDOW}` : "" }) }).catch(() => {});
}
setTimeout(pingServer, 3000);
setInterval(pingServer, 30000);
fetch("/api/me").then((r) => (r.ok ? boot() : showLogin())).catch(() => showLogin());
$(".top-user")?.addEventListener("click", () => openModule("conta"));
