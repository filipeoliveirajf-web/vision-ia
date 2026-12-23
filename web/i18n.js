"use strict";
// Idiomas da interface (português, inglês e espanhol), sem etapa de compilação.
// As telas continuam escritas em português; este arquivo troca, na hora em que aparecem na tela, os textos que
// estão no dicionário do idioma escolhido (web/i18n/<idioma>.js): textos inteiros, dicas (title), textos de exemplo
// (placeholder), rótulos de acessibilidade e as caixas de confirmação. Textos montados com valores (ex.: "3 câmeras
// online") entram como modelos com {0}, {1}… Dados digitados pelas pessoas (nomes de câmeras, pessoas, placas) não
// estão no dicionário e não mudam. Elementos com translate="no" ficam como estão.
// Carregado antes de app.js. Usado pelo servidor e pela Central.

const I18N_LANGS = { pt: "Português", en: "English", es: "Español" };
const I18N_LOCALES = { pt: "pt-BR", en: "en-US", es: "es-419" };
const LANG = (() => {
  let l = null;
  try { l = localStorage.getItem("vision.lang"); } catch { /* sem armazenamento local */ }
  if (!I18N_LANGS[l]) {
    const nav = (navigator.languages || [navigator.language || "pt"]).map((x) => String(x).slice(0, 2).toLowerCase());
    l = nav.find((x) => I18N_LANGS[x]) || "pt";
  }
  return l;
})();
const LOCALE = I18N_LOCALES[LANG];
document.documentElement.lang = LOCALE;

const I18N = {
  dict: new Map(),
  pats: [],          // [{re, out, key}] — modelos com {0}, {1}…
  add(dict, pats) {
    for (const [k, v] of Object.entries(dict || {})) if (v && v !== k) this.dict.set(k, v);
    for (const [k, v] of Object.entries(pats || {})) {
      if (!v || v === k) continue;
      const partes = k.split(/\{(\d+)\}/);
      let src = "^";
      const ordem = [];
      partes.forEach((p, i) => {
        if (i % 2) { src += "(.*?)"; ordem.push(Number(p)); } else src += p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      });
      // a parte fixa mais longa serve de filtro rápido (evita testar todos os modelos em cada texto)
      const chave = partes.filter((_, i) => i % 2 === 0).sort((a, b) => b.length - a.length)[0] || "";
      // modelo com pouco texto fixo (ex.: "{0} por {1}") só vale para valores curtos: não pode engolir uma frase
      const letras = partes.filter((_, i) => i % 2 === 0).join("").replace(/[^A-Za-zÀ-ú]/g, "").length;
      this.pats.push({ re: new RegExp(src + "$", "s"), ordem, out: v, chave, max: letras < 8 ? 24 : 80 });
    }
    this.pats.sort((a, b) => b.chave.length - a.chave.length);
  },
};
if (LANG !== "pt") document.write(`<script src="${document.currentScript?.src.replace(/i18n\.js(\?.*)?$/, "")}i18n/${LANG}.js"><\/script>`);

// Tradução de um texto (sem os espaços das pontas). Devolve o próprio texto quando não há tradução.
function t(s) {
  if (LANG === "pt" || s == null) return s;
  const str = String(s);
  const core = str.trim().replace(/\s+/g, " ");
  if (!core) return str;
  let tr = I18N.dict.get(core);
  if (tr === undefined) tr = i18nPattern(core);
  if (tr === undefined) return str;
  const ini = str.match(/^\s*/)[0], fim = str.match(/\s*$/)[0];
  return ini + tr + fim;
}
function i18nPattern(core) {
  for (const p of I18N.pats) {
    if (p.chave && !core.includes(p.chave)) continue;
    const m = core.match(p.re);
    if (!m || m.slice(1).some((x) => x.length > p.max)) continue;
    const vals = {};
    p.ordem.forEach((n, i) => { vals[n] = t(m[i + 1]); });   // o valor também pode ter tradução (ex.: "alta")
    return p.out.replace(/\{(\d+)\}/g, (_, n) => vals[n] ?? "");
  }
  return undefined;
}

// ------------------------------------------------------------------ tradução do que aparece na tela
const I18N_SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE", "KBD", "SAMP"]);
const I18N_ATTRS = ["title", "placeholder", "aria-label", "alt"];
function i18nSkip(el) {
  for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
    if (I18N_SKIP.has(e.tagName) || e.getAttribute("translate") === "no" || e.isContentEditable) return true;
  }
  return false;
}
function i18nText(node) {
  const v = node.nodeValue;
  if (!v || !/[A-Za-zÀ-ú]/.test(v)) return;
  const tr = t(v);
  if (tr !== v && !i18nSkip(node.parentElement)) node.nodeValue = tr;
}
function i18nAttrs(el) {
  for (const a of I18N_ATTRS) {
    const v = el.getAttribute(a);
    if (v) { const tr = t(v); if (tr !== v) el.setAttribute(a, tr); }
  }
  if (el.tagName === "INPUT" && /^(button|submit|reset)$/i.test(el.type) && el.value) {
    const tr = t(el.value); if (tr !== el.value) el.value = tr;
  }
}
function i18nTree(root) {
  if (LANG === "pt" || !root) return;
  if (root.nodeType === 3) { i18nText(root); return; }
  if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
  if (root.nodeType === 1) { if (i18nSkip(root)) return; i18nAttrs(root); }
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
    acceptNode: (n) => (n.nodeType === 1 && (I18N_SKIP.has(n.tagName) || n.getAttribute("translate") === "no")
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (n.nodeType === 3) i18nText(n); else i18nAttrs(n);
  }
}
if (LANG !== "pt") {
  const obs = new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === "childList") m.addedNodes.forEach(i18nTree);
      else if (m.type === "characterData") i18nText(m.target);
      else if (m.type === "attributes" && m.target.nodeType === 1) i18nAttrs(m.target);
    }
  });
  const start = () => {
    i18nTree(document.body);
    document.title = t(document.title);
    obs.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: I18N_ATTRS });
  };
  if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
  // caixas do navegador (confirmação, aviso, pergunta)
  const _confirm = window.confirm.bind(window), _alert = window.alert.bind(window), _prompt = window.prompt.bind(window);
  window.confirm = (msg) => _confirm(t(msg));
  window.alert = (msg) => _alert(t(msg));
  window.prompt = (msg, def) => _prompt(t(msg), def);
}

// Troca o idioma (guardado neste computador) e recarrega a página
function setLang(l) {
  if (!I18N_LANGS[l] || l === LANG) return;
  try { localStorage.setItem("vision.lang", l); } catch { /* sem armazenamento local */ }
  location.reload();
}
// Caixa de escolha do idioma, para a tela de entrada e para "Minha conta"
function langSelect(extraClass = "") {
  const sel = document.createElement("select");
  sel.className = `lang-select ${extraClass}`.trim();
  sel.setAttribute("translate", "no");
  sel.setAttribute("aria-label", "Idioma / Language / Idioma");
  for (const [k, v] of Object.entries(I18N_LANGS)) {
    const o = document.createElement("option");
    o.value = k; o.textContent = v; o.selected = k === LANG;
    sel.append(o);
  }
  sel.addEventListener("change", () => setLang(sel.value));
  return sel;
}

// Lugares marcados com data-lang-select (tela de entrada, barra da Central) recebem a caixa de idioma
function i18nFillSelects(root = document) {
  root.querySelectorAll("[data-lang-select]:not([data-filled])").forEach((el) => { el.dataset.filled = "1"; el.append(langSelect()); });
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => i18nFillSelects());
else i18nFillSelects();
