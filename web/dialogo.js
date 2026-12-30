"use strict";
// Janelas de confirmação e de pergunta do próprio programa. As do navegador (confirm, prompt, alert) mostram o
// endereço do servidor no alto ("127.0.0.1:37080 diz") e não seguem o visual. Usado pelo servidor e pela Central.
//   await ask("Excluir?")                      → true ou false
//   await askText("Nome:", "valor")            → o texto, ou null se cancelar
//   await askText("Lista:", "a", [["a", "A"]]) → uma das opções, ou null se cancelar
//   await askChoice("Excluir?", [[valor, rótulo, perigo]]) → o valor do botão, ou null se cancelar
// <dialog> modal fica acima de tudo, inclusive do mosaico em tela cheia e de outra janela aberta.

// O botão repete o verbo da pergunta ("Excluir a câmera…" → Excluir); vermelho quando apaga ou desliga algo
const DLG_VERBS = { Excluir: 1, Remover: 1, Apagar: 1, Descartar: 1, Revogar: 1, Desligar: 1, Zerar: 1, Tirar: 1, Limpar: 1,
  Juntar: 0, Fechar: 0, Reiniciar: 0, Esquecer: 0, Reverter: 0, Exigir: 0, Aplicar: 0, Suspender: 1 };

function openDialog(msg, { value, options, choices } = {}) {
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = t(text); return e; };
  return new Promise((resolve) => {
    const d = el("dialog", "dlg card"), f = el("form");
    const [title, ...rest] = String(msg).split(/\n+/).filter((x) => x.trim());
    const isInput = value !== undefined;
    const head = el("h3", "", title);
    head.id = "dlg-title";
    d.setAttribute("aria-labelledby", "dlg-title");
    f.append(head, ...rest.map((x) => el("p", "", x)));
    let input = null;
    if (isInput) {
      input = document.createElement(options ? "select" : "input");
      if (options) input.append(...options.map(([v, label]) => { const o = el("option", "", label); o.value = v; return o; }));
      else input.autocomplete = "off";
      input.value = value;
      input.setAttribute("aria-labelledby", "dlg-title");
      f.append(input);
    }
    let result = isInput || choices ? null : false;
    const close = (v) => { result = v; d.close(); };
    const bar = el("div", "dlg-bar"), cancel = el("button", "", "Cancelar");
    cancel.type = "button";
    cancel.addEventListener("click", () => d.close());
    bar.append(cancel);
    if (choices) {
      for (const [v, label, danger] of choices) {
        const b = el("button", danger ? "danger" : "primary", label);
        b.type = "button";
        b.addEventListener("click", () => close(v));
        bar.append(b);
      }
    } else {
      const verb = title.split(" ")[0].replace(/[^A-Za-zÀ-ú]/g, "");
      const known = !isInput && verb in DLG_VERBS;
      bar.append(el("button", known && DLG_VERBS[verb] ? "danger" : "primary", isInput ? "OK" : known ? verb : "Continuar"));
    }
    f.append(bar);
    f.addEventListener("submit", (e) => { e.preventDefault(); if (!choices) close(isInput ? input.value : true); });
    d.addEventListener("keydown", (e) => e.stopPropagation());   // Esc fecha só esta janela; atalhos da tela não disparam
    d.addEventListener("close", () => { d.remove(); resolve(result); });
    d.append(f);
    document.body.append(d);
    d.showModal();
    if (input) { input.focus(); input.select?.(); } else (choices ? cancel : bar.lastElementChild).focus();
  });
}
// Fechar o programa inteiro (Vision IA Cliente). Quem fecha as janelas é o próprio programa, da 2.0.13 em diante.
const inProgram = () => !!window.chrome?.webview;
const CLOSE_OLD_PROGRAM = "Para fechar por este botão, atualize o Vision IA Cliente deste computador. Por enquanto, feche no X da janela.";
function canCloseProgram() {
  const v = (/VisionIA-App\/([\d.]+)/.exec(navigator.userAgent)?.[1] || "").split(".").map(Number), min = [2, 0, 13];
  for (let i = 0; i < 3; i++) if ((v[i] || 0) !== min[i]) return (v[i] || 0) > min[i];
  return true;
}
const closeProgram = () => window.chrome.webview.postMessage("fechar-programa");

const ask = (msg) => openDialog(msg);
const askText = (msg, value = "", options = null) => openDialog(msg, { value, options });
const askChoice = (msg, choices) => openDialog(msg, { choices });
