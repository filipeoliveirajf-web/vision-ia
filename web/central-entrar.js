// D7: a Central manda para cá com a credencial no fragmento (#...), que não vai para logs nem para o histórico.
(async () => {
  const credencial = decodeURIComponent(location.hash.slice(1));
  history.replaceState(null, '', location.pathname);
  const falha = msg => {
    document.getElementById('titulo').textContent = 'Não foi possível entrar';
    document.getElementById('msg').textContent = msg;
    document.getElementById('login').classList.remove('hidden');
  };
  if (!credencial) { falha('Abra o painel deste servidor pela Central de Infraestrutura.'); return; }
  try {
    const r = await fetch('/api/central/entrar', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin', body: JSON.stringify({ credencial }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { falha(d.detail || `Erro ${r.status}`); return; }
    location.replace('/');
  } catch (e) { falha('Sem resposta do servidor.'); }
})();
