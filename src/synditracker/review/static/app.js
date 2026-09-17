// Falhas HTMX precisam ser visíveis; este arquivo local também permite CSP sem script inline.
(() => {
  const caixa = document.getElementById('htmx-erro');
  let timer = null;
  const mostrar = (texto) => {
    caixa.textContent = texto;
    caixa.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => { caixa.hidden = true; }, 12000);
  };
  document.body.addEventListener('htmx:responseError', (e) => {
    const s = e.detail.xhr.status;
    mostrar(s === 404
      ? 'Esta ação não existe no programa em execução (erro 404). Feche e abra de novo.'
      : `O servidor respondeu com erro ${s}. Nada foi alterado.`);
  });
  document.body.addEventListener('htmx:sendError', () => mostrar('Não foi possível falar com o programa. Ele ainda está aberto?'));
  document.body.addEventListener('htmx:timeout', () => mostrar('A resposta demorou demais. A ação pode ainda estar rodando.'));
})();
