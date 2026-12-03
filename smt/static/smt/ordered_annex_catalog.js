(() => {
  'use strict';
  const run = () => {
    const catalog = document.getElementById('prisma-ordered-annexes');
    const slot = document.getElementById('prisma-final-native-slot');
    if (!catalog || !slot) return;
    // Move the existing native panel with all its links/settings intact.
    for (const heading of document.querySelectorAll('h2')) {
      if (!/BAGAN\s+ALIR\s+PROSEDUR.*DRAW\.?IO/i.test(heading.textContent)) continue;
      const panel = heading.closest('fieldset, section.module, div.module') || heading.parentElement;
      if (!panel || panel.contains(catalog) || catalog.contains(panel) || !panel.querySelector('a[href*="process-designer"]')) continue;
      slot.querySelector('[data-native-fallback]').hidden = Boolean(panel.querySelector('img'));
      heading.textContent = 'Bagan Direksi (Draw.io)';
      panel.querySelectorAll('a').forEach(a => { if (/\/pdf\/$/.test(new URL(a.href, location.href).pathname)) a.textContent = 'Lihat PDF prosedur'; });
      slot.appendChild(panel);
      break;
    }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run);
  else run();
})();
