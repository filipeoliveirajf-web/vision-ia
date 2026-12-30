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
  return new Date(ts * 1000).toLocaleString(LOCALE, { dateStyle: 'short', timeStyle: 'medium' });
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
  if (s < 60) return `${Math.round(s)} s`;
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${hh} h` : hh ? `${hh} h ${m} min` : `${m} min`;
}

const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
const valido = v => typeof v === 'number' && isFinite(v) && v >= 0;
const pct = v => valido(v) ? `${Math.round(v)}%` : '—';
const num = (v, casas = 0) => valido(v) ? v.toLocaleString(LOCALE, { maximumFractionDigits: casas }) : '—';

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
const PAPEL_NOME = { admin: 'Administrador', leitura: 'Só leitura', operador: 'Operador' };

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
      tx.textContent = new Date(tt * 1000).toLocaleString(LOCALE, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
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
  mapa: { titulo: 'Mapa de infraestrutura', sub: 'Servidores de cada instalação, limites, capacidade da IA e câmeras', render: telaMapa },
  cameras: { titulo: 'Câmeras', sub: 'Onde cada câmera roda, transferência entre servidores', render: telaCameras },
  distribuicao: { titulo: 'Distribuição', sub: 'Modo, reserva, limites, sugestões e histórico de transferências', render: telaDistribuicao },
  analiticos: { titulo: 'Analíticos', sub: 'Tarefas de IA de cada câmera: ritmo, prioridade, estado e erros', render: telaAnaliticos },
  alertas: { titulo: 'Alertas', sub: 'Infraestrutura e alertas recebidos dos servidores', render: telaAlertas },
  eventos: { titulo: 'Eventos', sub: 'Eventos recebidos dos servidores (fila de saída sincronizada)', render: telaEventos, atualizar: false },
  auditoria: { titulo: 'Auditoria', sub: 'Quem fez o quê nos servidores e na Central', render: telaAuditoria, atualizar: false },
  sincronizacao: { titulo: 'Sincronização', sub: 'Fila de cada servidor, atraso, disponibilidade e reenvios', render: telaSincronizacao },
  operacoes: { titulo: 'Auditoria', sub: 'Quem fez o quê nos servidores e na Central', render: () => { auditoriaOrigem = 'central'; return telaAuditoria(); }, oculta: true, atualizar: false },
  licenciamento: { titulo: 'Licenciamento', sub: 'Licença de central e a cota de cada servidor', render: telaLicenciamento },
  usuarios: { titulo: 'Usuários', sub: 'Quem pode entrar na Central', render: telaUsuarios, admin: true },
  seguranca: { titulo: 'Segurança', sub: 'Verificação em duas etapas e backup cifrado da Central', render: telaSeguranca, admin: true, atualizar: false },
  atualizacoes: { titulo: 'Atualizações', sub: 'Pacotes do fornecedor aplicados aos servidores em lotes, com verificação e reversão', render: telaAtualizacoes, admin: true },
  configservidores: { titulo: 'Configuração dos servidores', sub: 'Backup, HTTPS e capturas definidos aqui chegam a cada servidor (os desligados recebem quando voltarem)', render: telaConfigServidores, admin: true, atualizar: false },
  config: { titulo: 'Configurações', sub: 'Nome, endereço e certificados da Central', render: telaConfig },
  // operação (D6): o operador só vê estas; o administrador vê também
  aovivo: { titulo: 'Ao vivo', sub: 'Câmeras das instalações que você acompanha, direto do local', render: telaAoVivo, op: true, atualizar: false },
  busca: { titulo: 'Busca', sub: 'Eventos, placas e rostos em todos os locais', render: telaBusca, op: true, atualizar: false,
    mostrar: () => temPerm('eventos') || temPerm('placas') || temPerm('faces') },
  gravacoes: { titulo: 'Gravações', sub: 'Trechos gravados nos servidores dos locais', render: telaGravacoes, op: true, atualizar: false,
    mostrar: () => temPerm('gravacoes') },
};
const telaInicial = () => (eOperador() ? 'aovivo' : 'painel');
const telaPermitida = id => { const t = TELAS[id]; return !!t && (!t.admin || eAdmin()) && (!eOperador() || t.op) && (!t.op || !t.mostrar || t.mostrar()) && (!t.op || eOperador() || eAdmin()); };

// Menu em grupos. Telas parecidas formam uma família: uma entrada no menu e abas no alto da tela.
const FAMILIAS = {
  servidores: { rotulo: 'Servidores', telas: ['servidores', 'recursos', 'mapa'] },
  cameras: { rotulo: 'Câmeras', telas: ['cameras', 'distribuicao', 'analiticos'] },
  alertas: { rotulo: 'Alertas e registros', telas: ['alertas', 'eventos', 'sincronizacao', 'auditoria'] },
  config: { rotulo: 'Configurações', telas: ['config', 'configservidores', 'seguranca'] },
};
const MENU = [
  [null, ['painel']],
  ['Infraestrutura', ['instalacoes', 'servidores', 'cameras']],
  ['Acompanhamento', ['alertas']],
  ['Administração', ['licenciamento', 'usuarios', 'atualizacoes', 'config']],
  ['Operação', ['aovivo', 'busca', 'gravacoes']],
];
const familiaDe = id => Object.keys(FAMILIAS).find(f => FAMILIAS[f].telas.includes(id)) || (id === 'servidor' ? 'servidores' : null);
const telasDaFamilia = f => FAMILIAS[f].telas.filter(telaPermitida);

function abasDaFamilia(ativa) {
  const f = familiaDe(ativa);
  if (!f || ativa === 'servidor') return null;
  const telas = telasDaFamilia(f);
  if (telas.length < 2) return null;
  return h('nav', { class: 'fc-nav fam-nav', 'aria-label': FAMILIAS[f].rotulo },
    ...telas.map(id => h('a', { class: id === ativa ? 'on' : '', href: `#/${id}`, style: 'text-decoration:none' }, TELAS[id].titulo)));
}

function menu(ativa) {
  const nav = $('#sidenav');
  nav.replaceChildren();
  const famAtiva = familiaDe(ativa) || ativa;
  for (const [secao, ids] of MENU) {
    const itens = ids.map(id => (FAMILIAS[id] ? telasDaFamilia(id)[0] : id)).filter(id => id && telaPermitida(id));
    if (!itens.length) continue;
    if (secao) nav.append(h('div', { class: 'nav-sec' }, secao));
    for (const id of itens) {
      const f = familiaDe(id);
      const rotulo = f ? FAMILIAS[f].rotulo : TELAS[id].titulo;
      nav.append(h('a', { class: 'nav-item' + ((f || id) === famAtiva ? ' on' : ''), href: `#/${id}`, style: 'text-decoration:none' },
        h('span', {}, rotulo), f === 'alertas' && h('span', { class: 'nav-badge hidden', id: 'badge-alertas' })));
    }
  }
  const on = nav.querySelector('.nav-item.on');   // no celular o menu é uma faixa rolável: mostra a tela atual
  if (on && nav.scrollWidth > nav.clientWidth) on.scrollIntoView({ block: 'nearest', inline: 'center' });
}

async function navegar() {
  if (!EU) return;
  let [, nome = telaInicial(), arg] = location.hash.split('/');
  if (!telaPermitida(nome)) { nome = telaInicial(); arg = undefined; }
  const tela = TELAS[nome];
  clearInterval(atualizador);
  if (aoSair) { try { aoSair(); } catch { /* tela já fechada */ } aoSair = null; }
  menu(nome);
  $('#page-title').textContent = tela.titulo;
  $('#page-sub').textContent = tela.sub;
  const alvo = $('#conteudo');
  const minha = ++geracao;
  const desenhar = async () => {
    try {
      const novo = await tela.render(arg ? decodeURIComponent(arg) : undefined);
      if (minha !== geracao) return;
      if (novo) {
        const abas = abasDaFamilia(nome);
        if (abas) alvo.replaceChildren(abas, novo); else alvo.replaceChildren(novo);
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
  if (eOperador()) return;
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
            if (!await ask(`Remover a instalação “${i.nome}”?`)) return;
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
  const [s, m, insts, disp] = await Promise.all([api(`/api/servidores/${uid}`), api(`/api/servidores/${uid}/metricas?horas=${horasGrafico}`),
    api('/api/instalacoes'), api(`/api/servidores/${uid}/disponibilidade`)]);
  const inv = s.inventario || {};
  const met = s.metricas || {};
  const periodo = h('div', { class: 'vc-filtros' }, h('span', { class: 'muted' }, 'Período:'),
    [[1, '1 hora'], [24, '24 horas'], [168, '7 dias'], [720, '30 dias']].map(([v, t]) =>
      h('button', { class: v === horasGrafico ? 'on' : '', onclick: () => { horasGrafico = v; navegar(); } }, t)));
  const abrirPainel = async botao => {
    const janela = window.open('', '_blank');   // aberta no clique (o navegador não bloqueia)
    botao.disabled = true;
    try {
      const r = await api(`/api/servidores/${uid}/painel`, { method: 'POST' });
      if (janela) { janela.opener = null; janela.location.href = r.url; } else location.href = r.url;
      aviso(`Abrindo o painel como ${r.perfil_nome.toLowerCase()}${r.online ? '' : ' (o servidor aparece fora do ar para a Central)'}`);
    } catch (e) { if (janela) janela.close(); aviso(e.message, 'danger'); }
    botao.disabled = false;
  };
  const painel = !s.revogado && EU.perfil_servidores && h('button', { class: 'primary', onclick: e => abrirPainel(e.currentTarget) }, 'Abrir painel do servidor');
  const acoes = (eAdmin() || painel) && h('div', { class: 'vc-acoes' }, painel || null,
    eAdmin() && !s.revogado && h('button', { onclick: async () => {
      try { const r = await api(`/api/servidores/${uid}/comandos`, { method: 'POST', body: { tipo: 'inventario' } });
        aviso(r.online ? 'Pedido enviado ao servidor' : 'Servidor fora do ar: o pedido vai quando ele voltar'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
    } }, 'Atualizar inventário'),
    eAdmin() && !s.revogado && h('button', { onclick: () => {
      const sel = h('select', {}, insts.map(i => h('option', { value: i.uid, selected: i.uid === s.instalacao_uid }, i.nome)));
      modal('Mover para outra instalação', h('div', { class: 'vc-form' }, h('label', {}, 'Instalação', sel), h('div', { class: 'vc-acoes' },
        h('button', { class: 'primary', onclick: async () => {
          try { await api(`/api/servidores/${uid}`, { method: 'PUT', body: { instalacao_uid: sel.value } }); fecharModal(); aviso('Servidor movido'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
        } }, 'Mover'), h('button', { onclick: fecharModal }, 'Cancelar'))));
    } }, 'Mover'),
    eAdmin() && !s.revogado && h('button', { class: 'danger', onclick: async () => {
      if (!await ask('Revogar o certificado deste servidor? Ele desconecta na hora e só volta com um novo código de registro. O monitoramento local continua funcionando.')) return;
      try { await api(`/api/servidores/${uid}/revogar`, { method: 'POST' }); aviso('Certificado revogado'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
    } }, 'Revogar certificado'),
    eAdmin() && s.revogado && h('button', { class: 'danger', onclick: async () => {
      if (!await ask('Remover o servidor e todo o histórico de métricas dele da Central?')) return;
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
    h('div', { class: 'grid-2' },
      h('div', { class: 'card' }, h('h3', {}, 'Sincronização'), dl([
        ['Itens na fila do servidor', num(s.sync_pendentes)],
        ['Mais antigo na fila', s.sync_pendentes && s.sync_mais_antigo ? `${quando(s.sync_mais_antigo)} (${ha(s.sync_mais_antigo)})` : '—'],
        ['Último lote recebido', s.sync_em ? `${quando(s.sync_em)} · até o item ${num(s.sync_seq)}` : 'nenhum ainda'],
        ['Itens recebidos', num(s.sync_recebidos)], ['Reenvios ignorados (já recebidos)', num(s.sync_repetidos)],
        ['Descartados no servidor (sem conexão)', num(s.sync_descartados)]]),
        h('div', { class: 'vc-acoes' }, h('a', { href: '#/eventos', onclick: () => { filtroEventos.servidor = uid; } }, 'Ver eventos deste servidor'),
          h('a', { href: '#/auditoria', onclick: () => { filtroAuditoria.servidor = uid; auditoriaOrigem = 'servidores'; } }, 'Ver auditoria'))),
      h('div', { class: 'card' }, h('h3', {}, 'Disponibilidade'), dl([
        ['Últimas 24 horas', dispTexto(disp.h24)], ['Últimos 7 dias', dispTexto(disp.d7)], ['Últimos 30 dias', dispTexto(disp.d30)]]),
        disp.quedas.length ? h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Sem conexão desde'), h('th', {}, 'Até'), h('th', {}, 'Duração'), h('th', {}, 'Motivo'))),
          h('tbody', {}, disp.quedas.slice(0, 15).map(q => h('tr', {}, h('td', { class: 'muted' }, quando(q.inicio)),
            h('td', { class: 'muted' }, q.fim ? quando(q.fim) : h('span', { class: 'badge danger' }, 'agora')), h('td', {}, duracao(q.duracao_s)), h('td', { class: 'muted' }, q.motivo || '')))))
          : h('p', { class: 'empty' }, 'Nenhuma queda de conexão nos últimos 30 dias.'))),
    cartaoOperadores(s),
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

// Como as estações dos operadores chegam a este servidor para o vídeo direto (D6)
function cartaoOperadores(s) {
  const ac = s.acesso_operadores || {};
  const alterar = () => {
    const campo = h('input', { value: s.endereco_operadores || '', maxlength: 200, placeholder: 'ex.: 10.0.5.20 ou servidor-loja.local:37443' });
    const erro = h('p', { class: 'error' });
    const f = h('form', { class: 'vc-form' }, h('p', { class: 'muted' }, 'Endereço (e porta HTTPS, se for diferente) que as estações dos operadores usam para chegar a este servidor. ',
      'Deixe em branco para usar o endereço de rede informado pelo próprio servidor.'), h('label', {}, 'Endereço', campo),
      h('div', { class: 'vc-acoes' }, h('button', { class: 'primary', type: 'submit' }, 'Salvar'), h('button', { type: 'button', onclick: fecharModal }, 'Cancelar')), erro);
    f.addEventListener('submit', async e => {
      e.preventDefault();
      try { await api(`/api/servidores/${s.uid}/endereco-operadores`, { method: 'PUT', body: { endereco: campo.value.trim() } }); acessoOp.limpar(); fecharModal(); aviso('Endereço salvo'); navegar(); }
      catch (err) { erro.textContent = err.message; }
    });
    modal('Endereço para operadores', f);
  };
  return h('div', { class: 'card' }, h('h3', {}, 'Acesso dos operadores'),
    h('dl', { class: 'vc-def' }, h('dt', {}, 'Vídeo direto em'), h('dd', {}, ac.url || h('span', { class: 'vc-nivel-alta' }, ac.motivo || '—')),
      h('dt', {}, 'Endereço definido'), h('dd', {}, s.endereco_operadores || h('span', { class: 'muted' }, 'automático (rede do servidor)')),
      h('dt', {}, 'Certificado (SHA-256)'), h('dd', { class: 'muted' }, ac.sha256 || '—')),
    eAdmin() && !s.revogado && h('div', { class: 'vc-acoes' }, h('button', { onclick: alterar }, 'Alterar endereço')));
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
let alertasOrigem = 'infra';
const SITUACAO = { novo: 'novo', em_atendimento: 'em atendimento', encaminhado: 'encaminhado', resolvido: 'resolvido',
  falso_positivo: 'falso positivo', encerrado: 'encerrado' };
const FECHADA = s => ['resolvido', 'falso_positivo', 'encerrado'].includes(s);
const PRIORIDADE = { critica: 'crítica', alta: 'alta', media: 'média', baixa: 'baixa' };

function selo(situacao) {
  const cls = FECHADA(situacao) ? 'ok' : situacao === 'novo' ? 'danger' : 'warn';
  return h('span', { class: 'badge ' + cls }, SITUACAO[situacao] || situacao || '—');
}

function tabelaEventos(lista) {
  return h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Quando'), h('th', {}, 'Prioridade'), h('th', {}, 'Evento'), h('th', {}, 'Câmera'),
      h('th', {}, 'Servidor'), h('th', {}, 'Situação'))),
    h('tbody', {}, lista.map(e => h('tr', { class: 'vc-link', onclick: () => detalheEvento(e) },
      h('td', { class: 'muted' }, quando(e.ts)),
      h('td', { class: `vc-nivel-${e.prioridade === 'critica' ? 'alta' : e.prioridade}` }, PRIORIDADE[e.prioridade] || e.prioridade || '—'),
      h('td', {}, e.titulo, h('div', { class: 'muted' }, e.tipo_nome || e.tipo)),
      h('td', {}, e.camera_nome || '—'),
      h('td', {}, e.servidor || '(removido)', h('div', { class: 'muted' }, e.instalacao || '')),
      h('td', {}, selo(e.situacao), e.atendido_por && h('div', { class: 'muted' }, e.atendido_por)))))));
}

function detalheEvento(e) {
  const dl = pares => h('dl', { class: 'vc-def' }, pares.filter(Boolean).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v === '' || v === null || v === undefined ? '—' : v)]));
  modal(e.titulo, h('div', {},
    dl([['Tipo', e.tipo_nome || e.tipo], ['Prioridade', PRIORIDADE[e.prioridade] || e.prioridade], ['Situação', SITUACAO[e.situacao] || e.situacao],
      ['Atendido por', e.atendido_por], ['Revisão', e.validacao], ['Quando', quando(e.ts)], ['Câmera', e.camera_nome],
      ['Servidor', `${e.servidor || '(removido)'} · ${e.instalacao || ''}`], ['Número no servidor', e.id_local],
      ['Recebido pela Central', quando(e.recebido)], ['Última alteração recebida', e.alterado ? quando(e.alterado) : null],
      ['Foto', e.tem_foto ? 'guardada no servidor local (abra o evento no Vision IA do servidor)' : 'sem foto'],
      ['Identificador', e.uid]]),
    e.dados && Object.keys(e.dados).length ? h('pre', { class: 'vc-codigo' }, JSON.stringify(e.dados, null, 2)) : null,
    h('div', { class: 'vc-acoes' }, h('button', { onclick: fecharModal }, 'Fechar'))));
}

async function telaAlertas() {
  const abas = h('div', { class: 'vc-filtros' },
    h('button', { class: alertasOrigem === 'infra' ? 'on' : '', onclick: () => { alertasOrigem = 'infra'; navegar(); } }, 'Infraestrutura'),
    h('button', { class: alertasOrigem === 'servidores' ? 'on' : '', onclick: () => { alertasOrigem = 'servidores'; navegar(); } }, 'Dos servidores'),
    h('span', { class: 'muted' }, '·'),
    h('button', { class: alertasTodos ? '' : 'on', onclick: () => { alertasTodos = false; navegar(); } }, 'Abertos'),
    h('button', { class: alertasTodos ? 'on' : '', onclick: () => { alertasTodos = true; navegar(); } }, 'Todos'));
  if (alertasOrigem === 'servidores') {
    const lista = await api(`/api/eventos?prioridade=critica,alta&abertos=${!alertasTodos}&horas=${alertasTodos ? 24 * 7 : 24 * 30}&limite=500`);
    return h('div', { class: 'vc-pagina' },
      h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'alerta', 'alertas')), abas),
      h('div', { class: 'card' }, lista.length ? tabelaEventos(lista)
        : h('p', { class: 'empty' }, alertasTodos ? 'Nenhum alerta recebido dos servidores nos últimos 7 dias.' : 'Nenhum alerta em aberto nos servidores (últimos 30 dias).')),
      h('p', { class: 'muted' }, 'Eventos de prioridade alta ou crítica (intrusão, placa ou rosto em lista de atenção, câmera sem sinal, falha de gravação...). ' +
        'O atendimento é feito no Vision IA do servidor; a situação aqui acompanha a de lá. Com a internet fora, os alertas chegam quando ela voltar, na ordem em que aconteceram.'));
  }
  const lista = await api(`/api/alertas?abertos=${!alertasTodos}&limite=500`);
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'alerta', 'alertas')), abas),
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
    h('p', { class: 'muted' }, 'Alertas abrem e fecham sozinhos: servidor sem comunicação, disco acima de 92%, memória acima de 95%, serviço com falha, câmeras sem imagem e ' +
      'eventos chegando com atraso. Dados descartados da fila de um servidor (tempo demais sem conexão) ficam abertos até alguém marcar como visto.'));
}

// ---------------- filtros comuns de Eventos e Auditoria
async function filtrosHistorico(estado, aoMudar, extras = []) {
  const servidores = await api('/api/servidores');
  const periodo = h('select', { onchange: e => { estado.horas = Number(e.target.value); aoMudar(); } },
    [[1, 'Última hora'], [24, 'Últimas 24 horas'], [168, 'Últimos 7 dias'], [720, 'Últimos 30 dias'], [2160, 'Últimos 90 dias']]
      .map(([v, t]) => h('option', { value: v, selected: v === estado.horas }, t)));
  const srv = h('select', { onchange: e => { estado.servidor = e.target.value; aoMudar(); } },
    h('option', { value: '' }, 'Todos os servidores'),
    servidores.map(x => h('option', { value: x.uid, selected: x.uid === estado.servidor }, `${x.nome || x.uid} · ${x.instalacao}`)));
  const busca = h('input', { type: 'search', placeholder: 'Buscar', value: estado.q || '', style: 'max-width:220px' });
  busca.addEventListener('keydown', e => { if (e.key === 'Enter') { estado.q = busca.value.trim(); aoMudar(); } });
  return h('div', { class: 'vc-filtros' }, periodo, srv, ...extras, busca,
    h('button', { onclick: () => { estado.q = busca.value.trim(); aoMudar(); } }, 'Atualizar'));
}

function parametros(o) {
  return new URLSearchParams(Object.entries(o).filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false)).toString();
}

// ---------------- eventos
const filtroEventos = { horas: 24, servidor: '', prioridade: '', abertos: false, q: '' };
async function telaEventos() {
  const f = filtroEventos;
  const carregar = (antes, antes_uid) => api('/api/eventos?' + parametros({ horas: f.horas, servidor: f.servidor, prioridade: f.prioridade, abertos: f.abertos, q: f.q, limite: 200, antes, antes_uid }));
  const lista = await carregar();
  const prio = h('select', { onchange: e => { f.prioridade = e.target.value; navegar(); } },
    [['', 'Todas as prioridades'], ['critica,alta', 'Alta e crítica'], ['media', 'Média'], ['baixa', 'Baixa']]
      .map(([v, t]) => h('option', { value: v, selected: v === f.prioridade }, t)));
  const sit = h('select', { onchange: e => { f.abertos = e.target.value === '1'; navegar(); } },
    h('option', { value: '', selected: !f.abertos }, 'Qualquer situação'), h('option', { value: '1', selected: f.abertos }, 'Só em aberto'));
  const corpo = h('div', {}, lista.length ? tabelaEventos(lista) : h('p', { class: 'empty' }, 'Nenhum evento recebido com esses filtros.'));
  const mais = h('button', { onclick: async () => {
    const ultimo = lista[lista.length - 1];
    const prox = await carregar(ultimo.ts, ultimo.uid);
    lista.push(...prox);
    corpo.replaceChildren(tabelaEventos(lista));
    if (prox.length < 200) mais.remove();
  } }, 'Carregar mais');
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, lista.length >= 200 ? 'Mais de 200 eventos' : plural(lista.length, 'evento', 'eventos')),
      await filtrosHistorico(f, navegar, [prio, sit])),
    h('div', { class: 'card' }, corpo, lista.length >= 200 ? mais : null),
    h('p', { class: 'muted' }, 'Cada evento chega uma vez só, mesmo depois de queda da internet ou da Central (identificador global). ' +
      'Alterações de atendimento e a anonimização da LGPD feitas no servidor também chegam; eventos de reconhecimento facial apagados no servidor são apagados aqui.'));
}

// ---------------- auditoria
let auditoriaOrigem = 'servidores';
const filtroAuditoria = { horas: 168, servidor: '', q: '' };
async function telaAuditoria() {
  const abas = h('div', { class: 'vc-filtros' },
    h('button', { class: auditoriaOrigem === 'servidores' ? 'on' : '', onclick: () => { auditoriaOrigem = 'servidores'; navegar(); } }, 'Nos servidores'),
    h('button', { class: auditoriaOrigem === 'central' ? 'on' : '', onclick: () => { auditoriaOrigem = 'central'; navegar(); } }, 'Na Central'));
  if (auditoriaOrigem === 'central') {
    const lista = await api('/api/operacoes?limite=500');
    return h('div', { class: 'vc-pagina' }, h('div', { class: 'toolbar' }, h('h2', {}, 'Operações na Central'), abas),
      h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Quando'), h('th', {}, 'Usuário'), h('th', {}, 'Ação'), h('th', {}, 'Alvo'), h('th', {}, 'Detalhes'), h('th', {}, 'IP'))),
        h('tbody', {}, lista.map(o => h('tr', {}, h('td', { class: 'muted' }, quando(o.ts)), h('td', {}, o.usuario || 'sistema'),
          h('td', {}, o.acao), h('td', {}, o.alvo || ''), h('td', { class: 'muted' }, o.detalhes ? JSON.stringify(o.detalhes) : ''),
          h('td', { class: 'muted' }, o.ip || '')))))) : h('p', { class: 'empty' }, 'Nenhuma operação registrada.')));
  }
  const f = filtroAuditoria;
  const lista = await api('/api/auditoria?' + parametros({ horas: f.horas, servidor: f.servidor, q: f.q, limite: 500 }));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, abas, await filtrosHistorico(f, navegar)),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Quando'), h('th', {}, 'Usuário'), h('th', {}, 'Ação'), h('th', {}, 'Alvo'), h('th', {}, 'Servidor'), h('th', {}, 'IP'))),
      h('tbody', {}, lista.map(a => h('tr', {},
        h('td', { class: 'muted' }, quando(a.ts)), h('td', {}, a.usuario || 'sistema'),
        h('td', { class: a.ok ? '' : 'vc-nivel-alta' }, a.acao_nome || a.acao, !a.ok && h('div', { class: 'muted' }, 'recusada')),
        h('td', {}, a.alvo || '', a.detalhes && Object.keys(a.detalhes).length ? h('div', { class: 'muted' }, JSON.stringify(a.detalhes).slice(0, 160)) : null),
        h('td', {}, a.servidor || '(removido)', h('div', { class: 'muted' }, a.instalacao || '')),
        h('td', { class: 'muted' }, a.ip || ''))))))
      : h('p', { class: 'empty' }, 'Nenhum registro de auditoria recebido com esses filtros.')),
    h('p', { class: 'muted' }, lista.length >= 500 ? 'Mostrando os 500 mais recentes: use o período, o servidor ou a busca para refinar. ' : '',
      'Entradas no sistema, alterações de cadastro e de configuração, consultas biométricas, exportações... registradas em cada servidor e copiadas para cá.'));
}

// ---------------- sincronização
function dispTexto(d) {
  if (!d || d.pct === null || d.pct === undefined) return h('span', { class: 'muted' }, 'sem histórico');
  const cls = d.pct >= 99.5 ? '' : d.pct >= 95 ? 'vc-nivel-media' : 'vc-nivel-alta';
  return h('span', { class: cls, title: `medido desde ${quando(d.desde)}` }, `${d.pct.toLocaleString(LOCALE, { maximumFractionDigits: 2 })}%`);
}

async function telaSincronizacao() {
  const r = await api('/api/sincronizacao');
  const lista = r.servidores;
  const atrasados = lista.filter(s => s.sync_pendentes && s.sync_mais_antigo && Date.now() / 1000 - s.sync_mais_antigo >= r.limite_atraso_s);
  const kpi = (valor, rotulo) => h('div', { class: 'vc-kpi' }, h('b', {}, valor), h('span', {}, rotulo));
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'vc-kpis' },
      kpi(num(r.eventos_24h), 'Eventos recebidos (24 h)'),
      kpi(num(r.auditoria_24h), 'Registros de auditoria (24 h)'),
      kpi(num(lista.reduce((t, s) => t + (s.sync_pendentes || 0), 0)), 'Itens na fila dos servidores'),
      kpi(atrasados.length, 'Servidores com atraso'),
      kpi(num(lista.reduce((t, s) => t + (s.sync_descartados || 0), 0)), 'Itens descartados (sem conexão)')),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', { class: 'num' }, 'Na fila'), h('th', {}, 'Mais antigo na fila'),
        h('th', {}, 'Último lote'), h('th', { class: 'num' }, 'Recebidos'), h('th', { class: 'num' }, 'Reenvios ignorados'),
        h('th', { class: 'num' }, 'Descartados'), h('th', {}, 'Disponível 24 h'), h('th', {}, 'Disponível 7 dias'))),
      h('tbody', {}, lista.map(s => {
        const atrasado = atrasados.includes(s);
        return h('tr', { class: 'vc-link', onclick: () => { location.hash = `#/servidor/${s.uid}`; } },
          h('td', {}, h('span', { class: 'vc-estado ' + (s.online ? 'on' : 'off') }, s.nome || s.uid), h('div', { class: 'muted' }, `${s.instalacao} · versão ${s.versao || '—'}`)),
          h('td', { class: 'num' + (atrasado ? ' vc-nivel-media' : '') }, num(s.sync_pendentes)),
          h('td', { class: atrasado ? 'vc-nivel-media' : 'muted' }, s.sync_pendentes && s.sync_mais_antigo ? ha(s.sync_mais_antigo) : '—'),
          h('td', { class: 'muted' }, s.sync_em ? ha(s.sync_em) : 'nenhum ainda', s.sync_atraso_s !== null && s.sync_atraso_s !== undefined && s.sync_em
            ? h('div', {}, s.sync_atraso_s < 60 ? 'chegou em menos de 1 min' : `chegou com ${duracao(s.sync_atraso_s)} de atraso`) : null),
          h('td', { class: 'num' }, num(s.sync_recebidos)),
          h('td', { class: 'num muted' }, num(s.sync_repetidos)),
          h('td', { class: 'num' + (s.sync_descartados ? ' vc-nivel-alta' : '') }, num(s.sync_descartados)),
          h('td', {}, dispTexto(s.disponibilidade_24h)), h('td', {}, dispTexto(s.disponibilidade_7d)));
      })))) : h('p', { class: 'empty' }, 'Nenhum servidor registrado.')),
    h('p', { class: 'muted' }, 'Cada servidor guarda eventos e auditoria numa fila no próprio banco e só apaga o que a Central confirmou ter gravado. ',
      'Sem conexão, a fila acumula (até 500 mil itens ou 30 dias) e esvazia sozinha quando a conexão volta. ',
      '"Reenvios ignorados" são itens que já tinham chegado e foram mandados de novo depois de uma queda: a Central reconhece e não duplica.'));
}

// ---------------- D4: distribuição de câmeras e tarefas de IA
const ANALITICO = { deteccao: 'Detecção', placas: 'Placas', faces: 'Faces' };
const PRIO_ROTULO = { alta: 'alta', normal: 'normal', baixa: 'baixa' };
const IA_ESTADO = { ok: ['IA funcionando', 'ok'], so_processador: ['IA só no processador', 'warn'], falhou: ['IA falhou', 'danger'],
  remota_indisponivel: ['IA remota fora do ar', 'danger'], parado: ['IA parada', 'danger'], desligada: ['sem IA neste servidor', ''] };
const TAREFA_ESTADO = { rodando: ['rodando', 'ok'], limitada: ['limitada pela capacidade', 'warn'], sem_imagem: ['sem imagem', 'danger'],
  sem_ia: ['sem IA', 'danger'], erro: ['erro', 'danger'], parada: ['parada', ''] };
const MODO = { manual: 'Manual', assistido: 'Assistido', automatico: 'Automático' };
const TRANSF = { importando: ['enviando ao destino', 'warn'], liberando: ['desligando na origem', 'warn'], concluida: ['concluída', 'ok'], falhou: ['falhou', 'danger'] };
const selo2 = (mapa, v) => { const [t, c] = mapa[v] || [v || '—', '']; return h('span', { class: 'badge' + (c ? ' ' + c : '') }, t); };

function iaDoServidor(s) {
  if (!s.funcoes.includes('ia') && !s.ia_estado) return h('span', { class: 'muted' }, 'sem a função de IA');
  return selo2(IA_ESTADO, s.ia_estado || 'desligada');
}

function ocupacao(usado, total, rotulo, reserva) {
  if (!total) return h('div', { class: 'muted' }, rotulo);
  const p = 100 * usado / total;
  const teto = reserva !== undefined ? 100 * (1 - reserva) : null;
  const b = h('div', { class: 'vc-barra' + (teto !== null ? (p > teto ? ' alta' : p > teto * 0.85 ? ' media' : '') : (p >= 100 ? ' alta' : p >= 85 ? ' media' : '')) },
    h('i', { style: `width:${Math.min(100, p)}%` }), teto !== null && h('b', { class: 'vc-teto', style: `left:${teto}%`, title: `reserva de ${Math.round(reserva * 100)}%` }));
  return h('div', { class: 'vc-ocup' }, h('span', {}, rotulo), b);
}

let instSelecionada = '';
async function seletorInstalacao(aoMudar) {
  const insts = await api('/api/instalacoes');
  if (!insts.length) return { insts, sel: null };
  if (!insts.some(i => i.uid === instSelecionada)) instSelecionada = insts[0].uid;
  const sel = h('select', { onchange: e => { instSelecionada = e.target.value; aoMudar(); } },
    insts.map(i => h('option', { value: i.uid, selected: i.uid === instSelecionada }, i.nome)));
  return { insts, sel };
}

function editarLimite(s) {
  modal(`Limite de câmeras — ${s.nome || s.uid}`, formulario([
    { nome: 'max_cameras', rotulo: 'Máximo de câmeras neste servidor (vazio = sem limite definido; sem limite, a Central não coloca câmeras nele automaticamente)', tipo: 'number' },
  ], { max_cameras: s.max_cameras ?? '' }, async d => {
    const v = d.max_cameras === '' ? null : Number(d.max_cameras);
    await api(`/api/servidores/${s.uid}/limites`, { method: 'PUT', body: { max_cameras: v } });
    fecharModal(); aviso('Limite salvo'); navegar();
  }));
}

// ---------------- mapa de infraestrutura
async function telaMapa() {
  const mapa = await api('/api/mapa');
  if (!mapa.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma instalação ainda. Crie uma em Instalações.'));
  return h('div', { class: 'vc-pagina' }, mapa.map(inst => h('div', { class: 'card' },
    h('div', { class: 'toolbar' }, h('h3', {}, inst.nome, inst.cidade && h('span', { class: 'muted' }, ` · ${inst.cidade}`)),
      h('span', { class: 'muted' }, `Distribuição: ${MODO[inst.distribuicao.modo]} · reserva de ${Math.round(inst.distribuicao.reserva * 100)}% da IA`)),
    inst.servidores.length ? h('div', { class: 'vc-mapa' }, inst.servidores.map(s => h('div', { class: 'vc-no' + (s.online ? '' : ' off') },
      h('div', { class: 'vc-no-topo' }, h('a', { href: `#/servidor/${s.uid}`, class: 'vc-estado ' + (s.online ? 'on' : 'off') }, s.nome || s.uid),
        eAdmin() && h('button', { class: 'vc-mini', title: 'Limite de câmeras', onclick: () => editarLimite(s) }, 'Limite')),
      h('div', { class: 'muted' }, s.funcoes.length ? s.funcoes.map(f => ({ video: 'vídeo', gravacao: 'gravação', ia: 'IA' }[f] || f)).join(' · ') : 'funções não informadas'),
      ocupacao(s.cameras, s.max_cameras, s.max_cameras ? `${s.cameras} de ${s.max_cameras} câmeras` : `${s.cameras} câmeras · limite não definido`),
      s.capacidade ? ocupacao(s.carga, s.capacidade, `IA: ${num(s.carga, 1)} de ${num(s.capacidade, 1)} análises/s`, inst.distribuicao.reserva)
        : h('div', { class: 'muted' }, s.carga ? `IA: ${num(s.carga, 1)} análises/s pedidas · capacidade ainda não medida` : 'IA: capacidade ainda não medida'),
      h('div', {}, iaDoServidor(s)),
      h('div', { class: 'vc-chips' }, s.cameras_lista.map(c => h('span', { class: 'vc-chip' + (c.online && !c.sem_imagem ? '' : ' off'), title: c.ia ? `${num(c.carga, 1)} análises/s` : 'sem analíticos' }, c.nome))))))
      : h('p', { class: 'empty' }, 'Nenhum servidor nesta instalação.'),
    inst.sem_servidor ? h('p', { class: 'vc-nivel-media' }, `${plural(inst.sem_servidor, 'câmera', 'câmeras')} do catálogo sem servidor (servidor removido).`) : null)),
  h('p', { class: 'muted' }, 'Capacidade da IA: a medida no próprio servidor (ao vivo, ou pelo teste "Medir capacidade" no Vision IA). Sem medição, o servidor não recebe câmeras com analíticos automaticamente. ',
    'A faixa marcada na barra é a reserva, que fica livre para picos.'));
}

// ---------------- câmeras (catálogo e transferência)
const filtroCam = { q: '' };
async function transferirCamera(c) {
  const destinos = await api(`/api/cameras/${c.uid}/destinos`);
  const livres = destinos.filter(d => !d.recusa);
  const corpo = h('div', { class: 'vc-form' },
    h('p', {}, `De ${c.servidor_nome || 'sem servidor'} para:`),
    destinos.length ? h('div', { class: 'table-wrap' }, h('table', {}, h('tbody', {}, destinos.map(d => h('tr', {},
      h('td', {}, d.nome || d.uid), h('td', {}, d.recusa ? h('span', { class: 'vc-nivel-media' }, d.recusa) : h('span', { class: 'badge ok' }, 'pode receber'))))))) :
      h('p', { class: 'empty' }, 'Não há outro servidor nesta instalação.'));
  if (livres.length) {
    corpo.append(formulario([
      { nome: 'destino', rotulo: 'Servidor de destino', tipo: 'select', opcoes: livres.map(d => [d.uid, d.nome || d.uid]) },
      { nome: 'motivo', rotulo: 'Motivo (fica no histórico)', max: 300 },
    ], {}, async d => {
      await api(`/api/cameras/${c.uid}/transferir`, { method: 'POST', body: { destino: d.destino, motivo: d.motivo || 'manual' } });
      fecharModal(); aviso('Transferência iniciada: o destino liga a câmera e, confirmado, a origem desliga'); navegar();
    }, 'Transferir'));
  } else {
    corpo.append(h('div', { class: 'vc-acoes' }, h('button', { onclick: fecharModal }, 'Fechar')));
  }
  modal(`Transferir ${c.nome}`, corpo);
}

async function telaCameras() {
  const { insts, sel } = await seletorInstalacao(navegar);
  if (!insts.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma instalação ainda.'));
  const lista = await api('/api/cameras?' + parametros({ instalacao: instSelecionada, q: filtroCam.q }));
  const busca = h('input', { type: 'search', placeholder: 'Buscar câmera ou setor', value: filtroCam.q, style: 'max-width:240px' });
  busca.addEventListener('keydown', e => { if (e.key === 'Enter') { filtroCam.q = busca.value.trim(); navegar(); } });
  const estadoCam = c => !c.ativa ? h('span', { class: 'badge' }, 'desligada') : c.sem_imagem || !c.online ? h('span', { class: 'badge danger' }, 'sem imagem') : h('span', { class: 'badge ok' }, 'com imagem');
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'câmera', 'câmeras')), h('div', { class: 'vc-filtros' }, sel, busca)),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Câmera'), h('th', {}, 'Servidor'), h('th', {}, 'Imagem'), h('th', {}, 'Analíticos'),
        h('th', { class: 'num' }, 'Carga da IA'), h('th', {}, 'Prioridade'), h('th', {}, 'Última transferência'), h('th', {}, ''))),
      h('tbody', {}, lista.map(c => {
        const t = c.ultima_transferencia;
        return h('tr', {},
          h('td', {}, c.nome, c.setor && h('div', { class: 'muted' }, c.setor), c.fixa && h('span', { class: 'badge', title: 'Não sai deste servidor por decisão automática' }, 'fixa')),
          h('td', {}, c.servidor_uid ? h('a', { href: `#/servidor/${c.servidor_uid}`, class: 'vc-estado ' + (c.servidor_online ? 'on' : 'off') }, c.servidor_nome) : h('span', { class: 'muted' }, 'sem servidor')),
          h('td', {}, estadoCam(c)),
          h('td', {}, (c.tarefas || []).length ? c.tarefas.map(x => ANALITICO[x.analitico] || x.analitico).join(', ') : h('span', { class: 'muted' }, 'nenhum')),
          h('td', { class: 'num' }, c.ia ? `${num(c.carga, 1)}/s` : '—'),
          h('td', {}, c.ia ? PRIO_ROTULO[c.prioridade] || c.prioridade : '—'),
          h('td', {}, t ? h('div', {}, selo2(TRANSF, t.estado), h('div', { class: 'muted', title: t.detalhe }, ha(t.criada))) : h('span', { class: 'muted' }, '—')),
          h('td', {}, eAdmin() && h('div', { class: 'vc-acoes' },
            h('button', { class: 'vc-mini', disabled: !c.tem_config, title: c.tem_config ? '' : 'A Central ainda não recebeu a configuração desta câmera', onclick: () => transferirCamera(c).catch(e => aviso(e.message, 'alta')) }, 'Transferir'),
            h('button', { class: 'vc-mini', onclick: async () => {
              try { await api(`/api/cameras/${c.uid}/fixar`, { method: 'POST', body: { fixa: !c.fixa } }); navegar(); } catch (e) { aviso(e.message, 'alta'); }
            } }, c.fixa ? 'Soltar' : 'Fixar'))));
      })))) : h('p', { class: 'empty' }, filtroCam.q ? 'Nenhuma câmera encontrada.' : 'Nenhuma câmera nesta instalação. As câmeras aparecem aqui quando os servidores mandam o inventário.')),
    h('p', { class: 'muted' }, 'Transferir: o servidor de destino liga a câmera com a mesma configuração (endereços, senha, analíticos e zonas) e, só depois de confirmar, a Central pede à origem para desligá-la. ',
      'As gravações anteriores continuam no servidor de origem. Se a origem estiver fora do ar, o pedido de desligar espera por ela.'));
}

// ---------------- distribuição (modo, limites, sugestões e histórico)
async function telaDistribuicao() {
  const { insts, sel } = await seletorInstalacao(navegar);
  if (!insts.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma instalação ainda.'));
  const d = await api(`/api/distribuicao/${instSelecionada}`);
  const cfg = d.config;
  const form = formulario([
    { nome: 'modo', rotulo: 'Modo', tipo: 'select', opcoes: [['manual', 'Manual — só quem opera transfere'], ['assistido', 'Assistido — a Central sugere, alguém aprova'], ['automatico', 'Automático — a Central transfere sozinha']] },
    { nome: 'reserva', rotulo: 'Reserva da IA de cada servidor (%)', tipo: 'number' },
    { nome: 'tolerancia_min', rotulo: 'Tolerância antes de agir (minutos sem comunicação ou com a IA parada)', tipo: 'number' },
  ], { modo: cfg.modo, reserva: Math.round(cfg.reserva * 100), tolerancia_min: cfg.tolerancia_min }, async v => {
    await api(`/api/distribuicao/${instSelecionada}`, { method: 'PUT', body: { modo: v.modo, reserva: Number(v.reserva) / 100, tolerancia_min: Number(v.tolerancia_min) } });
    aviso('Distribuição salva'); navegar();
  });
  form.querySelector('button[type=button]').remove();
  if (!eAdmin()) form.querySelectorAll('input, select, button').forEach(x => { x.disabled = true; });
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, 'Distribuição'), sel),
    h('div', { class: 'grid-2' },
      h('div', { class: 'card' }, h('h3', {}, 'Regras desta instalação'), form,
        cfg.atualizado_por && h('p', { class: 'muted' }, `Alterado por ${cfg.atualizado_por} ${ha(cfg.atualizado)}`)),
      h('div', { class: 'card' }, h('h3', {}, 'Sugestões abertas'),
        d.sugestoes.length ? h('div', { class: 'table-wrap' }, h('table', {}, h('tbody', {}, d.sugestoes.map(s => h('tr', {},
          h('td', {}, h('b', {}, s.camera), h('div', { class: 'muted' }, `${s.origem || '—'} → ${s.destino}`), h('div', { class: 'muted' }, s.motivo)),
          h('td', {}, eAdmin() && h('div', { class: 'vc-acoes' },
            h('button', { class: 'primary vc-mini', onclick: async () => { try { await api(`/api/sugestoes/${s.id}/aplicar`, { method: 'POST' }); aviso('Transferência iniciada'); navegar(); } catch (e) { aviso(e.message, 'alta'); } } }, 'Aplicar'),
            h('button', { class: 'vc-mini', onclick: async () => { try { await api(`/api/sugestoes/${s.id}/descartar`, { method: 'POST' }); navegar(); } catch (e) { aviso(e.message, 'alta'); } } }, 'Descartar'))))))))
          : h('p', { class: 'empty' }, cfg.modo === 'assistido' ? 'Nenhuma sugestão agora.' : 'Sugestões aparecem no modo assistido.'))),
    h('div', { class: 'card' }, h('h3', {}, 'Limites dos servidores'),
      d.servidores.length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', {}, 'Câmeras'), h('th', {}, 'IA (análises/s)'), h('th', {}, 'Situação da IA'), h('th', {}, ''))),
        h('tbody', {}, d.servidores.map(s => h('tr', {},
          h('td', {}, h('a', { href: `#/servidor/${s.uid}`, class: 'vc-estado ' + (s.online ? 'on' : 'off') }, s.nome || s.uid)),
          h('td', {}, ocupacao(s.cameras, s.max_cameras, s.max_cameras ? `${s.cameras} de ${s.max_cameras}` : `${s.cameras} · sem limite definido`)),
          h('td', {}, s.capacidade ? ocupacao(s.carga, s.capacidade, `${num(s.carga, 1)} de ${num(s.capacidade, 1)}`, cfg.reserva) : h('span', { class: 'muted' }, `${num(s.carga, 1)} · capacidade não medida`)),
          h('td', {}, iaDoServidor(s), s.ia_problema_desde && h('div', { class: 'vc-nivel-media' }, `desde ${quando(s.ia_problema_desde)}`)),
          h('td', {}, eAdmin() && h('button', { class: 'vc-mini', onclick: () => editarLimite(s) }, 'Alterar limite')))))))
        : h('p', { class: 'empty' }, 'Nenhum servidor nesta instalação.')),
    h('div', { class: 'card' }, h('h3', {}, 'Transferências'),
      d.transferencias.length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Quando'), h('th', {}, 'Câmera'), h('th', {}, 'De → para'), h('th', {}, 'Motivo'), h('th', {}, 'Situação'), h('th', {}, 'Por'))),
        h('tbody', {}, d.transferencias.map(t => h('tr', {},
          h('td', { class: 'muted' }, quando(t.criada)), h('td', {}, t.camera_nome),
          h('td', {}, `${t.origem_nome || '—'} → ${t.destino_nome || '—'}`), h('td', { class: 'muted' }, t.motivo),
          h('td', {}, selo2(TRANSF, t.estado), t.detalhe && h('div', { class: 'muted' }, t.detalhe)), h('td', { class: 'muted' }, t.criada_por))))))
        : h('p', { class: 'empty' }, 'Nenhuma transferência ainda.')),
    h('p', { class: 'muted' }, 'A Central redistribui quando um servidor fica sem comunicação além da tolerância, quando a IA dele para (placa de vídeo com falha, IA remota fora) ',
      'e quando a IA passa do teto (por exemplo, voltou só no processador). Nenhum destino recebe além do limite de câmeras nem além da capacidade medida menos a reserva; ',
      'o que não couber fica em alerta. Câmeras fixas nunca saem por decisão automática.'));
}

// ---------------- analíticos (gerenciador de tarefas de IA)
const filtroTarefas = { estado: '' };
function ajustarTarefa(t) {
  modal(`${ANALITICO[t.analitico] || t.analitico} — ${t.camera}`, formulario([
    { nome: 'ritmo', rotulo: t.analitico === 'placas' ? 'Leituras por segundo, no máximo (0 = acompanha a detecção)' : 'Análises por segundo', tipo: 'number', dica: t.analitico === 'faces' ? '0,2 a 25' : t.analitico === 'placas' ? '0 a 30' : '0,2 a 30' },
    { nome: 'prioridade', rotulo: 'Prioridade da câmera na divisão da IA (vale para todos os analíticos dela)', tipo: 'select', opcoes: [['alta', 'Alta'], ['normal', 'Normal'], ['baixa', 'Baixa']] },
  ], { ritmo: t.ritmo, prioridade: t.prioridade || 'normal' }, async d => {
    const r = await api(`/api/cameras/${t.camera_uid}/ritmo`, { method: 'POST', body: { analitico: t.analitico, ritmo: Number(d.ritmo), prioridade: d.prioridade } });
    fecharModal();
    aviso(r.online ? 'Enviado ao servidor: a tela mostra o novo valor no próximo inventário' : 'Servidor fora do ar: a alteração será aplicada quando ele voltar');
  }));
  $('#modal-content input[name=ritmo]').step = '0.1';
}

async function telaAnaliticos() {
  const { insts, sel } = await seletorInstalacao(navegar);
  if (!insts.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma instalação ainda.'));
  const lista = await api('/api/tarefas?' + parametros({ instalacao: instSelecionada, estado: filtroTarefas.estado }));
  const est = h('select', { onchange: e => { filtroTarefas.estado = e.target.value; navegar(); } },
    [['', 'Todos os estados'], ...Object.entries(TAREFA_ESTADO).map(([k, [t]]) => [k, t])].map(([v, t]) => h('option', { value: v, selected: v === filtroTarefas.estado }, t)));
  const problemas = lista.filter(t => ['erro', 'sem_ia', 'sem_imagem'].includes(t.estado)).length;
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'tarefa de IA', 'tarefas de IA'), problemas ? h('span', { class: 'vc-nivel-alta' }, ` · ${problemas} com problema`) : null),
      h('div', { class: 'vc-filtros' }, sel, est)),
    h('div', { class: 'card' }, lista.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Câmera'), h('th', {}, 'Servidor'), h('th', {}, 'Analítico'), h('th', {}, 'Modelo'), h('th', {}, 'Prioridade'),
        h('th', { class: 'num' }, 'Pedido'), h('th', { class: 'num' }, 'Na divisão'), h('th', { class: 'num' }, 'Conseguido'), h('th', {}, 'Estado'), h('th', {}, 'Última análise'), h('th', {}, ''))),
      h('tbody', {}, lista.map(t => h('tr', {},
        h('td', {}, t.camera), h('td', {}, h('span', { class: 'vc-estado ' + (t.servidor_online ? 'on' : 'off') }, t.servidor || '—')),
        h('td', {}, ANALITICO[t.analitico] || t.analitico), h('td', { class: 'muted' }, t.modelo || '—'), h('td', {}, PRIO_ROTULO[t.prioridade] || t.prioridade || '—'),
        h('td', { class: 'num' }, t.ritmo ? `${num(t.ritmo, 1)}/s` : t.analitico === 'placas' ? 'com a detecção' : '—'),
        h('td', { class: 'num' }, t.efetivo ? `${num(t.efetivo, 1)}/s` : 'sem limite'),
        h('td', { class: 'num' }, `${num(t.conseguido || 0, 1)}/s`),
        h('td', {}, selo2(TAREFA_ESTADO, t.estado), t.erro && h('div', { class: 'vc-nivel-alta', title: t.erro }, t.erro.slice(0, 80))),
        h('td', { class: 'muted' }, t.ultima ? ha(t.ultima) : 'nenhuma', t.ms ? h('div', {}, `${num(t.ms)} ms`) : null),
        h('td', {}, eAdmin() && t.servidor_uid && h('button', { class: 'vc-mini', onclick: () => ajustarTarefa(t) }, 'Ajustar')))))))
      : h('p', { class: 'empty' }, filtroTarefas.estado ? 'Nenhuma tarefa neste estado.' : 'Nenhuma câmera com analíticos nesta instalação.')),
    h('p', { class: 'muted' }, '"Pedido" é o ritmo configurado; "Na divisão" é o que coube quando a IA do servidor não dá conta de todas (as de prioridade alta perdem menos); ',
      '"Conseguido" é o que de fato rodou nos últimos 10 segundos. Os valores vêm do inventário de cada servidor (a cada poucos minutos ou logo após uma mudança).'));
}

// ---------------- usuários
async function telaUsuarios() {
  const [lista, insts, perms, seg, perfis] = await Promise.all([api('/api/usuarios'), api('/api/instalacoes'), api('/api/usuarios/permissoes'),
    api('/api/seguranca'), api('/api/usuarios/perfis-servidor')]);
  const exige = papel => papel !== 'operador' || seg.politica.mfa_operadores;
  const duasEtapas = u => u.mfa_ativo ? h('span', { class: 'badge ok' }, 'ativa')
    : exige(u.papel) ? h('span', { class: 'badge warn', title: 'Cadastra no próximo acesso' }, 'pendente') : h('span', { class: 'muted' }, 'não exigida');
  const zerar = async u => {
    if (!await ask(`Zerar a verificação em duas etapas de ${u.usuario}? As sessões dele caem e ele cadastra o celular de novo no próximo acesso.`)) return;
    try { await api(`/api/usuarios/${u.id}/mfa/zerar`, { method: 'POST' }); fecharModal(); aviso('Verificação zerada'); navegar(); } catch (err) { aviso(err.message, 'danger'); }
  };
  const nomeInst = new Map(insts.map(i => [i.uid, i.nome]));
  // Formulário de usuário: o operador tem instalações e permissões (o administrador vê tudo; o "só leitura" não opera)
  const editar = u => {
    const novo = !u;
    u = u || { papel: 'operador', ativo: true, instalacoes: null, permissoes: [] };
    const erro = h('p', { class: 'error' });
    const campo = (rotulo, el) => h('label', {}, rotulo, el);
    const usuario = novo && h('input', { name: 'usuario', required: true, maxlength: 40, minlength: 3, autocomplete: 'off', placeholder: 'letras, números, ponto, hífen' });
    const nome = h('input', { maxlength: 80, value: u.nome || '' });
    const senha = h('input', { type: 'password', minlength: 10, required: novo, autocomplete: 'new-password' });
    const papel = h('select', {}, Object.entries(PAPEL_NOME).map(([v, t]) => h('option', { value: v, selected: v === u.papel }, t)));
    const ativo = !novo && h('select', {}, h('option', { value: '1', selected: u.ativo }, 'Ativo'), h('option', { value: '0', selected: !u.ativo }, 'Bloqueado'));
    const todas = h('input', { type: 'checkbox', checked: u.instalacoes === null });
    const caixasInst = insts.map(i => h('input', { type: 'checkbox', value: i.uid, checked: (u.instalacoes || []).includes(i.uid) }));
    const caixasPerm = Object.keys(perms).map(k => h('input', { type: 'checkbox', value: k, checked: (u.permissoes || []).includes(k) }));
    const listaInst = h('div', { class: 'op-checks' }, insts.map((i, n) => h('label', { class: 'op-check' }, caixasInst[n], i.nome)));
    const blocoOp = h('fieldset', { class: 'op-campos' }, h('legend', {}, 'Operação'),
      h('label', { class: 'op-check' }, todas, 'Todas as instalações (inclusive as criadas depois)'), listaInst,
      h('div', { class: 'muted' }, 'Pode, além de assistir ao vivo:'),
      h('div', { class: 'op-checks' }, Object.entries(perms).map(([, t], n) => h('label', { class: 'op-check' }, caixasPerm[n], t))));
    const perfil = h('select', {}, Object.entries(perfis).map(([v, t]) => h('option', { value: v,
      selected: v === (novo ? '' : (u.perfil_servidores || '')) }, t)));
    const blocoPainel = h('fieldset', { class: 'op-campos' }, h('legend', {}, 'Painel dos servidores'),
      h('label', {}, 'Perfil ao abrir o painel de um servidor pela Central', perfil),
      h('div', { class: 'muted' }, 'Entra no painel do servidor sem senha própria, com este perfil, e fica registrado na auditoria de lá. ',
        'Bloquear ou mudar o perfil aqui desativa o acesso em todos os servidores.'));
    let papelAntes = papel.value;
    const ajustar = () => {
      blocoOp.classList.toggle('hidden', papel.value !== 'operador'); listaInst.classList.toggle('hidden', todas.checked);
      blocoPainel.classList.toggle('hidden', papel.value === 'operador');
      if (novo && papel.value !== papelAntes) perfil.value = papel.value === 'admin' ? 'superadmin' : '';
      papelAntes = papel.value;
    };
    papel.onchange = ajustar; todas.onchange = ajustar; ajustar();
    const botao = h('button', { class: 'primary', type: 'submit' }, novo ? 'Criar' : 'Salvar');
    const f = h('form', { class: 'vc-form' }, novo && campo('Usuário', usuario), campo('Nome', nome),
      campo(novo ? 'Senha (10+ caracteres, letras e números)' : 'Nova senha (deixe em branco para manter)', senha),
      campo('Permissão', papel), ativo && campo('Situação', ativo), blocoOp, blocoPainel,
      !novo && u.mfa_ativo && h('div', { class: 'vc-linha-acao' }, h('span', { class: 'muted' }, 'Verificação em duas etapas ativa. Perdeu o celular?'),
        h('button', { type: 'button', onclick: () => zerar(u) }, 'Zerar verificação')),
      h('div', { class: 'vc-acoes' }, botao, h('button', { type: 'button', onclick: fecharModal }, 'Cancelar')), erro);
    f.addEventListener('submit', async e => {
      e.preventDefault();
      erro.textContent = '';
      const corpo = { nome: nome.value, papel: papel.value };
      if (papel.value === 'operador') {
        corpo.permissoes = caixasPerm.filter(c => c.checked).map(c => c.value);
        const marcadas = caixasInst.filter(c => c.checked).map(c => c.value);
        if (!todas.checked && !marcadas.length) { erro.textContent = 'Escolha ao menos uma instalação (ou todas)'; return; }
        if (novo) corpo.instalacoes = todas.checked ? null : marcadas;
        else if (todas.checked) corpo.todas_instalacoes = true;
        else corpo.instalacoes = marcadas;
      }
      if (papel.value !== 'operador') corpo.perfil_servidores = perfil.value;
      if (senha.value) corpo.senha = senha.value;
      if (ativo) corpo.ativo = ativo.value === '1';
      botao.disabled = true;
      try {
        if (novo) await api('/api/usuarios', { method: 'POST', body: { ...corpo, usuario: usuario.value } });
        else await api(`/api/usuarios/${u.id}`, { method: 'PUT', body: corpo });
        fecharModal(); aviso(novo ? 'Usuário criado' : 'Usuário alterado'); navegar();
      } catch (err) { erro.textContent = err.message; } finally { botao.disabled = false; }
    });
    modal(novo ? 'Novo usuário' : `Alterar ${u.usuario}`, f);
  };
  const acessoTexto = u => {
    if (u.papel !== 'operador') return u.perfil_servidores ? h('span', {}, 'painel dos servidores',
      h('div', { class: 'muted' }, (perfis[u.perfil_servidores] || u.perfil_servidores).toLowerCase())) : '—';
    const onde = u.instalacoes === null ? 'todas as instalações' : u.instalacoes.map(i => nomeInst.get(i) || '?').join(', ') || 'nenhuma instalação';
    const pode = ['ao vivo', ...(u.permissoes || []).map(p => (perms[p] || p).toLowerCase())].join(', ');
    return h('span', {}, onde, h('div', { class: 'muted' }, pode));
  };
  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'toolbar' }, h('h2', {}, plural(lista.length, 'usuário', 'usuários')), h('button', { class: 'primary', onclick: () => editar(null) }, 'Novo usuário')),
    h('div', { class: 'card' }, h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Usuário'), h('th', {}, 'Nome'), h('th', {}, 'Permissão'), h('th', {}, 'Acesso'), h('th', {}, 'Duas etapas'), h('th', {}, 'Situação'), h('th', {}, 'Último acesso'), h('th', {}, ''))),
      h('tbody', {}, lista.map(u => h('tr', {}, h('td', {}, u.usuario), h('td', {}, u.nome || '—'),
        h('td', {}, PAPEL_NOME[u.papel] || u.papel), h('td', {}, acessoTexto(u)), h('td', {}, duasEtapas(u)),
        h('td', {}, u.ativo ? h('span', { class: 'badge ok' }, 'ativo') : h('span', { class: 'badge danger' }, 'bloqueado')),
        h('td', { class: 'muted' }, quando(u.ultimo_login)), h('td', {}, h('button', { onclick: () => editar(u) }, 'Alterar')))))))),
    h('p', { class: 'muted' }, 'Operadores entram nesta mesma página e veem só a operação (ao vivo, busca e gravações) das instalações escolhidas. ',
      'Administradores e usuários de leitura podem abrir o painel de cada servidor com o perfil escolhido (botão Abrir painel, em Servidores). ',
      'Alterar, bloquear ou trocar a senha de um operador corta o vídeo que ele estiver assistindo em até 30 segundos.'));
}

// ---------------- segurança (D7): verificação em duas etapas e backup cifrado
function tamanho(b) {
  if (b >= 1 << 30) return `${(b / (1 << 30)).toFixed(1)} GB`;
  if (b >= 1 << 20) return `${(b / (1 << 20)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(b / 1024))} KB`;
}

async function telaSeguranca() {
  const s = await api('/api/seguranca');
  const b = s.backup;

  // verificação em duas etapas
  const opMfa = h('input', { type: 'checkbox', checked: s.politica.mfa_operadores });
  opMfa.onchange = async () => {
    try { await api('/api/seguranca/politica', { method: 'PUT', body: { mfa_operadores: opMfa.checked } }); aviso('Política salva'); navegar(); }
    catch (err) { aviso(err.message, 'danger'); opMfa.checked = !opMfa.checked; }
  };
  const cartaoMfa = h('div', { class: 'card' }, h('h3', {}, 'Verificação em duas etapas'),
    h('p', { class: 'muted' }, 'Além da senha, quem entra na Central digita um código do aplicativo autenticador do celular. ',
      'Administradores e usuários de somente leitura sempre precisam dela.'),
    h('label', { class: 'op-check' }, opMfa, 'Exigir também dos operadores'),
    s.sem_mfa.length
      ? h('p', {}, h('span', { class: 'badge warn' }, `${s.sem_mfa.length} pendente${s.sem_mfa.length > 1 ? 's' : ''}`), ' ',
        'Cadastram no próximo acesso: ', s.sem_mfa.map(u => `${u.usuario} (${(PAPEL_NOME[u.papel] || u.papel).toLowerCase()})`).join(', '), '.')
      : h('p', {}, h('span', { class: 'badge ok' }, 'todos com verificação'), ' Ninguém que precisa dela está sem.'),
    h('p', { class: 'muted' }, 'Quem perder o celular entra com um código de recuperação, ou um administrador zera a verificação em Usuários.'));

  // configuração do backup
  const erro = h('p', { class: 'error' });
  const ativo = h('input', { type: 'checkbox', checked: b.ativo });
  const hora = h('input', { type: 'time', value: b.hora, required: true });
  const manter = h('input', { type: 'number', min: 1, max: 365, value: b.manter, required: true });
  const pasta = h('input', { value: b.pasta, maxlength: 260, placeholder: b.pasta_efetiva });
  const senha = h('input', { type: 'password', minlength: 12, autocomplete: 'new-password', required: !b.senha_definida,
    placeholder: b.senha_definida ? 'deixe em branco para manter a atual' : 'pelo menos 12 caracteres' });
  const senha2 = h('input', { type: 'password', minlength: 12, autocomplete: 'new-password', required: !b.senha_definida });
  const salvar = h('button', { class: 'primary', type: 'submit' }, 'Salvar');
  const form = h('form', { class: 'vc-form' },
    h('label', { class: 'op-check' }, ativo, 'Backup automático todos os dias'),
    h('div', { class: 'vc-linha' }, h('label', {}, 'Horário', hora), h('label', {}, 'Guardar os últimos', manter)),
    h('label', {}, 'Pasta (vazia: a padrão da Central)', pasta),
    h('label', {}, b.senha_definida ? 'Nova senha do backup' : 'Senha do backup', senha),
    h('label', {}, 'Repita a senha', senha2),
    h('p', { class: 'muted' }, 'Sem a senha, ninguém lê o backup, nem você: anote-a num lugar seguro, fora deste computador. ',
      'Ela é pedida para restaurar a Central em outra máquina.'),
    h('div', { class: 'vc-acoes' }, salvar), erro);
  form.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    if (senha.value !== senha2.value) { erro.textContent = 'As duas senhas não são iguais'; return; }
    salvar.disabled = true;
    try {
      await api('/api/seguranca/backup', { method: 'PUT', body: { ativo: ativo.checked, hora: hora.value, manter: Number(manter.value),
        pasta: pasta.value, senha: senha.value ? senha.value : null } });
      aviso('Backup configurado'); navegar();
    } catch (err) { erro.textContent = err.message; } finally { salvar.disabled = false; }
  });

  const agora = h('button', { class: 'primary', disabled: !b.senha_definida || b.em_andamento }, b.em_andamento ? 'Backup em andamento…' : 'Fazer backup agora');
  agora.onclick = async () => {
    agora.disabled = true; agora.textContent = 'Fazendo o backup…';
    try { const r = await api('/api/seguranca/backup', { method: 'POST' }); aviso(`Backup feito: ${r.nome}`); }
    catch (err) { aviso(err.message, 'danger'); }
    navegar();
  };
  const ult = b.ultimo || {};
  const situacao = b.problema
    ? h('p', {}, h('span', { class: 'badge warn' }, 'atenção'), ' ', b.problema)
    : h('p', {}, h('span', { class: 'badge ok' }, 'em dia'), ` Último backup ${ha(ult.ts)} (${tamanho(ult.tamanho || 0)}, ${ult.duracao_s ?? '?'} s).`);

  const testar = async (nome, botao) => {
    botao.disabled = true; botao.textContent = 'Testando…';
    try {
      const r = await api(`/api/seguranca/backup/${encodeURIComponent(nome)}/testar`, { method: 'POST', body: {} });
      aviso(r.ok ? 'Restauração testada: tudo voltou' : 'O teste de restauração encontrou problemas', r.ok ? '' : 'danger');
    } catch (err) { aviso(err.message, 'danger'); }
    navegar();
  };
  const t = b.teste || {};
  const cartaoTeste = t.nome && h('div', { class: 'card' }, h('h3', {}, 'Último teste de restauração'),
    h('p', {}, h('span', { class: `badge ${t.ok ? 'ok' : 'danger'}` }, t.ok ? 'passou' : 'falhou'), ` ${t.nome}, ${ha(t.ts)}`),
    h('ul', { class: 'vc-etapas' }, (t.etapas || []).map(e => h('li', {}, h('span', { class: `badge ${e.ok ? 'ok' : 'danger'}` }, e.ok ? 'ok' : 'falhou'), ' ', e.etapa,
      e.detalhe ? h('span', { class: 'muted' }, ` — ${e.detalhe}`) : null))));

  const arquivos = b.arquivos.length
    ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Arquivo'), h('th', {}, 'Tamanho'), h('th', {}, 'Feito'), h('th', {}, ''))),
      h('tbody', {}, b.arquivos.map(a => {
        const bt = h('button', { class: 'vc-mini' }, 'Testar restauração');
        bt.onclick = () => testar(a.nome, bt);
        return h('tr', {}, h('td', {}, h('code', {}, a.nome)), h('td', {}, tamanho(a.tamanho)), h('td', { class: 'muted' }, quando(a.ts)),
          h('td', {}, bt, ' ', h('a', { class: 'vc-mini button', href: `/api/seguranca/backup/${encodeURIComponent(a.nome)}`, download: a.nome }, 'Baixar')));
      }))))
    : h('p', { class: 'empty' }, b.senha_definida ? 'Nenhum backup nesta pasta ainda.' : 'Defina a senha do backup para começar.');

  return h('div', { class: 'vc-pagina' }, cartaoMfa,
    h('div', { class: 'card' }, h('div', { class: 'toolbar' }, h('h3', {}, 'Backup cifrado da Central'), agora), situacao,
      h('p', { class: 'muted' }, 'Guarda o banco inteiro da Central, a autoridade certificadora (que identifica os servidores) e as chaves, ',
        `cifrados com a senha do backup. Pasta: ${b.pasta_efetiva}.`), form),
    h('div', { class: 'card' }, h('h3', {}, 'Arquivos de backup'), arquivos,
      h('p', { class: 'muted' }, 'O teste restaura o backup num banco temporário, confere as linhas de cada tabela e apaga o banco de teste. ',
        'Para restaurar de verdade (em outra máquina, por exemplo): instale a Central e use o atalho ',
        h('strong', {}, 'Restaurar backup da Vision IA Central'), ' do menu Iniciar (ele para o serviço, pede o arquivo e a senha do backup e inicia de novo).')),
    cartaoTeste);
}

// ---------------- configuração dos servidores (D7)
const CFG_ESTADO = { aplicada: ['aplicada', 'ok'], pendente: ['a caminho', 'warn'], erro: ['recusada', 'danger'], sem: ['nada definido', ''] };
const CFG_CHAVE = { backup: 'backup', exigir_https: 'HTTPS', capturas_por_min: 'capturas' };

function formConfigServidores(escopo, dados, herda) {
  const solto = herda ? 'Usar o padrão' : 'Não gerenciar (cada servidor decide)';
  const erro = h('p', { class: 'error' });
  const b = dados.backup || {};
  const bModo = h('select', {}, h('option', { value: '' }, solto), h('option', { value: 'sim', selected: !!dados.backup }, 'Definir aqui'));
  const bAtivo = h('input', { type: 'checkbox', checked: dados.backup ? b.ativo : true });
  const bHora = h('input', { type: 'time', value: b.hora || '03:30' });
  const bManter = h('input', { type: 'number', min: 1, max: 365, value: b.manter || 14 });
  const bSenha = h('input', { type: 'password', minlength: 12, autocomplete: 'new-password',
    placeholder: b.senha_definida ? 'deixe em branco para manter a atual' : 'vazia: cada servidor usa a própria senha' });
  const bTirar = h('input', { type: 'checkbox' });
  const bCampos = h('div', {},
    h('label', { class: 'op-check' }, bAtivo, 'Backup automático todos os dias'),
    h('div', { class: 'vc-linha' }, h('label', {}, 'Horário', bHora), h('label', {}, 'Guardar os últimos', bManter)),
    h('label', {}, b.senha_definida ? 'Nova senha do backup dos servidores' : 'Senha do backup dos servidores (opcional)', bSenha),
    b.senha_definida && h('label', { class: 'op-check' }, bTirar, 'Tirar a senha definida aqui (cada servidor volta a usar a própria)'),
    h('p', { class: 'muted' }, 'A pasta de destino continua a de cada servidor. Com senha, o backup do servidor vai inteiro cifrado.'));
  const mostrarB = () => bCampos.classList.toggle('hidden', !bModo.value);
  bModo.onchange = mostrarB; mostrarB();

  const https = h('select', {}, h('option', { value: '' }, solto),
    h('option', { value: 'sim', selected: dados.exigir_https === true }, 'Exigir HTTPS (recusar HTTP vindo da rede)'),
    h('option', { value: 'nao', selected: dados.exigir_https === false }, 'Aceitar HTTP e HTTPS'));
  const capModo = h('select', {}, h('option', { value: '' }, solto), h('option', { value: 'sim', selected: dados.capturas_por_min != null }, 'Definir aqui'));
  const cap = h('input', { type: 'number', min: 0, max: 600, value: dados.capturas_por_min ?? 6 });
  const mostrarC = () => cap.classList.toggle('hidden', !capModo.value);
  capModo.onchange = mostrarC; mostrarC();

  const salvar = h('button', { class: 'primary', type: 'submit' }, 'Salvar e enviar aos servidores');
  const form = h('form', { class: 'vc-form' },
    h('h4', {}, 'Backup dos servidores'), h('label', {}, 'Gerenciar', bModo), bCampos,
    h('h4', {}, 'Acesso pelo navegador'), h('label', {}, 'HTTPS', https),
    h('h4', {}, 'Capturas'), h('label', {}, 'Fotos por minuto, por câmera (0 = sem limite)', h('div', { class: 'vc-linha' }, capModo, cap)),
    h('div', { class: 'vc-acoes' }, salvar), erro);
  form.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    if (bSenha.value && bSenha.value.length < 12) { erro.textContent = 'A senha do backup precisa de pelo menos 12 caracteres'; return; }
    const body = {
      backup: bModo.value ? { ativo: bAtivo.checked, hora: bHora.value, manter: Number(bManter.value),
        senha: bTirar.checked ? '' : (bSenha.value || null) } : null,
      exigir_https: https.value ? https.value === 'sim' : null,
      capturas_por_min: capModo.value ? Number(cap.value) : null,
    };
    salvar.disabled = true;
    try {
      const r = await api(`/api/config-servidores/${encodeURIComponent(escopo)}`, { method: 'PUT', body });
      aviso(r.enviados ? `Configuração salva e enviada a ${r.enviados} servidor${r.enviados > 1 ? 'es' : ''}` : 'Configuração salva');
      navegar();
    } catch (err) { erro.textContent = err.message; } finally { salvar.disabled = false; }
  });
  return form;
}

let cfgInstalacao = '';
async function telaConfigServidores() {
  const s = await api('/api/config-servidores');
  const alterado = e => (e.alterado ? h('p', { class: 'muted' }, `Alterado ${ha(e.alterado)} por ${e.alterado_por || '—'}.`) : null);

  const insts = s.instalacoes;
  if (!insts.some(i => i.uid === cfgInstalacao)) cfgInstalacao = insts[0]?.uid || '';
  const escolha = h('select', {}, insts.map(i => h('option', { value: i.uid, selected: i.uid === cfgInstalacao },
    i.nome + (Object.keys(i.dados).length ? ' (com ajustes)' : ''))));
  escolha.onchange = () => { cfgInstalacao = escolha.value; navegar(); };
  const inst = insts.find(i => i.uid === cfgInstalacao);

  const reenviar = async (srv, botao) => {
    botao.disabled = true;
    try { const r = await api(`/api/config-servidores/${srv.uid}/reenviar`, { method: 'POST' }); aviso(r.online ? 'Reenviada' : 'Reenviada: chega quando o servidor voltar'); }
    catch (err) { aviso(err.message, 'danger'); }
    navegar();
  };
  const linhas = s.servidores.map(x => {
    const [txt, cls] = CFG_ESTADO[x.estado] || [x.estado, ''];
    let det = '';
    if (x.estado === 'aplicada') det = `aplicada ${ha(x.aplicado_em)}`;
    else if (x.estado === 'pendente') det = x.online ? 'enviada agora' : 'servidor fora do ar: recebe quando voltar';
    else if (x.estado === 'erro') det = x.erro;
    const bt = (x.estado === 'erro' || x.estado === 'pendente') ? h('button', { class: 'vc-mini' }, 'Reenviar') : null;
    if (bt) bt.onclick = () => reenviar(x, bt);
    return h('tr', {}, h('td', {}, x.nome || x.uid.slice(0, 8)), h('td', {}, x.instalacao), h('td', { class: 'muted' }, x.versao || '—'),
      h('td', {}, h('span', { class: `badge ${cls}` }, txt), ' ', h('span', { class: 'muted' }, det)),
      h('td', { class: 'muted' }, x.chaves.map(k => CFG_CHAVE[k] || k).join(', ') || '—'), h('td', {}, bt));
  });
  const tabela = linhas.length
    ? h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', {}, 'Instalação'),
      h('th', {}, 'Versão'), h('th', {}, 'Situação'), h('th', {}, 'Definido'), h('th', {}, ''))), h('tbody', {}, linhas)))
    : h('p', { class: 'empty' }, 'Nenhum servidor registrado ainda.');

  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'card' }, h('h3', {}, 'Situação nos servidores'), tabela,
      h('p', { class: 'muted' }, 'Cada servidor confirma o que aplicou. Quem está fora do ar recebe ao voltar; o que um servidor recusar ',
        '(versão antiga, por exemplo) fica marcado aqui e só é mandado de novo pelo botão Reenviar.')),
    h('div', { class: 'card' }, h('h3', {}, 'Padrão para todos os servidores'), alterado(s.global), formConfigServidores('global', s.global.dados, false)),
    inst && h('div', { class: 'card' }, h('div', { class: 'toolbar' }, h('h3', {}, 'Ajustes de uma instalação'), escolha),
      h('p', { class: 'muted' }, 'O que for definido aqui vale só para os servidores desta instalação, no lugar do padrão.'),
      alterado(inst), formConfigServidores(inst.uid, inst.dados, true)));
}

// ---------------- atualização em lote (D7)
const ATU_SRV = { aguardando: ['aguardando o lote', ''], instalando: ['instalando', 'warn'], reiniciando: ['reiniciando', 'warn'],
  verificando: ['verificando', 'warn'], ok: ['atualizado', 'ok'], falhou: ['falhou', 'danger'], revertendo: ['revertendo', 'warn'],
  revertido: ['revertido', 'danger'], erro_reversao: ['não reverteu', 'danger'], nao_iniciado: ['não iniciado', ''] };
const ATU_IMP = { andamento: ['em andamento', 'warn'], concluida: ['concluída', 'ok'], interrompida: ['interrompida', 'danger'],
  revertida: ['revertida', 'danger'], cancelada: ['cancelada', ''] };

function enviarPacote() {
  const erro = h('p', { class: 'error' });
  const arq = h('input', { type: 'file', accept: '.vupd', required: true });
  const enviar = h('button', { class: 'primary', type: 'submit' }, 'Enviar e conferir');
  const f = h('form', { class: 'vc-form' },
    h('p', { class: 'muted' }, 'Pacote .vupd enviado pelo fornecedor. A Central confere a assinatura e cada arquivo antes de aceitar; ',
      'cada servidor confere de novo antes de aplicar.'),
    h('label', {}, 'Arquivo', arq), h('div', { class: 'vc-acoes' }, enviar), erro);
  f.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    const a = arq.files[0]; if (!a) return;
    enviar.disabled = true; enviar.textContent = 'Enviando…';
    try {
      const r = await fetch('/api/atualizacoes/pacotes', { method: 'POST', body: a, headers: { 'Content-Type': 'application/octet-stream' }, credentials: 'same-origin' });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Erro ${r.status}`);
      fecharModal(); aviso(`Pacote da versão ${d.versao} conferido e guardado`); navegar();
    } catch (err) { erro.textContent = err.message; } finally { enviar.disabled = false; enviar.textContent = 'Enviar e conferir'; }
  });
  modal('Enviar pacote de atualização', f);
}

function implantar(pac, servidores) {
  const erro = h('p', { class: 'error' });
  const marcas = servidores.map(s => {
    const cb = h('input', { type: 'checkbox', value: s.uid, checked: s.versao !== pac.versao });
    return { s, cb };
  });
  const porLote = h('input', { type: 'number', min: 1, max: 100, value: 2 });
  const piloto = h('input', { type: 'checkbox', checked: true });
  const prazo = h('input', { type: 'number', min: 5, max: 240, value: 15 });
  const reverter = h('input', { type: 'checkbox', checked: true });
  const iniciar = h('button', { class: 'primary', type: 'submit' }, 'Iniciar atualização');
  const f = h('form', { class: 'vc-form' },
    h('p', {}, `Versão ${pac.versao}`, pac.versao_minima ? h('span', { class: 'muted' }, ` (exige ${pac.versao_minima} ou mais nova)`) : null),
    pac.notas && h('p', { class: 'muted' }, pac.notas),
    h('div', { class: 'mfa-lista' }, marcas.map(({ s, cb }) => h('label', { class: 'op-check' }, cb,
      `${s.nome} · ${s.instalacao} · ${s.versao || '?'}`, s.online ? null : h('span', { class: 'badge warn' }, 'fora do ar')))),
    h('div', { class: 'vc-linha' }, h('label', {}, 'Servidores por lote', porLote), h('label', {}, 'Prazo de cada passo (min)', prazo)),
    h('label', { class: 'op-check' }, piloto, 'Primeiro lote com um servidor só (piloto)'),
    h('label', { class: 'op-check' }, reverter, 'Se algum falhar, reverter também os que já atualizaram'),
    h('p', { class: 'muted' }, 'Cada servidor faz backup, aplica, reinicia e é verificado; o próximo lote só começa com o anterior inteiro bem. ',
      'Servidor fora do ar além do prazo conta como falha e interrompe a atualização.'),
    h('div', { class: 'vc-acoes' }, iniciar), erro);
  f.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    const escolhidos = marcas.filter(m => m.cb.checked).map(m => m.s.uid);
    if (!escolhidos.length) { erro.textContent = 'Escolha ao menos um servidor'; return; }
    iniciar.disabled = true;
    try {
      const r = await api('/api/atualizacoes/implantacoes', { method: 'POST', body: { pacote: pac.id, servidores: escolhidos,
        por_lote: Number(porLote.value), piloto: piloto.checked, prazo_min: Number(prazo.value), reverter_lote: reverter.checked } });
      fecharModal();
      aviso(`Atualização iniciada: ${r.servidores} servidor${r.servidores > 1 ? 'es' : ''} em ${r.lotes} lote${r.lotes > 1 ? 's' : ''}` +
        (r.fora.length ? ` (${r.fora.length} fora: ${r.fora.map(x => `${x.nome}, ${x.motivo}`).join('; ')})` : ''));
      navegar();
    } catch (err) { erro.textContent = err.message; } finally { iniciar.disabled = false; }
  });
  modal('Atualizar servidores', f);
}

async function telaAtualizacoes() {
  const s = await api('/api/atualizacoes');
  const novo = h('button', { class: 'primary' }, 'Enviar pacote');
  novo.onclick = enviarPacote;
  const emAndamento = s.implantacoes.some(i => i.estado === 'andamento');
  const pacotes = s.pacotes.length
    ? h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Versão'), h('th', {}, 'Tamanho'),
      h('th', {}, 'Enviado'), h('th', {}, ''))), h('tbody', {}, s.pacotes.map(p => {
        const usar = h('button', { class: 'vc-mini', disabled: emAndamento || !p.arquivo }, 'Atualizar servidores');
        usar.onclick = () => implantar(p, s.servidores);
        const apagar = h('button', { class: 'vc-mini' }, 'Apagar');
        apagar.onclick = async () => {
          if (!await ask(`Apagar o pacote da versão ${p.versao} da Central?`)) return;
          try { await api(`/api/atualizacoes/pacotes/${p.id}`, { method: 'DELETE' }); aviso('Pacote apagado'); navegar(); }
          catch (err) { aviso(err.message, 'danger'); }
        };
        return h('tr', {}, h('td', {}, h('strong', {}, p.versao), p.notas ? h('div', { class: 'muted' }, p.notas.slice(0, 140)) : null),
          h('td', {}, tamanho(p.tamanho)), h('td', { class: 'muted' }, `${quando(p.enviado)} · ${p.enviado_por}`),
          h('td', {}, p.arquivo ? [usar, ' ', apagar] : h('span', { class: 'muted' }, 'arquivo apagado')));
      }))))
    : h('p', { class: 'empty' }, 'Nenhum pacote enviado ainda.');

  const acao = async (i, qual, texto) => {
    if (!await ask(texto)) return;
    try { const r = await api(`/api/atualizacoes/implantacoes/${i.id}/${qual}`, { method: 'POST' });
      aviso(qual === 'reverter' ? `Reversão mandada a ${r.servidores} servidor${r.servidores === 1 ? '' : 'es'}` : 'Atualização cancelada'); }
    catch (err) { aviso(err.message, 'danger'); }
    navegar();
  };
  const imps = s.implantacoes.map(i => {
    const [txt, cls] = ATU_IMP[i.estado] || [i.estado, ''];
    const botoes = [];
    if (i.estado === 'andamento') {
      const b = h('button', { class: 'vc-mini' }, 'Cancelar');
      b.onclick = () => acao(i, 'cancelar', 'Cancelar? Os lotes que ainda não começaram não começam mais (quem já atualizou continua).');
      botoes.push(b);
    }
    if (i.estado !== 'revertida' && i.servidores.some(x => x.estado === 'ok')) {
      const b = h('button', { class: 'vc-mini' }, 'Reverter os atualizados');
      b.onclick = () => acao(i, 'reverter', `Voltar para a versão anterior os servidores atualizados para ${i.versao}?`);
      botoes.push(b);
    }
    return h('div', { class: 'card' },
      h('div', { class: 'toolbar' }, h('h3', {}, `Versão ${i.versao}`), h('div', {}, ...botoes)),
      h('p', {}, h('span', { class: `badge ${cls}` }, txt), ' ',
        h('span', { class: 'muted' }, `iniciada ${ha(i.criada)} por ${i.criada_por} · lote ${Math.min(i.lote_atual, i.lotes)} de ${i.lotes} · prazo ${i.prazo_min} min` +
          (i.reverter_lote ? ' · reverte o lote se falhar' : ''))),
      i.motivo && h('p', { class: i.estado === 'interrompida' ? 'error' : 'muted' }, i.motivo),
      h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Lote'), h('th', {}, 'Servidor'),
        h('th', {}, 'Instalação'), h('th', {}, 'Versão'), h('th', {}, 'Situação'))),
      h('tbody', {}, i.servidores.map(x => {
        const [t, c] = ATU_SRV[x.estado] || [x.estado, ''];
        return h('tr', {}, h('td', {}, String(x.lote)), h('td', {}, x.nome), h('td', {}, x.instalacao),
          h('td', { class: 'muted' }, x.versao_agora || x.versao_antes),
          h('td', {}, h('span', { class: `badge ${c}` }, t), ' ', h('span', { class: 'muted' }, x.detalhe || ''),
            x.online ? null : h('span', { class: 'muted' }, ' · fora do ar')));
      })))));
  });

  return h('div', { class: 'vc-pagina' },
    h('div', { class: 'card' }, h('div', { class: 'toolbar' }, h('h3', {}, 'Pacotes de atualização'), novo), pacotes,
      h('p', { class: 'muted' }, 'Só troca arquivos do programa (como a atualização manual no painel de cada servidor). ',
        'Python, FFmpeg e executáveis mudam pelo instalador completo.')),
    ...(imps.length ? imps : [h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma atualização feita pela Central ainda.'))]));
}

// ---------------- licenciamento (D5)
const MODULO_NOME = { CORE: 'Gravação e ao vivo', FACE: 'Reconhecimento facial', LPR: 'Leitura de placas', FLOW: 'Contagem de fluxo', HEATMAP: 'Mapa de calor' };
const LIC_SRV = { ativa: ['ativa', 'ok'], carencia: ['em carência', 'warn'], avaliacao: ['em avaliação', 'warn'], vencida: ['vencida', 'danger'],
  invalida: ['inválida', 'danger'], avaliacao_encerrada: ['avaliação encerrada', 'danger'], cota_vencida: ['sem renovação da Central', 'danger'],
  cota_invalida: ['cota inválida', 'danger'] };
const SEM_LIMITE = 'sem limite';

function lerArquivo(arquivo) {
  return new Promise((ok, falha) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => falha(new Error('Não foi possível ler o arquivo')); r.readAsText(arquivo); });
}

function instalarLicencaCentral() {
  const erro = h('p', { class: 'error' });
  const arq = h('input', { type: 'file', accept: '.vlic,.json', required: true });
  const f = h('form', { class: 'vc-form' },
    h('p', { class: 'muted' }, 'Arquivo de licença de central enviado pelo fornecedor (emitido para o código desta Central). ',
      'Uma licença nova da mesma Central (renovação ou ampliação) substitui a atual e as cotas de todos os servidores são reemitidas.'),
    h('label', {}, 'Arquivo', arq),
    h('div', { class: 'vc-acoes' }, h('button', { class: 'primary', type: 'submit' }, 'Instalar'), h('button', { type: 'button', onclick: fecharModal }, 'Cancelar')), erro);
  f.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    try {
      const r = await api('/api/licenca', { method: 'POST', body: { texto: await lerArquivo(arq.files[0]) } });
      fecharModal();
      aviso(r.repetida ? 'Esta licença já estava instalada' : `Licença ${r.id} instalada${r.reemitidas ? ` · ${plural(r.reemitidas, 'cota reemitida', 'cotas reemitidas')}` : ''}`);
      navegar();
    } catch (err) { erro.textContent = err.message; }
  });
  modal('Instalar licença de central', f);
}

function editarCota(s, lic, sit) {
  const lim = s.limites || {};
  const disp = k => (sit.totais[k] || 0) - (sit.comprometido[k] || 0) + ((s.comprometido || {})[k] || 0);
  const campoNum = (nome, valor, total) => h('input', { type: 'number', name: nome, min: total ? 1 : 0, max: total || null, value: valor ?? '',
    placeholder: total ? `1 a ${total}` : '0 = sem limite' });
  const dica = k => sit.totais[k] ? h('small', { class: 'muted' }, ` (licença: ${sit.totais[k]} · livre para este servidor: ${Math.max(0, disp(k))})`) : h('small', { class: 'muted' }, ' (a licença não limita)');
  const linhasMod = Object.keys(lic.modulos).sort((x, y) => (x === 'CORE' ? -1 : y === 'CORE' ? 1 : x.localeCompare(y))).map(m => {
    // cota nova: módulo com limite próprio vem marcado só se ainda há saldo dele
    const marcado = s.limites ? m in (lim.modulos || {}) : ['max_cameras', 'max_cadastros'].every(k => !sit.totais[`${m}.${k}`] || disp(`${m}.${k}`) > 0);
    const caixa = h('input', { type: 'checkbox', name: `mod_${m}`, checked: marcado, disabled: m === 'CORE' });
    const limites = ['max_cameras', 'max_cadastros'].filter(k => sit.totais[`${m}.${k}`]).map(k => h('label', {}, `${k === 'max_cameras' ? 'Câmeras' : 'Cadastros'} com ${MODULO_NOME[m] || m}`, dica(`${m}.${k}`),
      campoNum(`${m}.${k}`, ((lim.modulos || {})[m] || {})[k] ?? (s.limites ? '' : Math.min(sit.totais[`${m}.${k}`], Math.max(1, disp(`${m}.${k}`)))), sit.totais[`${m}.${k}`])));
    return h('fieldset', { class: 'vc-mod' }, h('label', { class: 'vc-check' }, caixa, ` ${MODULO_NOME[m] || m} (${m})`), limites);
  });
  const erro = h('p', { class: 'error' });
  const f = h('form', { class: 'vc-form' },
    h('label', {}, 'Câmeras', dica('max_cameras'), campoNum('max_cameras', lim.max_cameras ?? (s.limites ? '' : Math.max(1, disp('max_cameras'))), sit.totais.max_cameras)),
    h('label', {}, 'Câmeras com IA', dica('max_cameras_ia'), campoNum('max_cameras_ia', lim.max_cameras_ia ?? (s.limites ? '' : Math.max(1, disp('max_cameras_ia'))), sit.totais.max_cameras_ia)),
    h('p', { class: 'muted' }, 'Módulos desta cota:'), linhasMod,
    h('p', { class: 'muted' }, `Usuários (${lic.max_usuarios || SEM_LIMITE}) e empresas (${lic.max_empresas || SEM_LIMITE}) valem para cada servidor, como na licença.`),
    h('div', { class: 'vc-acoes' }, h('button', { class: 'primary', type: 'submit' }, 'Salvar e enviar'), h('button', { type: 'button', onclick: fecharModal }, 'Cancelar')), erro);
  f.addEventListener('submit', async e => {
    e.preventDefault(); erro.textContent = '';
    const d = Object.fromEntries(new FormData(f).entries());
    const modulos = {};
    for (const m of Object.keys(lic.modulos)) {
      if (m !== 'CORE' && !d[`mod_${m}`]) continue;
      modulos[m] = {};
      for (const k of ['max_cameras', 'max_cadastros']) if (d[`${m}.${k}`]) modulos[m][k] = Number(d[`${m}.${k}`]);
    }
    try {
      const r = await api(`/api/licenca/cotas/${s.uid}`, { method: 'PUT', body: { max_cameras: Number(d.max_cameras || 0), max_cameras_ia: Number(d.max_cameras_ia || 0), modulos } });
      fecharModal(); aviso(r.online ? `Cota nº ${r.seq} enviada ao servidor` : `Cota nº ${r.seq} guardada: vai ao servidor quando ele conectar`); navegar();
    } catch (err) { erro.textContent = err.message; }
  });
  modal(`Cota de ${s.nome}`, f);
}

function transferirCota(sit) {
  const com = sit.servidores.filter(s => s.limites && !s.removido);
  const chaves = Object.keys(sit.totais).filter(k => sit.totais[k]);
  if (com.length < 2 || !chaves.length) { aviso(com.length < 2 ? 'É preciso ter dois servidores com cota' : 'A licença não tem limites para transferir', 'media'); return; }
  const ops = com.map(s => [s.uid, s.nome]);
  modal('Transferir cota entre servidores', h('div', {},
    h('p', { class: 'muted' }, 'A origem recebe a cota reduzida na hora. O aumento no destino vale assim que a origem confirmar a cota nova; ',
      'se a origem estiver fora do ar, quando a cota antiga dela vencer (ela pode estar usando a cota antiga até lá).'),
    formulario([
      { nome: 'origem', rotulo: 'De', tipo: 'select', opcoes: ops },
      { nome: 'destino', rotulo: 'Para', tipo: 'select', opcoes: ops.slice(1).concat(ops.slice(0, 1)) },
      { nome: 'limite', rotulo: 'O quê', tipo: 'select', opcoes: chaves.map(k => [k, sit.rotulos[k] || k]) },
      { nome: 'quantidade', rotulo: 'Quantidade', tipo: 'number', obrigatorio: true },
    ], { quantidade: 1 }, async d => {
      const r = await api('/api/licenca/transferir', { method: 'POST', body: { ...d, quantidade: Number(d.quantidade) } });
      fecharModal(); aviso(r.mensagem, r.estado === 'concluida' ? '' : 'media'); navegar();
    }, 'Transferir')));
}

function limitesTexto(lim) {
  if (!lim) return h('span', { class: 'muted' }, 'sem cota');
  const mods = Object.entries(lim.modulos || {}).map(([m, i]) => m + (i.max_cameras ? ` (${i.max_cameras} câm.)` : '') + (i.max_cadastros ? ` (${i.max_cadastros} cad.)` : ''));
  return h('div', {}, h('b', {}, `${lim.max_cameras || SEM_LIMITE} câmeras`), ` · ${lim.max_cameras_ia || SEM_LIMITE} com IA`, h('div', { class: 'muted' }, mods.join(', ')));
}

function situacaoCota(s) {
  const out = [];
  if (s.removido) out.push(h('span', { class: 'badge' }, 'fora da Central'));
  else if (!s.limites) out.push(h('span', { class: 'badge' }, 'sem cota'));
  else if (s.erro) out.push(h('span', { class: 'badge danger', title: s.erro }, 'recusada'), h('div', { class: 'vc-nivel-alta' }, s.erro));
  else if (s.seq && s.confirmada_seq >= s.seq) out.push(h('span', { class: 'badge ok' }, `cota nº ${s.seq} confirmada`));
  else if (s.seq) out.push(h('span', { class: 'badge warn' }, `cota nº ${s.seq} ${s.online ? 'enviada' : 'na fila (servidor fora do ar)'}`));
  if (s.pendente && s.pendente.n) out.push(h('div', { class: 'vc-nivel-media' }, `aguardando +${s.pendente.n} de ${s.pendente.origem_nome || 'outro servidor'}`));
  const reserva = Object.values(s.comprometido || {}).some(v => v) && (!s.limites || s.removido);
  if (reserva) out.push(h('div', { class: 'muted' }, 'saldo reservado até o servidor confirmar ou a última cota vencer'));
  return h('div', {}, out);
}

function licencaNoServidor(l) {
  if (!l) return h('span', { class: 'muted' }, 'não informada');
  const origem = l.origem === 'central' ? `cota da Central${l.cota_seq ? ' nº ' + l.cota_seq : ''}` : l.origem === 'avaliacao' ? 'avaliação' : 'licença própria';
  return h('div', {}, selo2(LIC_SRV, l.status), h('div', { class: 'muted' }, origem, l.max_cameras ? ` · ${l.max_cameras} câmeras` : ''),
    l.aviso_central && h('div', { class: 'vc-nivel-media' }, l.aviso_central));
}

async function telaLicenciamento() {
  const sit = await api('/api/licenca');
  const lic = sit.licenca;
  const copiar = h('button', { class: 'vc-mini', onclick: async () => {
    try { await navigator.clipboard.writeText(sit.codigo); aviso('Código copiado'); } catch { aviso('Selecione o código e copie', 'media'); }
  } }, 'Copiar');
  const cardCodigo = h('div', { class: 'card' }, h('h3', {}, 'Esta Central'),
    h('dl', { class: 'vc-def' }, h('dt', {}, 'Identificação'), h('dd', {}, sit.id)),
    h('p', { class: 'muted' }, 'Código para o fornecedor emitir a licença de central (só esta Central consegue usar a licença emitida para ele):'),
    h('code', { class: 'vc-codigo' }, sit.codigo), h('div', { class: 'vc-acoes', style: 'margin-top:8px' }, copiar),
    h('p', { class: 'muted' }, 'A chave que gera este código fica na pasta de certificados da Central (licenca_central.pem). Inclua essa pasta no backup: sem ela, uma Central reinstalada precisa de licença nova.'));
  let cardLic;
  if (!lic) {
    cardLic = h('div', { class: 'card' }, h('h3', {}, 'Licença de central'),
      sit.erro ? h('p', { class: 'error' }, sit.erro) : h('p', { class: 'empty' }, 'Nenhuma licença de central instalada. Sem ela cada servidor usa a licença própria (ou a avaliação).'),
      eAdmin() && h('div', { class: 'vc-acoes' }, h('button', { class: 'primary', onclick: instalarLicencaCentral }, 'Instalar licença')));
  } else {
    const dias = lic.dias_restantes;
    cardLic = h('div', { class: 'card' }, h('h3', {}, 'Licença de central'),
      h('dl', { class: 'vc-def' },
        h('dt', {}, 'Licença'), h('dd', {}, lic.id),
        h('dt', {}, 'Cliente'), h('dd', {}, (lic.cliente && lic.cliente.nome) || '—'),
        h('dt', {}, 'Plano'), h('dd', {}, lic.plano || '—'),
        h('dt', {}, 'Vencimento'), h('dd', { class: dias !== null && dias <= 30 ? 'vc-nivel-' + (dias <= 7 ? 'alta' : 'media') : '' },
          new Date(lic.vencimento + 'T12:00:00').toLocaleDateString(LOCALE), dias !== null && (dias < 0 ? ' · vencida' : ` · faltam ${plural(dias, 'dia', 'dias')}`)),
        h('dt', {}, 'Servidores'), h('dd', {}, lic.max_servidores || SEM_LIMITE),
        h('dt', {}, 'Sem a Central por até'), h('dd', {}, plural(lic.tolerancia_dias || 30, 'dia', 'dias')),
        h('dt', {}, 'Módulos'), h('dd', {}, Object.keys(lic.modulos).map(m => MODULO_NOME[m] || m).join(', ')),
        h('dt', {}, 'Instalada'), h('dd', {}, `${quando(sit.instalada)} por ${sit.instalada_por || '—'}`)),
      eAdmin() && h('div', { class: 'vc-acoes' }, h('button', { onclick: instalarLicencaCentral }, 'Instalar licença nova (renovação ou ampliação)')));
  }
  const partes = [h('div', { class: 'grid-2' }, cardCodigo, cardLic)];
  if (lic) {
    const chaves = Object.keys(sit.totais).filter(k => sit.totais[k]);
    partes.push(h('div', { class: 'card' }, h('h3', {}, 'Saldo da licença'),
      chaves.length ? h('div', { class: 'vc-saldo' }, chaves.map(k => {
        const tot = sit.totais[k], comp = sit.comprometido[k] || 0, atr = sit.atribuido[k] || 0;
        const r = sit.rotulos[k] || k;
        return h('div', {}, ocupacao(comp, tot, `${r[0].toUpperCase() + r.slice(1)}: ${atr} de ${tot} atribuídas`),
          comp > atr && h('div', { class: 'muted' }, `${comp - atr} reservada(s) por cotas antigas ainda não confirmadas`));
      })) : h('p', { class: 'muted' }, 'A licença não limita câmeras: as cotas só levam os módulos e o prazo.'),
      ['max_cameras', 'max_cameras_ia'].some(k => !sit.totais[k]) ? h('p', { class: 'muted' }, 'Sem limite na licença: ', ['max_cameras', 'max_cameras_ia'].filter(k => !sit.totais[k]).map(k => sit.rotulos[k] || k).join(' e '), '.') : null));
    partes.push(h('div', { class: 'card' },
      h('div', { class: 'toolbar' }, h('h3', {}, 'Cotas dos servidores'), eAdmin() && h('button', { onclick: () => transferirCota(sit) }, 'Transferir entre servidores')),
      sit.servidores.length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Servidor'), h('th', {}, 'Cota'), h('th', {}, 'Situação'), h('th', {}, 'Sem a Central até'), h('th', {}, 'Licença no servidor'), h('th', {}, ''))),
        h('tbody', {}, sit.servidores.map(s => h('tr', {},
          h('td', {}, s.removido ? s.nome : h('a', { href: `#/servidor/${s.uid}`, class: 'vc-estado ' + (s.online ? 'on' : 'off') }, s.nome), s.instalacao && h('div', { class: 'muted' }, s.instalacao)),
          h('td', {}, limitesTexto(s.limites)),
          h('td', {}, situacaoCota(s)),
          h('td', { class: 'muted' }, s.valida_ate ? quando(s.valida_ate) : '—', s.emitida && h('div', {}, `emitida ${ha(s.emitida)}`)),
          h('td', {}, s.removido ? '—' : licencaNoServidor(s.licenca_servidor)),
          h('td', {}, eAdmin() && !s.removido && h('div', { class: 'vc-acoes' },
            h('button', { class: 'vc-mini' + (s.limites ? '' : ' primary'), onclick: () => editarCota(s, lic, sit) }, s.limites ? 'Alterar' : 'Definir cota'),
            s.limites && h('button', { class: 'vc-mini', title: 'Emite de novo (prazo renovado) e põe na fila do servidor', onclick: async () => {
              try { const r = await api(`/api/licenca/cotas/${s.uid}/reenviar`, { method: 'POST' }); aviso(`Cota nº ${r.seq} enviada`); navegar(); } catch (e) { aviso(e.message, 'alta'); }
            } }, 'Reenviar'),
            s.limites && h('button', { class: 'vc-mini', onclick: async () => {
              if (!await ask(`Tirar a cota de ${s.nome}? Ele volta a usar a licença própria (ou a avaliação).`)) return;
              try { await api(`/api/licenca/cotas/${s.uid}`, { method: 'DELETE' }); aviso('Cota removida'); navegar(); } catch (e) { aviso(e.message, 'alta'); }
            } }, 'Remover'))))))))
        : h('p', { class: 'empty' }, 'Nenhum servidor registrado na Central.')));
  }
  partes.push(h('p', { class: 'muted' }, 'Cada servidor confere sozinho a cadeia de assinaturas (fornecedor → Central → cota), sem internet. A Central renova as cotas dos servidores todo dia; ',
    'um servidor sem falar com a Central além do prazo bloqueia cadastros e módulos pagos (gravação e ao vivo continuam), a não ser que tenha licença própria válida.'));
  return h('div', { class: 'vc-pagina' }, partes);
}
TELAS.licenciamento.atualizar = false;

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
      h('p', { class: 'muted' }, 'Certificado desta página (HTTPS). O Vision IA Cliente mostra esta impressão digital ao conectar na Central pela primeira vez; o operador confere aqui e confirma uma única vez:'),
      h('code', { class: 'vc-codigo' }, c.tls_sha256 || '—'),
      h('p', { class: 'muted' }, 'Endereços novos valem para códigos gerados depois da mudança. Servidores já registrados continuam conectando pelo endereço que usaram no registro.'))),
  h('div', { class: 'card' }, h('h3', {}, 'Minha senha'), formulario([
    { nome: 'atual', rotulo: 'Senha atual', tipo: 'password', obrigatorio: true, auto: 'current-password' },
    { nome: 'nova', rotulo: 'Nova senha (10+ caracteres, letras e números)', tipo: 'password', obrigatorio: true, min: 10, auto: 'new-password' },
  ], {}, async d => { await api('/api/eu/senha', { method: 'POST', body: d }); aviso('Senha trocada'); navegar(); }, 'Trocar senha')));
}
TELAS.config.atualizar = false;
TELAS.usuarios.atualizar = false;

// ------------------------------------------------------------------ operação (D6: operador multi-servidor)
// O operador vê um catálogo único de câmeras (instalação, setor, nome) sem saber em qual servidor cada uma roda.
// O vídeo e as fotos vêm direto do servidor certo, com a credencial curta que a Central assina para cada servidor
// (POST /api/operador/acesso). A Central não repassa vídeo.
const eOperador = () => EU && EU.papel === 'operador';
const temPerm = p => !!EU && (EU.permissoes || []).includes(p);
let aoSair = null;   // limpeza da tela de operação aberta (conexões de vídeo)
// A tela registra a limpeza dela; se o usuário já foi para outra tela enquanto esta carregava, limpa na hora
function aoSairDa(g, f) { if (g !== geracao) { f(); return; } aoSair = f; }

const acessoOp = {
  dados: null, em: 0, pedido: null,
  async obter(renovar) {
    const d = this.dados;
    if (!renovar && d && Date.now() / 1000 < this.em + d.validade_s * 0.6) return d;
    if (!this.pedido) {
      this.pedido = api('/api/operador/acesso', { method: 'POST' })
        .then(async r => { await informarCliente(r); this.dados = r; this.em = Date.now() / 1000; return r; })
        .finally(() => { this.pedido = null; });
    }
    return this.pedido;
  },
  limpar() { this.dados = null; this.em = 0; },
};

// Dentro do Vision IA Cliente (janela do programa): a Central informa o certificado de cada servidor dos locais, e a
// janela aceita só esses (o certificado da própria Central já foi confirmado no Cliente). Espera a confirmação.
const noCliente = () => !!(window.chrome && window.chrome.webview);
function informarCliente(a) {
  if (!noCliente()) return Promise.resolve();
  const linhas = Object.values(a.servidores).filter(x => x.sha256).map(x => `${x.url} ${x.sha256}`);
  if (!linhas.length) return Promise.resolve();
  return new Promise(ok => {
    const fim = () => { clearTimeout(t); window.chrome.webview.removeEventListener('message', ouvir); ok(); };
    const ouvir = ev => { if (ev.data === 'certificados-ok') fim(); };
    const t = setTimeout(fim, 3000);   // Cliente antigo: segue sem a confirmação
    window.chrome.webview.addEventListener('message', ouvir);
    window.chrome.webview.postMessage(['certificados', ...linhas].join('\n'));
  });
}

// Endereço de um arquivo de um servidor (foto de evento, gravação) com a credencial dele
function urlServidor(a, s, caminho) {
  const srv = a && a.servidores[s];
  if (!srv) return '';
  return `${srv.url}${caminho}${caminho.includes('?') ? '&' : '?'}credencial=${encodeURIComponent(srv.credencial)}`;
}

// Por que não deu para conectar: certificado não aceito/servidor inacessível (o navegador não responde) ou
// credencial recusada (o servidor responde 401)
async function diagnosticar(srv) {
  try {
    const r = await fetch(`${srv.url}/api/cameras/0/timeline?start=0&end=1&credencial=${encodeURIComponent(srv.credencial)}`,
      { cache: 'no-store', credentials: 'omit' });
    return r.status === 401 ? 'recusado' : 'ok';
  } catch { return 'inacessivel'; }
}

const MOTIVO_CONEXAO = {
  inacessivel: noCliente()
    ? 'Sem conexão com o servidor do local: confira a rede e o firewall (ou o endereço para operadores, na Central).'
    : 'O navegador não conseguiu falar com o servidor do local. Se for a primeira vez neste computador, abra o servidor e aceite o certificado dele.',
  recusado: 'O servidor do local recusou a credencial da Central (confira o relógio do servidor e se ele está conectado à Central).',
};

// Uma conexão de vídeo por servidor (WebSocket com as imagens de todas as câmeras do mosaico daquele servidor)
class ConexaoVideo {
  constructor(s) { this.s = s; this.alvos = new Map(); this.ws = null; this.timer = null; this.tentativas = 0; this.estado = 'parado'; this.motivo = ''; this.srv = null; }
  assinar(cam, alvo) {
    if (!this.alvos.has(cam)) this.alvos.set(cam, new Set());
    this.alvos.get(cam).add(alvo);
    alvo.estado(this);
    this.agendar();
    return () => { const set = this.alvos.get(cam); if (set) { set.delete(alvo); if (!set.size) this.alvos.delete(cam); } this.agendar(); };
  }
  agendar() {
    if (this.pendente) return;
    this.pendente = true;
    queueMicrotask(() => {
      this.pendente = false;
      if (!this.alvos.size) { this.fechar(); return; }
      if (this.ws && this.ws.readyState === WebSocket.OPEN) this.enviar();
      else if (!this.ws && !this.timer && !this.abrindo) this.conectar();
    });
  }
  enviar() {
    const subs = [...this.alvos.entries()].map(([cam, set]) => ({ cam, hd: [...set].some(t => t.hd), fps: Math.max(...[...set].map(t => t.fps || 8)) }));
    this.ws.send(JSON.stringify({ subs }));
  }
  mudar(estado, motivo = '') {
    this.estado = estado; this.motivo = motivo;
    for (const set of this.alvos.values()) for (const t of set) t.estado(this);
  }
  async conectar(renovar = false) {
    this.abrindo = true;
    let a;
    try { a = await acessoOp.obter(renovar); } catch (e) { this.abrindo = false; this.mudar('erro', e.message); this.repetir(); return; }
    this.abrindo = false;
    if (!this.alvos.size || this.ws) return;
    const srv = a.servidores[this.s];
    if (!srv) { this.mudar('indisponivel', a.indisponiveis[this.s] || 'servidor indisponível'); this.repetir(20000, true); return; }
    this.srv = srv;
    if (this.estado !== 'ok') this.mudar('conectando');
    const ws = new WebSocket(`${srv.url.replace(/^https:/, 'wss:')}/api/live/ws?credencial=${encodeURIComponent(srv.credencial)}`);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    let abriu = false;
    ws.onopen = () => { abriu = true; this.tentativas = 0; this.mudar('ok'); this.enviar(); };
    ws.onmessage = e => {
      if (typeof e.data === 'string') return;
      const set = this.alvos.get(new DataView(e.data).getUint32(0));
      if (!set) return;
      const blob = new Blob([new Uint8Array(e.data, 5)], { type: 'image/jpeg' });
      for (const t of set) t.quadro(blob);
    };
    ws.onclose = async e => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (!this.alvos.size) return;
      if (abriu) {   // caiu depois de aberta: 4401 = credencial vencida ou revogada; outra = rede
        this.mudar('conectando');
        this.repetir(e.code === 4401 ? 500 : 0, e.code === 4401);
        return;
      }
      const causa = await diagnosticar(srv);
      if (causa === 'ok') { this.mudar('conectando'); this.repetir(0, true); return; }
      this.mudar(causa, MOTIVO_CONEXAO[causa]);
      this.repetir(causa === 'inacessivel' ? 15000 : 30000, causa === 'recusado');
    };
  }
  repetir(ms, renovar = false) {
    clearTimeout(this.timer);
    this.tentativas++;
    const espera = ms || Math.min(30000, 1500 * this.tentativas);
    this.timer = setTimeout(() => { this.timer = null; if (this.alvos.size && !this.ws) this.conectar(renovar); }, espera);
  }
  agora() { clearTimeout(this.timer); this.timer = null; if (!this.ws && this.alvos.size) this.conectar(true); }
  fechar() {
    clearTimeout(this.timer); this.timer = null;
    if (this.ws) { const ws = this.ws; this.ws = null; ws.onclose = null; ws.close(); }
    this.estado = 'parado';
  }
}

const conexoesVideo = new Map();
function conexaoVideo(s) {
  if (!conexoesVideo.has(s)) conexoesVideo.set(s, new ConexaoVideo(s));
  return conexoesVideo.get(s);
}
function fecharVideo() { for (const c of conexoesVideo.values()) c.fechar(); conexoesVideo.clear(); }

// Mosaico salvo por operador neste navegador
const chaveMosaico = () => `visionia.central.mosaico.${EU ? EU.usuario : ''}`;
function lerMosaico() {
  try {
    const m = JSON.parse(localStorage.getItem(chaveMosaico()) || 'null');
    if (m && [1, 4, 9, 16].includes(m.n) && Array.isArray(m.cams)) return m;
  } catch { /* sem armazenamento local */ }
  return { n: 4, cams: [] };
}
function salvarMosaico(m) { try { localStorage.setItem(chaveMosaico(), JSON.stringify(m)); } catch { /* sem armazenamento */ } }

async function telaAoVivo() {
  const g = geracao;
  const [cams, a] = await Promise.all([api('/api/operador/cameras'), acessoOp.obter().catch(() => null)]);
  const porUid = new Map(cams.map(c => [c.uid, c]));
  const m = lerMosaico();
  m.cams = m.cams.slice(0, 16).map(u => (porUid.has(u) ? u : null));
  let selecionado = Math.max(0, m.cams.findIndex(u => !u));
  const grade = h('div', { class: 'op-grade' });
  const paradas = [];
  let filtro = '';

  const desenharGrade = () => {
    while (paradas.length) paradas.pop()();
    grade.className = `op-grade op-n${m.n}`;
    grade.replaceChildren();
    for (let i = 0; i < m.n; i++) grade.append(quadro(i));
  };

  const quadro = i => {
    const c = porUid.get(m.cams[i]);
    const el = h('div', { class: 'op-quadro' + (i === selecionado ? ' sel' : ''), onclick: () => { selecionado = i; grade.querySelectorAll('.op-quadro').forEach((q, n) => q.classList.toggle('sel', n === i)); } });
    if (!c) { el.append(h('div', { class: 'op-vazio' }, 'Escolha uma câmera na lista')); return el; }
    const img = h('img', { alt: c.nome });
    const msg = h('div', { class: 'op-msg' });
    const titulo = h('div', { class: 'op-titulo' }, h('b', {}, c.nome), h('span', {}, [c.instalacao, c.setor].filter(Boolean).join(' · ')));
    const fechar = h('button', { class: 'op-fechar', title: 'Tirar do mosaico', 'aria-label': 'Tirar do mosaico', onclick: e => { e.stopPropagation(); m.cams[i] = null; salvarMosaico(m); selecionado = i; desenharGrade(); } }, '×');
    el.append(img, msg, titulo, fechar);
    el.addEventListener('dblclick', () => {
      if (m.n === 1 && m.anterior) { m.n = m.anterior.n; m.cams = m.anterior.cams; delete m.anterior; selecionado = 0; }
      else if (m.n !== 1) { m.anterior = { n: m.n, cams: [...m.cams] }; m.n = 1; m.cams = [c.uid]; selecionado = 0; }
      salvarMosaico(m); desenharGrade(); marcarBotoes();
    });
    const local = a && a.cameras[c.uid];
    if (!c.disponivel) { msg.textContent = c.motivo || 'indisponível'; el.classList.add('op-off'); return el; }
    if (!local) { msg.textContent = (a && a.indisponiveis[c.s]) || 'câmera ainda não informada pelo servidor do local'; el.classList.add('op-off'); return el; }
    let ultimo = 0;
    const alvo = {
      hd: m.n === 1, fps: m.n >= 9 ? 5 : 8,
      quadro(blob) {
        ultimo = Date.now();
        const antiga = img.dataset.url;
        const url = URL.createObjectURL(blob);
        img.src = url; img.dataset.url = url;
        if (antiga) URL.revokeObjectURL(antiga);
        el.classList.remove('op-off', 'op-espera');
        msg.replaceChildren();
      },
      estado(cx) {
        if (cx.estado === 'ok') { if (!ultimo) { msg.textContent = 'aguardando imagem…'; el.classList.add('op-espera'); } return; }
        el.classList.add('op-off');
        if (cx.estado === 'inacessivel' && cx.srv && noCliente()) {
          msg.replaceChildren(h('span', {}, cx.motivo), h('span', { class: 'op-acoes' },
            h('button', { onclick: e => { e.stopPropagation(); cx.agora(); } }, 'Tentar de novo')));
        } else if (cx.estado === 'inacessivel' && cx.srv) {
          msg.replaceChildren(h('span', {}, cx.motivo), h('span', { class: 'op-acoes' },
            h('a', { href: cx.srv.url, target: '_blank', rel: 'noopener', onclick: e => e.stopPropagation() }, 'Abrir servidor'),
            h('button', { onclick: e => { e.stopPropagation(); cx.agora(); } }, 'Tentar de novo')),
            cx.srv.sha256 && h('small', { class: 'op-sha', title: 'Impressão digital do certificado que o navegador deve mostrar' }, `certificado ${cx.srv.sha256.slice(0, 23)}…`));
        } else {
          msg.textContent = cx.motivo || (cx.estado === 'conectando' ? 'conectando…' : cx.estado === 'parado' ? '' : cx.estado);
        }
      },
    };
    paradas.push(conexaoVideo(c.s).assinar(local, alvo));
    // sem imagem há 10 s com a conexão aberta: a câmera não está mandando vídeo
    const vigia = setInterval(() => {
      if (ultimo && Date.now() - ultimo > 10000) { msg.textContent = 'sem imagem da câmera'; el.classList.add('op-espera'); }
      else if (!ultimo && conexaoVideo(c.s).estado === 'ok' && !c.online) msg.textContent = 'câmera sem imagem no servidor do local';
    }, 3000);
    paradas.push(() => clearInterval(vigia), () => { if (img.dataset.url) URL.revokeObjectURL(img.dataset.url); });
    return el;
  };

  const colocar = uid => {
    if (m.n === 1 && m.cams[0] === uid) return;
    let i = m.cams.indexOf(uid);
    if (i >= 0 && i < m.n) { selecionado = i; desenharGrade(); return; }
    i = selecionado < m.n ? selecionado : 0;
    m.cams[i] = uid;
    const prox = m.cams.findIndex((u, n) => n < m.n && !u);
    selecionado = prox >= 0 ? prox : (i + 1) % m.n;
    salvarMosaico(m); desenharGrade();
  };

  const botoes = h('div', { class: 'vc-filtros' }, h('span', { class: 'muted' }, 'Mosaico:'),
    [1, 4, 9, 16].map(n => h('button', { 'data-n': n, onclick: () => { m.n = n; delete m.anterior; selecionado = Math.max(0, m.cams.findIndex((u, k) => k < n && !u)); salvarMosaico(m); desenharGrade(); marcarBotoes(); } }, n === 1 ? '1 câmera' : `${n}`)),
    h('button', { onclick: () => { m.cams = []; selecionado = 0; salvarMosaico(m); desenharGrade(); } }, 'Limpar'));
  const marcarBotoes = () => botoes.querySelectorAll('[data-n]').forEach(b => b.classList.toggle('on', Number(b.dataset.n) === m.n));
  marcarBotoes();

  const arvore = h('div', { class: 'op-arvore' });
  const desenharArvore = () => {
    const f = filtro.trim().toLowerCase();
    const grupos = new Map();
    for (const c of cams) {
      if (f && !`${c.nome} ${c.setor} ${c.instalacao}`.toLowerCase().includes(f)) continue;
      const g = grupos.get(c.instalacao) || new Map();
      grupos.set(c.instalacao, g);
      const setor = c.setor || 'Sem setor';
      if (!g.has(setor)) g.set(setor, []);
      g.get(setor).push(c);
    }
    arvore.replaceChildren(...[...grupos.entries()].map(([inst, setores]) => h('details', { open: true }, h('summary', {}, inst),
      [...setores.entries()].map(([setor, lista]) => h('div', { class: 'op-setor' }, h('div', { class: 'op-setor-nome' }, setor),
        lista.map(c => h('button', { class: 'op-cam' + (c.disponivel ? '' : ' off'), title: c.disponivel ? (c.online ? 'on-line' : 'sem imagem no servidor do local') : c.motivo, onclick: () => colocar(c.uid) },
          h('span', { class: 'vc-estado ' + (c.disponivel && c.online ? 'on' : 'off') }), h('span', {}, c.nome))))))));
    if (!grupos.size) arvore.append(h('p', { class: 'empty' }, cams.length ? 'Nenhuma câmera com esse nome.' : 'Nenhuma câmera nas instalações que você acompanha.'));
  };
  desenharArvore();
  const busca = h('input', { type: 'search', placeholder: 'Procurar câmera, setor ou local', oninput: e => { filtro = e.target.value; desenharArvore(); } });

  desenharGrade();
  // a lista acompanha o estado das câmeras e dos locais (o vídeo aberto não é refeito)
  const relogio = setInterval(async () => {
    if (document.hidden) return;
    try {
      const novas = await api('/api/operador/cameras');
      cams.splice(0, cams.length, ...novas);
      for (const c of novas) porUid.set(c.uid, c);
      desenharArvore();
    } catch { /* tenta de novo no próximo ciclo */ }
  }, 30000);
  aoSairDa(g, () => { clearInterval(relogio); while (paradas.length) paradas.pop()(); });
  const indisp = a ? Object.keys(a.indisponiveis).length : 0;
  return h('div', { class: 'op-aovivo' },
    h('aside', { class: 'card op-lista' }, h('h3', {}, plural(cams.length, 'câmera', 'câmeras')), busca, arvore),
    h('div', { class: 'op-centro' }, h('div', { class: 'toolbar' }, botoes,
      indisp ? h('span', { class: 'badge warn' }, plural(indisp, 'local indisponível', 'locais indisponíveis')) : null), grade));
}

// ---------------- busca (eventos, placas e rosto em todos os servidores)
let abaBusca = null;
function telaBusca() {
  const abas = [['eventos', 'Eventos', temPerm('eventos') || temPerm('placas') || temPerm('faces')], ['placas', 'Placas', temPerm('placas')],
    ['rosto', 'Rosto', temPerm('faces')]].filter(x => x[2]);
  if (!abas.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Seu usuário não tem permissão para buscas. Fale com o administrador da Central.'));
  if (!abas.some(x => x[0] === abaBusca)) abaBusca = abas[0][0];
  const corpo = h('div', { class: 'vc-pagina' });
  const barra = h('div', { class: 'vc-filtros' }, abas.map(([id, t]) => h('button', { class: id === abaBusca ? 'on' : '', onclick: () => { abaBusca = id; navegar(); } }, t)));
  const tela = { eventos: buscaEventos, placas: buscaPlacas, rosto: buscaRosto }[abaBusca];
  corpo.append(barra);
  return tela(corpo);
}

function fotoServidor(a, s, foto, alt) {
  if (!foto) return h('span', { class: 'op-semfoto muted' }, 'sem foto');
  const url = urlServidor(a, s, `/media/snapshots/${foto.split('/').map(encodeURIComponent).join('/')}`);
  if (!url) return h('span', { class: 'op-semfoto muted', title: (a && a.indisponiveis[s]) || '' }, 'local indisponível');
  const img = h('img', { class: 'op-foto', src: url, alt, loading: 'lazy', onclick: () => modal(alt, h('img', { class: 'op-foto-grande', src: url, alt })) });
  img.addEventListener('error', () => img.replaceWith(h('span', { class: 'op-semfoto muted', title: 'O navegador não conseguiu abrir a foto no servidor do local' }, 'foto indisponível')), { once: true });
  return img;
}

function situacaoServidores(sit) {
  if (!sit.length) return h('p', { class: 'empty' }, 'Nenhum servidor com câmeras nas suas instalações.');
  const rot = { ok: ['respondeu', 'ok'], fora: ['fora do ar', 'danger'], sem_resposta: ['sem resposta', 'warn'], erro: ['erro', 'danger'] };
  return h('div', { class: 'op-sit' }, sit.map((x, n) => h('span', { class: 'badge ' + (rot[x.estado] || ['', ''])[1], title: x.mensagem },
    `Local ${n + 1}: ${(rot[x.estado] || [x.estado])[0]}${x.estado === 'ok' ? ` (${x.total})` : ''}`)));
}

const filtroOp = { horas: 24, q: '', instalacao: '' };
async function buscaEventos(corpo) {
  const [cams, a] = await Promise.all([api('/api/operador/cameras'), acessoOp.obter().catch(() => null)]);
  const insts = [...new Map(cams.map(c => [c.instalacao_uid, c.instalacao])).entries()];
  const tabela = h('tbody');
  let ultimo = null;
  const mais = h('button', { class: 'hidden' }, 'Carregar mais');
  const carregar = async proximos => {
    const p = new URLSearchParams({ horas: filtroOp.horas, q: filtroOp.q, limite: 100 });
    if (filtroOp.instalacao) p.set('instalacao', filtroOp.instalacao);
    if (proximos && ultimo) p.set('antes', ultimo);
    const lista = await api(`/api/operador/eventos?${p}`);
    if (!proximos) tabela.replaceChildren();
    for (const e of lista) {
      tabela.append(h('tr', {}, h('td', {}, fotoServidor(a, e.s, e.foto, e.titulo || e.tipo_nome)), h('td', { class: 'muted' }, quando(e.ts)),
        h('td', {}, h('b', {}, e.titulo || e.tipo_nome), h('div', { class: 'muted' }, e.tipo_nome)),
        h('td', {}, e.camera || '—', h('div', { class: 'muted' }, e.instalacao)),
        h('td', {}, h('span', { class: 'badge ' + (e.prioridade === 'alta' ? 'danger' : e.prioridade === 'baixa' ? '' : 'warn') }, e.prioridade || 'normal'))));
    }
    if (!tabela.children.length) tabela.append(h('tr', {}, h('td', { colspan: 5, class: 'empty' }, 'Nenhum evento no período.')));
    ultimo = lista.length ? lista[lista.length - 1].ts : null;
    mais.classList.toggle('hidden', lista.length < 100);
  };
  mais.onclick = () => carregar(true).catch(e => aviso(e.message, 'alta'));
  const q = h('input', { type: 'search', placeholder: 'Texto, câmera ou tipo', value: filtroOp.q });
  const form = h('form', { class: 'vc-filtros op-form', onsubmit: e => { e.preventDefault(); filtroOp.q = q.value; carregar().catch(err => aviso(err.message, 'alta')); } },
    h('select', { onchange: e => { filtroOp.horas = Number(e.target.value); carregar().catch(err => aviso(err.message, 'alta')); } },
      [[1, 'Última hora'], [24, 'Últimas 24 horas'], [168, 'Últimos 7 dias'], [720, 'Últimos 30 dias']].map(([v, t]) => h('option', { value: v, selected: v === filtroOp.horas }, t))),
    insts.length > 1 && h('select', { onchange: e => { filtroOp.instalacao = e.target.value; carregar().catch(err => aviso(err.message, 'alta')); } },
      h('option', { value: '' }, 'Todas as instalações'), insts.map(([v, t]) => h('option', { value: v, selected: v === filtroOp.instalacao }, t))),
    q, h('button', { class: 'primary', type: 'submit' }, 'Buscar'));
  await carregar();
  corpo.append(h('div', { class: 'card' }, form, h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Foto'), h('th', {}, 'Quando'), h('th', {}, 'Evento'), h('th', {}, 'Câmera'), h('th', {}, 'Prioridade'))), tabela)), mais));
  return corpo;
}

const hoje = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const diasAtras = n => new Date(Date.now() - n * 86400000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

function buscaPlacas(corpo) {
  const placa = h('input', { name: 'placa', required: true, maxlength: 10, minlength: 2, placeholder: 'ABC1D23 ou parte dela', autocomplete: 'off', style: 'text-transform:uppercase' });
  const desde = h('input', { type: 'date', value: diasAtras(7) }), ate = h('input', { type: 'date', value: hoje() });
  const saida = h('div', { class: 'vc-pagina' });
  const botao = h('button', { class: 'primary', type: 'submit' }, 'Buscar em todos os locais');
  const form = h('form', { class: 'vc-filtros op-form', onsubmit: async e => {
    e.preventDefault();
    botao.disabled = true;
    saida.replaceChildren(h('p', { class: 'muted' }, 'Pesquisando nos servidores dos locais (até 20 s)…'));
    try {
      const [r, a] = await Promise.all([api('/api/operador/busca/placas', { method: 'POST', body: { placa: placa.value, desde: desde.value, ate: ate.value } }), acessoOp.obter().catch(() => null)]);
      saida.replaceChildren(situacaoServidores(r.servidores), r.resultados.length ? h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Foto'), h('th', {}, 'Placa'), h('th', {}, 'Onde'), h('th', {}, 'Primeira'), h('th', {}, 'Última'), h('th', { class: 'num' }, 'Leituras'), h('th', { class: 'num' }, 'Confiança'))),
        h('tbody', {}, r.resultados.map(x => h('tr', {}, h('td', {}, fotoServidor(a, x.s, x.foto, x.placa)),
          h('td', {}, h('b', { class: 'op-placa' }, x.placa), x.exata ? null : h('div', { class: 'muted' }, 'parecida'), x.lista ? h('span', { class: 'badge ' + (x.lista === 'bloqueada' ? 'danger' : x.lista === 'monitorada' ? 'warn' : 'ok') }, { permitida: 'liberada', monitorada: 'suspeita' }[x.lista] || x.lista) : null),
          h('td', {}, x.camera || (x.cameras || []).map(c => c.nome).join(', ') || '—', h('div', { class: 'muted' }, [x.instalacao, x.setor].filter(Boolean).join(' · '))),
          h('td', { class: 'muted' }, quando(x.primeira)), h('td', { class: 'muted' }, quando(x.ultima)),
          h('td', { class: 'num' }, num(x.leituras)), h('td', { class: 'num' }, pct((x.confianca || 0) * 100))))))) : h('p', { class: 'empty' }, 'Nenhuma placa encontrada nos locais que responderam.'));
    } catch (err) { saida.replaceChildren(h('p', { class: 'error' }, err.message)); } finally { botao.disabled = false; }
  } }, h('label', {}, 'Placa', placa), h('label', {}, 'De', desde), h('label', {}, 'Até', ate), botao);
  corpo.append(h('div', { class: 'card' }, form, saida));
  return corpo;
}

function buscaRosto(corpo) {
  const arquivo = h('input', { type: 'file', accept: 'image/jpeg,image/png', required: true });
  const motivo = h('textarea', { rows: 2, maxlength: 300, minlength: 10, required: true, placeholder: 'Ex.: ocorrência 1234/2026 — localizar suspeito de furto' });
  const desde = h('input', { type: 'date', value: diasAtras(7) }), ate = h('input', { type: 'date', value: hoje() });
  const saida = h('div', { class: 'vc-pagina' });
  const botao = h('button', { class: 'primary', type: 'submit' }, 'Buscar em todos os locais');
  const form = h('form', { class: 'vc-form op-form-rosto', onsubmit: async e => {
    e.preventDefault();
    const f = arquivo.files[0];
    if (!f) return;
    if (f.size > 4 * 1024 * 1024) { aviso('Foto grande demais (máximo 4 MB)', 'alta'); return; }
    botao.disabled = true;
    saida.replaceChildren(h('p', { class: 'muted' }, 'Pesquisando nos servidores dos locais (até 20 s)…'));
    try {
      const b64 = await new Promise((ok, falha) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.onerror = () => falha(new Error('Não foi possível ler a foto')); r.readAsDataURL(f); });
      const [r, a] = await Promise.all([api('/api/operador/busca/faces', { method: 'POST', body: { foto: b64, motivo: motivo.value, desde: desde.value, ate: ate.value } }), acessoOp.obter().catch(() => null)]);
      saida.replaceChildren(h('p', { class: 'op-aviso' }, r.aviso), situacaoServidores(r.servidores), r.resultados.length ? h('div', { class: 'op-rostos' },
        r.resultados.map(x => h('div', { class: 'op-rosto' + (x.acima_do_limiar ? ' forte' : '') }, fotoServidor(a, x.s, x.foto, x.camera || 'Rosto'),
          h('b', {}, `${Math.round((x.similaridade || 0) * 100)}% parecido`), h('span', {}, x.pessoa || 'pessoa não cadastrada'),
          h('span', { class: 'muted' }, `${x.camera || '—'} · ${[x.instalacao, x.setor].filter(Boolean).join(' · ')}`), h('span', { class: 'muted' }, quando(x.quando)))))
        : h('p', { class: 'empty' }, 'Nenhum rosto parecido nos locais que responderam.'));
    } catch (err) { saida.replaceChildren(h('p', { class: 'error' }, err.message)); } finally { botao.disabled = false; }
  } },
  h('p', { class: 'muted' }, 'A busca facial exige justificativa. Ela fica registrada na Central e na auditoria de cada servidor; a foto não é guardada.'),
  h('label', {}, 'Foto do rosto (JPEG ou PNG, até 4 MB)', arquivo), h('label', {}, 'Justificativa', motivo),
  h('div', { class: 'vc-filtros' }, h('label', {}, 'De', desde), h('label', {}, 'Até', ate)), h('div', { class: 'vc-acoes' }, botao));
  corpo.append(h('div', { class: 'card' }, form, saida));
  return corpo;
}

// ---------------- gravações (trechos gravados no servidor do local, direto do servidor)
let gravSel = { cam: '', dia: '' };
async function telaGravacoes() {
  const g = geracao;
  const [cams, acesso] = await Promise.all([api('/api/operador/cameras'), acessoOp.obter(true)]);
  let a = acesso;
  const lista = cams.filter(c => c.grava);
  if (!lista.length) return h('div', { class: 'card' }, h('p', { class: 'empty' }, 'Nenhuma câmera com gravação nas instalações que você acompanha.'));
  if (!lista.some(c => c.uid === gravSel.cam)) gravSel.cam = lista[0].uid;
  gravSel.dia = gravSel.dia || hoje();
  const sel = h('select', {}, lista.map(c => h('option', { value: c.uid, selected: c.uid === gravSel.cam }, `${c.instalacao} · ${c.setor ? c.setor + ' · ' : ''}${c.nome}`)));
  const dia = h('input', { type: 'date', value: gravSel.dia, max: hoje() });
  const video = h('video', { class: 'op-video', controls: true, playsinline: true });
  const info = h('div', { class: 'muted' });
  const trechos = h('div', { class: 'op-trechos' });
  let segs = [], atual = -1;
  const tocar = async i => {
    const c = lista.find(x => x.uid === gravSel.cam);
    atual = i;
    trechos.querySelectorAll('button').forEach(b => b.classList.toggle('on', Number(b.dataset.de) <= i && i <= Number(b.dataset.ate)));
    try { a = await acessoOp.obter(); } catch { /* usa a credencial que já tem */ }
    video.src = urlServidor(a, c.s, `/media/recordings/${segs[i].path.split('/').map(encodeURIComponent).join('/')}`);
    video.play().catch(() => { /* o navegador pode exigir um clique */ });
    info.textContent = `${quando(segs[i].start)} até ${quando(segs[i].end)}`;
  };
  video.addEventListener('ended', () => { if (atual >= 0 && atual + 1 < segs.length) tocar(atual + 1); });
  video.addEventListener('error', () => { if (atual >= 0) info.textContent = 'O navegador não tocou este trecho (formato de vídeo ou servidor do local inacessível).'; });
  const carregar = async () => {
    gravSel = { cam: sel.value, dia: dia.value || hoje() };
    const c = lista.find(x => x.uid === gravSel.cam);
    const local = a.cameras[c.uid];
    trechos.replaceChildren(); segs = []; atual = -1; video.removeAttribute('src'); video.load(); info.textContent = '';
    try { a = await acessoOp.obter(); } catch { /* usa a credencial que já tem */ }
    if (!a.servidores[c.s] || !local) { info.textContent = a.indisponiveis[c.s] || c.motivo || 'local indisponível'; return; }
    const ini = new Date(`${gravSel.dia}T00:00:00`).getTime() / 1000;
    let r;
    try {
      const resp = await fetch(urlServidor(a, c.s, `/api/cameras/${local}/timeline?start=${ini}&end=${ini + 86400}`), { cache: 'no-store', credentials: 'omit' });
      if (!resp.ok) throw new Error(resp.status === 401 ? MOTIVO_CONEXAO.recusado : `O servidor do local respondeu ${resp.status}`);
      r = await resp.json();
    } catch (e) { info.replaceChildren(e instanceof TypeError ? MOTIVO_CONEXAO.inacessivel : e.message, ' ', e instanceof TypeError ? h('a', { href: a.servidores[c.s].url, target: '_blank', rel: 'noopener' }, 'Abrir servidor') : ''); return; }
    segs = r.local || [];
    if (!segs.length) { info.textContent = 'Nenhum trecho gravado neste dia.'; return; }
    // trechos seguidos viram um bloco na lista (a reprodução passa de um para o outro sozinha)
    let bloco = null;
    segs.forEach((s, i) => {
      if (bloco && s.start - bloco.fim < 5) { bloco.fim = s.end; bloco.el.dataset.ate = i; bloco.el.lastChild.textContent = new Date(s.end * 1000).toLocaleTimeString(LOCALE, { timeStyle: 'short' }); return; }
      const el = h('button', { 'data-de': i, 'data-ate': i, onclick: () => tocar(i) }, new Date(s.start * 1000).toLocaleTimeString(LOCALE, { timeStyle: 'short' }), ' – ', h('span', {}, new Date(s.end * 1000).toLocaleTimeString(LOCALE, { timeStyle: 'short' })));
      bloco = { fim: s.end, el };
      trechos.append(el);
    });
    info.textContent = 'Escolha um horário para assistir.';
  };
  sel.onchange = carregar; dia.onchange = carregar;
  await carregar();
  aoSairDa(g, () => { video.pause(); video.removeAttribute('src'); video.load(); });
  return h('div', { class: 'vc-pagina' }, h('div', { class: 'card' }, h('div', { class: 'vc-filtros' }, h('label', {}, 'Câmera', sel), h('label', {}, 'Dia', dia)),
    h('div', { class: 'op-play' }, video, h('div', {}, info, trechos))));
}

// ------------------------------------------------------------------ entrada
function mostrar(id) {
  for (const x of ['login', 'troca', 'mfa', 'shell']) $('#' + x).classList.toggle('hidden', x !== id);
}
function mostrarLogin() {
  if (aoSair) { try { aoSair(); } catch { /* tela já fechada */ } aoSair = null; }
  fecharVideo(); acessoOp.limpar();
  EU = null; clearInterval(atualizador); pedirCodigo(false); mostrar('login'); $('#login-form [name=usuario]').focus(); }
function pedirCodigo(sim) {
  $('#login-codigo').classList.toggle('hidden', !sim);
  $('#login-codigo-info').classList.toggle('hidden', !sim);
  if (!sim) $('#login-form [name=codigo]').value = '';
}

async function carregarEu() {
  EU = await api('/api/eu');
  $('#user-name').textContent = EU.nome || EU.usuario;
  $('#user-role').textContent = PAPEL_NOME[EU.papel] || EU.papel;
  $('.brand').setAttribute('href', `#/${telaInicial()}`);
  $('#user-avatar').textContent = (EU.nome || EU.usuario).slice(0, 1).toUpperCase();
  $('#top-central').textContent = EU.central;
  $('#side-version').textContent = `Central ${EU.versao}`;
  document.title = `${EU.central} — Vision IA`;
}

async function iniciar() {
  try { await carregarEu(); } catch { mostrarLogin(); return; }
  if (EU.trocar_senha) { mostrar('troca'); return; }
  if (EU.mfa_pendente) { cadastrarMfa(); return; }
  mostrar('shell');
  navegar();
}

$('#login-form').addEventListener('submit', async e => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target).entries());
  $('#login-error').textContent = '';
  try {
    const r = await api('/api/login', { method: 'POST', body: d });
    if (r.mfa_codigo) {   // senha certa: falta o código do celular
      pedirCodigo(true); $('#login-form [name=codigo]').focus(); return;
    }
    e.target.reset(); pedirCodigo(false); iniciar();
  } catch (err) {
    $('#login-error').textContent = err.message;
    if (!$('#login-codigo').classList.contains('hidden')) $('#login-form [name=codigo]').select();
  }
});

// Verificação em duas etapas: cadastro obrigatório antes de qualquer tela
async function cadastrarMfa() {
  mostrar('mfa');
  $('#mfa-cadastro').classList.remove('hidden'); $('#mfa-codigos').classList.add('hidden');
  $('#mfa-error').textContent = ''; $('#mfa-form [name=codigo]').value = '';
  try {
    const r = await api('/api/eu/mfa/inicio', { method: 'POST' });
    $('#mfa-qr').innerHTML = r.qr_svg;   // SVG gerado pela própria Central
    $('#mfa-qr svg')?.setAttribute('aria-label', 'QR code para o aplicativo autenticador');
    $('#mfa-segredo').textContent = r.segredo.match(/.{1,4}/g).join(' ');
    $('#mfa-form [name=codigo]').focus();
  } catch (err) { $('#mfa-error').textContent = err.message; }
}
$('#mfa-form').addEventListener('submit', async e => {
  e.preventDefault();
  if ($('#mfa-cadastro').classList.contains('hidden')) return;
  $('#mfa-error').textContent = '';
  try {
    const r = await api('/api/eu/mfa/ativar', { method: 'POST', body: { codigo: $('#mfa-form [name=codigo]').value } });
    $('#mfa-lista').replaceChildren(...r.codigos_recuperacao.map(c => h('li', {}, h('code', {}, c))));
    $('#mfa-cadastro').classList.add('hidden'); $('#mfa-codigos').classList.remove('hidden');
    $('#mfa-continuar').focus();
  } catch (err) { $('#mfa-error').textContent = err.message; $('#mfa-form [name=codigo]').select(); }
});
$('#mfa-continuar').addEventListener('click', () => { $('#mfa-lista').replaceChildren(); iniciar(); });
$('#mfa-sair').addEventListener('click', async () => { try { await api('/api/logout', { method: 'POST' }); } catch { /* já saiu */ } mostrarLogin(); });

$('#troca-form').addEventListener('submit', async e => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target).entries());
  $('#troca-error').textContent = '';
  if (d.nova !== d.nova2) { $('#troca-error').textContent = 'As duas senhas novas não são iguais'; return; }
  try { await api('/api/eu/senha', { method: 'POST', body: { atual: d.atual, nova: d.nova } }); e.target.reset(); iniciar(); } catch (err) { $('#troca-error').textContent = err.message; }
});

$('#logout').addEventListener('click', async () => { try { await api('/api/logout', { method: 'POST' }); } catch { /* já saiu */ } mostrarLogin(); });
// Só no Vision IA Cliente: fecha o programa inteiro neste computador (os servidores continuam gravando)
$('#fechar-programa').classList.toggle('hidden', !inProgram());
$('#fechar-programa').addEventListener('click', async () => {
  if (!canCloseProgram()) { toast(CLOSE_OLD_PROGRAM, 'alta'); return; }
  if (!await ask('Fechar o Vision IA neste computador?\nTodas as janelas do programa serão fechadas. As câmeras continuam gravando no servidor.')) return;
  try { await api('/api/logout', { method: 'POST' }); } catch { /* já saiu */ }
  closeProgram();
});

iniciar();
