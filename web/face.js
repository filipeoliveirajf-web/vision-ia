"use strict";
// Vision IA → Inteligência Artificial → Reconhecimento Facial.
// Telas: painel, monitoramento, revisão humana, histórico, pessoas, coleções, verificação e busca,
// configurações, hardware e LGPD. Regras: resultado algorítmico nunca confirma identidade sozinho;
// toda correspondência passa por revisão humana; o operador não navega pela base inteira.

const FC_STATUS = { pendente: "Pendente", em_analise: "Em análise", confirmado: "Confirmado pelo operador", nao_correspondente: "Não correspondente", inconclusivo: "Inconclusivo", encerrado: "Encerrado" };
const FC_STATUS_CLS = { pendente: "warn", em_analise: "warn", confirmado: "ok", nao_correspondente: "", inconclusivo: "", encerrado: "" };
const FC_LISTS = { conhecido: "Liberado", suspeito: "Suspeito", bloqueado: "Bloqueado", vip: "VIP" };
// VIP saiu da escolha; quem já estava nela continua até alguém trocar
const fcListOpts = (cur) => Object.entries(FC_LISTS).filter(([k]) => k !== "vip" || cur === "vip")
  .map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(v)}</option>`).join("");
const FC_PRIO = { baixa: "Baixa", media: "Média", alta: "Alta", critica: "Crítica" };
const FC_CAM_ST = { ativo: ["ok", "Analisando"], sem_imagem: ["warn", "Sem imagem"], erro: ["danger", "Erro"], bloqueado_licenca: ["danger", "Sem licença"], desligado: ["", "Desligado"] };
const FC_REASONS = { tamanho: "rosto pequeno", nitidez: "desfocado", iluminacao: "iluminação", exposicao: "exposição", pose: "pose", oclusao: "oclusão", deteccao: "detecção fraca", alinhamento: "alinhamento" };
const fcPct = (v) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const fcSt = (s) => `<span class="badge ${FC_STATUS_CLS[s] ?? ""}">${esc(FC_STATUS[s] || s)}</span>`;
const fcList = (l) => (l ? `<span class="badge ${l === "bloqueado" ? "danger" : l === "suspeito" ? "warn" : "ok"}">${esc(FC_LISTS[l] || l)}</span>` : "");
let fcLic = null;
const lic_has = (f) => !fcLic || (fcLic.ativo && (fcLic.recursos || []).includes(f));
const fcMs = (v) => (v ? `${Math.round(v)} ms` : "—");

const FC_TABS = [
  ["painel", "Visão geral", () => can("face.view")],
  ["capturas", "Capturas", () => can("face.view")],
  ["monitor", "Monitoramento", () => can("face.view")],
  ["revisao", "Revisão", () => can("face.validate")],
  ["historico", "Histórico", () => can("face.view")],
  ["pessoas", "Pessoas", () => can("face.database")],
  ["colecoes", "Coleções", () => can("face.database")],
  ["busca", "Verificação e busca", () => can("face.verify") || can("face.forensics")],
  ["config", "Configurações", () => can("face.config")],
  ["lgpd", "LGPD", () => can("face.config")],
];

routes["pessoas"] = async (params) => {
  const tabs = FC_TABS.filter(([, , ok]) => ok());
  let saved = null;
  try { saved = localStorage.getItem("vision.face.tab"); } catch { /* sem armazenamento */ }
  let cur = params?.get?.("aba") || saved;
  if (!tabs.some(([k]) => k === cur)) cur = tabs[0]?.[0];
  const el = h(`<div class="fc">
    <div class="fc-head"><div><small class="muted">Os resultados indicam compatibilidade, não confirmam identidade</small></div>
      <div id="fc-lic" class="fc-lic"></div></div>
    <nav class="fc-nav">${tabs.map(([k, l]) => `<button data-t="${k}">${esc(l)}</button>`).join("")}</nav>
    <div id="fc-body"></div></div>`);
  page().append(el);
  let cleanup = null;
  const lic = await api("/api/face/license").catch(() => null);
  fcLic = lic;
  if (lic) {
    $("#fc-lic", el).innerHTML = `<span class="badge ${lic.ativo ? "ok" : "danger"}">${lic.ativo ? "Licenciado" : "Sem licença"}</span>
      <small class="muted">Câmeras ${lic.cameras}/${lic.max_cameras || "∞"} · Cadastros ${lic.cadastros}/${lic.max_cadastros || "∞"}</small>`;
  }
  const show = async (k) => {
    try { cleanup?.(); } catch { /* ignora */ }
    cleanup = null;
    cur = k;
    try { localStorage.setItem("vision.face.tab", k); } catch { /* ignora */ }
    $$(".fc-nav button", el).forEach((b) => b.classList.toggle("on", b.dataset.t === k));
    const body = $("#fc-body", el);
    body.innerHTML = "";
    try {
      const r = await FC_VIEWS[k](body, lic);
      if (typeof r === "function") cleanup = r;
    } catch (e) {
      body.append(h(`<div class="empty">${esc(e.message || String(e))}</div>`));
    }
    paintIcons(body);
  };
  $$(".fc-nav button", el).forEach((b) => b.addEventListener("click", () => show(b.dataset.t)));
  if (cur) await show(cur);
  else el.append(h(`<div class="empty">Seu perfil não tem acesso às telas do reconhecimento facial.</div>`));
  return () => { try { cleanup?.(); } catch { /* ignora */ } };
};

// ------------------------------------------------------------------ utilitários
function fcQuality(q) {
  if (!q || !Object.keys(q).length) return "";
  const rows = [
    ["Tamanho do rosto", q.face_px != null ? `${q.face_px} px` : "—"],
    ["Nitidez", q.sharpness != null ? Number(q.sharpness).toFixed(1) : "—"],
    ["Brilho", q.brightness != null ? Math.round(q.brightness) : "—"],
    ["Pose (giro / inclinação)", q.yaw != null ? `${Math.round(q.yaw)}° / ${Math.round(q.pitch)}°` : "—"],
    ["Oclusão", q.occlusion != null ? fcPct(q.occlusion) : "—"],
    ["Confiança da detecção", q.det_score != null ? fcPct(q.det_score) : "—"],
    ["Erro de alinhamento", q.align_error != null ? Number(q.align_error).toFixed(3) : "—"],
  ];
  return `<table class="fc-kv">${rows.map(([a, b]) => `<tr><th>${a}</th><td>${b}</td></tr>`).join("")}
    ${q.reasons?.length ? `<tr><th>Avisos</th><td>${q.reasons.map(esc).join("; ")}</td></tr>` : ""}</table>`;
}
function fcSnapshot(m) { return m.snapshot ? `/media/snapshots/${encodeURIComponent(m.snapshot)}` : ""; }

async function fcMatchModal(mid, onChange) {
  const m = await api(`/api/face/matches/${mid}`);
  const canReview = can("face.validate");
  const body = openModal(`<h3>${m.kind === "desconhecido" ? "Rosto sem correspondência" : "Possível correspondência"} ${fcSt(m.status)}</h3>
    <p class="muted">${esc(m.camera)} · ${fmtTime(m.ts)} · modelo ${esc(m.model)}${m.model_version ? ` ${esc(m.model_version)}` : ""}</p>
    <div class="fc-compare">
      <figure>${fcSnapshot(m) ? `<img src="${fcSnapshot(m)}" alt="">` : `<div class="empty">Sem imagem</div>`}<figcaption>Câmera</figcaption></figure>
      ${m.person_id ? `<figure><img src="/api/face/matches/${m.id}/reference" alt="" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'empty',textContent:'Foto do cadastro indisponível'}))"><figcaption>Cadastro: ${esc(m.person || "")} ${fcList(m.person_list)}</figcaption></figure>` : ""}
    </div>
    ${m.similarity != null ? `<p><b>${m.kind === "desconhecido" ? "Maior similaridade encontrada no cadastro" : "Similaridade"}:</b> ${fcPct(m.similarity)} <span class="muted">(limiar ${fcPct(m.threshold)})</span></p>` : ""}
    ${m.candidates?.length ? `<details><summary>Outras candidatas (${m.candidates.length})</summary><ul>${m.candidates.map((c) => `<li>${esc(c.person || "")} — ${fcPct(c.similarity)}</li>`).join("")}</ul></details>` : ""}
    <details><summary>Qualidade da imagem</summary>${fcQuality(m.quality)}</details>
    ${m.operator ? `<p class="muted">Revisado por ${esc(m.operator)} em ${fmtTime(m.reviewed_ts)}${m.review_notes ? ` — ${esc(m.review_notes)}` : ""}</p>` : ""}
    ${m.notes?.length ? `<details><summary>Anotações</summary><ul>${m.notes.map((n) => `<li>${fmtTime(n.ts)} · ${esc(n.username || "")}: ${esc(n.text || n.action)}</li>`).join("")}</ul></details>` : ""}
    <p class="fc-note">Resultado algorítmico: indica compatibilidade, não confirma identidade. Nenhuma medida deve ser tomada sem análise humana da evidência.</p>
    ${canReview ? `<form id="fc-rv" class="stack"><label>Observação da revisão<textarea name="notes" rows="2" maxlength="1000"></textarea></label>
      <div class="toolbar" style="margin:0">${Object.entries(FC_STATUS).filter(([k]) => k !== "pendente").map(([k, v]) => `<button type="button" data-s="${k}" ${k === "confirmado" ? 'class="primary"' : ""}>${esc(v)}</button>`).join("")}</div></form>` : ""}
    <div class="toolbar" style="margin-top:10px">${m.camera_id ? `<button id="fc-rec">Ver gravação deste momento</button>` : ""}</div>`);
  $$("#fc-rv [data-s]", body).forEach((b) => b.addEventListener("click", async () => {
    try {
      await api(`/api/face/matches/${mid}/review`, { method: "POST", body: { status: b.dataset.s, notes: $("#fc-rv", body).notes.value } });
      toast("Revisão registrada");
      closeModal();
      onChange?.();
    } catch (e) { showError(e); }
  }));
  $("#fc-rec", body)?.addEventListener("click", () => { closeModal(); location.hash = `#/gravacoes?camera=${m.camera_id}&date=${dayStr(new Date(m.ts * 1000))}&ts=${m.ts - 10}`; });
}

function fcMatchCard(m) {
  const c = h(`<div class="fc-card" data-id="${m.id}">
    ${fcSnapshot(m) ? `<img src="${fcSnapshot(m)}" loading="lazy" alt="">` : `<div class="fc-noimg"></div>`}
    <div class="fc-card-b"><div><b>${m.kind === "desconhecido" ? "Sem correspondência" : esc(m.person || "")}</b> ${m.similarity != null && m.kind !== "desconhecido" ? `<small>${fcPct(m.similarity)}</small>` : ""}</div>
      <small class="muted">${esc(m.camera)} · ${fmtTime(m.ts)}</small><div>${fcSt(m.status)} ${fcList(m.person_list)}</div></div></div>`);
  return c;
}

// ------------------------------------------------------------------ telas
const FC_VIEWS = {};

FC_VIEWS.painel = async (body) => {
  body.append(h(`<div class="stack"><div class="kpis" id="fc-k"></div>
    <div class="grid-2"><div id="fc-p3"></div><div id="fc-p1"></div></div></div>`));
  const load = async () => {
    if (offscreen(body)) return;
    const s = await api("/api/face/status");
    const p = s.pipeline || {};
    const kpi = (label, val, foot, color) => `<div class="card kpi c-${color}"><div class="kpi-label">${label}</div><div class="kpi-value">${val}</div><div class="kpi-foot">${foot}</div></div>`;
    $("#fc-k", body).innerHTML = [
      kpi("Câmeras com reconhecimento", `${s.cameras_online}<small>/${s.cameras_enabled}</small>`, s.cameras_offline ? `${s.cameras_offline} sem imagem` : "todas com imagem", "blue"),
      kpi("Rostos capturados hoje", s.captures_today, "a melhor foto de cada pessoa", "cyan"),
      kpi("Pessoas cadastradas (ativas)", s.persons, `limite da licença: ${s.license?.max_cadastros || "sem limite"}`, "violet"),
      kpi("Ocorrências hoje", s.events_today, `${s.reviewed_today} revisadas`, "cyan"),
      kpi("Aguardando revisão", s.pending, "últimos 30 dias", s.pending ? "red" : "green"),
    ].join("");
    const svc = s.service || {};
    // o estado do serviço é assunto de quem administra; o operador vê só as ocorrências
    if (simpleUI()) $("#fc-p1", body).remove();
    else $("#fc-p1", body).replaceChildren(panel("Processamento", "pulse", `<table class="fc-kv">
      <tr><th>Serviço</th><td>${svc.loaded ? `<span class="badge ok">Carregado</span>` : svc.error ? `<span class="badge danger">Erro</span> ${esc(svc.error)}` : `<span class="badge">Aguardando câmeras</span>`}</td></tr>
      <tr><th>Aceleração</th><td>${esc(svc.backend_name || svc.backend || "—")}${svc.provider ? ` <small class="muted">(${esc(svc.provider)})</small>` : ""}</td></tr>
      <tr><th>Rostos analisados</th><td>${String(p.analyzed_per_s ?? 0).replace(".", ",")} por segundo</td></tr>
      <tr><th>Tempo por análise</th><td>${fcMs(p.lat_p50)}</td></tr>
      ${p.db_errors ? `<tr><th>Erros ao gravar</th><td><span class="badge danger">${p.db_errors} erro(s)</span></td></tr>` : ""}
      ${svc.recoveries?.length ? `<tr><th>Recuperações automáticas</th><td>${svc.recoveries.length} (última: ${esc(svc.recoveries.at(-1)?.erro || "")})</td></tr>` : ""}
      </table>${s.reprocess?.running ? `<p class="warn-text">Reprocessando cadastros: ${s.reprocess.done}/${s.reprocess.total}</p>` : ""}`));
    const st = s.by_status_today || {};
    $("#fc-p3", body).replaceChildren(panel("Ocorrências de hoje por situação", "list", Object.keys(st).length
      ? `<div class="fc-bars">${Object.entries(FC_STATUS).map(([k, v]) => `<div><span>${esc(v)}</span><b>${st[k] || 0}</b></div>`).join("")}</div>`
      : `<div class="empty">Nenhuma ocorrência hoje.</div>`));
  };
  await load();
  const t = setInterval(() => load().catch(() => {}), 5000);
  return () => clearInterval(t);
};

// ------------------------------------------------------------------ capturas (a foto de cada passagem)
const FC_CAP_KINDS = { reconhecidas: "Com pessoa sugerida", sem_cadastro: "Sem cadastro", baixa_qualidade: "Sem qualidade para comparar" };
let fcReason = "";   // justificativa das buscas desta sessão (cada busca vai para a auditoria com ela)

function fcCapHtml(c) {
  const who = c.person ? esc(c.person) : c.comparable ? "Sem cadastro" : "Sem qualidade para comparar";
  const sim = c.search_similarity ?? (c.person ? c.similarity : null);
  return `<button type="button" class="fc-cap" data-cap="${c.id}"><img src="/api/face/captures/${c.id}/photo?v=${c.photo_ts}" loading="lazy" alt="">
    <span><b class="${c.person ? "" : "muted"}">${who}</b>${sim != null ? ` <small>${fcPct(sim)}</small>` : ""}
    ${c.status === "confirmado" ? `<span class="badge ok">Conferida</span>` : ""}
    <small class="muted">${esc(c.camera)}</small><small class="muted">${fcSeen(c)}</small></span></button>`;
}
// uma captura junta as passagens seguidas da mesma pessoa: mostra o período
function fcSeen(c) {
  return c.last_ts - c.ts < 60 ? fmtTime(c.ts) : `${fmtTime(c.ts)} – ${fmtTime(c.last_ts).split(" ").pop()}`;
}
function fcCapBind(box, onChange) {
  $$("[data-cap]", box).forEach((b) => b.addEventListener("click", () => fcCapModal(Number(b.dataset.cap), onChange).catch(showError)));
}

async function fcCapModal(cid, onChange) {
  const c = await api(`/api/face/captures/${cid}`);
  const search = can("face.forensics") && c.comparable;
  const body = openModal(`<h3>Rosto capturado</h3>
    <p class="muted">${esc(c.camera)} · ${fcSeen(c)}${c.seen > 1 ? ` · Passagens: ${c.seen}` : ""}</p>
    <div class="fc-compare"><figure><img src="/api/face/captures/${c.id}/photo?v=${c.photo_ts}" alt=""><figcaption>Câmera</figcaption></figure>
      <div class="stack"><p style="margin:0"><b>Pessoa sugerida:</b> ${c.person ? `${esc(c.person)} ${c.similarity != null ? fcPct(c.similarity) : ""} ${fcList(c.person_list)}` : `<span class="muted">nenhuma</span>`}</p>
        ${c.operator ? `<p class="muted" style="margin:0">Conferida por ${esc(c.operator)} em ${fmtTime(c.reviewed_ts)}</p>` : ""}
        ${c.comparable ? "" : `<p class="warn-text" style="margin:0">A qualidade desta foto não permite comparar.</p>`}
        ${c.person && !c.status && can("face.validate") ? `<div class="toolbar" style="margin:0"><button class="primary" data-ok="${c.person_id}">Confirmar pessoa</button><button data-no>Não é a pessoa</button></div>` : ""}
        <details><summary>Qualidade da imagem</summary>${fcQuality(c.quality)}</details></div></div>
    ${search ? `<label>Justificativa da busca (obrigatória)<input id="fc-cr" minlength="10" maxlength="300" value="${esc(fcReason)}" placeholder="ex.: conferência de acesso"></label>` : ""}
    <div class="toolbar" style="margin-top:10px">
      ${search ? `<button class="primary" id="fc-cc">Comparar com o cadastro</button><button id="fc-cs">Procurar outras passagens</button>` : ""}
      ${c.camera_id && can("playback.view") ? `<button id="fc-crec">Ver gravação deste momento</button>` : ""}
      ${can("face.manage") ? `${c.comparable && !c.person ? `<button id="fc-cn">Cadastrar pessoa</button>` : ""}<button class="danger" id="fc-cd">Excluir captura</button>` : ""}</div>
    <div id="fc-cout"></div>
    <p class="fc-note">Resultado algorítmico: indica compatibilidade, não confirma identidade. Nenhuma medida deve ser tomada sem análise humana da evidência.</p>`);
  const out = $("#fc-cout", body);
  const done = (msg) => { toast(msg); closeModal(); onChange?.(); };
  const review = async (person_id) => {
    try { await api(`/api/face/captures/${cid}/review`, { method: "POST", body: { person_id } }); done("Conferência registrada"); } catch (e) { showError(e); }
  };
  const bindReview = (box) => $$("[data-ok]", box).forEach((b) => b.addEventListener("click", () => review(Number(b.dataset.ok))));
  bindReview(body);
  $("[data-no]", body)?.addEventListener("click", () => review(null));
  const run = async (path, render) => {
    const inp = $("#fc-cr", body);
    if (!inp.reportValidity() || inp.value.trim().length < 10) { inp.focus(); toast("Informe a justificativa da busca (mínimo 10 caracteres)"); return; }
    fcReason = inp.value.trim();
    out.innerHTML = `<div class="empty">Processando…</div>`;
    try { out.innerHTML = render(await api(`/api/face/captures/${cid}/${path}`, { method: "POST", body: { reason: fcReason } })); } catch (e) { out.innerHTML = ""; showError(e); }
  };
  $("#fc-cc", body)?.addEventListener("click", async () => {
    await run("compare", (r) => `${r.no_match ? `<p class="fc-result"><b>Nenhuma candidata acima do limiar</b> (${fcPct(r.threshold)}).</p>` : ""}
      <div class="fc-cands">${r.candidates.map((p) => `<figure class="${p.above_threshold ? "hit" : ""}"><img src="/api/face/photos/${p.photo}" alt=""><figcaption>${esc(p.person)} ${fcList(p.list)}<br>${fcPct(p.similarity)}${p.above_threshold ? "" : " <small class=muted>(abaixo do limiar)</small>"}</figcaption>
        ${can("face.validate") ? `<button data-ok="${p.person_id}">É esta pessoa</button>` : ""}</figure>`).join("") || `<div class="empty">Nenhum cadastro para comparar.</div>`}</div>`);
    bindReview(out);
  });
  $("#fc-cs", body)?.addEventListener("click", async () => {
    await run("similar", (r) => `<p class="muted">${r.searched} captura(s) comparadas; ${r.results.length} resultado(s).</p>
      <div class="fc-caps">${r.results.map(fcCapHtml).join("")}</div>`);
    fcCapBind(out, onChange);
  });
  $("#fc-crec", body)?.addEventListener("click", () => { closeModal(); location.hash = `#/gravacoes?camera=${c.camera_id}&date=${dayStr(new Date(c.photo_ts * 1000))}&ts=${c.photo_ts - 10}`; });
  $("#fc-cd", body)?.addEventListener("click", async () => {
    if (!await ask("Excluir esta captura? A foto e a assinatura são apagadas.")) return;
    try { await api(`/api/face/captures/${cid}`, { method: "DELETE" }); done("Captura excluída"); } catch (e) { showError(e); }
  });
  $("#fc-cn", body)?.addEventListener("click", () => {
    out.innerHTML = `<form class="fc-filters"><label>Nome ou código<input name="name" maxlength="120" required></label>
      <label>Categoria<select name="list">${fcListOpts("conhecido")}</select></label><button class="primary">Cadastrar</button></form>`;
    const f = $("form", out);
    f.name.focus();
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api(`/api/face/captures/${cid}/person`, { method: "POST", body: new FormData(f) }); done("Pessoa cadastrada"); } catch (err) { showError(err); }
    });
  });
}

FC_VIEWS.capturas = async (body) => {
  body.append(h(`<div class="stack">
    <form id="fc-cf" class="card fc-filters">
      <label>De<input type="date" name="start" value="${today()}"></label>
      <label>Até<input type="date" name="end" value="${today()}"></label>
      <label>Câmera<select name="camera"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Mostrar<select name="kind"><option value="">Todas as capturas</option>${Object.entries(FC_CAP_KINDS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label></form>
    <div class="fc-caps" id="fc-cl"></div>
    <div class="toolbar"><span class="muted" id="fc-cn1"></span><button id="fc-cp" disabled>Anterior</button><button id="fc-cx" disabled>Próxima</button>
      ${can("face.config") ? `<button id="fc-cm">Juntar fotos repetidas</button><button id="fc-cq" hidden>Apagar as sem qualidade</button><span class="muted" id="fc-cms"></span>` : ""}</div>
    <p class="muted" id="fc-cret" style="font-size:12px;margin:0"></p></div>`));
  const LIM = 60;
  let offset = 0, seq = 0, last = "";
  const load = async (quiet = false) => {
    const my = ++seq;
    const f = Object.fromEntries([...new FormData($("#fc-cf", body))].filter(([, v]) => v));
    const r = await api(`/api/face/captures?${new URLSearchParams({ ...f, limit: LIM, offset, quiet })}`);
    if (my !== seq) return;
    // só redesenha quando mudou: as fotos não piscam a cada atualização
    const sig = JSON.stringify(r.rows.map((c) => [c.id, c.score, c.last_ts, c.person, c.status]));
    if (sig !== last || !r.rows.length) {
      last = sig;
      const list = $("#fc-cl", body);
      list.innerHTML = r.rows.length ? r.rows.map(fcCapHtml).join("") : `<div class="empty">Nenhum rosto capturado no período.</div>`;
      fcCapBind(list, () => load(true).catch(showError));
    }
    $("#fc-cn1", body).textContent = r.total ? `${offset + 1}–${offset + r.rows.length} de ${r.total}` : "";
    $("#fc-cp", body).disabled = offset === 0;
    $("#fc-cx", body).disabled = offset + LIM >= r.total;
    const low = $("#fc-cq", body);
    if (low) low.hidden = !r.low_quality;
    $("#fc-cret", body).textContent = `As capturas são apagadas depois de ${r.retention_days} dias.`;
  };
  $("#fc-cf", body).addEventListener("submit", (e) => e.preventDefault());
  $("#fc-cf", body).addEventListener("change", () => { offset = 0; load().catch(showError); });
  $("#fc-cp", body).addEventListener("click", () => { offset = Math.max(0, offset - LIM); load().catch(showError); });
  $("#fc-cx", body).addEventListener("click", () => { offset += LIM; load().catch(showError); });
  $("#fc-cq", body)?.addEventListener("click", async () => {
    if (!await ask("Apagar todas as capturas sem qualidade para comparar? As já conferidas por um operador ficam. As outras não podem ser recuperadas.")) return;
    try {
      const j = await api("/api/face/captures/low-quality", { method: "DELETE" });
      toast(`Capturas apagadas: ${j.removed}`);
      offset = 0;
      await load(true);
    } catch (e) { showError(e); }
  });
  const btn = $("#fc-cm", body);
  const follow = async () => {      // acompanha a junção até o fim
    btn.disabled = true;
    try {
      let j;
      while ((j = await api("/api/face/captures/merge")).running) {
        $("#fc-cms", body).textContent = `Analisando ${j.done} de ${j.total}…`;
        await new Promise((ok) => setTimeout(ok, 1000));
        if (!body.isConnected) return;
      }
      $("#fc-cms", body).textContent = j.error ? "" : `Fotos repetidas removidas: ${j.removed}`;
      if (j.error) showError(new Error(j.error));
      offset = 0;
      await load(true);
    } finally { btn.disabled = false; }
  };
  btn?.addEventListener("click", async () => {
    if (!await ask("Juntar as fotos repetidas da mesma pessoa? Fica a melhor foto de cada uma, por câmera e período. As outras são apagadas e não podem ser recuperadas.")) return;
    try { await api("/api/face/captures/merge", { method: "POST" }); await follow(); } catch (e) { showError(e); }
  });
  await load();
  if (btn) api("/api/face/captures/merge").then((j) => { if (j.running) return follow(); }).catch(() => {});
  const fresh = () => { if (!offset && !offscreen(body)) load(true).catch(() => {}); };
  const onFace = throttled(fresh, 700);       // o servidor avisa a cada captura; o relógio é só garantia
  document.addEventListener("vms-face", onFace);
  const t = setInterval(fresh, 5000);
  return () => { clearInterval(t); onFace.cancel?.(); document.removeEventListener("vms-face", onFace); };
};

FC_VIEWS.monitor = async (body) => {
  const cams = await api("/api/face/cameras");
  const on = cams.filter((c) => c.face.enabled && c.analytics);
  body.append(h(`<div class="fc-mon">
    <div><div class="toolbar" style="margin:0 0 10px"><b>Câmeras com reconhecimento (${on.length})</b>
      ${can("analytics.manage") ? `<button id="fc-cfg-cams" style="margin-left:auto">Configurar câmeras</button>` : ""}</div>
      <div class="fc-camgrid" id="fc-cams"></div></div>
    <div class="fc-feed"><b>Ocorrências em tempo real</b><div id="fc-feed"></div></div></div>`));
  $("#fc-cfg-cams", body)?.addEventListener("click", () => openModule("analiticos"));
  const grid = $("#fc-cams", body);
  if (!on.length) grid.append(h(`<div class="empty">Nenhuma câmera com reconhecimento facial ligado. Ligue em Cercas e analíticos → câmera → Rostos.</div>`));
  for (const c of on) {
    const [cls, txt] = FC_CAM_ST[c.analysis?.status] || ["", c.analysis?.status || ""];
    grid.append(h(`<div class="fc-cam" data-cid="${c.id}">
      ${can("live.view") ? `<img data-src="/api/cameras/${c.id}/live?overlay=1&fps=4" alt="">` : `<div class="fc-noimg">sem permissão de ao vivo</div>`}
      <div class="fc-cam-b"><b>${esc(c.name)}</b> <span class="badge ${cls}" data-st>${esc(txt)}</span>
        <small class="muted" data-info>${c.resolution ? `${c.resolution[0]}×${c.resolution[1]}` : ""} · ${c.face.fps} análises/s · modo ${c.face.mode === "direto" ? "direto" : "pessoas"}</small></div></div>`));
  }
  // Só abre o vídeo das câmeras visíveis: 32 MJPEG simultâneos pesariam no navegador
  const io = new IntersectionObserver((ents) => {
    for (const e of ents) {
      const img = $("img", e.target);
      if (!img) continue;
      if (e.isIntersecting && !img.src) img.src = img.dataset.src;
      else if (!e.isIntersecting && img.src) img.removeAttribute("src");
    }
  });
  $$(".fc-cam", grid).forEach((n) => io.observe(n));
  const feed = $("#fc-feed", body);
  const addCard = (m, top = true) => {
    const c = fcMatchCard(m);
    c.addEventListener("click", () => fcMatchModal(m.id, refresh));
    top ? feed.prepend(c) : feed.append(c);
    while (feed.children.length > 40) feed.lastElementChild.remove();
  };
  const refresh = async () => {
    const r = await api(`/api/face/matches?limit=20&start=${today()}`);
    feed.innerHTML = r.rows.length ? "" : `<div class="empty">Nenhuma ocorrência hoje.</div>`;
    r.rows.forEach((m) => addCard(m, false));
  };
  await refresh();
  const onEv = throttled((e) => { if (String(e.detail?.type || "").startsWith("rosto_") && !offscreen(body)) refresh().catch(() => {}); }, 1500);
  document.addEventListener("vms-event", onEv);
  const tick = setInterval(async () => {
    if (offscreen(body)) return;
    const st = await api("/api/face/cameras").catch(() => null);
    for (const c of st || []) {
      const n = $(`.fc-cam[data-cid="${c.id}"]`, grid);
      if (!n) continue;
      const [cls, txt] = FC_CAM_ST[c.analysis?.status] || ["", c.analysis?.status || ""];
      const b = $("[data-st]", n);
      b.className = `badge ${cls}`;
      b.textContent = `${txt}${c.analysis?.analyzed_fps ? ` · ${String(c.analysis.analyzed_fps).replace(".", ",")}/s` : ""}${c.analysis?.lat_p95 ? ` · P95 ${Math.round(c.analysis.lat_p95)} ms` : ""}`;
    }
  }, 4000);
  return () => { io.disconnect(); clearInterval(tick); onEv.cancel?.(); document.removeEventListener("vms-event", onEv); $$("img", grid).forEach((i) => i.removeAttribute("src")); };
};

FC_VIEWS.revisao = async (body) => {
  body.append(h(`<div class="stack"><p class="muted" style="margin:0">Fila de revisão humana: compare a imagem da câmera com a foto do cadastro e registre a conclusão. As decisões ficam na auditoria.</p>
    <div class="fc-cards" id="fc-rv-list"></div><div id="fc-rv-more"></div></div>`));
  const list = $("#fc-rv-list", body);
  const load = async () => {
    const r = await api("/api/face/matches?status=pendente,em_analise&limit=60");
    list.innerHTML = "";
    if (!r.rows.length) list.append(h(`<div class="empty">Nada aguardando revisão.</div>`));
    for (const m of r.rows) {
      const c = fcMatchCard(m);
      c.addEventListener("click", () => fcMatchModal(m.id, load));
      list.append(c);
    }
    $("#fc-rv-more", body).textContent = r.total > r.rows.length ? `Mostrando ${r.rows.length} de ${r.total}.` : "";
  };
  await load();
  const onEv = throttled((e) => { if (String(e.detail?.type || "").startsWith("rosto_") && !offscreen(body)) load().catch(() => {}); }, 3000);
  document.addEventListener("vms-event", onEv);
  return () => { onEv.cancel?.(); document.removeEventListener("vms-event", onEv); };
};

FC_VIEWS.historico = async (body) => {
  const colls = can("face.database") || can("face.validate") ? await api("/api/face/collections").catch(() => []) : [];
  body.append(h(`<div class="stack">
    <form id="fc-hf" class="card fc-filters">
      <label>De<input type="date" name="start" value="${daysAgo(7)}"></label>
      <label>Até<input type="date" name="end" value="${today()}"></label>
      <label>Câmera<select name="camera"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Situação<select name="status"><option value="">Todas</option>${Object.entries(FC_STATUS).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label>
      <label>Tipo<select name="kind"><option value="">Todos</option><option value="correspondencia">Correspondência</option><option value="desconhecido">Sem correspondência</option></select></label>
      ${colls.length ? `<label>Coleção<select name="collection"><option value="">Todas</option>${colls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>` : ""}
      <label>Operador<input name="operator" placeholder="usuário"></label>
      <button class="primary">Filtrar</button></form>
    <div class="card" id="fc-ht"></div>
    <div class="toolbar"><span class="muted" id="fc-hc"></span><button id="fc-hp" disabled>Anterior</button><button id="fc-hn" disabled>Próxima</button></div></div>`));
  let offset = 0;
  const LIM = 50;
  const load = async () => {
    const f = Object.fromEntries([...new FormData($("#fc-hf", body))].filter(([, v]) => v));
    const qs = new URLSearchParams({ ...f, limit: LIM, offset });
    const r = await api(`/api/face/matches?${qs}`);
    $("#fc-ht", body).innerHTML = table([
      ["snapshot", "", (v, m) => (v ? `<img class="fc-thumb" src="${fcSnapshot(m)}" loading="lazy" alt="">` : "")],
      ["ts", "Data/hora", (v) => fmtTime(v)], ["camera", "Câmera"],
      ["person", "Cadastro", (v, m) => (m.kind === "desconhecido" ? `<span class="muted">sem correspondência</span>` : `${esc(v || "")} ${fcList(m.person_list)}`)],
      ["similarity", "Similaridade", (v, m) => (m.kind === "desconhecido" ? "—" : fcPct(v))],
      ["status", "Situação", (v) => fcSt(v)], ["operator", "Revisor"],
      ["id", "", (v) => `<button data-open="${v}">Abrir</button>`],
    ], r.rows, "Nenhuma ocorrência no período.");
    $$("[data-open]", body).forEach((b) => b.addEventListener("click", () => fcMatchModal(Number(b.dataset.open), load)));
    $("#fc-hc", body).textContent = r.total ? `${offset + 1}–${offset + r.rows.length} de ${r.total}` : "";
    $("#fc-hp", body).disabled = offset === 0;
    $("#fc-hn", body).disabled = offset + LIM >= r.total;
  };
  $("#fc-hf", body).addEventListener("submit", (e) => { e.preventDefault(); offset = 0; load().catch(showError); });
  $("#fc-hp", body).addEventListener("click", () => { offset = Math.max(0, offset - LIM); load().catch(showError); });
  $("#fc-hn", body).addEventListener("click", () => { offset += LIM; load().catch(showError); });
  await load();
};

// ------------------------------------------------------------------ pessoas
FC_VIEWS.pessoas = async (body) => {
  const [colls, pol] = await Promise.all([api("/api/face/collections").catch(() => []), api("/api/face/policy")]);
  const isAdmin = can("face.manage");
  body.append(h(`<div class="stack">
    ${pol.ready ? "" : `<div class="card warn-text">${can("face.config") ? "Registre a finalidade e a base legal na aba LGPD antes de cadastrar pessoas." : "O cadastro de pessoas fica liberado depois que o administrador registrar a finalidade e a base legal (Reconhecimento Facial → LGPD)."}</div>`}
    <form id="fc-pf" class="card fc-filters">
      <label>Nome ou código<input name="q" placeholder="buscar" autocomplete="off"></label>
      <label>Coleção<select name="collection"><option value="">Todas</option>${colls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Situação<select name="status"><option value="ativo">Ativos</option><option value="inativo">Inativos</option><option value="">Todos</option></select></label>
      <button class="primary">Buscar</button>${isAdmin ? `<button type="button" id="fc-add" style="margin-left:auto">Cadastrar pessoa</button>` : ""}</form>
    <p class="muted" style="margin:0">Cada consulta ao cadastro fica registrada na auditoria. Use 2 a 5 fotos nítidas e de frente; fotos que não passam na avaliação de qualidade são recusadas.</p>
    <div class="people" id="fc-plist"></div></div>`));
  const list = $("#fc-plist", body);
  const load = async () => {
    const f = Object.fromEntries(new FormData($("#fc-pf", body)));
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
    const people = await api(`/api/persons?${qs}`);
    list.innerHTML = "";
    if (!people.length) list.append(h(`<div class="card muted">Nenhum cadastro encontrado.</div>`));
    for (const p of people) {
      const expired = p.expires_at && p.expires_at * 1000 < Date.now();
      const card = h(`<div class="card person">
        <div class="toolbar" style="margin:0"><strong>${esc(p.display)}</strong>${fcList(p.list)}${p.status === "inativo" ? `<span class="badge">Inativo</span>` : ""}${expired ? `<span class="badge danger">Vencido</span>` : ""}</div>
        <div class="photos">${p.photos.slice(0, 5).map((f) => `<img src="/api/face/photos/${f.id}" loading="lazy" alt="">`).join("")}</div>
        <small class="muted">${esc(p.purpose || "")}${p.expires_at ? ` · válido até ${new Date(p.expires_at * 1000).toLocaleDateString(LOCALE)}` : ""}</small>
        <div class="toolbar" style="margin:6px 0 0"><button data-open>Abrir</button></div></div>`);
      $("[data-open]", card).addEventListener("click", () => fcPersonModal(p.id, colls, pol, load));
      list.append(card);
    }
  };
  $("#fc-pf", body).addEventListener("submit", (e) => { e.preventDefault(); load().catch(showError); });
  $("#fc-add", body)?.addEventListener("click", () => fcPersonForm(null, colls, pol, load));
  await load();
};

function fcPersonFields(p, colls, pol) {
  const v = (k) => esc(p?.[k] ?? "");
  const exp = p?.expires_at ? dayStr(new Date(p.expires_at * 1000)) : "";
  const pc = new Set(p?.collections || []);
  return `<div class="row"><label>Nome<input name="name" value="${v("name")}" maxlength="120"></label>
      <label>Código autorizado (no lugar do nome)<input name="code" value="${v("code")}" maxlength="60"></label></div>
    <div class="row"><label>Categoria<select name="list">${fcListOpts(p?.list || "conhecido")}</select></label>
      <label>Responsável pelo cadastro<input name="responsible" value="${v("responsible")}" placeholder="${esc(state.user.username)}"></label></div>
    <label>Finalidade do tratamento<input name="purpose" value="${v("purpose") || esc(pol.policy.finalidade || "")}" required maxlength="300"></label>
    <div class="row"><label>Base legal<select name="legal_basis">${pol.legal_bases.map((b) => `<option ${b === (p?.legal_basis || pol.policy.base_legal) ? "selected" : ""}>${esc(b)}</option>`).join("")}</select></label>
      <label>Válido até<input type="date" name="expires" value="${exp}"></label></div>
    <div class="row"><label class="inline"><input type="checkbox" name="consent" ${p?.consent ? "checked" : ""}> Consentimento registrado</label>
      <label>Referência do consentimento (termo, protocolo)<input name="consent_ref" value="${v("consent_ref")}" maxlength="200"></label></div>
    ${colls.length ? `<fieldset class="fc-colls"><legend>Coleções</legend>${colls.map((c) => `<label class="inline"><input type="checkbox" name="coll" value="${c.id}" ${pc.has(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("")}</fieldset>` : ""}
    <label>Observações<textarea name="notes" rows="2" maxlength="1000">${v("notes")}</textarea></label>`;
}

function fcPersonForm(p, colls, pol, done) {
  const body = openModal(`<h3>${p ? "Editar cadastro" : "Cadastrar pessoa"}</h3><form id="fc-pform" class="stack">
    ${fcPersonFields(p, colls, pol)}
    ${p ? `<label>Situação<select name="status"><option value="ativo" ${p.status !== "inativo" ? "selected" : ""}>Ativo</option><option value="inativo" ${p.status === "inativo" ? "selected" : ""}>Inativo (não é comparado)</option></select></label>`
      : `<label>Fotos do rosto (até 10)<input type="file" name="photos" accept="image/jpeg,image/png" multiple required></label>`}
    <p class="muted">Dado biométrico é dado pessoal sensível (LGPD, art. 11): cadastre só com finalidade e base legal documentadas e informe as pessoas sobre o monitoramento. Nunca cadastre rostos tirados das gravações sem essa base.</p>
    <button class="primary">Salvar</button></form>`);
  $("#fc-pform", body).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const collIds = $$("[name=coll]:checked", f).map((x) => Number(x.value));
    try {
      if (p) {
        const b = { name: f.name.value, code: f.code.value, list: f.list.value, notes: f.notes.value, purpose: f.purpose.value, legal_basis: f.legal_basis.value,
          responsible: f.responsible.value, consent: f.consent.checked, consent_ref: f.consent_ref.value, expires: f.expires.value, status: f.status.value, collections: collIds };
        await api(`/api/persons/${p.id}`, { method: "PUT", body: b });
        toast("Cadastro atualizado");
      } else {
        const fd = new FormData(f);
        fd.delete("coll");
        fd.set("consent", f.consent.checked ? "true" : "false");
        fd.set("collections", collIds.join(","));
        const r = await api("/api/persons", { method: "POST", body: fd });
        toast(r.errors?.length ? `Cadastrado. Fotos recusadas: ${r.errors.join("; ")}` : "Pessoa cadastrada", r.errors?.length ? "media" : "baixa");
      }
      closeModal();
      done?.();
    } catch (err) { showError(err); }
  });
}

async function fcPersonModal(pid, colls, pol, done) {
  const p = await api(`/api/persons/${pid}`);
  const isAdmin = can("face.manage");
  const collNames = colls.filter((c) => p.collections.includes(c.id)).map((c) => c.name);
  const body = openModal(`<h3>${esc(p.display)} ${fcList(p.list)} ${p.status === "inativo" ? `<span class="badge">Inativo</span>` : ""}</h3>
    <div class="fc-photos">${p.photos.map((f) => `<figure><img src="/api/face/photos/${f.id}" alt=""><figcaption>${new Date(f.created_at * 1000).toLocaleDateString(LOCALE)}
      ${isAdmin ? `<button class="link" data-rm="${f.id}" title="Remover foto">remover</button> <label class="link">trocar<input type="file" accept="image/*" class="hidden" data-rep="${f.id}"></label>` : ""}</figcaption></figure>`).join("")}
      ${isAdmin ? `<label class="fc-addph">+ Foto<input type="file" accept="image/*" class="hidden" id="fc-ph"></label>` : ""}</div>
    <table class="fc-kv">
      <tr><th>Finalidade</th><td>${esc(p.purpose || "—")}</td></tr><tr><th>Base legal</th><td>${esc(p.legal_basis || "—")}</td></tr>
      <tr><th>Consentimento</th><td>${p.consent ? `sim${p.consent_ref ? ` (${esc(p.consent_ref)})` : ""}` : "não registrado"}</td></tr>
      <tr><th>Responsável</th><td>${esc(p.responsible || "—")}</td></tr>
      <tr><th>Validade</th><td>${p.expires_at ? new Date(p.expires_at * 1000).toLocaleDateString(LOCALE) : "sem prazo"}</td></tr>
      <tr><th>Coleções</th><td>${collNames.map(esc).join(", ") || "—"}</td></tr>
      <tr><th>Criado</th><td>${fmtTime(p.created_at)}${p.created_by ? ` por ${esc(p.created_by)}` : ""}</td></tr>
      ${p.notes ? `<tr><th>Observações</th><td>${esc(p.notes)}</td></tr>` : ""}</table>
    <details><summary>Histórico do cadastro (${p.history.length})</summary><ul class="fc-hist">${p.history.map((x) => `<li>${fmtTime(x.ts)} · ${esc(x.username || "sistema")} · ${esc(x.action)}</li>`).join("")}</ul></details>
    <div class="toolbar" style="margin-top:12px">
      ${isAdmin ? `<button class="primary" id="fc-ed">Editar</button>` : ""}
      ${lic_has("TRACKING") ? `<button id="fc-tl">Trajeto nas câmeras</button>` : ""}
      ${isAdmin ? `<a class="btn" href="/api/persons/${p.id}/export" title="Exportação dos dados do titular (LGPD)">Exportar dados do titular</a><button class="danger" id="fc-del">Excluir</button>` : ""}</div>
    <div id="fc-tlbox"></div>`);
  const reopen = () => { closeModal(); fcPersonModal(pid, colls, pol, done); done?.(); };
  $("#fc-ed", body)?.addEventListener("click", () => { closeModal(); fcPersonForm(p, colls, pol, done); });
  const upload = async (file, replace) => {
    const fd = new FormData(); fd.append("photo", file);
    if (replace) fd.append("replace", replace);
    try { await api(`/api/persons/${pid}/photos`, { method: "POST", body: fd }); toast(replace ? "Foto trocada" : "Foto adicionada"); reopen(); } catch (e) { showError(e); }
  };
  $("#fc-ph", body)?.addEventListener("change", (e) => upload(e.target.files[0]));
  $$("[data-rep]", body).forEach((i) => i.addEventListener("change", (e) => upload(e.target.files[0], i.dataset.rep)));
  $$("[data-rm]", body).forEach((b) => b.addEventListener("click", async () => {
    if (!await ask("Remover esta foto e a assinatura facial dela?")) return;
    try { await api(`/api/persons/${pid}/photos/${b.dataset.rm}`, { method: "DELETE" }); reopen(); } catch (e) { showError(e); }
  }));
  $("#fc-del", body)?.addEventListener("click", async () => {
    const occ = await askChoice(`Excluir o cadastro de ${p.display}?\nAs ocorrências são as vezes em que esta pessoa foi reconhecida. Se ficarem, ficam sem o nome dela.`,
      [[false, "Excluir só o cadastro", true], [true, "Excluir cadastro e ocorrências", true]]);
    if (occ === null) return;
    try { await api(`/api/persons/${pid}?ocorrencias=${occ}`, { method: "DELETE" }); toast("Cadastro excluído com eliminação segura das fotos"); closeModal(); done?.(); } catch (e) { showError(e); }
  });
  $("#fc-tl", body)?.addEventListener("click", async () => {
    try {
      const t = await api(`/api/persons/${pid}/timeline?days=30`);
      const rows = t;
      $("#fc-tlbox", body).innerHTML = rows.length ? `<ul class="fc-hist">${rows.map((r) => `<li>${fmtTime(r.ts)} · ${esc(r.camera || camName(r.camera_id))} · ${fcSt(r.status)}</li>`).join("")}</ul>` : `<div class="empty">Sem passagens nos últimos 30 dias.</div>`;
    } catch (e) { showError(e); }
  });
}

// ------------------------------------------------------------------ coleções
FC_VIEWS.colecoes = async (body, lic) => {
  const isAdmin = can("face.manage");
  body.append(h(`<div class="stack"><div class="toolbar" style="margin:0"><p class="muted" style="margin:0">Coleções separam os cadastros por finalidade (ex.: colaboradores, visitantes, lista de observação), com prioridade de alerta e câmeras próprias.</p>
    ${isAdmin ? `<button class="primary" id="fc-cadd" style="margin-left:auto">Nova coleção</button>` : ""}</div><div class="card" id="fc-ct"></div></div>`));
  const load = async () => {
    const rows = await api("/api/face/collections");
    $("#fc-ct", body).innerHTML = table([
      ["name", "Coleção", (v, r) => `${esc(v)}${r.active ? "" : ` <span class="badge">inativa</span>`}`], ["purpose", "Finalidade"], ["legal_basis", "Base legal"],
      ["priority", "Prioridade", (v) => esc(FC_PRIO[v] || v)], ["alert", "Alerta", (v) => (v ? "sim" : "não")],
      ["cameras", "Câmeras", (v) => (v.length ? v.map((c) => esc(camName(c))).join(", ") : "todas")], ["persons", "Pessoas"],
      ["id", "", (v) => (isAdmin ? `<button data-ce="${v}">Editar</button> <button class="danger" data-cd="${v}">Excluir</button>` : "")],
    ], rows, "Nenhuma coleção. Sem coleção, as câmeras comparam com todos os cadastros ativos da empresa.");
    $$("[data-ce]", body).forEach((b) => b.addEventListener("click", () => form(rows.find((r) => r.id === Number(b.dataset.ce)))));
    $$("[data-cd]", body).forEach((b) => b.addEventListener("click", async () => {
      if (!await ask("Excluir a coleção? Os cadastros continuam, só saem dela.")) return;
      try { await api(`/api/face/collections/${b.dataset.cd}`, { method: "DELETE" }); load(); } catch (e) { showError(e); }
    }));
  };
  const form = async (c) => {
    const pol = await api("/api/face/policy");
    const cams = new Set(c?.cameras || []);
    const m = openModal(`<h3>${c ? "Editar coleção" : "Nova coleção"}</h3><form id="fc-cf" class="stack">
      <label>Nome<input name="name" value="${esc(c?.name || "")}" required maxlength="80"></label>
      <label>Finalidade<input name="purpose" value="${esc(c?.purpose || "")}" required maxlength="300"></label>
      <div class="row"><label>Base legal<select name="legal_basis">${pol.legal_bases.map((b) => `<option ${b === c?.legal_basis ? "selected" : ""}>${esc(b)}</option>`).join("")}</select></label>
        <label>Prioridade do alerta<select name="priority">${Object.entries(FC_PRIO).map(([k, v]) => `<option value="${k}" ${k === (c?.priority || "media") ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label>Guardar ocorrências por (dias)<input type="number" name="retention_days" min="1" max="3650" value="${c?.retention_days ?? ""}" placeholder="padrão"></label></div>
      <label class="inline"><input type="checkbox" name="alert" ${c?.alert ?? 1 ? "checked" : ""} ${lic?.recursos?.includes("ALERTS") ? "" : "disabled"}> Gerar alerta ao encontrar alguém desta coleção ${lic?.recursos?.includes("ALERTS") ? "" : "(recurso Face Alerts não licenciado)"}</label>
      <label class="inline"><input type="checkbox" name="active" ${c?.active ?? 1 ? "checked" : ""}> Ativa</label>
      <fieldset class="fc-colls"><legend>Câmeras que buscam nesta coleção (nenhuma marcada = todas)</legend>${state.cameras.map((x) => `<label class="inline"><input type="checkbox" name="cam" value="${x.id}" ${cams.has(x.id) ? "checked" : ""}> ${esc(x.name)}</label>`).join("")}</fieldset>
      <button class="primary">Salvar</button></form>`);
    $("#fc-cf", m).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const b = { name: f.name.value, purpose: f.purpose.value, legal_basis: f.legal_basis.value, priority: f.priority.value, alert: f.alert.checked, active: f.active.checked,
        retention_days: f.retention_days.value ? Number(f.retention_days.value) : null, cameras: $$("[name=cam]:checked", f).map((x) => Number(x.value)) };
      try { await api(c ? `/api/face/collections/${c.id}` : "/api/face/collections", { method: c ? "PUT" : "POST", body: b }); closeModal(); load(); } catch (err) { showError(err); }
    });
  };
  $("#fc-cadd", body)?.addEventListener("click", () => form(null));
  await load();
};

// ------------------------------------------------------------------ verificação 1:1, identificação 1:N e busca forense
FC_VIEWS.busca = async (body) => {
  const colls = await api("/api/face/collections").catch(() => []);
  body.append(h(`<div class="stack">
    <p class="fc-note">Toda busca exige justificativa e fica registrada na auditoria. Os resultados são candidatas por similaridade: nenhum resultado confirma identidade sem análise humana.</p>
    <div class="grid-2">
      ${can("face.verify") ? `<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="face"></span>Verificação 1:1</h3></div>
        <form id="fc-v" class="stack"><label>Código do cadastro (número)<input name="person_id" type="number" min="1" required></label>
          <label>Foto para comparar<input type="file" name="photo" accept="image/*" required></label>
          <label>Motivo (obrigatório)<input name="reason" minlength="10" maxlength="300" required placeholder="ex.: conferência de acesso"></label><button class="primary">Comparar</button></form><div id="fc-vr"></div></div>` : ""}
      ${can("face.forensics") ? `<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="users"></span>Identificação 1:N no cadastro</h3></div>
        <form id="fc-i" class="stack"><label>Foto<input type="file" name="photo" accept="image/*" required></label>
          ${colls.length ? `<label>Somente na coleção<select name="collections"><option value="">Todas</option>${colls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>` : ""}
          <div class="row"><label>Candidatas<input type="number" name="k" min="1" max="20" value="5"></label></div>
          <label>Justificativa (obrigatória)<input name="reason" minlength="10" maxlength="300" required></label><button class="primary">Buscar</button></form><div id="fc-ir"></div></div>` : ""}
    </div>
    ${can("face.forensics") ? `<div class="panel"><div class="panel-head"><h3><span class="ico" data-icon="eye"></span>Busca forense nas ocorrências e capturas</h3></div>
      <form id="fc-f" class="fc-filters"><label>Foto<input type="file" name="photo" accept="image/*" required></label>
        <label>De<input type="date" name="start" value="${daysAgo(30)}"></label><label>Até<input type="date" name="end" value="${today()}"></label>
        <label>Câmera<select name="camera"><option value="">Todas</option>${state.cameras.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
        <label style="flex:1;min-width:240px">Justificativa (obrigatória)<input name="reason" minlength="10" maxlength="300" required></label><button class="primary">Buscar</button></form>
      <div id="fc-fr"></div></div>` : ""}</div>`));
  const send = (form, url, out, render) => form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    for (const [k, v] of [...fd]) if (v === "") fd.delete(k);
    const box = $(out, body);
    box.innerHTML = `<div class="empty">Processando…</div>`;
    try { box.innerHTML = render(await api(url, { method: "POST", body: fd })); paintIcons(box); bindOpen(box); } catch (err) { box.innerHTML = ""; showError(err); }
  });
  const bindOpen = (box) => { fcCapBind(box); return $$("[data-open]", box).forEach((b) => b.addEventListener("click", () => fcMatchModal(Number(b.dataset.open)))); };
  send($("#fc-v", body), "/api/face/verify", "#fc-vr", (r) => `<div class="fc-result ${r.result === "compativel" ? "ok" : ""}">
    <b>${r.result === "compativel" ? "Compatível" : "Não compatível"}</b> com ${esc(r.person)} — similaridade ${fcPct(r.similarity)} (limiar ${fcPct(r.threshold)})
    <p class="muted">${esc(r.note)}</p></div>`);
  send($("#fc-i", body), "/api/face/identify", "#fc-ir", (r) => `${r.no_match ? `<p class="fc-result"><b>Nenhuma candidata acima do limiar</b> (${fcPct(r.threshold)}).</p>` : ""}
    ${r.candidates.length ? `<div class="fc-cands">${r.candidates.map((c) => `<figure class="${c.above_threshold ? "hit" : ""}"><img src="/api/face/photos/${c.photo}" alt=""><figcaption>${esc(c.person || "")} ${fcList(c.list)}<br>${fcPct(c.similarity)}${c.above_threshold ? "" : " <small class=muted>(abaixo do limiar)</small>"}</figcaption></figure>`).join("")}</div>` : ""}
    <p class="muted">${esc(r.note)}</p>`);
  send($("#fc-f", body), "/api/face/forensics", "#fc-fr", (r) => `<p class="muted">${r.searched} ocorrência(s) com assinatura analisadas; ${r.results.length} resultado(s).</p>
    ${table([["snapshot", "", (v, m) => (v ? `<img class="fc-thumb" src="${fcSnapshot(m)}" alt="">` : "")], ["ts", "Data/hora", (v) => fmtTime(v)], ["camera", "Câmera"],
      ["search_similarity", "Similaridade", (v, m) => `${fcPct(v)}${m.above_threshold ? "" : " <small class=muted>(abaixo do limiar)</small>"}`],
      ["person", "Cadastro na ocorrência", (v, m) => (m.kind === "desconhecido" ? "—" : esc(v || ""))], ["status", "Situação", (v) => fcSt(v)],
      ["id", "", (v) => `<button data-open="${v}">Abrir</button>`]], r.results, "Nada encontrado. Lembre que só ficam guardadas as assinaturas das ocorrências enquanto durar a retenção.")}
    <h4>Capturas parecidas</h4><p class="muted">${r.captures_searched} captura(s) comparadas; ${r.captures.length} resultado(s).</p>
    ${r.captures.length ? `<div class="fc-caps">${r.captures.map(fcCapHtml).join("")}</div>` : ""}
    <p class="muted">${esc(r.note)}</p>`);
};

// ------------------------------------------------------------------ configurações
FC_VIEWS.config = async (body) => {
  const d = await api("/api/face/settings");
  const s = d.settings, q = s.quality;
  const dets = d.models.filter((m) => m.kind === "detector"), recs = d.models.filter((m) => m.kind === "reconhecimento");
  const opt = (m, sel) => `<option value="${esc(m.file)}" ${m.file === sel ? "selected" : ""} ${m.status !== "ok" ? "disabled" : ""}>${esc(m.name)} · ${esc(m.license)}${m.status !== "ok" ? ` (${esc(m.erro || m.status)})` : ""}</option>`;
  const ro = d.editable ? "" : "disabled";
  body.append(h(`<div class="stack"><form id="fc-sf" class="stack">
    <div class="grid-2">
      ${panel("Modelos", "gear", `<div class="stack">
        <label>Detector de rostos<select name="detector" ${ro}>${dets.map((m) => opt(m, s.detector)).join("")}</select></label>
        <label>Reconhecimento (assinatura facial)<select name="recognizer" ${ro}>${recs.map((m) => opt(m, s.recognizer)).join("")}</select></label>
        <label>Limiar de similaridade do modelo atual<input type="number" name="threshold" step="0.01" min="0.2" max="0.95" value="${d.threshold}" ${ro}></label>
        <p class="muted">Limiar calibrado de fábrica: ${(recs.find((m) => m.file === s.recognizer)?.threshold ?? "").toString().replace(".", ",")}. Subir o limiar reduz falsos alertas e aumenta as perdas. Trocar o modelo de reconhecimento reprocessa as fotos cadastradas.</p>
        <label>Candidatas por ocorrência<input type="number" name="candidates" min="1" max="10" value="${s.candidates}" ${ro}></label>
        <label>Confiança mínima da detecção<input type="number" name="detect_conf" step="0.05" min="0.3" max="0.95" value="${s.detect_conf}" ${ro}></label></div>`).outerHTML}
      ${panel("Qualidade mínima para comparar", "eye", `<div class="row">
        <label>Rosto mínimo (px)<input type="number" name="q.min_face_px" min="24" max="400" value="${q.min_face_px}" ${ro}></label>
        <label>Nitidez mínima<input type="number" name="q.min_sharpness" step="0.5" min="0" max="500" value="${q.min_sharpness}" ${ro}></label>
        <label>Brilho mínimo<input type="number" name="q.min_brightness" min="0" max="255" value="${q.min_brightness}" ${ro}></label>
        <label>Brilho máximo<input type="number" name="q.max_brightness" min="0" max="255" value="${q.max_brightness}" ${ro}></label>
        <label>Giro máximo (°)<input type="number" name="q.max_yaw" min="5" max="90" value="${q.max_yaw}" ${ro}></label>
        <label>Inclinação máxima (°)<input type="number" name="q.max_pitch" min="5" max="90" value="${q.max_pitch}" ${ro}></label>
        <label>Oclusão máxima<input type="number" name="q.max_occlusion" step="0.05" min="0" max="1" value="${q.max_occlusion}" ${ro}></label>
        <label>Erro máx. de alinhamento<input type="number" name="q.max_align_error" step="0.01" min="0.01" max="1" value="${q.max_align_error}" ${ro}></label>
        <label>Detecção mínima<input type="number" name="q.min_det_score" step="0.01" min="0.3" max="1" value="${q.min_det_score}" ${ro}></label></div>
        <p class="muted">Rostos abaixo destes critérios não são comparados (evita falsos alertas). Não há classificação de atributos sensíveis.</p>`).outerHTML}
      ${panel("Processamento", "pulse", `<div class="row">
        <label>Análises por segundo por câmera (padrão)<input type="number" name="analysis_fps" step="0.5" min="0.5" max="15" value="${s.analysis_fps}" ${ro}></label>
        <label>Tentativas por pessoa rastreada<input type="number" name="max_attempts" min="1" max="60" value="${s.max_attempts}" ${ro}></label>
        <label>Fila por câmera (quadros)<input type="number" name="queue_per_camera" min="1" max="8" value="${s.queue_per_camera}" ${ro}></label>
        <label>Processos de análise (0 = automático)<input type="number" name="workers" min="0" max="32" value="${s.workers}" ${ro}></label>
        <label>Repetir aviso de desconhecido após (s)<input type="number" name="unknown_dedup_s" min="10" max="3600" value="${s.unknown_dedup_s}" ${ro}></label></div>
        <p class="muted">A gravação não depende desta análise: quadros atrasados são descartados e cada câmera tem fila própria.</p>`).outerHTML}
      ${panel("Retenção e evidências", "folder", `<div class="row">
        <label>Guardar ocorrências por (dias)<input type="number" name="match_retention_days" min="1" max="3650" value="${s.match_retention_days}" ${ro}></label>
        <label>Limite de espaço das evidências (MB)<input type="number" name="storage_limit_mb" min="100" max="1000000" value="${s.storage_limit_mb}" ${ro}></label>
        <label>Guardar capturas de rosto por (dias)<input type="number" name="capture_retention_days" min="1" max="3650" value="${s.capture_retention_days}" ${ro}></label>
        <label>Juntar capturas da mesma pessoa por (min)<input type="number" name="capture_merge_min" min="1" max="1440" value="${s.capture_merge_min}" ${ro}></label>
        <label>Limite de espaço das capturas (MB)<input type="number" name="capture_storage_mb" min="64" max="1000000" value="${s.capture_storage_mb}" ${ro}></label></div>
        <label class="inline"><input type="checkbox" name="capture_low_quality" ${s.capture_low_quality ? "checked" : ""} ${ro}> Guardar também rostos sem qualidade para comparar (borrados, de lado ou escuros)</label>
        <label class="inline"><input type="checkbox" name="store_match_templates" ${s.store_match_templates ? "checked" : ""} ${ro}> Guardar a assinatura cifrada das ocorrências e capturas (permite a busca forense)</label>
        <label class="inline"><input type="checkbox" name="alerts.popup" ${s.alerts?.popup ? "checked" : ""} ${ro}> Mostrar alerta na tela ao encontrar alguém de coleção com alerta</label>`).outerHTML}
    </div>
    ${d.editable ? `<div class="toolbar"><button class="primary">Salvar configurações</button><button type="button" id="fc-rl">Recarregar o serviço</button></div>` : `<p class="muted">Somente administradores com permissão de configurações podem alterar.</p>`}
  </form>
  <div class="grid-2" style="margin-top:16px"><div id="fc-models"></div><div id="fc-keys"></div></div></div>`));
  const f = $("#fc-sf", body);
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const n = (k) => Number(f.elements[k].value);
    const data = { detector: f.detector.value, recognizer: f.recognizer.value, candidates: n("candidates"), detect_conf: n("detect_conf"),
      analysis_fps: n("analysis_fps"), max_attempts: n("max_attempts"), queue_per_camera: n("queue_per_camera"), workers: n("workers"),
      unknown_dedup_s: n("unknown_dedup_s"), match_retention_days: n("match_retention_days"), storage_limit_mb: n("storage_limit_mb"),
      capture_retention_days: n("capture_retention_days"), capture_storage_mb: n("capture_storage_mb"), capture_merge_min: n("capture_merge_min"),
      capture_low_quality: f.capture_low_quality.checked, store_match_templates: f.store_match_templates.checked, alerts: { ...s.alerts, popup: f.elements["alerts.popup"].checked },
      thresholds: { ...s.thresholds, [f.recognizer.value]: n("threshold") }, quality: {} };
    // critério sem campo na tela: mantém o valor que já estava
    for (const k of Object.keys(q)) data.quality[k] = f.elements[`q.${k}`] ? n(`q.${k}`) : q[k];
    if (data.recognizer !== s.recognizer && !await ask("Trocar o modelo de reconhecimento reprocessa todas as fotos cadastradas (pode levar alguns minutos). Continuar?")) return;
    try { await api("/api/face/settings", { method: "PUT", body: { data } }); toast("Configurações salvas"); } catch (err) { showError(err); }
  });
  $("#fc-rl", body)?.addEventListener("click", async () => { try { await api("/api/face/service/reload", { method: "POST" }); toast("Serviço recarregado"); } catch (e) { showError(e); } });
  // Modelos e chaves
  $("#fc-models", body).replaceChildren(panel("Inventário de modelos", "list", `${table([["name", "Modelo"], ["version", "Versão"], ["license", "Licença"],
    ["status", "Situação", (v, m) => (v === "ok" ? `<span class="badge ok" title="SHA-256 ${esc(m.sha256)}">íntegro</span>` : `<span class="badge danger">${esc(m.erro || v)}</span>`)]], d.models)}
    <p class="muted">Só são aceitos modelos com licença de uso comercial declarada e hash conferido. ${d.editable && state.user.superadmin ? `<button id="fc-mreg" class="link">Registrar modelo próprio</button>` : ""}</p>`));
  $("#fc-mreg", body)?.addEventListener("click", () => {
    const m = openModal(`<h3>Registrar modelo</h3><form id="fc-mf" class="stack">
      <p class="muted">Copie o arquivo .onnx para a pasta <code>models</code> do servidor antes. O SHA-256 do arquivo é calculado e guardado no registro. Informe a licença e a origem: modelos sem licença de uso comercial são recusados.</p>
      <label>Arquivo<input name="file" required placeholder="meu_modelo.onnx"></label>
      <div class="row"><label>Tipo<select name="kind"><option value="reconhecimento">Reconhecimento</option><option value="detector">Detector</option></select></label>
        <label>Família<select name="family">${Object.entries(d.families.detector).concat(Object.entries(d.families.reconhecimento)).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label></div>
      <div class="row"><label>Nome<input name="name" required></label><label>Versão<input name="version" required></label></div>
      <div class="row"><label>Licença (SPDX ou contrato)<input name="license" required placeholder="Apache-2.0 / contrato nº"></label><label>Origem<input name="origin" required placeholder="URL ou fornecedor"></label></div>
      <label>Limiar calibrado (reconhecimento)<input type="number" name="threshold" step="0.01" min="0.2" max="0.95"></label>
      <label class="inline"><input type="checkbox" name="commercial_declared" required> Declaro que a licença permite uso comercial</label>
      <button class="primary">Registrar</button></form>`);
    $("#fc-mf", m).addEventListener("submit", async (e) => {
      e.preventDefault();
      const b = Object.fromEntries(new FormData(e.target));
      b.commercial_declared = e.target.commercial_declared.checked;
      b.threshold = b.threshold ? Number(b.threshold) : null;
      try { await api("/api/face/models", { method: "POST", body: b }); toast("Modelo registrado"); closeModal(); body.replaceChildren(); FC_VIEWS.config(body).then(() => paintIcons(body)); } catch (err) { showError(err); }
    });
  });
  const k = await api("/api/face/keys").catch(() => null);
  if (k) {
    $("#fc-keys", body).replaceChildren(panel("Criptografia dos dados biométricos", "lock", `<table class="fc-kv"><tr><th>Chave atual</th><td>versão ${k.current}</td></tr><tr><th>Versões guardadas</th><td>${k.versions.length}</td></tr>
      </table><p class="muted">${esc(k.algorithm || "")}</p>
      <p class="muted">Fotos e assinaturas faciais ficam cifradas no disco. A rotação gera uma chave nova e recifra tudo.</p>
      ${d.editable ? `<button id="fc-rot">Rotacionar chave agora</button>` : ""}`));
    $("#fc-rot", body)?.addEventListener("click", async () => {
      if (!await ask("Gerar uma nova chave e recifrar todas as fotos e assinaturas?")) return;
      try { const r = await api("/api/face/keys/rotate", { method: "POST" }); toast(`Chave rotacionada: ${r.templates ?? 0} assinaturas, ${r.fotos ?? 0} fotos`); } catch (e) { showError(e); }
    });
  }
  const diag = techBlock("Diagnóstico da aceleração", "placa de vídeo e versões usadas pelo reconhecimento facial");
  body.append(diag);
  let stop = null;
  diag.addEventListener("toggle", async () => {
    if (diag.open && !stop) { stop = () => {}; stop = await fcHardware($(".tech-body", diag)); }
  });
  return () => stop?.();
};

// ------------------------------------------------------------------ diagnóstico da aceleração (dentro de Configurações)
async function fcHardware(body) {
  const load = async () => {
    const d = await api("/api/face/hardware");
    const be = Object.entries(d.backends).map(([k, b]) => `<tr><th>${{ nvidia: "NVIDIA", amd: "AMD", intel: "Intel", cpu: "CPU" }[k] || esc(k)}</th>
      <td>${b.ok ? `<span class="badge ok">disponível</span>` : `<span class="badge">indisponível</span>`} ${esc(b.provider || "")}</td><td class="muted">${esc(b.detail || "")}</td></tr>`).join("");
    const svc = d.service || {};
    body.innerHTML = "";
    body.append(h(`<div class="grid-2">
      ${panel("Aceleração disponível", "pulse", `<table class="fc-kv fc-accel">${be}</table>
        <p class="muted">Em uso: <b>${esc(svc.backend_name || svc.backend || "nenhum (serviço não carregado)")}</b>${svc.failed_backends?.length ? ` · falharam: ${svc.failed_backends.map(esc).join(", ")}` : ""}.
        A escolha automática segue NVIDIA → Intel → CPU.</p>`).outerHTML}
      ${panel("Software", "list", `<table class="fc-kv">
        <tr><th>ONNX Runtime</th><td>${esc(d.onnxruntime || "—")}</td></tr>
        <tr><th>Provedores de execução</th><td>${d.providers.map(esc).join(", ")}</td></tr>
        <tr><th>Dispositivos OpenVINO</th><td>${d.openvino_devices.map(esc).join(", ") || "—"}</td></tr>
        <tr><th>nvidia-smi</th><td>${d.nvidia_smi ? "sim" : "não"}</td></tr>
        <tr><th>Decodificação de vídeo</th><td>${esc(d.decode_accel || "—")}</td></tr>
        </table>`).outerHTML}
    </div>`));
    paintIcons(body);
  };
  await load();
  const t = setInterval(() => { if (!offscreen(body)) load().catch(() => {}); }, 10000);
  return () => clearInterval(t);
}

// ------------------------------------------------------------------ LGPD
FC_VIEWS.lgpd = async (body) => {
  const [pol, rep, reqs] = await Promise.all([api("/api/face/policy"), api("/api/face/lgpd/report"), api("/api/face/lgpd/requests")]);
  const p = pol.policy;
  const KINDS = { acesso: "Acesso aos dados", correcao: "Correção", eliminacao: "Eliminação", portabilidade: "Portabilidade", revogacao: "Revogação do consentimento", informacao: "Informação sobre compartilhamento", oposicao: "Oposição ao tratamento" };
  const RST = { aberta: "Aberta", em_andamento: "Em andamento", atendida: "Atendida", indeferida: "Indeferida" };
  const c = rep.cadastros || {};
  body.append(h(`<div class="stack">
    ${panel("Política de uso", "lock", `${pol.ready ? `<p><span class="badge ok">Registrada</span> ${esc(p.finalidade)} · ${esc(p.base_legal)}</p>` : `<p class="warn-text">Registre a finalidade e a base legal antes de cadastrar pessoas ou ligar o reconhecimento facial.</p>`}
      <form id="fc-pol" class="stack">
        <label>Finalidade do tratamento<input name="finalidade" value="${esc(p.finalidade)}" placeholder="Ex.: controle de acesso de colaboradores à área restrita" required></label>
        <label>Base legal<select name="base_legal">${pol.legal_bases.map((b) => `<option ${b === p.base_legal ? "selected" : ""}>${esc(b)}</option>`).join("")}</select></label>
        <div class="row"><label>Encarregado / responsável<input name="responsavel" value="${esc(p.responsavel)}"></label><label>Contato para o titular<input name="contato_titular" value="${esc(p.contato_titular)}"></label></div>
        <div class="row"><label>Guardar eventos faciais por (dias)<input type="number" name="retencao_eventos_dias" min="1" max="3650" value="${p.retencao_eventos_dias}"></label>
          <label>Cadastro vence após (dias, 0 = sem prazo)<input type="number" name="retencao_cadastro_dias" min="0" max="3650" value="${p.retencao_cadastro_dias}"></label></div>
        <label class="inline"><input type="checkbox" name="aviso_no_local" ${p.aviso_no_local ? "checked" : ""}> Há aviso de reconhecimento facial no local</label>
        <label>Observações<textarea name="observacoes" rows="2">${esc(p.observacoes)}</textarea></label>
        <p class="muted">Toda correspondência passa por revisão humana; o sistema não toma nenhuma medida automática.</p>
        <button class="primary">Salvar política</button></form>`).outerHTML}
    <div class="grid-2">
      ${panel("Relatório de tratamento", "report", `<table class="fc-kv">
        <tr><th>Cadastros</th><td>${c.total ?? 0} (${c.ativos ?? 0} ativos)</td></tr>
        <tr><th>Com consentimento registrado</th><td>${c.com_consentimento ?? 0}</td></tr><tr><th>Com prazo de validade</th><td>${c.com_validade ?? 0}</td></tr>
        <tr><th>Ocorrências (30 dias)</th><td>${Object.entries(rep.correspondencias_30d || {}).map(([k, v]) => `${esc(FC_STATUS[k] || k)}: ${v}`).join(" · ") || "0"}</td></tr>
        <tr><th>Operações (30 dias)</th><td>${Object.entries(rep.operacoes_30d || {}).map(([k, v]) => `${esc(t(k))}: ${v}`).join(" · ") || "—"}</td></tr>
        <tr><th>Modelos</th><td>${esc(rep.configuracao?.detector || "")} · ${esc(rep.configuracao?.reconhecimento || "")}</td></tr>
        <tr><th>Retenção das ocorrências</th><td>${rep.retencao_eventos_dias} dias</td></tr></table>
        <div class="toolbar"><button id="fc-ripd">Baixar rascunho do RIPD</button><button id="fc-audit">Ver auditoria facial</button></div>`).outerHTML}
      ${panel("Solicitações dos titulares", "users", `<div id="fc-req"></div><button id="fc-rnew">Registrar solicitação</button>
        <p class="muted">Prazo de resposta sugerido: 15 dias. Para eliminação, exclua o cadastro em Pessoas (eliminação segura das fotos).</p>`).outerHTML}
    </div><div id="fc-aud"></div></div>`));
  $("#fc-pol", body).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const b = { ...p, ...Object.fromEntries(new FormData(f)) };
    b.aviso_no_local = f.aviso_no_local.checked; b.exige_validacao = true;
    for (const k of ["retencao_eventos_dias", "retencao_cadastro_dias"]) b[k] = Number(b[k]);
    b.similaridade_minima = Number(p.similaridade_minima || 0.45);
    try { await api("/api/face/policy", { method: "PUT", body: b }); toast("Política salva"); } catch (err) { showError(err); }
  });
  $("#fc-ripd", body).addEventListener("click", () => download("/api/face/lgpd/ripd"));
  $("#fc-audit", body).addEventListener("click", async () => {
    const rows = await api("/api/face/lgpd/audit?days=30");
    $("#fc-aud", body).replaceChildren(panel("Auditoria facial (30 dias)", "list", table([["ts", "Data/hora", (v) => fmtTime(v)], ["username", "Usuário"], ["action", "Ação"], ["target", "Alvo"],
      ["ok", "", (v) => (v ? "" : `<span class="badge danger">negado</span>`)]], rows, "Sem registros.")));
    paintIcons(body);
  });
  const drawReqs = (rows) => {
    $("#fc-req", body).innerHTML = table([["created_at", "Aberta em", (v) => fmtTime(v)], ["titular", "Titular"], ["kind", "Tipo", (v) => esc(KINDS[v] || v)],
      ["status", "Situação", (v, r) => `${esc(RST[v] || v)}${r.due_at && !["atendida", "indeferida"].includes(v) && r.due_at * 1000 < Date.now() ? ` <span class="badge danger">atrasada</span>` : ""}`],
      ["id", "", (v, r) => (["atendida", "indeferida"].includes(r.status) ? "" : `<button data-rq="${v}">Responder</button>`)]], rows, "Nenhuma solicitação registrada.");
    $$("[data-rq]", body).forEach((b) => b.addEventListener("click", () => {
      const m = openModal(`<h3>Responder solicitação</h3><form id="fc-rf" class="stack"><label>Situação<select name="status">${Object.entries(RST).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label>Resposta / justificativa<textarea name="response" rows="3" maxlength="2000"></textarea></label><button class="primary">Salvar</button></form>`);
      $("#fc-rf", m).addEventListener("submit", async (e) => {
        e.preventDefault();
        try { await api(`/api/face/lgpd/requests/${b.dataset.rq}`, { method: "PUT", body: Object.fromEntries(new FormData(e.target)) }); closeModal(); drawReqs((await api("/api/face/lgpd/requests")).rows); } catch (err) { showError(err); }
      });
    }));
  };
  drawReqs(reqs.rows);
  $("#fc-rnew", body).addEventListener("click", () => {
    const m = openModal(`<h3>Registrar solicitação do titular</h3><form id="fc-rn" class="stack">
      <label>Titular (nome ou identificação)<input name="titular" required maxlength="200"></label>
      <label>Tipo<select name="kind">${Object.entries(KINDS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
      <label>Código do cadastro (se houver)<input type="number" name="person_id" min="1"></label>
      <label>Descrição<textarea name="description" rows="3" maxlength="2000"></textarea></label><button class="primary">Registrar</button></form>`);
    $("#fc-rn", m).addEventListener("submit", async (e) => {
      e.preventDefault();
      const b = Object.fromEntries(new FormData(e.target));
      b.person_id = b.person_id ? Number(b.person_id) : null;
      try { await api("/api/face/lgpd/requests", { method: "POST", body: b }); closeModal(); drawReqs((await api("/api/face/lgpd/requests")).rows); } catch (err) { showError(err); }
    });
  });
};
