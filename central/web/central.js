/* Vision IA — Central de Infraestrutura. Telas com dados reais da API da Central (PostgreSQL). */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
let EU = null;
let atualizador = null;
let geracao = 0;   // cada navegação invalida respostas atrasadas da tela anterior

// ------------------------------------------------------------------ utilidades
function h(tag, attrs, ...filhos) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') el.style.cssText = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const f of filhos.flat()) {
    if (f === null || f === undefined || f === false) continue;
    el.append(f instanceof Node ? f : document.createTextNode(String(f)));
  }
  return el;
}

async function api(caminho, opcoes = {}) {
  const o = { method: opcoes.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (opcoes.body !== undefined) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(opcoes.body); }
  const r = await fetch(caminho, o);
  let dados = null;
  try { dados = await r.json(); } catch { dados = null; }
  if (r.status === 401 && !caminho.startsWith('/api/login')) { mostrarLogin(); throw new Error('Sessão encerrada'); }
  if (!r.ok) {
    let msg = dados && dados.detail;
    if (Array.isArray(msg)) msg = msg.map(d => d.msg).join('; ');
    throw new Error(msg || `Erro ${r.status}`);
  }
  return dados;
}

function aviso(texto, nivel) {
  const t = h('div', { class: 'toast' + (nivel ? ' ' + nivel : '') }, texto);
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 5000);
}

function quando(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'medium' });
}

function ha(ts) {
  if (!ts) return 'nunca';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `há ${Math.round(s)} s`;
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 86400) return `há ${Math.round(s / 3600)} h`;
  return `há ${Math.round(s / 86400)} dias`;
}

function duracao(s) {
  if (s === undefined || s === null || s < 0) return '—';
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${hh} h` : hh ? `${hh} h ${m} min` : `${m} min`;
}

const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
const valido = v => typeof v === 'number' && isFinite(v) && v >= 0;
const pct = v => valido(v) ? `${Math.round(v)}%` : '—';
const num = (v, casas = 0) => valido(v) ? v.toLocaleString('pt-BR', { maximumFractionDigits: casas }) : '—';

function barra(v) {
  if (!valido(v)) return h('span', { class: 'muted' }, '—');
  const cls = v >= 90 ? ' alta' : v >= 75 ? ' media' : '';
  return h('div', { class: 'vc-uso' }, pct(v), h('div', { class: 'vc-barra' + cls }, h('i', { style: `width:${Math.min(100, v)}%` })));
}

function estado(s) {
  if (s.revogado) return h('span', { class: 'vc-estado rev' }, 'revogado');
  if (s.online) return h('span', { class: 'vc-estado on' }, 'conectado');
  return h('span', { class: 'vc-estado off' }, s.ultimo_contato ? 'sem comunicação' : 'aguardando 1ª conexão');
}

const eAdmin = () => EU && EU.papel === 'admin';

function modal(titulo, corpo) {
  const c = $('#modal-content');
  c.replaceChildren(h('h3', {}, titulo), corpo);
  $('#modal').classList.remove('hidden');
  const primeiro = c.querySelector('input, select, textarea, button');
  if (primeiro) primeiro.focus();
}
function fecharModal() { $('#modal').classList.add('hidden'); $('#modal-content').replaceChildren(); }
$('#modal .modal-close').addEventListener('click', fecharModal);
$('#modal').addEventListener('click', e => { if (e.target.id === 'modal') fecharModal(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') fecharModal(); });

function formulario(campos, valores, aoSalvar, rotulo = 'Salvar') {
  const erro = h('p', { class: 'error' });
  const f = h('form', { class: 'vc-form' },
    campos.map(c => {
      let inp;
      if (c.tipo === 'select') {
        inp = h('select', { name: c.nome }, c.opcoes.map(([v, t]) => h('option', { value: v }, t)));
      } else if (c.tipo === 'textarea') {
        inp = h('textarea', { name: c.nome, rows: 3, maxlength: c.max });
      } else {
        inp = h('input', { name: c.nome, type: c.tipo || 'text', required: c.obrigatorio, maxlength: c.max,
                           minlength: c.min, autocomplete: c.auto || 'off', placeholder: c.dica });
      }
      const v = valores && valores[c.nome];
      if (v !== undefined && v !== null) inp.value = v;
      return h('label', {}, c.rotulo, inp);
    }),
    h('div', { class: 'vc-acoes' }, h('button', { class: 'primary', type: 'submit' }, rotulo),
      h('button', { type: 'button', onclick: fecharModal }, 'Cancelar')),
    erro);
  f.addEventListener('submit', async e => {
    e.preventDefault();
    erro.textContent = '';
    const dados = Object.fromEntries(new FormData(f).entries());
    const botao = f.querySelector('button[type=submit]');
    botao.disabled = true;
    try { await aoSalvar(dados); } catch (err) { erro.textContent = err.message; } finally { botao.disabled = false; }
  });
  return f;
}

// ------------------------------------------------------------------ gráfico de série temporal (uma medida por gráfico)
function grafico(titulo, pontos, campo, opcoes = {}) {
  const unidade = opcoes.unidade ?? '%';
  const serie = pontos.map(p => ({ t: p.t, v: valido(p[campo]) ? p[campo] : null }));
  const comValor = serie.filter(p => p.v !== null);
  const ultimo = comValor.length ? comValor[comValor.length - 1].v : null;
  const fmt = v => v === null ? '—' : (unidade === '%' ? `${Math.round(v)}%` : `${num(v, opcoes.casas ?? 0)}${unidade ? ' ' + unidade : ''}`);
  const caixa = h('div', { class: 'card vc-grafico' },
    h('h4', {}, titulo), h('div', { class: 'vc-atual' }, fmt(ultimo)));
  if (comValor.length < 2) {
    caixa.append(h('p', { class: 'empty' }, comValor.length ? 'Poucos dados no período' : 'Sem dados no período'));
    return caixa;
  }
  const H = 150, E = 40, D = 8, T = 8, B = 20;
  const t0 = serie[0].t, t1 = serie[serie.length - 1].t;
  let max = opcoes.max ?? Math.max(...comValor.map(p => p.v));
  if (!(max > 0)) max = 1;
  const ns = 'http://www.w3.org/2000/svg';
  const s = (tag, a) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(a)) el.setAttribute(k, v); return el; };
  const svg = s('svg', { role: 'img', 'aria-label': `${titulo}: último valor ${fmt(ultimo)}` });
  const passo = opcoes.passo || 60;
  const dica = $('#dica');
  let W = 0, x = null;
  const y = v => T + (H - T - B) * (1 - v / max);
  // desenhado na largura real (em pixels) do quadro: texto e linhas nunca ficam esticados; redesenha se a janela mudar
  const desenhar = largura => {
    W = Math.max(200, Math.round(largura));
    x = t => E + (W - E - D) * ((t - t0) / Math.max(1, t1 - t0));
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.replaceChildren();
    for (const f of [0, 0.5, 1]) {
      const yy = y(max * f);
      svg.append(s('line', { class: 'grade', x1: E, x2: W - D, y1: yy, y2: yy }));
      const tx = s('text', { x: E - 6, y: yy + 3.5, 'text-anchor': 'end' });
      tx.textContent = unidade === '%' ? `${Math.round(max * f)}%` : num(max * f, max < 10 ? 1 : 0);
      svg.append(tx);
    }
    for (const [tt, ancora] of [[t0, 'start'], [t1, 'end']]) {
      const tx = s('text', { x: x(tt), y: H - 5, 'text-anchor': ancora });
      tx.textContent = new Date(tt * 1000).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
      svg.append(tx);
    }
    // trechos sem dado (servidor desligado) ficam em branco: não se liga um ponto ao outro por cima do buraco
    let d = '', area = '', ini = null, ant = null;
    const fechar = () => { if (ini !== null) area += `L${x(ant.t).toFixed(1)},${y(0)}L${x(ini.t).toFixed(1)},${y(0)}Z`; };
    for (const p of serie) {
      if (p.v === null || (ant && p.t - ant.t > passo * 2.5)) { fechar(); ini = null; if (p.v === null) { ant = null; continue; } }
      const cmd = ini === null ? 'M' : 'L';
      d += `${cmd}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`;
      area += `${cmd}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`;
      if (ini === null) ini = p;
      ant = p;
    }
    fechar();
    svg.append(s('path', { class: 'area', d: area }), s('path', { class: 'linha', d }),
      s('line', { class: 'mira hidden', y1: T, y2: H - B }), s('circle', { class: 'ponto hidden', r: 4 }));
  };
  const mover = ev => {
    if (!x) return;
    const r = svg.getBoundingClientRect();
    const tx = t0 + (t1 - t0) * Math.min(1, Math.max(0, ((ev.clientX - r.left) - E) / (W - E - D)));
    let melhor = comValor[0];
    for (const p of comValor) if (Math.abs(p.t - tx) < Math.abs(melhor.t - tx)) melhor = p;
    const mira = svg.querySelector('.mira'), ponto = svg.querySelector('.ponto');
    mira.setAttribute('x1', x(melhor.t)); mira.setAttribute('x2', x(melhor.t));
    ponto.setAttribute('cx', x(melhor.t)); ponto.setAttribute('cy', y(melhor.v));
    mira.classList.remove('hidden'); ponto.classList.remove('hidden');
    dica.replaceChildren(h('b', {}, fmt(melhor.v)), h('span', {}, `${titulo} · ${quando(melhor.t)}`));
    dica.classList.remove('hidden');
    dica.style.left = `${Math.max(8, Math.min(window.innerWidth - dica.offsetWidth - 8, ev.clientX + 14))}px`;
    dica.style.top = `${Math.max(8, ev.clientY - dica.offsetHeight - 10)}px`;
  };
  const sair = () => { svg.querySelector('.mira')?.classList.add('hidden'); svg.querySelector('.ponto')?.classList.add('hidden'); dica.classList.add('hidden'); };
  svg.addEventListener('pointermove', mover);
  svg.addEventListener('pointerleave', sair);
  new ResizeObserver(e => { const w = e[0].contentRect.width; if (w && Math.round(w) !== W) desenhar(w); }).observe(svg);
  caixa.append(svg);
  return caixa;
}

function tabelaDeMetricas(pontos) {
  const cols = [['cpu', 'CPU'], ['ram', 'Memória'], ['disco', 'Disco'], ['gpu', 'GPU'], ['cameras_online', 'Câmeras on-line']];
  return h('details', { class: 'vc-tabela' }, h('summary', {}, 'Ver os valores em tabela'),
    h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Horário'), cols.map(([, t]) => h('th', { class: 'num' }, t)))),
      h('tbody', {}, pontos.slice().reverse().slice(0, 200).map(p => h('tr', {}, h('td', {}, quando(p.t)),
        cols.map(([c]) => h('td', { class: 'num' }, c === 'cameras_online' ? num(p[c], 1) : pct(p[c])))))))));
}

// ------------------------------------------------------------------ telas
const TELAS = {
  painel: { titulo: 'Painel global', sub: 'Todas as instalações conectadas à Central', render: telaPainel },
  instalacoes: { titulo: 'Instalações', sub: 'Locais atendidos e códigos de registro de servidores', render: telaInstalacoes },
  servidores: { titulo: 'Servidores', sub: 'Servidores Vision IA registrados na Central', render: telaServidores },
  servidor: { titulo: 'Servidor', sub: '', render: telaServidor, oculta: true },
  recursos: { titulo: 'Recursos', sub: 'Uso de processador, memória, disco e placas de vídeo agora', render: telaRecursos },
  alertas: { titulo: 'Alertas', sub: 'Problemas de infraestrutura detectados pela Central', render: telaAlertas },
  operacoes: { titulo: 'Operações', sub: 'Histórico de tudo o que foi feito na Central', render: telaOperacoes },
  usuarios: { titulo: 'Usuários', sub: 'Quem pode entrar na Central', render: telaUsuarios, admin: true },
  config: { titulo: 'Configurações', sub: 'Nome, endereço e certificados da Central', render: telaConfig },
};

function menu(ativa) {
  const nav = $('#sidenav');
  nav.replaceChildren(h('div', { class: 'nav-sec' }, 'Central'));
  for (const [id, t] of Object.entries(TELAS)) {
    if (t.oculta || (t.admin && !eAdmin())) continue;
    const on = id === ativa || (ativa === 'servidor' && id === 'servidores');
    nav.append(h('a', { class: 'nav-item' + (on ? ' on' : ''), href: `#/${id}`, style: 'text-decoration:none' },
      h('span', {}, t.titulo), id === 'alertas' && h('span', { class: 'nav-badge hidden', id: 'badge-alertas' })));
  }
}

async function navegar() {
  if (!EU) return;
  const [, nome = 'painel', arg] = location.hash.split('/');
  const tela = TELAS[nome] || TELAS.painel;
  clearInterval(atualizador);
  menu(TELAS[nome] ? nome : 'painel');
  $('#page-title').textContent = tela.titulo;
  $('#page-sub').textContent = tela.sub;
  const alvo = $('#conteudo');
  const minha = ++geracao;
  const desenhar = async () => {
    try {
      const novo = await tela.render(arg ? decodeURIComponent(arg) : undefined);
      if (minha !== geracao) return;
      if (novo) {
        alvo.replaceChildren(novo);
        if (novo.dataset.titulo) { $('#page-title').textContent = novo.dataset.titulo; $('#page-sub').textContent = novo.dataset.sub || ''; }
      }
    } catch (e) {
      if (minha !== geracao) return;
      alvo.replaceChildren(h('div', { class: 'card' }, h('p', { class: 'error' }, e.message)));
    }
    contarAlertas();
  };
  await desenhar();
  if (tela.atualizar !== false) atualizador = setInterval(() => { if (!document.hidden && $('#modal').classList.contains('hidden')) desenhar(); }, 15000);
}
window.addEventListener('hashchange', navegar);

async function contarAlertas() {
  try {
    const a = await api('/api/alertas?abertos=true&limite=1000');
    const b = $('#badge-alertas');
    if (b) { b.textContent = a.length; b.classList.toggle('hidden', !a.length); }
  } catch { /* sem sessão: o login aparece */ }
}

// ---------------- painel
async function telaPainel() {
  const p = await api('/api/painel');
  const kpi = (valor, rotulo, extra) => h('div', { class: 'vc-kpi' }, h('b', {}, valor, extra && h('small', {}, extra)), h('span', {}, rotulo));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'vc-kpis' },
      kpi(p.instalacoes, 'Instalações'),
      kpi(p.online, 'Servidores conectados', ` de ${p.servidores}`),
      kpi(num(p.cameras_online), 'Câmeras on-line', ` de ${num(p.cameras)}`),
      kpi(pct(p.cpu), 'CPU média (conectados)'),
      kpi(pct(p.ram), 'Memória média (conectados)'),
      kpi(p.alertas.length, 'Alertas abertos')),
    h('div', { class: 'grid-2' },
      h('div', { class: 'card' }, h('h3', {}, 'Instalações'),
        p.por_instalacao.length ? h('div', { class: 'table-wrap' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', {}, 'Instalação'), h('th', {}, 'Cidade'), h('th', { class: 'num' }, 'Servidores'), h('th', { class: 'num' }, 'Câmeras on-line'))),
          h('tbody', {}, p.por_instalacao.map(i => h('tr', { class: 'vc-link', onclick: () => { location.hash = `#/servidores/${i.uid}`; } },
            h('td', {}, i.nome, i.cliente && h('div', { class: 'muted' }, i.cliente)), h('td', {}, i.cidade || '—'),
            h('td', { class: 'num' }, `${i.online} / ${i.servidores}`), h('td', { class: 'num' }, `${num(i.cameras_online)} / ${num(i.cameras)}`))))))
          : h('p', { class: 'empty' }, 'Nenhuma instalação ainda. Crie uma em Instalações para gerar o código de registro do primeiro servidor.')),
      h('div', { class: 'card' }, h('h3', {}, 'Alertas abertos'),
        p.alertas.length ? h('div', { class: 'table-wrap' }, h('table', {}, h('tbody', {}, p.alertas.map(a => h('tr', {},
          h('td', { class: `vc-nivel-${a.nivel}` }, a.nivel), h('td', {}, a.mensagem, h('div', { class: 'muted' }, [a.instalacao, a.servidor].filter(Boolean).join(' · '))),
          h('td', { class: 'muted' }, ha(a.ts)))))))
          : h('p', { class: 'empty' }, 'Nenhum alerta aberto.'))));
}

// ---------------- instalações
const CAMPOS_INST = [
  { nome: 'nome', rotulo: 'Nome da instalação', obrigatorio: true, max: 120, dica: 'Ex.: Matriz, Filial Centro' },
  { nome: 'cliente', rotulo: 'Cliente (opcional)', max: 120 },
  { nome: 'endereco', rotulo: 'Endereço (opcional)', max: 200 },
  { nome: 'cidade', rotulo: 'Cidade (opcional)', max: 80 },
  { nome: 'observacoes', rotulo: 'Observações', tipo: 'textarea', max: 1000 },
];

async function mostrarCodigo(inst) {
  const horas = h('select', {}, [[24, '24 horas'], [72, '3 dias'], [168, '7 dias'], [1, '1 hora']].map(([v, t]) => h('option', { value: v }, t)));
  const saida = h('div', { class: 'stack' });
  const gerar = async () => {
    try {
      const c = await api(`/api/instalacoes/${inst.uid}/codigo`, { method: 'POST', body: { horas: Number(horas.value) } });
      const copiar = h('button', { type: 'button', onclick: async () => {
        try { await navigator.clipboard.writeText(c.codigo); aviso('Código copiado'); } catch { aviso('Selecione o código e copie com Ctrl+C'); }
      } }, 'Copiar');
      saida.replaceChildren(h('code', { class: 'vc-codigo' }, c.codigo),
        h('p', { class: 'muted' }, `Vale uma vez, até ${quando(c.expira)}. No servidor Vision IA: Manutenção › Central de Infraestrutura › Registrar.`), copiar);
    } catch (e) { saida.replaceChildren(h('p', { class: 'error' }, e.message)); }
  };
  modal(`Registrar servidor em “${inst.nome}”`, h('div', { class: 'stack' },
    h('p', { class: 'muted' }, 'O código leva o endereço da Central e a impressão digital do certificado dela. O servidor confere essa impressão antes de enviar qualquer dado.'),
    h('div', { class: 'row' }, h('label', {}, 'Validade', horas), h('button', { class: 'primary', type: 'button', onclick: gerar }, 'Gerar código')), saida));
}

async function telaInstalacoes() {
  const lista = await api('/api/instalacoes');
  const nova = () => modal('Nova instalação', formulario(CAMPOS_INST, {}, async d => {
    await api('/api/instalacoes', { method: 'POST', body: d }); fecharModal(); aviso('Instalação criada'); navegar();
  }, 'Criar'));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'instalação', 'instalações')), eAdmin() && h('button', { class: 'primary', onclick: nova }, 'Nova instalação')),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Nome'), h('th', {}, 'Cliente'), h('th', {}, 'Cidade'), h('th', { class: 'num' }, 'Servidores'), h('th', {}, ''))),
      h('tbody', {}, lista.map(i => h('tr', {},
        h('td', {}, h('a', { href: `#/servidores/${i.uid}` }, i.nome), i.endereco && h('div', { class: 'muted' }, i.endereco)),
        h('td', {}, i.cliente || '—'), h('td', {}, i.cidade || '—'), h('td', { class: 'num' }, `${i.online} / ${i.servidores}`),
        h('td', {}, eAdmin() && h('div', { class: 'vc-acoes' },
          h('button', { onclick: () => mostrarCodigo(i) }, 'Código de registro'),
          h('button', { onclick: () => modal('Alterar instalação', formulario(CAMPOS_INST, i, async d => {
            await api(`/api/instalacoes/${i.uid}`, { method: 'PUT', body: d }); fecharModal(); aviso('Instalação alterada'); navegar();
          })) }, 'Alterar'),
          h('button', { class: 'danger', onclick: async () => {
            if (!confirm(`Remover a instalação “${i.nome}”?`)) return;
            try { await api(`/api/instalacoes/${i.uid}`, { method: 'DELETE' }); aviso('Instalação removida'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
          } }, 'Remover'))))))))
      : h('p', { class: 'empty' }, 'Nenhuma instalação. Uma instalação é um local (empresa, filial, prédio) com um ou mais servidores Vision IA.')));
}

// ---------------- servidores
async function telaServidores(instalacao) {
  const [lista, insts] = await Promise.all([api('/api/servidores' + (instalacao ? `?instalacao=${encodeURIComponent(instalacao)}` : '')), api('/api/instalacoes')]);
  const filtro = h('select', { onchange: e => { location.hash = e.target.value ? `#/servidores/${e.target.value}` : '#/servidores'; } },
    h('option', { value: '' }, 'Todas as instalações'), insts.map(i => h('option', { value: i.uid, selected: i.uid === instalacao }, i.nome)));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'servidor', 'servidores')), filtro),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', {}, 'Instalação'), h('th', {}, 'Estado'), h('th', {}, 'Versão'),
        h('th', {}, 'CPU'), h('th', {}, 'Memória'), h('th', {}, 'Disco'), h('th', { class: 'num' }, 'Câmeras'), h('th', {}, 'Último contato'))),
      h('tbody', {}, lista.map(s => {
        const m = s.metricas || {};
        return h('tr', { class: 'vc-link', onclick: () => { location.hash = `#/servidor/${s.uid}`; } },
          h('td', {}, h('a', { href: `#/servidor/${s.uid}` }, s.nome || s.uid), s.id_local && h('div', { class: 'muted' }, `ID ${s.id_local}`)),
          h('td', {}, s.instalacao), h('td', {}, estado(s)), h('td', {}, s.versao || '—'),
          h('td', {}, barra(m.cpu)), h('td', {}, barra(m.ram)), h('td', {}, barra(m.disco)),
          h('td', { class: 'num' }, valido(m.cameras_total) ? `${num(m.cameras_online)} / ${num(m.cameras_total)}` : '—'),
          h('td', { class: 'muted' }, ha(s.ultimo_contato)));
      })))) : h('p', { class: 'empty' }, 'Nenhum servidor registrado. Gere um código de registro em Instalações e cole no servidor Vision IA.')));
}

let horasGrafico = 24;
async function telaServidor(uid) {
  const [s, m, insts] = await Promise.all([api(`/api/servidores/${uid}`), api(`/api/servidores/${uid}/metricas?horas=${horasGrafico}`), api('/api/instalacoes')]);
  const inv = s.inventario || {};
  const met = s.metricas || {};
  const periodo = h('div', { class: 'vc-filtros' }, h('span', { class: 'muted' }, 'Período:'),
    [[1, '1 hora'], [24, '24 horas'], [168, '7 dias'], [720, '30 dias']].map(([v, t]) =>
      h('button', { class: v === horasGrafico ? 'on' : '', onclick: () => { horasGrafico = v; navegar(); } }, t)));
  const acoes = eAdmin() && h('div', { class: 'vc-acoes' },
    !s.revogado && h('button', { onclick: async () => {
      try { const r = await api(`/api/servidores/${uid}/comandos`, { method: 'POST', body: { tipo: 'inventario' } });
        aviso(r.online ? 'Pedido enviado ao servidor' : 'Servidor fora do ar: o pedido vai quando ele voltar'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
    } }, 'Atualizar inventário'),
    !s.revogado && h('button', { onclick: () => {
      const sel = h('select', {}, insts.map(i => h('option', { value: i.uid, selected: i.uid === s.instalacao_uid }, i.nome)));
      modal('Mover para outra instalação', h('div', { class: 'vc-form' }, h('label', {}, 'Instalação', sel), h('div', { class: 'vc-acoes' },
        h('button', { class: 'primary', onclick: async () => {
          try { await api(`/api/servidores/${uid}`, { method: 'PUT', body: { instalacao_uid: sel.value } }); fecharModal(); aviso('Servidor movido'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
        } }, 'Mover'), h('button', { onclick: fecharModal }, 'Cancelar'))));
    } }, 'Mover'),
    !s.revogado && h('button', { class: 'danger', onclick: async () => {
      if (!confirm('Revogar o certificado deste servidor? Ele desconecta na hora e só volta com um novo código de registro. O monitoramento local continua funcionando.')) return;
      try { await api(`/api/servidores/${uid}/revogar`, { method: 'POST' }); aviso('Certificado revogado'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
    } }, 'Revogar certificado'),
    s.revogado && h('button', { class: 'danger', onclick: async () => {
      if (!confirm('Remover o servidor e todo o histórico de métricas dele da Central?')) return;
      try { await api(`/api/servidores/${uid}`, { method: 'DELETE' }); aviso('Servidor removido'); location.hash = '#/servidores'; } catch (e) { aviso(e.message, 'alta'); }
    } }, 'Remover da Central'));
  const dl = pares => h('dl', { class: 'vc-def' }, pares.filter(Boolean).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v === '' || v === null || v === undefined ? '—' : v)]));
  const pts = m.pontos;
  return h('div', { class: 'vc-pagina', 'data-titulo': s.nome || 'Servidor', 'data-sub': `${s.instalacao} · ${s.uid}` },
    h('div', { class: 'toolbar' }, h('h2', {}, estado(s)), acoes),
    h('div', { class: 'vc-kpis' },
      h('div', { class: 'vc-kpi' }, h('b', {}, pct(met.cpu)), h('span', {}, 'CPU agora')),
      h('div', { class: 'vc-kpi' }, h('b', {}, pct(met.ram)), h('span', {}, `Memória (${num(met.ram_usada_gb, 1)} de ${num(inv.ram_total_gb, 1)} GB)`)),
      h('div', { class: 'vc-kpi' }, h('b', {}, pct(met.disco)), h('span', {}, `Disco de gravação (${num(met.disco_livre_gb, 0)} GB livres)`)),
      h('div', { class: 'vc-kpi' }, h('b', {}, valido(met.cameras_total) ? `${num(met.cameras_online)}` : '—', valido(met.cameras_total) && h('small', {}, ` de ${num(met.cameras_total)}`)), h('span', {}, 'Câmeras on-line')),
      h('div', { class: 'vc-kpi' }, h('b', {}, num(met.fps, 0)), h('span', {}, 'Quadros por segundo recebidos')),
      h('div', { class: 'vc-kpi' }, h('b', {}, duracao(met.ativo_ha_s)), h('span', {}, 'Servidor ligado há'))),
    h('div', { class: 'toolbar' }, h('h2', {}, 'Histórico'), periodo),
    h('div', { class: 'vc-graficos' },
      grafico('CPU', pts, 'cpu', { max: 100, passo: m.passo_s }),
      grafico('Memória', pts, 'ram', { max: 100, passo: m.passo_s }),
      grafico('Disco de gravação', pts, 'disco', { max: 100, passo: m.passo_s }),
      grafico('Placa de vídeo (maior uso)', pts, 'gpu', { max: 100, passo: m.passo_s }),
      grafico('Câmeras on-line', pts, 'cameras_online', { unidade: '', passo: m.passo_s, casas: 1 }),
      grafico('Rede recebida', pts, 'rede_rx', { unidade: 'Mbit/s', passo: m.passo_s, casas: 1 })),
    pts.length ? tabelaDeMetricas(pts) : null,
    h('div', { class: 'grid-2' },
      h('div', { class: 'card' }, h('h3', {}, 'Servidor'), dl([
        ['Versão', s.versao], ['ID local', s.id_local], ['Código da instalação', s.codigo_instalacao],
        ['Funções', (s.funcoes || []).join(', ')], ['Conectado desde', s.online ? quando(s.conectado_desde) : '—'],
        ['Endereço de origem', s.origem], ['Último contato', quando(s.ultimo_contato)],
        ['Certificado vence', quando(s.cert_vence)], ['Inventário recebido', quando(s.inventario_em)]])),
      h('div', { class: 'card' }, h('h3', {}, 'Hardware'), dl([
        ['Sistema', inv.sistema], ['Processador', inv.processador],
        ['Núcleos / threads', inv.nucleos ? `${inv.nucleos} / ${inv.threads || '—'}` : null],
        ['Memória', valido(inv.ram_total_gb) ? `${num(inv.ram_total_gb, 1)} GB` : null],
        ['Aceleração de IA', [].concat(inv.aceleracao_ia || []).join(', ')],
        ...(inv.gpus || []).map((g, n) => [`Placa de vídeo ${n + 1}`, `${g.nome || '—'}${g.memoria_total_mb ? ` · ${num(g.memoria_total_mb / 1024, 1)} GB` : ''}`]),
        ...(inv.discos || []).map(d => [`Disco ${d.caminho}`, `${num(d.livre_gb, 0)} GB livres de ${num(d.total_gb, 0)} GB${d.tipo ? ` · ${d.tipo}` : ''}`]),
        ...(inv.redes || []).map(r => [`Rede ${r.nome}`, `${(r.enderecos || []).join(', ')}${r.velocidade_mbps ? ` · ${r.velocidade_mbps} Mbit/s` : ''}`]),
        ['Serviços ativos', [].concat(inv.servicos_ativos || []).join(', ')]]))),
    h('div', { class: 'card' }, h('h3', {}, `Câmeras (${(inv.cameras || []).length})`),
      (inv.cameras || []).length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Câmera'), h('th', {}, 'Setor'), h('th', {}, 'Estado'), h('th', {}, 'Gravação'), h('th', {}, 'IA'), h('th', {}, 'Identificador'))),
        h('tbody', {}, inv.cameras.map(c => h('tr', {}, h('td', {}, c.nome), h('td', {}, c.setor || '—'),
          h('td', {}, !c.ativa ? h('span', { class: 'muted' }, 'desativada') : h('span', { class: 'vc-estado ' + (c.online ? 'on' : 'off') }, c.online ? 'on-line' : 'sem imagem')),
          h('td', {}, c.grava ? 'sim' : 'não'), h('td', {}, c.ia ? 'sim' : 'não'), h('td', { class: 'muted' }, c.uid))))))
        : h('p', { class: 'empty' }, 'O servidor ainda não enviou a lista de câmeras.')),
    h('div', { class: 'grid-2' },
      h('div', { class: 'card' }, h('h3', {}, 'Alertas do servidor'), s.alertas.length ? h('table', {}, h('tbody', {}, s.alertas.map(a => h('tr', {},
        h('td', { class: `vc-nivel-${a.nivel}` }, a.nivel), h('td', {}, a.mensagem), h('td', { class: 'muted' }, quando(a.ts)),
        h('td', {}, a.resolvido_em ? h('span', { class: 'badge ok' }, 'resolvido') : h('span', { class: 'badge danger' }, 'aberto'))))))
        : h('p', { class: 'empty' }, 'Nenhum alerta.')),
      h('div', { class: 'card' }, h('h3', {}, 'Comandos'), s.comandos.length ? h('table', {}, h('tbody', {}, s.comandos.map(c => h('tr', {},
        h('td', {}, c.tipo), h('td', { class: 'muted' }, `${quando(c.criado)} · ${c.criado_por}`),
        h('td', {}, c.concluido_em ? h('span', { class: 'badge ' + (c.ok ? 'ok' : 'danger') }, c.ok ? 'feito' : 'falhou') : h('span', { class: 'badge warn' }, c.enviado_em ? 'enviado' : 'na fila')),
        h('td', { class: 'muted' }, c.detalhe || '')))))
        : h('p', { class: 'empty' }, 'Nenhum comando enviado.'))));
}

// ---------------- recursos
async function telaRecursos() {
  const lista = await api('/api/recursos');
  return h('div', { class: 'vc-pagina' }, h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', {}, 'Instalação'), h('th', {}, 'Processador'), h('th', {}, 'CPU'), h('th', {}, 'Memória'),
      h('th', {}, 'Disco'), h('th', {}, 'Placas de vídeo'), h('th', { class: 'num' }, 'Fila de IA'), h('th', { class: 'num' }, 'Rede (Mbit/s)'))),
    h('tbody', {}, lista.map(r => {
      const m = r.metricas || {};
      const gpus = m.gpus || [];
      return h('tr', { class: 'vc-link', onclick: () => { location.hash = `#/servidor/${r.uid}`; } },
        h('td', {}, h('span', { class: 'vc-estado ' + (r.online ? 'on' : 'off') }, r.nome)), h('td', {}, r.instalacao),
        h('td', { class: 'muted' }, r.processador || '—'),
        h('td', {}, r.online ? barra(m.cpu) : '—'), h('td', {}, r.online ? barra(m.ram) : '—'), h('td', {}, barra(m.disco)),
        h('td', {}, gpus.length ? gpus.map(g => h('div', {}, h('span', { class: 'muted' }, g.nome || 'GPU'), r.online ? barra(g.uso) : null)) : h('span', { class: 'muted' }, 'nenhuma')),
        h('td', { class: 'num' }, r.online ? num(m.fila_ia) : '—'),
        h('td', { class: 'num' }, r.online ? `↓ ${num(m.rede_rx_mbps, 1)} ↑ ${num(m.rede_tx_mbps, 1)}` : '—'));
    })))) : h('p', { class: 'empty' }, 'Nenhum servidor registrado.')),
  h('p', { class: 'muted' }, 'Valores da última medição de cada servidor (enviada a cada 15 segundos). Servidores sem comunicação mostram só o disco.'));
}

// ---------------- alertas
let alertasTodos = false;
async function telaAlertas() {
  const lista = await api(`/api/alertas?abertos=${!alertasTodos}&limite=500`);
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'alerta', 'alertas')),
      h('div', { class: 'vc-filtros' },
        h('button', { class: alertasTodos ? '' : 'on', onclick: () => { alertasTodos = false; navegar(); } }, 'Abertos'),
        h('button', { class: alertasTodos ? 'on' : '', onclick: () => { alertasTodos = true; navegar(); } }, 'Todos'))),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Nível'), h('th', {}, 'Alerta'), h('th', {}, 'Servidor'), h('th', {}, 'Início'), h('th', {}, 'Situação'), h('th', {}, ''))),
      h('tbody', {}, lista.map(a => h('tr', {},
        h('td', { class: `vc-nivel-${a.nivel}` }, a.nivel), h('td', {}, a.mensagem),
        h('td', {}, a.servidor_uid ? h('a', { href: `#/servidor/${a.servidor_uid}` }, a.servidor || a.servidor_uid) : '—', h('div', { class: 'muted' }, a.instalacao || '')),
        h('td', { class: 'muted' }, quando(a.ts)),
        h('td', {}, a.resolvido_em ? h('span', { class: 'badge ok' }, `resolvido ${quando(a.resolvido_em)}`)
          : a.reconhecido_em ? h('span', { class: 'badge warn' }, `visto por ${a.reconhecido_por}`) : h('span', { class: 'badge danger' }, 'aberto')),
        h('td', {}, !a.resolvido_em && !a.reconhecido_em && h('button', { onclick: async () => {
          try { await api(`/api/alertas/${a.id}/reconhecer`, { method: 'POST' }); navegar(); } catch (e) { aviso(e.message, 'alta'); }
        } }, 'Marcar como visto')))))))
      : h('p', { class: 'empty' }, alertasTodos ? 'Nenhum alerta registrado.' : 'Nenhum alerta aberto.')),
    h('p', { class: 'muted' }, 'Alertas abrem e fecham sozinhos: servidor sem comunicação, disco acima de 92%, memória acima de 95%, serviço com falha e câmeras sem imagem.'));
}

// ---------------- operações
async function telaOperacoes() {
  const lista = await api('/api/operacoes?limite=500');
  return h('div', { class: 'vc-pagina' }, h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Quando'), h('th', {}, 'Usuário'), h('th', {}, 'Ação'), h('th', {}, 'Alvo'), h('th', {}, 'Detalhes'), h('th', {}, 'IP'))),
    h('tbody', {}, lista.map(o => h('tr', {}, h('td', { class: 'muted' }, quando(o.ts)), h('td', {}, o.usuario || 'sistema'),
      h('td', {}, o.acao), h('td', {}, o.alvo || ''), h('td', { class: 'muted' }, o.detalhes ? JSON.stringify(o.detalhes) : ''),
      h('td', { class: 'muted' }, o.ip || '')))))) : h('p', { class: 'empty' }, 'Nenhuma operação registrada.')));
}

// ---------------- usuários
async function telaUsuarios() {
  const lista = await api('/api/usuarios');
  const novo = () => modal('Novo usuário', formulario([
    { nome: 'usuario', rotulo: 'Usuário', obrigatorio: true, max: 40, min: 3, dica: 'letras, números, ponto, hífen' },
    { nome: 'nome', rotulo: 'Nome', max: 80 },
    { nome: 'senha', rotulo: 'Senha (10+ caracteres, letras e números)', tipo: 'password', obrigatorio: true, min: 10, auto: 'new-password' },
    { nome: 'papel', rotulo: 'Permissão', tipo: 'select', opcoes: [['leitura', 'Só leitura'], ['admin', 'Administrador']] },
  ], {}, async d => { await api('/api/usuarios', { method: 'POST', body: d }); fecharModal(); aviso('Usuário criado'); navegar(); }, 'Criar'));
  const alterar = u => modal(`Alterar ${u.usuario}`, formulario([
    { nome: 'nome', rotulo: 'Nome', max: 80 },
    { nome: 'papel', rotulo: 'Permissão', tipo: 'select', opcoes: [['leitura', 'Só leitura'], ['admin', 'Administrador']] },
    { nome: 'ativo', rotulo: 'Situação', tipo: 'select', opcoes: [['1', 'Ativo'], ['0', 'Bloqueado']] },
    { nome: 'senha', rotulo: 'Nova senha (deixe em branco para manter)', tipo: 'password', min: 10, auto: 'new-password' },
  ], { ...u, ativo: u.ativo ? '1' : '0' }, async d => {
    const corpo = { nome: d.nome, papel: d.papel, ativo: d.ativo === '1' };
    if (d.senha) corpo.senha = d.senha;
    await api(`/api/usuarios/${u.id}`, { method: 'PUT', body: corpo }); fecharModal(); aviso('Usuário alterado'); navegar();
  }));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'usuário', 'usuários')), h('button', { class: 'primary', onclick: novo }, 'Novo usuário')),
    h('div', { class: 'card' }, h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Usuário'), h('th', {}, 'Nome'), h('th', {}, 'Permissão'), h('th', {}, 'Situação'), h('th', {}, 'Último acesso'), h('th', {}, ''))),
      h('tbody', {}, lista.map(u => h('tr', {}, h('td', {}, u.usuario), h('td', {}, u.nome || '—'),
        h('td', {}, u.papel === 'admin' ? 'Administrador' : 'Só leitura'),
        h('td', {}, u.ativo ? h('span', { class: 'badge ok' }, 'ativo') : h('span', { class: 'badge danger' }, 'bloqueado')),
        h('td', { class: 'muted' }, quando(u.ultimo_login)), h('td', {}, h('button', { onclick: () => alterar(u) }, 'Alterar')))))))));
}

// ---------------- configurações
async function telaConfig() {
  const c = await api('/api/config');
  const salvar = async d => {
    await api('/api/config', { method: 'PUT', body: d }); fecharModal(); aviso('Configuração salva'); carregarEu(); navegar();
  };
  return h('div', { class: 'vc-pagina' }, h('div', { class: 'grid-2' },
    h('div', { class: 'card' }, h('h3', {}, 'Central'), h('dl', { class: 'vc-def' },
      h('dt', {}, 'Nome'), h('dd', {}, c.nome), h('dt', {}, 'Endereço para os servidores'), h('dd', {}, c.endereco_publico),
      h('dt', {}, 'Porta da interface (HTTPS)'), h('dd', {}, c.porta_web), h('dt', {}, 'Porta dos servidores (gRPC com mTLS)'), h('dd', {}, c.porta_grpc),
      h('dt', {}, 'Guardar métricas por'), h('dd', {}, `${c.retencao_metricas_dias} dias`),
      h('dt', {}, 'Servidor sem comunicação após'), h('dd', {}, `${c.limite_silencio_s} segundos`),
      h('dt', {}, 'Versão'), h('dd', {}, `${c.versao} (banco ${c.schema})`)),
      eAdmin() && h('div', { class: 'vc-acoes', style: 'margin-top:12px' },
        h('button', { onclick: () => modal('Alterar a Central', formulario([
          { nome: 'nome', rotulo: 'Nome da Central', max: 80, obrigatorio: true },
          { nome: 'endereco_publico', rotulo: 'Endereço (nome ou IP) que os servidores usam para chegar à Central', max: 200, obrigatorio: true },
        ], c, salvar)) }, 'Alterar'))),
    h('div', { class: 'card' }, h('h3', {}, 'Certificados'),
      h('p', { class: 'muted' }, 'A Central tem a própria autoridade certificadora. Cada servidor registrado recebe um certificado dela e só conecta com ele (TLS com certificado dos dois lados). Os códigos de registro levam esta impressão digital:'),
      h('code', { class: 'vc-codigo' }, c.ac_impressao),
      h('p', { class: 'muted' }, 'Endereços novos valem para códigos gerados depois da mudança. Servidores já registrados continuam conectando pelo endereço que usaram no registro.'))),
  h('div', { class: 'card' }, h('h3', {}, 'Minha senha'), formulario([
    { nome: 'atual', rotulo: 'Senha atual', tipo: 'password', obrigatorio: true, auto: 'current-password' },
    { nome: 'nova', rotulo: 'Nova senha (10+ caracteres, letras e números)', tipo: 'password', obrigatorio: true, min: 10, auto: 'new-password' },
  ], {}, async d => { await api('/api/eu/senha', { method: 'POST', body: d }); aviso('Senha trocada'); navegar(); }, 'Trocar senha')));
}
TELAS.config.atualizar = false;
TELAS.usuarios.atualizar = false;

// ------------------------------------------------------------------ entrada
function mostrar(id) {
  for (const x of ['login', 'troca', 'shell']) $('#' + x).classList.toggle('hidden', x !== id);
}
function mostrarLogin() { EU = null; clearInterval(atualizador); mostrar('login'); $('#login-form [name=usuario]').focus(); }

async function carregarEu() {
  EU = await api('/api/eu');
  $('#user-name').textContent = EU.nome || EU.usuario;
  $('#user-role').textContent = EU.papel === 'admin' ? 'Administrador' : 'Só leitura';
  $('#user-avatar').textContent = (EU.nome || EU.usuario).slice(0, 1).toUpperCase();
  $('#top-central').textContent = EU.central;
  $('#side-version').textContent = `Central ${EU.versao}`;
  document.title = `${EU.central} — Vision IA`;
}

async function iniciar() {
  try { await carregarEu(); } catch { mostrarLogin(); return; }
  if (EU.trocar_senha) { mostrar('troca'); return; }
  mostrar('shell');
  navegar();
}

$('#login-form').addEventListener('submit', async e => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target).entries());
  $('#login-error').textContent = '';
  try { await api('/api/login', { method: 'POST', body: d }); e.target.reset(); iniciar(); } catch (err) { $('#login-error').textContent = err.message; }
});

$('#troca-form').addEventListener('submit', async e => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target).entries());
  $('#troca-error').textContent = '';
  if (d.nova !== d.nova2) { $('#troca-error').textContent = 'As duas senhas novas não são iguais'; return; }
  try { await api('/api/eu/senha', { method: 'POST', body: { atual: d.atual, nova: d.nova } }); e.target.reset(); iniciar(); } catch (err) { $('#troca-error').textContent = err.message; }
});

$('#logout').addEventListener('click', async () => { try { await api('/api/logout', { method: 'POST' }); } catch { /* já saiu */ } mostrarLogin(); });

iniciar();
