"use strict";
// Dispositivos: lista de câmeras, busca na rede e cadastro com IP, usuário e senha separados.

// main/sub(canal, usuário, senha) montam o caminho RTSP de cada fabricante
const BRANDS = {
  auto: { name: "Detectar automaticamente (RTSP direto, sem ONVIF)", rtsp: true, channel: true },
  intelbras: { name: "Intelbras / Dahua / Imou / Amcrest", main: (ch) => `/cam/realmonitor?channel=${ch}&subtype=0`, sub: (ch) => `/cam/realmonitor?channel=${ch}&subtype=1`, channel: true },
  hikvision: { name: "Hikvision / Hilook", main: (ch) => `/Streaming/Channels/${ch}01`, sub: (ch) => `/Streaming/Channels/${ch}02`, channel: true },
  ezviz: { name: "Ezviz / Hikvision antiga", main: (ch) => `/h264/ch${ch}/main/av_stream`, sub: (ch) => `/h264/ch${ch}/sub/av_stream`, channel: true },
  uniview: { name: "Uniview", main: (ch) => `/unicast/c${ch}/s0/live`, sub: (ch) => `/unicast/c${ch}/s1/live`, channel: true },
  tapo: { name: "TP-Link Tapo / VIGI", main: () => "/stream1", sub: () => "/stream2" },
  reolink: { name: "Reolink", main: (ch) => `/h264Preview_0${ch}_main`, sub: (ch) => `/h264Preview_0${ch}_sub`, channel: true },
  xiongmai: { name: "Xiongmai / iCSee / XMEye", main: (ch, u, p) => `/user=${encodeURIComponent(u)}&password=${encodeURIComponent(p)}&channel=${ch}&stream=0.sdp`, sub: (ch, u, p) => `/user=${encodeURIComponent(u)}&password=${encodeURIComponent(p)}&channel=${ch}&stream=1.sdp`, channel: true },
  hisilicon: { name: "Genérica chinesa (Giga, Jortan, Tecvoz…: /11)", main: () => "/11", sub: () => "/12" },
  v380: { name: "V380 / Yoosee", main: () => "/onvif1", sub: () => "/onvif2" },
  hanwha: { name: "Hanwha / Samsung Wisenet", main: () => "/profile2/media.smp", sub: () => "/profile3/media.smp" },
  axis: { name: "Axis", main: () => "/axis-media/media.amp", sub: null },
  foscam: { name: "Foscam", main: () => "/videoMain", sub: () => "/videoSub" },
  vivotek: { name: "Vivotek", main: () => "/live.sdp", sub: () => "/live2.sdp" },
  milesight: { name: "Milesight", main: () => "/main", sub: () => "/sub" },
  bosch: { name: "Bosch", main: () => "/?inst=1", sub: () => "/?inst=2" },
  panasonic: { name: "Panasonic", main: () => "/MediaInput/h264/stream_1", sub: () => "/MediaInput/h264/stream_2" },
  onvif: { name: "Outra marca (detectar pelo ONVIF)", onvif: true },
  webcam: { name: "Webcam USB (ligada neste servidor)", webcam: true },
  manual: { name: "Endereço completo (avançado)", manual: true },
};

function parseRtsp(url) {
  const m = /^rtsp:\/\/(?:([^:@/]*)(?::([^@/]*))?@)?([^:/?#]+)(?::(\d+))?(\/.*)?$/i.exec(url || "");
  if (!m) return null;
  const dec = (s) => { try { return decodeURIComponent(s || ""); } catch { return s || ""; } };
  return { user: dec(m[1]), pass: dec(m[2]), ip: m[3], port: +(m[4] || 554), path: m[5] || "/" };
}

function buildRtsp(user, pass, ip, port, path) {
  const auth = user ? `${encodeURIComponent(user)}${pass ? ":" + encodeURIComponent(pass) : ""}@` : "";
  return `rtsp://${auth}${ip.trim()}:${port || 554}${path}`;
}

function detectBrand(url) {
  if (/^webcam:/i.test(url || "")) return { brand: "webcam" };
  const p = parseRtsp(url);
  if (!p) return { brand: "manual" };
  let m;
  if ((m = /^\/cam\/realmonitor\?channel=(\d+)&subtype=0$/i.exec(p.path))) return { brand: "intelbras", channel: +m[1], ...p };
  if ((m = /^\/Streaming\/Channels\/(\d+)01$/i.exec(p.path))) return { brand: "hikvision", channel: +m[1], ...p };
  if ((m = /^\/unicast\/c(\d+)\/s0\/live$/i.exec(p.path))) return { brand: "uniview", channel: +m[1], ...p };
  if (/^\/axis-media\/media\.amp$/i.test(p.path)) return { brand: "axis", channel: 1, ...p };
  // demais marcas: compara com o caminho que cada uma gera (canais 1 a 64)
  for (const [k, b] of Object.entries(BRANDS)) {
    if (!b.main) continue;
    for (let ch = 1; ch <= (b.channel ? 64 : 1); ch++) {
      if (b.main(ch, p.user, p.pass).toLowerCase() === p.path.toLowerCase()) return { brand: k, channel: ch, ...p };
    }
  }
  return { brand: "manual", ...p };
}

function maskUrl(url) {
  return (url || "").replace(/(rtsp:\/\/[^:@/]*:)([^@/]*)@/i, (_, a, b) => `${a}${"•".repeat(Math.min(8, b.length || 1))}@`);
}

routes["cameras"] = async () => {
  await loadCameras();
  const isAdmin = can("cameras.manage");
  const el = h(`<div>
    <div class="toolbar"><h2>Câmeras</h2>${isAdmin ? `<button id="find">Procurar câmeras na rede</button><button id="add-nvr">Adicionar DVR/NVR</button><button class="primary" id="add">Adicionar câmera</button>` : ""}</div>
    <div class="card table-wrap"><table><thead><tr><th>Nome</th><th>Grupo</th><th>IP / gravador</th><th>Situação</th><th>Resolução</th><th>Gravação</th><th>Analíticos</th><th></th></tr></thead><tbody id="tb"></tbody></table></div></div>`);
  page().append(el);
  if (!state.cameras.length) $("#tb", el).append(h(`<tr><td colspan="8" class="muted">Nenhuma câmera cadastrada. Use <strong>Procurar câmeras na rede</strong> ou <strong>Adicionar câmera</strong>.</td></tr>`));
  for (const c of state.cameras) {
    const s = c.status || {};
    const a = c.analytics;
    const feats = [a.zones?.length && "cerca", a.lines?.length && "linha", a.lpr?.enabled && "placas", a.face?.enabled && "rostos"].filter(Boolean);
    const tr = h(`<tr>
      <td>${esc(c.name)}</td>
      <td>${esc(c.group_name || "Grupo Padrão")}${c.sector || c.unit_name ? `<br><small class="muted">${esc([c.unit_name, c.sector, c.area].filter(Boolean).join(" › "))}</small>` : ""}</td>
      <td>${c.recorder ? `${esc(c.recorder.name)}<div class="muted" style="font-size:12px">canal ${c.channel}</div>` : esc(parseRtsp(c.main_url)?.ip || (/^webcam:/i.test(c.main_url || "") ? "Webcam USB" : "—"))}</td>
      <td>${!c.enabled && c.transferida_para ? `<span class="badge" title="A Central de Infraestrutura passou esta câmera para outro servidor${c.transferida_em ? " em " + new Date(c.transferida_em * 1000).toLocaleString(LOCALE) : ""}. As gravações anteriores continuam aqui.">transferida para ${esc(c.transferida_para)}</span>` : !c.enabled ? `<span class="badge">desativada</span>` : s.online ? (s.decoding ? `<span class="badge ok">online · ${s.fps} fps</span>` : s.direct_viewers ? `<span class="badge ok" title="Assistida pelo vídeo direto: o servidor só repassa o vídeo da câmera, sem decodificar">online · vídeo direto</span>` : `<span class="badge ok" title="Ninguém assistindo e analíticos desligados: o vídeo só é processado quando necessário">online · em espera</span>`) : `<span class="badge danger">sem sinal</span>`}
        ${s.live_error && !s.online ? `<div class="muted" style="font-size:12px">${esc(s.live_error)}</div>` : ""}
        ${s.live_note ? `<div class="muted" style="font-size:12px">${esc(s.live_note)}</div>` : ""}</td>
      <td>${s.resolution?.[0] ? s.resolution.join("×") : "—"}</td>
      <td>${c.record ? (s.recording ? `<span class="badge ok">gravando</span>` : `<span class="badge warn" title="${esc(s.record_error || "")}">parada</span>`) : "desligada"}</td>
      <td>${a.enabled ? esc(feats.join(", ") || "detecção") : "desligados"}</td>
      <td style="white-space:nowrap">${isAdmin ? `<button class="edit">Editar</button> <button class="danger del">Excluir</button>` : ""}</td></tr>`);
    $(".edit", tr)?.addEventListener("click", () => cameraForm(c));
    $(".del", tr)?.addEventListener("click", async () => {
      if (!await ask(`Excluir a câmera "${c.name}"? As gravações já feitas continuam no disco até a retenção apagá-las.`)) return;
      await api(`/api/cameras/${c.id}`, { method: "DELETE" }).catch(showError);
      route();
    });
    $("#tb", el).append(tr);
  }
  $("#add", el)?.addEventListener("click", () => cameraForm(null));
  $("#find", el)?.addEventListener("click", openDiscovery);
  $("#add-nvr", el)?.addEventListener("click", () => recorderWizard());
};

// ------------------------------------------------------------------ busca na rede
async function openDiscovery() {
  const body = openModal(`<h3>Procurar câmeras na rede</h3>
    <p class="muted" id="disc-status">Procurando câmeras na rede local… (pode levar até 20 segundos)</p>
    <div class="table-wrap"><table><thead><tr><th>IP</th><th>Fabricante / modelo</th><th>Encontrada por</th><th></th></tr></thead><tbody id="disc-tb"></tbody></table></div>
    <div class="toolbar" style="margin-top:12px"><button id="disc-again" disabled>Procurar de novo</button></div>
    <p class="muted" style="font-size:12px">Não encontrou a câmera? Confira se ela está ligada na mesma rede deste computador e, para identificá-la pelo nome, ative o ONVIF na câmera. Também dá para cadastrar pelo IP em <strong>Adicionar câmera</strong>.</p>`);
  const tb = $("#disc-tb", body), status = $("#disc-status", body), again = $("#disc-again", body);
  async function run() {
    again.disabled = true;
    tb.innerHTML = "";
    status.textContent = "Procurando câmeras na rede local… (pode levar até 20 segundos)";
    try {
      const r = await api("/api/discovery", { timeout: 120000 });
      status.textContent = `${r.devices.length} dispositivo(s) encontrado(s) em ${r.seconds} s. Redes verificadas: ${r.networks.join(", ") || "nenhuma"}.`;
      if (!r.devices.length) tb.append(h(`<tr><td colspan="4" class="muted">Nenhuma câmera encontrada.</td></tr>`));
      for (const d of r.devices) {
        const how = [d.onvif ? `ONVIF (porta ${d.onvif_port})` : "", ...(d.ports || []).map((p) => ({ 554: "RTSP 554", 80: "web 80", 37777: "porta 37777", 8000: "porta 8000" }[p] || p))].filter(Boolean).join(", ");
        const desc = [d.vendor, d.model, d.name && d.name !== d.model ? `“${d.name}”` : ""].filter(Boolean).join(" · ") || "Desconhecido";
        const tr = h(`<tr><td><strong>${esc(d.ip)}</strong></td><td>${esc(desc)}</td><td class="muted" style="font-size:12px">${esc(how)}</td>
          <td style="white-space:nowrap">${d.added ? `<span class="badge ok">já cadastrada</span> ` : ""}<button class="as-nvr" title="Adicionar todas as câmeras do gravador">Como DVR/NVR</button> <button class="primary">Adicionar</button></td></tr>`);
        $(".as-nvr", tr).addEventListener("click", () => recorderWizard({ host: d.ip, brand: d.brand === "intelbras" || d.brand === "hikvision" ? d.brand : "auto", http_port: d.onvif ? d.onvif_port : 80 }));
        $("button.primary", tr).addEventListener("click", () => cameraForm(null, {
          ip: d.ip, brand: BRANDS[d.brand] ? d.brand : "auto", onvif_port: d.onvif_port || 80,
          name: d.name || d.model || `Câmera ${d.ip}`,
        }));
        tb.append(tr);
      }
    } catch (e) {
      status.textContent = `Falha na busca: ${e.message}`;
    }
    again.disabled = false;
  }
  again.addEventListener("click", run);
  run();
}

// ------------------------------------------------------------------ cadastro
let cameraOrg = {};
async function cameraForm(c, prefill = {}) {
  cameraOrg = await api("/api/organization").catch(() => ({}));
  const det = c ? detectBrand(c.main_url) : { brand: prefill.brand || "auto", ip: prefill.ip || "", user: "admin", pass: "", port: 554, channel: 1 };
  const onvifPort = c?.onvif_port || prefill.onvif_port || 80;
  const brandOpts = Object.entries(BRANDS).map(([k, b]) => `<option value="${k}" ${k === det.brand ? "selected" : ""}>${esc(b.name)}</option>`).join("");
  const groups = [...new Set(state.cameras.map((x) => x.group_name || "Grupo Padrão"))];
  const body = openModal(`<h3>${c ? "Editar câmera" : "Nova câmera"}</h3>
    <form id="cf" class="stack" autocomplete="off">
      <label>Nome da câmera<input name="name" required value="${esc(c?.name || prefill.name || "")}" placeholder="Ex.: Portão de entrada"></label>
      <label>Fabricante<select name="brand">${brandOpts}</select></label>
      <div id="f-auto" class="stack">
        <div class="row">
          <label>IP da câmera (ou do DVR/NVR)<input name="ip" value="${esc(det.ip || "")}" placeholder="192.168.1.108" inputmode="decimal"></label>
          <label style="flex:0 0 120px">Porta RTSP<input name="port" type="number" min="1" max="65535" value="${det.port || 554}"></label>
        </div>
        <div class="row">
          <label>Usuário<input name="user" value="${esc(det.user ?? "admin")}" autocomplete="off"></label>
          <label>Senha<input name="pass" type="password" value="${esc(det.pass || "")}" autocomplete="new-password"></label>
          <label class="inline auto" style="align-self:end;padding-bottom:8px"><input type="checkbox" id="show-pass"> Mostrar</label>
        </div>
        <div class="row">
          <label id="f-channel">Canal (câmeras em DVR/NVR: 1, 2, 3…)<input name="channel" type="number" min="1" max="256" value="${det.channel || 1}"></label>
          <label>Porta HTTP/ONVIF (PTZ e detecção)<input name="onvif_port" type="number" min="1" max="65535" value="${onvifPort}"></label>
        </div>
        <label class="inline" id="f-usesub"><input type="checkbox" name="use_sub" ${!c || c.sub_url ? "checked" : ""}> Usar também o fluxo extra (secundário)</label>
        <div id="f-onvif" class="toolbar" style="margin:0"><button type="button" id="detect">Detectar endereço</button><span class="muted" id="detect-out" style="font-size:12px"></span></div>
        <div class="muted" style="font-size:12px">Endereço gerado: <code id="preview"></code></div>
        <div class="ok-note hidden" id="detect-note" style="font-size:12px"></div>
      </div>
      <div id="f-webcam" class="stack">
        <div class="row"><label>Webcam<select name="wc_device"></select></label>
          <label>Resolução<select name="wc_mode"></select></label></div>
        <div class="toolbar" style="margin:0"><button type="button" id="wc-find">Procurar de novo</button><span class="muted" id="wc-out" style="font-size:12px"></span></div>
        <p class="muted" style="font-size:12px;margin:0">A webcam precisa estar ligada no computador do servidor e fechada nos outros programas (Teams, Zoom, Câmera do Windows). Não grava som.</p>
      </div>
      <div id="f-manual" class="stack">
        <label>Endereço do fluxo principal (gravação): RTSP, HTTP ou arquivo<input name="main_url" value="${esc(c?.main_url || "")}" placeholder="rtsp://usuario:senha@192.168.1.10:554/..."></label>
        <label>Endereço do fluxo secundário (opcional)<input name="sub_url" value="${esc(c?.sub_url || "")}"></label>
      </div>
      <div class="row">
        <label>Ao vivo<select name="live_stream">
          <option value="auto">Automático: extra nos quadros pequenos, principal nos grandes</option>
          <option value="main">Sempre o fluxo principal (melhor qualidade)</option>
          <option value="sub">Sempre o fluxo extra (mais leve)</option></select></label>
        <label>Analíticos (IA)<select name="analytics_stream">
          <option value="sub">Fluxo extra (recomendado, mais leve)</option>
          <option value="main">Fluxo principal (mais detalhes, mais processamento)</option></select></label>
      </div>
      <div class="row">
        <label>Grupo (organiza a lista de câmeras)<input name="group_name" list="cam-groups" value="${esc(c?.group_name || "Grupo Padrão")}"></label>
        <label>Unidade<select name="unit_id"><option value="">—</option>${(cameraOrg.units || []).map((u) => `<option value="${u.id}" ${u.id === c?.unit_id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select></label>
      </div>
      <details ${c?.sector || c?.location ? "open" : ""}><summary>Localização e finalidade</summary><div class="stack" style="margin-top:8px">
        <div class="row"><label>Prédio<input name="building" list="org-b" value="${esc(c?.building || "")}"></label><label>Pavimento<input name="floor" list="org-f" value="${esc(c?.floor || "")}"></label>
          <label>Setor<input name="sector" list="org-s" value="${esc(c?.sector || "")}"></label><label>Área<input name="area" list="org-a" value="${esc(c?.area || "")}"></label></div>
        <div class="row"><label>Finalidade<input name="purpose" list="org-p" value="${esc(c?.purpose || "")}" placeholder="Ex.: controle de acesso de veículos"></label>
          <label>Endereço / referência<input name="location" value="${esc(c?.location || "")}"></label></div>
        <label>Observações<input name="notes" value="${esc(c?.notes || "")}"></label>
        ${["b:buildings", "f:floors", "s:sectors", "a:areas", "p:purposes"].map((x) => { const [k, n] = x.split(":"); return `<datalist id="org-${k}">${(cameraOrg[n] || []).map((v) => `<option value="${esc(v)}">`).join("")}</datalist>`; }).join("")}
      </div></details>
      <datalist id="cam-groups">${groups.map((g) => `<option value="${esc(g)}">`).join("")}</datalist>
      <div class="row">
        <label class="inline"><input type="checkbox" name="enabled" ${c?.enabled === 0 ? "" : "checked"}> Ativa</label>
        <label class="inline"><input type="checkbox" name="record" ${c?.record === 0 ? "" : "checked"}> Gravar continuamente</label>
      </div>
      <div class="toolbar" style="margin:0"><button type="button" id="probe">Testar conexão</button><span id="probe-out" class="muted" style="font-size:13px"></span></div>
      <div class="toolbar" style="margin:0"><button class="primary">Salvar</button></div>
    </form>`);
  const form = $("#cf", body);
  const f = (n) => form.elements[n];
  let detected = null; // endereços obtidos pela câmera (ONVIF ou detecção RTSP direta)
  let lastAuto = { main: "", sub: "" }; // último endereço montado (levado ao modo avançado)

  let webcams = null;  // webcams ligadas no servidor (consultadas ao escolher "Webcam USB")
  const webcamName = (u) => (u || "").split("?")[0];
  function webcamModes() {
    const d = webcams.find((x) => x.url === f("wc_device").value);
    const modes = d?.modes || [];
    f("wc_mode").innerHTML = `${modes.map((m) => `<option value="${esc(m.url)}">${esc(m.label)}</option>`).join("")}<option value="">Automática</option>`;
    const saved = modes.find((m) => m.url === c?.main_url);
    // 720p basta para a maioria; maior que isso pesa no processador
    const auto = c?.main_url === d?.url ? null : saved || modes.find((m) => m.height <= 720);
    f("wc_mode").value = auto ? auto.url : "";
  }
  async function findWebcams() {
    webcams = [];
    const out = $("#wc-out", body);
    out.textContent = "Procurando webcams…";
    try {
      const r = await api("/api/webcams");
      webcams = r.devices;
      const cur = /^webcam:/i.test(c?.main_url || "") ? webcamName(c.main_url) : "";
      if (cur && !webcams.some((d) => d.url === cur)) webcams.push({ url: cur, name: decodeURIComponent(cur.slice(7)), modes: [{ label: "Resolução atual", height: 720, url: c.main_url }] });
      f("wc_device").innerHTML = webcams.map((d) => `<option value="${esc(d.url)}">${esc(d.name)}</option>`).join("");
      if (cur) f("wc_device").value = cur;
      webcamModes();
      out.textContent = !r.supported ? "Webcam USB: disponível só no servidor instalado no Windows" : r.devices.length ? "" : "Nenhuma webcam encontrada neste servidor.";
    } catch (e) { out.textContent = `Falhou: ${e.message}`; }
  }
  $("#wc-find", body).addEventListener("click", findWebcams);
  f("wc_device").addEventListener("change", webcamModes);

  function urls() {
    const brand = f("brand").value;
    const b = BRANDS[brand];
    if (b.webcam) return { main: f("wc_mode").value || f("wc_device").value, sub: "" };
    if (b.manual) return { main: f("main_url").value.trim(), sub: f("sub_url").value.trim() };
    if (b.onvif || b.rtsp) return detected ? { main: detected.main, sub: f("use_sub").checked ? detected.sub : "" } : { main: "", sub: "" };
    const ip = f("ip").value.trim();
    if (!ip) return { main: "", sub: "" };
    const ch = Math.max(1, +f("channel").value || 1);
    const user = f("user").value.trim(), pass = f("pass").value;
    const main = buildRtsp(user, pass, ip, +f("port").value || 554, b.main(ch, user, pass));
    const sub = b.sub && f("use_sub").checked ? buildRtsp(user, pass, ip, +f("port").value || 554, b.sub(ch, user, pass)) : "";
    return { main, sub };
  }
  function refresh() {
    const b = BRANDS[f("brand").value];
    $("#f-auto", body).classList.toggle("hidden", !!b.manual || !!b.webcam);
    $("#f-webcam", body).classList.toggle("hidden", !b.webcam);
    if (b.webcam && !webcams) findWebcams();
    $("#f-manual", body).classList.toggle("hidden", !b.manual);
    $("#f-channel", body).classList.toggle("hidden", !b.channel);
    $("#f-onvif", body).classList.toggle("hidden", !b.onvif && !b.rtsp);
    $("#detect", body).textContent = b.onvif ? "Detectar endereço pela câmera (ONVIF)" : "Detectar endereço automaticamente";
    $("#f-usesub", body).classList.toggle("hidden", !b.onvif && !b.rtsp && !b.sub);
    const u = urls();
    if (!b.manual && !b.webcam && u.main) lastAuto = u;
    $("#preview", body).textContent = (b.onvif || b.rtsp) && !detected ? (f("ip").value.trim() ? "clique em Detectar endereço (ou só em Salvar)" : "preencha o IP") : maskUrl(u.main) || "preencha o IP";
  }
  form.addEventListener("input", (e) => {
    // na detecção automática o endereço leva IP, porta, canal, usuário e senha: mudou algum, detecta de novo
    if (BRANDS[f("brand").value].rtsp && detected && ["ip", "port", "channel", "user", "pass"].includes(e.target.name)) {
      detected = null;
      $("#detect-out", body).textContent = "";
    }
    refresh();
  });
  form.addEventListener("change", (e) => {
    if (e.target.name === "brand") {
      // ao passar para o modo avançado, leva o endereço montado até agora
      if (BRANDS[e.target.value].manual && !f("main_url").value && lastAuto.main) {
        f("main_url").value = lastAuto.main;
        f("sub_url").value = lastAuto.sub || "";
      }
      detected = null;
      $("#detect-out", body).textContent = "";
      $("#detect-note", body).classList.add("hidden");
    }
    refresh();
  });
  $("#show-pass", body).addEventListener("change", (e) => (f("pass").type = e.target.checked ? "text" : "password"));

  async function detect() {
    const out = $("#detect-out", body);
    if (!f("ip").value.trim()) { out.textContent = "Informe o IP primeiro."; return false; }
    if (BRANDS[f("brand").value].rtsp) return detectRtsp(out);
    out.textContent = "Consultando a câmera…";
    try {
      const list = await api("/api/discovery/streams", { method: "POST", body: { ip: f("ip").value.trim(), onvif_port: +f("onvif_port").value || 80, username: f("user").value.trim(), password: f("pass").value, camera_id: c?.id || null } });
      detected = { main: list[0].url, sub: list[1]?.url || "" };
      out.textContent = `Encontrado: principal ${list[0].width}×${list[0].height}${list[1] ? `, secundário ${list[1].width}×${list[1].height}` : ""}.`;
      refresh();
      return true;
    } catch (e) {
      out.textContent = `Falhou: ${e.message}`;
      return false;
    }
  }
  // Sem ONVIF: testa direto na porta RTSP os caminhos de vários fabricantes
  async function detectRtsp(out) {
    out.textContent = "Procurando o endereço do vídeo na câmera… (até 1 minuto)";
    $("#detect", body).disabled = true;
    try {
      const r = await api("/api/discovery/rtsp", { method: "POST", body: { ip: f("ip").value.trim(), port: +f("port").value || 554, username: f("user").value.trim(), password: f("pass").value, channel: +f("channel").value || 1, camera_id: c?.id || null } });
      const res = (i) => (i?.width ? ` ${i.width}×${i.height}` : "") + (i?.codec ? ` ${i.codec.toUpperCase()}` : "");
      const msg = `Encontrado: ${r.brand_name}. Principal${res(r.main)}${r.sub_url ? `, extra${res(r.sub)}` : ", sem fluxo extra"}.`;
      if (BRANDS[r.brand] && !BRANDS[r.brand].rtsp) {
        // marca conhecida: passa a montar o endereço por ela (editar IP/senha depois continua funcionando)
        f("brand").value = r.brand;
        detected = null;
        if (!r.sub_url) f("use_sub").checked = false;
      } else {
        detected = { main: r.main_url, sub: r.sub_url || "" };
      }
      refresh();
      out.textContent = "";
      const note = $("#detect-note", body);
      note.textContent = `✓ ${msg}`;
      note.classList.remove("hidden");
      return true;
    } catch (e) {
      out.textContent = `Falhou: ${e.message}`;
      return false;
    } finally {
      $("#detect", body).disabled = false;
    }
  }
  $("#detect", body).addEventListener("click", detect);

  $("#probe", body).addEventListener("click", async () => {
    const out = $("#probe-out", body);
    const bb = BRANDS[f("brand").value];
    if ((bb.onvif || bb.rtsp) && !detected && !(await detect())) { out.textContent = "Não foi possível detectar o endereço (veja acima)."; return; }
    const u = urls();
    if (!u.main) { out.textContent = bb.webcam ? "Escolha a webcam na lista" : "Preencha o IP (ou o endereço)."; return; }
    out.textContent = "Testando…";
    const test = async (label, url) => {
      if (!url) return "";
      try {
        const r = await api("/api/cameras/probe", { method: "POST", body: { url, camera_id: c?.id || null } });
        if (!r.ok) return `${label}: falhou (${r.error})`;
        const v = r.streams.find((s) => s.codec_type === "video");
        const warn = v && /hevc|h265/i.test(v.codec_name) ? " (H.265: a reprodução de gravações no navegador pode falhar; prefira H.264)" : "";
        return `${label}: OK, ${v ? `${v.codec_name} ${v.width}×${v.height}` : "sem vídeo"}${warn}`;
      } catch (e) { return `${label}: ${e.message}`; }
    };
    const res = [await test("Principal", u.main), await test("Secundário", u.sub)];
    out.innerHTML = res.filter(Boolean).map(esc).join("<br>");
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = BRANDS[f("brand").value];
    if (b.onvif && !detected && !(await detect())) { showError(new Error("Não foi possível obter o endereço pela câmera (ONVIF). Confira IP, usuário, senha e porta ONVIF, ou use o modo avançado.")); return; }
    if (b.rtsp && !detected && !(await detect())) { showError(new Error($("#detect-out", body).textContent.replace(/^Falhou: /, "") || "Não foi possível detectar o endereço.")); return; }
    const u = urls();
    if (!u.main) { showError(new Error(b.webcam ? "Escolha a webcam na lista" : b.manual ? "Informe o endereço do fluxo principal." : "Informe o IP da câmera.")); return; }
    const payload = {
      name: f("name").value.trim(), main_url: u.main, sub_url: u.sub || null,
      enabled: f("enabled").checked, record: f("record").checked,
      group_name: f("group_name").value.trim() || "Grupo Padrão", onvif_port: +f("onvif_port").value || 80,
      live_stream: f("live_stream").value, analytics_stream: f("analytics_stream").value,
      unit_id: +f("unit_id").value || null, building: f("building").value.trim(), floor: f("floor").value.trim(),
      sector: f("sector").value.trim(), area: f("area").value.trim(), purpose: f("purpose").value.trim(),
      location: f("location").value.trim(), notes: f("notes").value.trim(),
    };
    try {
      await api(c ? `/api/cameras/${c.id}` : "/api/cameras", { method: c ? "PUT" : "POST", body: payload });
      closeModal();
      toast("Câmera salva");
      if (state.active?.name === "cameras") route(); else openModule("cameras", new URLSearchParams(), true);
    } catch (err) { showError(err); }
  });
  f("live_stream").value = c?.live_stream || "auto";
  f("analytics_stream").value = c?.analytics_stream || "sub";
  refresh();
  f("name").focus();
}

// ------------------------------------------------------------------ DVR/NVR: adiciona todas as câmeras de uma vez
function recorderWizard(prefill = {}) {
  const body = openModal(`<h3>Adicionar DVR/NVR</h3>
    <p class="muted" style="margin-top:0">O Vision IA lê os canais do gravador com os nomes cadastrados nele e adiciona as câmeras de uma vez.</p>
    <form id="rf" class="stack" autocomplete="off">
      <label>Fabricante<select name="brand">
        <option value="auto">Detectar automaticamente</option>
        <option value="intelbras">Intelbras / Dahua (NVD, MHDX, NVR, XVR)</option>
        <option value="hikvision">Hikvision</option>
        <option value="onvif">Outra marca (ONVIF)</option></select></label>
      <div class="row">
        <label>IP do gravador<input name="host" required value="${esc(prefill.host || "")}" placeholder="192.168.1.100" inputmode="decimal"></label>
        <label style="flex:0 0 110px">Porta HTTP<input name="http_port" type="number" min="1" max="65535" value="${prefill.http_port || 80}"></label>
        <label style="flex:0 0 110px">Porta RTSP<input name="rtsp_port" type="number" min="1" max="65535" value="554"></label>
      </div>
      <div class="row">
        <label>Usuário<input name="username" value="admin" autocomplete="off"></label>
        <label>Senha<input name="password" type="password" autocomplete="new-password"></label>
      </div>
      <div class="toolbar" style="margin:0"><button class="primary" id="scan">Ler canais do gravador</button><span class="muted" id="scan-out"></span></div>
    </form>
    <div id="step2" class="stack hidden" style="margin-top:14px"></div>`);
  const form = $("#rf", body);
  if (prefill.brand) form.elements.brand.value = prefill.brand;
  const conn = () => ({
    brand: form.elements.brand.value, host: form.elements.host.value.trim(),
    http_port: +form.elements.http_port.value || 80, rtsp_port: +form.elements.rtsp_port.value || 554,
    username: form.elements.username.value.trim(), password: form.elements.password.value,
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = $("#scan-out", body);
    out.textContent = "Lendo os canais…";
    $("#scan", body).disabled = true;
    try {
      const info = await api("/api/recorders/scan", { method: "POST", body: conn() });
      out.textContent = "";
      showChannels(info);
    } catch (err) {
      out.textContent = `Falhou: ${err.message}`;
    } finally {
      $("#scan", body).disabled = false;
    }
  });

  function showChannels(info) {
    const st = $("#step2", body);
    st.classList.remove("hidden");
    const brandName = { intelbras: "Intelbras / Dahua", hikvision: "Hikvision", onvif: "ONVIF" }[info.brand] || info.brand;
    const defName = info.model ? `${info.model} (${conn().host})` : `Gravador ${conn().host}`;
    st.innerHTML = `<div class="badge ok" style="justify-self:start">${esc(brandName)}${info.model ? " · " + esc(info.model) : ""} · ${info.channels.length} canais</div>
      <div class="row">
        <label>Nome do gravador<input id="r-name" value="${esc(defName)}"></label>
        <label>Grupo das câmeras<input id="r-group" placeholder="igual ao nome do gravador"></label>
      </div>
      <div class="toolbar" style="margin:0"><label class="inline"><input type="checkbox" id="r-all" checked> Marcar todos</label>
        <span class="muted" id="probe-st" style="font-size:12px">Verificando quais canais têm câmera…</span></div>
      <div class="table-wrap" style="max-height:340px;overflow:auto"><table class="ch-table"><thead><tr><th></th><th>Canal</th><th>Nome (pode alterar)</th><th>Situação</th></tr></thead><tbody></tbody></table></div>
      <label class="inline"><input type="checkbox" id="r-record"> Gravar também no Vision IA (o DVR/NVR já grava; marque para ter uma cópia neste computador)</label>
      <p class="muted" style="margin:0;font-size:12px">${["intelbras", "hikvision"].includes(info.brand) ? "As gravações do aparelho poderão ser assistidas em Reprodução." : "Para esta marca, as gravações do aparelho não podem ser assistidas pelo Vision IA (só ao vivo)."}</p>
      <div class="toolbar" style="margin:0"><button class="primary" id="r-save">Adicionar câmeras</button></div>`;
    const tb = $("tbody", st);
    info.channels.forEach((c, i) => {
      tb.append(h(`<tr data-i="${i}"><td><input type="checkbox" checked aria-label="Adicionar canal ${c.channel}"></td><td>${c.channel}</td>
        <td><input type="text" value="${esc(c.name)}" aria-label="Nome do canal ${c.channel}"></td><td class="muted ch-st" style="font-size:12px">verificando…</td></tr>`));
    });
    const rows = () => $$("tr[data-i]", tb);
    const updateCount = () => { $("#r-save", st).textContent = `Adicionar ${rows().filter((r) => $("input[type=checkbox]", r).checked).length} câmera(s)`; };
    tb.addEventListener("change", updateCount);
    $("#r-all", st).addEventListener("change", (e) => { rows().forEach((r) => ($("input[type=checkbox]", r).checked = e.target.checked)); updateCount(); });
    updateCount();

    // Testa os canais (fluxo secundário, mais leve) para saber quais têm câmera ligada
    api("/api/recorders/probe", { method: "POST", body: { urls: info.channels.map((c) => c.sub_url || c.main_url) } }).then((res) => {
      let withVideo = 0;
      res.forEach((r, i) => {
        const row = rows()[i];
        if (!row) return;
        $(".ch-st", row).innerHTML = r.ok ? `<span class="badge ok">com vídeo</span> ${esc(r.codec_name || "")} ${r.width || ""}×${r.height || ""}` : `<span class="badge">sem câmera</span> <span title="${esc(r.error || "")}">${esc((r.error || "").slice(0, 40))}</span>`;
        if (r.ok) withVideo++;
      });
      if (withVideo) {
        rows().forEach((row, i) => ($("input[type=checkbox]", row).checked = !!res[i]?.ok));
        $("#probe-st", st).textContent = `${withVideo} de ${res.length} canais com câmera ligada (marcados).`;
      } else {
        $("#probe-st", st).textContent = "Não foi possível abrir o vídeo dos canais (confira a porta RTSP). Todos continuam marcados.";
      }
      updateCount();
    }).catch(() => { $("#probe-st", st).textContent = "Não foi possível verificar os canais."; });

    $("#r-save", st).addEventListener("click", async () => {
      const chosen = rows().filter((r) => $("input[type=checkbox]", r).checked).map((r) => {
        const c = info.channels[+r.dataset.i];
        return { ...c, name: $("input[type=text]", r).value.trim() || `Canal ${c.channel}` };
      });
      if (!chosen.length) { toast("Marque pelo menos um canal"); return; }
      const name = $("#r-name", st).value.trim() || defName;
      try {
        const r = await api("/api/recorders", { method: "POST", body: {
          ...conn(), brand: info.brand, name, model: info.model || "", group_name: $("#r-group", st).value.trim() || name,
          record: $("#r-record", st).checked, channels: chosen } });
        closeModal();
        toast(`${r.cameras} câmera(s) adicionada(s) de ${name}`);
        if (state.active?.name === "cameras") route(); else openModule("cameras", new URLSearchParams(), true);
      } catch (err) { showError(err); }
    });
  }
}
