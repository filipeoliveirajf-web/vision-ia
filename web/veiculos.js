"use strict";
// Vision Vehicle Intelligence: identificação visual de veículos (cliente: operador; servidor: administração).
// Regras de exibição: atributo de alta confiança aparece normalmente; de média, como "provável"; de baixa,
// como "não identificado". A pontuação é do modelo (não é probabilidade calibrada) e a origem é sempre mostrada.

const VV_COLOR_HEX = { branco: "#f3f4f6", preto: "#15181d", prata: "#b9bec6", cinza: "#6b7280", vermelho: "#d63a3a", azul: "#2f6fe0", verde: "#2f9e57", amarelo: "#f2c230", marrom: "#7a4a2a", bege: "#d8c3a0", laranja: "#ef7d22", outras: "linear-gradient(135deg,#d63a3a,#2f6fe0,#2f9e57)" };
const VV_CAT = { carro: "Carro", moto: "Moto", onibus: "Ônibus", caminhao: "Caminhão" };
const VV_TIER = { alta: "Alta", media: "Média", baixa: "Baixa" };
const VV_MATCH = {
  compativel: ["ok", "Compatível com o cadastro"],
  divergente: ["warn", "Conferir: diferente do cadastro"],
  inconclusivo: ["", "Cadastro sem dado comparável"],
  sem_cadastro: ["", "Sem cadastro"],
};
const vvPct = (v) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const vvSwatch = (c) => (c ? `<i class="vv-sw" style="background:${VV_COLOR_HEX[c] || "#888"}" title="${esc(c)}"></i>` : "");
const vvCap = (t) => (t ? t.charAt(0).toUpperCase() + t.slice(1) : "");

// Texto de um atributo conforme a camada de confiança
function vvAttr(a, none = "não identificado") {
  if (!a || !a.value) return `<span class="muted">${none}</span>`;
  if (a.tier === "media") return `<span class="vv-prob" title="Identificação provável (confiança média)">${esc(a.value)} <small>provável</small></span>`;
  return esc(a.value);
}
function vvTitle(s) {
  const make = s.make?.value, model = s.model?.value;
  if (!make && !model) return `<span class="muted">Marca e modelo não identificados</span>`;
  const t = [make, model].filter(Boolean).join(" ");
  const prob = (s.model?.value ? s.model.tier : s.make.tier) === "media";
  return prob ? `<span class="vv-prob">${esc(t)} <small>provável</small></span>` : esc(t);
}
const vvImg = (s, kind = "crop") => `/api/veiculos/${s.id}/imagem?tipo=${kind}`;

// ------------------------------------------------------------------ tela do operador
routes["veiculos"] = async () => {
  const filters = await api("/api/veiculos/filtros");
  const sum = await api("/api/veiculos/resumo?hours=24");
  const cfg = can("settings.manage") ? await api("/api/veiculos-admin/status").catch(() => null) : null;
  const el = h(`<div class="stack" style="max-width:1500px">
    <div class="vv-kpis" id="vv-kpis"></div>
    <div id="vv-banner"></div>
    <div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="car"></span>Veículos identificados</h3>
      <div style="margin-left:auto;display:flex;gap:8px">${can("settings.manage") ? `<button id="vv-admin">Administração</button>` : ""}<button id="vv-clear">Limpar filtros</button></div></div>
      <form id="vv-f" class="vv-filters">
        <label>Placa<input name="plate" placeholder="ABC1D23" maxlength="8" autocomplete="off"></label>
        <label>Marca<select name="make"><option value="">Todas</option>${filters.makes.map((m) => `<option>${esc(m)}</option>`).join("")}</select></label>
        <label>Modelo<select name="model"><option value="">Todos</option>${[...new Set(filters.models.map((m) => m.model))].map((m) => `<option>${esc(m)}</option>`).join("")}</select></label>
        <label>Cor<select name="color"><option value="">Todas</option>${filters.colors.map((c) => `<option value="${c}">${esc(vvCap(c))}</option>`).join("")}</select></label>
        <label>Categoria<select name="category"><option value="">Todas</option>${Object.entries(filters.categories).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label>
        <label>Câmera<select name="camera_id"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
        <label>Período<select name="period"><option value="1">Últimas 24 h</option><option value="0.25">Últimas 6 h</option><option value="7">7 dias</option><option value="30">30 dias</option><option value="">Tudo</option></select></label>
        <label>Cadastro<select name="match"><option value="">Qualquer</option><option value="divergente">Conferir (diferente)</option><option value="compativel">Compatível</option><option value="sem_cadastro">Sem cadastro</option></select></label>
      </form>
      <div id="vv-list" class="vv-grid"></div>
      <div class="vv-more"><span id="vv-count" class="muted"></span><button id="vv-next" hidden>Carregar mais</button></div></div>
    <p class="muted vv-note">A identificação visual é uma estimativa por imagem: use <b>Confirmar</b> ou <b>Corrigir</b> para registrar o que você viu. Pontuações são do modelo e não são probabilidades calibradas. Diferença com o cadastro pede conferência humana: não indica fraude.</p>
  </div>`);
  page().append(el);
  paintIcons(el);

  const kp = (label, value, tone = "") => `<div class="vv-kpi ${tone}"><b>${esc(String(value))}</b><span>${esc(label)}</span></div>`;
  $("#vv-kpis", el).innerHTML = kp("Veículos nas últimas 24 h", sum.total) + kp("Com marca/modelo identificados", sum.identified) +
    kp("Para conferir (diferem do cadastro)", sum.divergences, sum.divergences ? "warn" : "") +
    kp("Cores mais vistas", Object.entries(sum.by_color).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([c, n]) => `${vvCap(c)} (${n})`).join(", ") || "—");
  const banner = $("#vv-banner", el);
  if (cfg && !cfg.models.vmmr_ready) {
    banner.innerHTML = `<div class="notice">Sem modelo de marca/modelo instalado: o sistema identifica <b>cor</b> e <b>categoria</b>; marca e modelo aparecem como "não identificados" até um modelo ser instalado em Administração.</div>`;
  } else if (cfg && !cfg.enabled) {
    banner.innerHTML = `<div class="notice">O reconhecimento visual está desligado. Ative em Administração.</div>`;
  }

  const f = $("#vv-f", el);
  let offset = 0, loading = false, total = 0;
  const query = () => {
    const q = new URLSearchParams({ limit: "60", offset: String(offset) });
    for (const [k, v] of new FormData(f)) if (v && k !== "period") q.set(k, v);
    const days = f.period.value;
    if (days) q.set("since", String(Date.now() / 1000 - Number(days) * 86400));
    return q;
  };
  const card = (s) => {
    const m = VV_MATCH[s.match_status];
    const c = h(`<article class="vv-card" tabindex="0" data-id="${s.id}">
      <div class="vv-thumb">${s.has_crop ? `<img loading="lazy" src="${vvImg(s)}" alt="">` : `<span class="muted">sem imagem</span>`}
        ${s.plate ? `<span class="vv-plate">${esc(s.plate)}</span>` : ""}
        ${s.review !== "pendente" ? `<span class="vv-rev ${s.review}">${esc({ confirmado: "conferido", corrigido: "corrigido", descartado: "descartado" }[s.review] || "")}</span>` : ""}</div>
      <div class="vv-body"><b class="vv-name">${vvTitle(s)}${s.generation?.value && s.generation.tier === "alta" ? ` <small>${esc(s.generation.value)}</small>` : ""}</b>
        <div class="vv-attrs">${vvSwatch(s.color.value)}${s.color.value ? esc(vvCap(s.color.value)) : "cor n/d"}${s.low_light ? ' <small class="muted">(pouca luz)</small>' : ""} · ${esc(VV_CAT[s.category.value] || "—")}</div>
        <div class="vv-meta"><span>${esc(camName(s.camera_id))}</span><time>${fmtTime(s.ts_last)}</time></div>
        ${m && s.match_status !== "sem_cadastro" ? `<span class="badge ${m[0]}">${esc(m[1])}</span>` : ""}
      </div></article>`);
    const open = () => vvDetail(s.id, () => load(true));
    c.addEventListener("click", open);
    c.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
    return c;
  };
  async function load(reset) {
    if (loading) return;
    loading = true;
    if (reset) { offset = 0; $("#vv-list", el).innerHTML = ""; }
    try {
      const r = await api("/api/veiculos?" + query());
      total = r.total;
      const box = $("#vv-list", el);
      if (!r.items.length && reset) box.innerHTML = `<div class="empty">Nenhum veículo encontrado com estes filtros.</div>`;
      r.items.forEach((s) => box.append(card(s)));
      offset += r.items.length;
      $("#vv-count", el).textContent = `${Math.min(offset, total)} de ${total}`;
      $("#vv-next", el).hidden = offset >= total;
    } catch (e) { showError(e); }
    loading = false;
  }
  let t;
  const later = () => { clearTimeout(t); t = setTimeout(() => load(true), 350); };
  f.addEventListener("input", later);
  f.addEventListener("submit", (e) => e.preventDefault());
  $("#vv-next", el).addEventListener("click", () => load(false));
  $("#vv-clear", el).addEventListener("click", () => { f.reset(); load(true); });
  $("#vv-admin", el)?.addEventListener("click", () => openModule("veiculos_admin"));
  const refresh = throttled(() => (offset > 60 || offscreen(el) ? null : load(true)), 3000);
  const onVeh = () => refresh();
  document.addEventListener("vms-vehicle", onVeh);
  await load(true);
  return () => { refresh.cancel(); document.removeEventListener("vms-vehicle", onVeh); clearTimeout(t); };
};

// ------------------------------------------------------------------ detalhe do veículo
async function vvDetail(id, changed) {
  let d;
  try { d = await api(`/api/veiculos/${id}`); } catch (e) { return showError(e); }
  const canReview = can("vehicles.review"), canReid = can("vehicles.reid");
  const row = (label, a, extra = "") => `<tr><th>${label}</th><td>${vvAttr(a)}${extra}</td><td>${a?.value ? vvPct(a.conf) : "—"}</td>
    <td>${a?.value ? `<span class="badge ${a.tier === "alta" ? "ok" : a.tier === "media" ? "warn" : ""}">${VV_TIER[a.tier] || "—"}</span>` : ""}</td>
    <td><small class="muted">${esc(vvSource(d.sources, label))}</small></td></tr>`;
  const reg = d.registry, det = d.match_detail;
  const m = VV_MATCH[d.match_status];
  const body = openModal(`<div class="vv-det">
    <div class="vv-det-img"><div class="vv-tabs"><button data-k="frame" ${d.has_frame ? "" : "disabled"}>Cena</button><button data-k="crop" class="on">Recorte</button></div>
      <img id="vv-big" alt="" src="${d.has_crop ? vvImg(d, "crop") : ""}"></div>
    <div class="vv-det-info">
      <h3>${vvTitle(d)}${d.generation?.value && d.generation.tier === "alta" ? ` <small>${esc(d.generation.value)}</small>` : ""}</h3>
      <div class="vv-line">${d.plate ? `<span class="vv-plate big">${esc(d.plate)}</span> <small class="muted">leitura ${vvPct(d.plate_conf)}</small>` : '<span class="muted">Placa não lida</span>'}
        ${m ? `<span class="badge ${m[0]}">${esc(m[1])}</span>` : ""}</div>
      <div class="muted">${esc(d.camera_name || camName(d.camera_id))} · ${fmtTime(d.ts_first)}${d.ts_last - d.ts_first > 2 ? ` a ${new Date(d.ts_last * 1000).toLocaleTimeString("pt-BR")}` : ""}</div>
      <table class="data vv-attr-table"><thead><tr><th></th><th>Resultado</th><th>Pontuação</th><th>Confiança</th><th>Origem</th></tr></thead><tbody>
        ${row("Marca", d.make)}${row("Modelo", d.model)}${row("Geração", d.generation)}
        ${row("Cor", d.color, d.low_light ? ' <small class="muted">(pouca luz: menos confiável)</small>' : "")}${row("Categoria", { ...d.category, value: VV_CAT[d.category.value] || d.category.value })}
      </tbody></table>
      <small class="muted">${d.vmmr === "sem_modelo" ? "Nenhum modelo de marca/modelo estava ativo nesta análise." : `Modelo: ${esc(d.model_version)}`} · pontuação do modelo, não probabilidade calibrada · qualidade do quadro ${vvPct(d.quality)}</small>
      ${reg ? `<h4>Cadastro × imagem <small class="muted">(origem: ${reg.source === "api_externa" ? "consulta externa" : "cadastro local"})</small></h4>
        ${det && Object.keys(det.fields).length ? `<table class="data"><thead><tr><th></th><th>Cadastro</th><th>Imagem</th><th></th></tr></thead><tbody>${Object.entries(det.fields).map(([k, v]) => `<tr><th>${esc(vvCap(k))}</th><td>${esc(v.cadastro)}</td><td>${esc(v.visual)}</td><td><span class="badge ${v.resultado === "divergente" ? "warn" : v.resultado === "inconclusivo" ? "" : "ok"}">${esc({ compativel: "compatível", proximo: "próximo", divergente: "diferente: conferir", inconclusivo: "inconclusivo" }[v.resultado])}</span></td></tr>`).join("")}</tbody></table>` : `<p class="muted">O cadastro não tem dado comparável com a imagem.</p>`}
        ${d.match_status === "divergente" ? `<p class="notice">A imagem difere do cadastro. Isso <b>não</b> indica fraude por si só: confira o veículo (troca de cor, cadastro desatualizado, leitura de placa ou erro da IA).</p>` : ""}` : ""}
      ${d.review !== "pendente" ? `<p class="muted">Conferido por ${esc(d.review_by || "")} em ${d.review_ts ? fmtTime(d.review_ts) : ""}: <b>${esc(d.review)}</b>${d.correction ? ` — ${esc(Object.entries(d.correction).map(([k, v]) => `${k}: ${v}`).join("; "))}` : ""}</p>` : ""}
      <div class="vv-actions">
        ${canReview ? `<button class="primary" data-a="ok">Confirmar</button><button data-a="fix">Corrigir</button><button data-a="no">Descartar</button>` : ""}
        ${canReid ? `<button data-a="same">Buscar em outras câmeras</button>` : ""}
        <button data-a="rec">▶ Gravação</button>
      </div>
      <div id="vv-sub"></div>
      ${d.history.length ? `<h4>Outras passagens desta placa</h4><div class="vv-hist">${d.history.map((x) => `<button class="vv-h" data-id="${x.id}">${x.has_crop ? `<img loading="lazy" src="${vvImg(x)}" alt="">` : ""}<span>${esc(camName(x.camera_id))}<br><small>${fmtTime(x.ts_last)}</small></span></button>`).join("")}</div>` : ""}
    </div></div>`);
  const big = $("#vv-big", body);
  $$(".vv-tabs button", body).forEach((b) => b.addEventListener("click", () => { $$(".vv-tabs button", body).forEach((x) => x.classList.toggle("on", x === b)); big.src = vvImg(d, b.dataset.k); }));
  $$(".vv-h", body).forEach((b) => b.addEventListener("click", () => { closeModal(); vvDetail(Number(b.dataset.id), changed); }));
  $("[data-a=rec]", body).addEventListener("click", () => { closeModal(); location.hash = `#/gravacoes?camera=${d.camera_id}&date=${dayStr(new Date(d.ts_first * 1000))}&ts=${Math.floor(d.ts_first) - 10}`; });
  const review = async (payload) => {
    try { await api(`/api/veiculos/${id}/revisao`, { method: "POST", body: payload }); toast("Registrado"); closeModal(); changed?.(); } catch (e) { showError(e); }
  };
  $("[data-a=ok]", body)?.addEventListener("click", () => review({ action: "confirmar" }));
  $("[data-a=no]", body)?.addEventListener("click", () => review({ action: "descartar" }));
  $("[data-a=fix]", body)?.addEventListener("click", () => {
    const sub = $("#vv-sub", body);
    sub.innerHTML = `<form class="vv-fix stack"><h4>O que estava errado?</h4><div class="row">
      <label>Marca<input name="make" maxlength="60" value="${esc(d.make?.value || "")}"></label><label>Modelo<input name="model" maxlength="60" value="${esc(d.model?.value || "")}"></label>
      <label>Geração<input name="generation" maxlength="40"></label>
      <label>Cor<select name="color"><option value="">(sem mudança)</option>${Object.keys(VV_COLOR_HEX).map((c) => `<option value="${c}">${esc(vvCap(c))}</option>`).join("")}</select></label></div>
      <label>Observação<input name="note" maxlength="300"></label><button class="primary">Salvar correção</button></form>`;
    $("form", sub).addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target;
      review({ action: "corrigir", make: f.make.value.trim(), model: f.model.value.trim(), generation: f.generation.value.trim(), color: f.color.value, note: f.note.value.trim() });
    });
  });
  $("[data-a=same]", body)?.addEventListener("click", async () => {
    const sub = $("#vv-sub", body);
    sub.innerHTML = `<p class="muted">Procurando…</p>`;
    try {
      const r = await api(`/api/veiculos/${id}/semelhantes?hours=24`);
      sub.innerHTML = `<h4>Possíveis passagens em outras câmeras</h4><p class="notice">${esc(r.notice)}</p>` + (r.items.length
        ? `<div class="vv-hist">${r.items.map((x) => `<button class="vv-h" data-id="${x.id}">${x.has_crop ? `<img loading="lazy" src="${vvImg(x)}" alt="">` : ""}<span>${esc(camName(x.camera_id))}<br><small>${fmtTime(x.ts_last)}</small><br><span class="badge ${x.level === "provavel" ? "ok" : ""}">${x.level === "provavel" ? "correspondência provável" : "possível"} · ${Math.round(x.similarity * 100)}%</span></span></button>`).join("")}</div>`
        : `<div class="empty">Nenhuma passagem semelhante encontrada nas últimas 24 h.</div>`);
      $$(".vv-h", sub).forEach((b) => b.addEventListener("click", () => { closeModal(); vvDetail(Number(b.dataset.id), changed); }));
    } catch (e) { sub.innerHTML = ""; showError(e); }
  });
}
function vvSource(src, label) {
  const k = { Marca: "make", Modelo: "model", Geração: "generation", Cor: "cor", Categoria: "categoria" }[label];
  const v = src?.[k] || "";
  if (v.startsWith("modelo_ia:")) return `IA (${v.slice(10)})`;
  return { analise_de_pixels: "análise da carroceria", detector_yolox: "detector de objetos", ocr_lpr: "leitura de placa" }[v] || "—";
}

// ------------------------------------------------------------------ administração (servidor)
routes["veiculos_admin"] = async () => {
  const [stat, conf, mods] = await Promise.all([api("/api/veiculos-admin/status"), api("/api/veiculos-admin/config"), api("/api/veiculos-admin/modelos")]);
  const c = conf.config, api_ = c.registry_api;
  const el = h(`<div class="stack" style="max-width:1300px"></div>`);
  page().append(el);
  let timer;

  // ---- estado e métricas
  const statusPanel = panel("Estado do módulo", "pulse", `<div id="va-st"></div>`, `<button id="va-toggle" style="margin-left:auto" class="${c.enabled ? "danger" : "primary"}">${c.enabled ? "Desligar reconhecimento visual" : "Ligar reconhecimento visual"}</button>`);
  el.append(statusPanel);
  const paintStatus = (s) => {
    const sv = s.service, hw = s.hardware, lat = sv.latency_ms;
    const gpu = (hw.gpus || []).map((g) => `${esc(g.name)}: ${g.util ?? "—"}% · VRAM ${g.vram_used_mb ?? "—"}/${g.vram_total_mb ?? "—"} MB`).join("<br>") || "Sem GPU detectada (processador)";
    const k = (l, v, tone = "") => `<div class="vv-kpi ${tone}"><b>${v}</b><span>${l}</span></div>`;
    $("#va-st", el).innerHTML = `<div class="vv-kpis">
      ${k("Situação", s.enabled ? "Ligado" : "Desligado", s.enabled ? "" : "warn")}
      ${k("Fila de análise", sv.queue)}${k("Análises por minuto", sv.per_minute)}
      ${k("Latência (mediana / p95)", `${lat.p50 ?? "—"} / ${lat.p95 ?? "—"} ms`)}
      ${k("Descartadas por limite", sv.dropped, sv.dropped ? "warn" : "")}${k("Falhas de inferência", sv.failures, sv.failures ? "warn" : "")}
      ${k("Veículos em rastreio", sv.tracking)}${k("Registros (24 h / total)", `${s.counts.last_24h} / ${s.counts.total}`)}
      ${k("Identificados (24 h)", s.counts.identified_24h)}${k("Divergências (24 h)", s.counts.divergences_24h)}</div>
      <div class="vv-two"><div><h4>Equipamento</h4><p>CPU ${hw.cpu ?? "—"}% · RAM ${hw.ram_percent ?? "—"}%${hw.temp != null ? ` · ${hw.temp} °C` : ""}<br>${gpu}<br><small class="muted">Aceleração: ${esc(hw.provider)}</small></p></div>
      <div><h4>Taxa de identificação correta</h4><p>${s.accuracy.rate == null ? "Ainda não medida." : `<b>${Math.round(s.accuracy.rate * 100)}%</b> de ${s.accuracy.reviewed} conferidas`}<br><small class="muted">${esc(s.accuracy.note)}</small></p>
        <small class="muted">Imagens guardadas: ${s.storage.images_mb} MB (cifradas)</small></div></div>`;
  };
  paintStatus(stat);
  $("#va-toggle", el).addEventListener("click", async () => {
    const body = await vaConfigBody(el, c, api_, true);
    body.enabled = !c.enabled;
    try { await api("/api/veiculos-admin/config", { method: "PUT", body }); toast(body.enabled ? "Reconhecimento ligado" : "Reconhecimento desligado"); renderTab(state.active); } catch (e) { showError(e); }
  });

  // ---- modelos
  const modelPanel = panel("Modelos de IA", "zone", `<div id="va-models"></div>
    <form id="va-up" class="row" style="margin-top:12px;align-items:end"><label>Instalar pacote (.zip com manifest.json + model.onnx)<input type="file" name="file" accept=".zip" required></label>
      <label class="inline"><input type="checkbox" name="activate"> Ativar ao instalar</label><button class="primary">Instalar</button></form>
    <details style="margin-top:10px"><summary>Formato do pacote e como obter um modelo</summary>
      <p class="muted">${esc(mods.format)}</p>
      <p class="muted">O Vision IA <b>não acompanha um modelo de marca/modelo</b>: é preciso treinar (por exemplo, com o conjunto UFPR-VeSV, que tem 26 marcas e 136 modelos de veículos brasileiros, ou outro conjunto cuja licença permita o seu uso) ou licenciar um modelo, e converter para ONNX. O script <code>scripts/pacote_modelo_veiculos.py</code> monta o pacote e confere o arquivo. Sem modelo, o sistema identifica só cor e categoria. Para Re-ID, o descritor básico (<code>${esc(mods.basic_descriptor)}</code>) é usado até que um modelo de reidentificação seja instalado.</p></details>
    <h4>Testar uma imagem</h4><form id="va-test" class="row" style="align-items:end"><label>Foto de um veículo<input type="file" name="file" accept="image/*" required></label>
      <label>Categoria<select name="category">${Object.entries(VV_CAT).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label><button>Analisar</button></form><div id="va-test-out"></div>`);
  el.append(modelPanel);
  const paintModels = (m) => {
    $("#va-models", el).innerHTML = table([
      ["task", "Função", (v) => esc(m.tasks[v] || v)], ["name", "Modelo", (v, r) => `<b>${esc(v)}</b><br><small class="muted">${esc(r.key)}</small>`],
      ["classes", "Classes", (v) => (v || "—")], ["license", "Licença", (v) => esc(v || "—")], ["size_mb", "Tamanho", (v) => `${v} MB`],
      ["sha256", "SHA-256", (v) => `<small class="muted" title="${esc(v)}">${esc((v || "").slice(0, 12))}…</small>`],
      ["active", "", (v, r) => (v ? '<span class="badge ok">ativo</span> ' : "") + `<button data-act="${v ? "off" : "on"}" data-t="${r.task}" data-k="${esc(r.key)}">${v ? "Desativar" : "Ativar"}</button> ${v ? "" : `<button class="danger" data-act="del" data-t="${r.task}" data-k="${esc(r.key)}">Remover</button>`}`],
    ], m.installed, "Nenhum modelo instalado. Marca, modelo e geração ficam \"não identificados\"; cor e categoria funcionam normalmente.");
    $$("[data-act]", el).forEach((b) => b.addEventListener("click", async () => {
      try {
        if (b.dataset.act === "del") { if (!confirm("Remover este modelo?")) return; await api(`/api/veiculos-admin/modelos/${b.dataset.t}/${encodeURIComponent(b.dataset.k)}`, { method: "DELETE" }); }
        else await api("/api/veiculos-admin/modelos/ativar", { method: "POST", body: { task: b.dataset.t, key: b.dataset.act === "on" ? b.dataset.k : null } });
        renderTab(state.active);
      } catch (e) { showError(e); }
    }));
  };
  paintModels(mods);
  $("#va-up", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, fd = new FormData();
    fd.append("file", f.file.files[0]);
    try {
      const r = await fetch(`/api/veiculos-admin/modelos?activate=${f.activate.checked}`, { method: "POST", body: fd, credentials: "same-origin" });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || `Erro ${r.status}`);
      toast(`Modelo instalado: ${j.key}`); renderTab(state.active);
    } catch (err) { showError(err); }
  });
  $("#va-test", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, fd = new FormData();
    fd.append("file", f.file.files[0]);
    const out = $("#va-test-out", el);
    out.innerHTML = `<p class="muted">Analisando…</p>`;
    try {
      const r = await fetch(`/api/veiculos-admin/testar-imagem?category=${f.category.value}`, { method: "POST", body: fd, credentials: "same-origin" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || `Erro ${r.status}`);
      out.innerHTML = `<table class="data"><tbody><tr><th>Cor</th><td>${vvSwatch(j.color)} ${esc(vvCap(j.color || "—"))} (${vvPct(j.color_conf)})${j.low_light ? " · pouca luz" : ""}</td></tr>
        <tr><th>Marca / modelo</th><td>${j.vmmr === "sem_modelo" ? '<span class="muted">sem modelo ativo</span>' : `${esc(j.make || "não identificado")} ${esc(j.model || "")} ${j.generation ? esc(j.generation) : ""} <small class="muted">marca ${vvPct(j.make_conf)} · modelo ${vvPct(j.model_conf)} · geração ${vvPct(j.generation_conf)}</small>`}</td></tr>
        ${j.vmmr_top ? `<tr><th>Melhores classes</th><td>${j.vmmr_top.map((t) => `${esc(t.label)} (${vvPct(t.score)})`).join("<br>")}</td></tr>` : ""}
        <tr><th>Qualidade / tempo</th><td>${vvPct(j.quality)} · ${j.ms} ms</td></tr></tbody></table>`;
    } catch (err) { out.innerHTML = ""; showError(err); }
  });

  // ---- configuração
  const cams = conf.cameras;
  const cfgPanel = panel("Configuração", "gear", `<form id="va-cfg" class="stack">
    <fieldset><legend>Câmeras participantes (nenhuma marcada = todas com analítico de placas ligado)</legend>
      <div class="vv-cams">${cams.map((x) => `<label class="inline"><input type="checkbox" name="cam" value="${x.id}" ${c.cameras.includes(x.id) ? "checked" : ""}> ${esc(x.name)}</label>`).join("") || "<span class='muted'>Nenhuma câmera.</span>"}</div></fieldset>
    <fieldset><legend>Limiares de confiança</legend><div class="row">
      <label>Alta (mostra normalmente)<input type="number" step="any" min="0.5" max="0.99" name="high" value="${c.thresholds.high}"></label>
      <label>Média (mostra como provável)<input type="number" step="any" min="0.2" max="0.98" name="medium" value="${c.thresholds.medium}"></label>
      <label>Geração (só afirma acima de)<input type="number" step="any" min="0.4" max="0.99" name="generation" value="${c.thresholds.generation}"></label></div>
      <small class="muted">Abaixo do limiar médio, o atributo é mostrado como "não identificado".</small></fieldset>
    <fieldset><legend>Desempenho (para não prejudicar vídeo e gravação)</legend><div class="row">
      <label>Qualidade mínima do quadro<input type="number" step="any" min="0.05" max="0.95" name="min_quality" value="${c.min_quality}"></label>
      <label>Análises por veículo<input type="number" min="1" max="10" name="max_analyses" value="${c.max_analyses}"></label>
      <label>Avaliações por segundo (por câmera)<input type="number" step="any" min="0.2" max="10" name="fps_limit" value="${c.fps_limit}"></label>
      <label>Fila por câmera<input type="number" min="1" max="20" name="max_pending_per_camera" value="${c.max_pending_per_camera}"></label>
      <label>Processos de análise<input type="number" min="1" max="8" name="workers" value="${c.workers}"></label></div></fieldset>
    <fieldset><legend>Armazenamento e alertas</legend><div class="row">
      <label>Guardar registros por (dias)<input type="number" min="1" max="3650" name="retention_days" value="${c.retention_days}"></label>
      <label class="inline"><input type="checkbox" name="store_images" ${c.store_images ? "checked" : ""}> Guardar o recorte do veículo</label>
      <label class="inline"><input type="checkbox" name="store_frame" ${c.store_frame ? "checked" : ""}> Guardar a foto da cena</label>
      <label class="inline"><input type="checkbox" name="alert_divergence" ${c.alert_divergence ? "checked" : ""}> Avisar quando a imagem diferir do cadastro (conferência humana)</label></div>
      <small class="muted">As imagens são cifradas no disco e só abrem pelo sistema, com permissão e dentro do escopo de câmeras do usuário. Defina o prazo conforme a finalidade e a política de privacidade (LGPD).</small></fieldset>
    <fieldset><legend>Reidentificação entre câmeras</legend><div class="row">
      <label>Possível correspondência a partir de<input type="number" step="any" min="0.3" max="0.99" name="reid_possible" value="${c.reid.possible}"></label>
      <label>Correspondência provável a partir de<input type="number" step="any" min="0.4" max="0.999" name="reid_probable" value="${c.reid.probable}"></label></div>
      <small class="muted">A busca indica semelhança de aparência e nunca afirma a identidade do veículo.</small></fieldset>
    <fieldset><legend>Consulta cadastral externa (opcional)</legend>
      <p class="muted">Use somente uma API de dados veiculares <b>contratada e autorizada</b> por você; o Vision IA não fornece nem inclui uma. Sem ela, a identificação visual funciona igual. Cada consulta é registrada na auditoria e o resultado fica em cache.</p>
      <label class="inline"><input type="checkbox" name="api_enabled" ${api_.enabled ? "checked" : ""}> Habilitar consulta externa</label>
      <div class="row"><label style="flex:2">Endereço (use {placa})<input name="api_url" value="${esc(api_.url)}" placeholder="https://api.exemplo.com.br/v1/veiculo/{placa}"></label>
        <label>Método<select name="api_method"><option ${api_.method === "GET" ? "selected" : ""}>GET</option><option ${api_.method === "POST" ? "selected" : ""}>POST</option></select></label></div>
      <div class="row"><label>Chave de acesso<input type="password" name="api_key" autocomplete="new-password" placeholder="${api_.has_key ? "(definida — deixe em branco para manter)" : ""}"></label>
        <label>Cabeçalho<input name="api_key_header" value="${esc(api_.key_header)}"></label><label>Prefixo<input name="api_key_prefix" value="${esc(api_.key_prefix)}"></label></div>
      <div class="row"><label>Tempo limite (s)<input type="number" min="1" max="30" name="api_timeout" value="${api_.timeout}"></label>
        <label>Guardar em cache (dias)<input type="number" min="1" max="365" name="api_ttl_days" value="${api_.ttl_days}"></label>
        <label>Máx. consultas por minuto<input type="number" min="1" max="600" name="api_rate" value="${api_.rate_per_minute}"></label></div>
      <div class="row">${[["make", "Marca"], ["model", "Modelo"], ["version", "Versão"], ["year_model", "Ano do modelo"], ["year_manufacture", "Ano de fabricação"], ["color", "Cor"]].map(([k, l]) => `<label>Campo da resposta: ${l}<input name="map_${k}" value="${esc(api_.map[k] || "")}" placeholder="ex.: dados.marca"></label>`).join("")}</div>
      <div class="row" style="align-items:end"><label>Testar com a placa<input id="va-tp" maxlength="8" placeholder="ABC1D23"></label><button type="button" id="va-tq">Consultar</button><span id="va-tr" class="muted"></span></div>
    </fieldset>
    <button class="primary">Salvar configuração</button></form>`);
  el.append(cfgPanel);
  $("#va-cfg", el).addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/veiculos-admin/config", { method: "PUT", body: await vaConfigBody(el, c, api_, false) }); toast("Configuração salva"); renderTab(state.active); } catch (err) { showError(err); }
  });
  $("#va-tq", el).addEventListener("click", async () => {
    const out = $("#va-tr", el);
    out.textContent = "Consultando…";
    try {
      const r = await api("/api/veiculos-admin/testar-consulta", { method: "POST", body: { plate: $("#va-tp", el).value.trim() } });
      out.textContent = `Resposta: ${[r.registry.make, r.registry.model, r.registry.year_model, r.registry.color].filter(Boolean).join(" · ")}`;
    } catch (err) { out.textContent = ""; showError(err); }
  });

  // ---- falhas
  const fails = await api("/api/veiculos-admin/falhas?limit=50");
  el.append(panel("Falhas de inferência (últimas 50)", "alert", table([["ts", "Quando", fmtTime], ["stage", "Etapa"], ["camera_id", "Câmera", (v) => (v ? esc(camName(v)) : "—")], ["error", "Erro"]], fails, "Nenhuma falha registrada.")));
  paintIcons(el);
  timer = setInterval(async () => { if (offscreen(el)) return; try { paintStatus(await api("/api/veiculos-admin/status")); } catch { /* servidor reiniciando */ } }, 5000);
  return () => clearInterval(timer);
};

// Monta o corpo do PUT a partir do formulário (ou, se for só o liga/desliga, da configuração atual)
async function vaConfigBody(el, c, api_, fromCurrent) {
  if (fromCurrent) {
    return { enabled: c.enabled, cameras: c.cameras, min_quality: c.min_quality, max_analyses: c.max_analyses, fps_limit: c.fps_limit,
      max_pending_per_camera: c.max_pending_per_camera, workers: c.workers, high: c.thresholds.high, medium: c.thresholds.medium, generation: c.thresholds.generation,
      retention_days: c.retention_days, store_images: c.store_images, store_frame: c.store_frame, alert_divergence: c.alert_divergence,
      reid_possible: c.reid.possible, reid_probable: c.reid.probable, api_enabled: api_.enabled, api_url: api_.url, api_method: api_.method,
      api_key_header: api_.key_header, api_key_prefix: api_.key_prefix, api_timeout: api_.timeout, api_ttl_days: api_.ttl_days, api_rate: api_.rate_per_minute, api_map: api_.map };
  }
  const f = $("#va-cfg", el);
  const n = (k) => Number(f[k].value);
  const map = {};
  for (const k of ["make", "model", "version", "year_model", "year_manufacture", "color"]) map[k] = f[`map_${k}`].value.trim();
  const body = {
    enabled: c.enabled, cameras: $$("input[name=cam]:checked", f).map((i) => Number(i.value)),
    min_quality: n("min_quality"), max_analyses: n("max_analyses"), fps_limit: n("fps_limit"), max_pending_per_camera: n("max_pending_per_camera"), workers: n("workers"),
    high: n("high"), medium: n("medium"), generation: n("generation"), retention_days: n("retention_days"),
    store_images: f.store_images.checked, store_frame: f.store_frame.checked, alert_divergence: f.alert_divergence.checked,
    reid_possible: n("reid_possible"), reid_probable: n("reid_probable"),
    api_enabled: f.api_enabled.checked, api_url: f.api_url.value.trim(), api_method: f.api_method.value, api_key_header: f.api_key_header.value, api_key_prefix: f.api_key_prefix.value,
    api_timeout: n("api_timeout"), api_ttl_days: n("api_ttl_days"), api_rate: n("api_rate"), api_map: map,
  };
  if (f.api_key.value) body.api_key = f.api_key.value;     // em branco = manter a chave atual
  return body;
}
