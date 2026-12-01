(() => {
  const root = document.querySelector('.prisma-info');
  if (!root) return;
  const nodes = Array.from(root.querySelectorAll('[data-topic]'));
  const details = Array.from(root.querySelectorAll('[data-detail]'));
  const grid = root.querySelector('.module-grid');
  const message = root.querySelector('#info-selection');
  function select(key, focus) {
    const selected = details.find(item => item.dataset.detail === key);
    if (!selected) return;
    details.forEach(item => { item.hidden = item !== selected; });
    nodes.forEach(item => item.classList.toggle('active', item.dataset.topic === key));
    grid.classList.add('single');
    message.textContent = 'Penjelasan terpilih: ' + selected.querySelector('h2').textContent;
    if (focus) {
      selected.scrollIntoView({behavior: 'smooth', block: 'start'});
      selected.focus({preventScroll: true});
    }
  }
  nodes.forEach(node => node.addEventListener('click', event => {
    event.preventDefault();
    const key = node.dataset.topic;
    history.replaceState(null, '', '#detail-' + key);
    select(key, true);
  }));
  root.querySelector('#info-show-all').addEventListener('click', () => {
    details.forEach(item => { item.hidden = false; });
    nodes.forEach(item => item.classList.remove('active'));
    grid.classList.remove('single');
    history.replaceState(null, '', location.pathname + location.search);
    message.textContent = 'Semua penjelasan ditampilkan.';
  });
  function fromHash() { if (location.hash.startsWith('#detail-')) select(location.hash.slice(8), false); }
  window.addEventListener('hashchange', fromHash);
  fromHash();
})();
