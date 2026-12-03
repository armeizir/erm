(() => {
 'use strict';
 const run=()=>{
  const catalog=document.getElementById('prisma-ordered-annexes');if(!catalog)return;
  const slot=document.getElementById('prisma-final-native-slot');
  for(const heading of document.querySelectorAll('h2')){
   if(!/BAGAN\s+ALIR\s+PROSEDUR.*DRAW\.?IO/i.test(heading.textContent))continue;
   const panel=heading.closest('fieldset,section.module,div.module')||heading.parentElement;
   if(!panel||panel.contains(catalog)||catalog.contains(panel)||!panel.querySelector('a[href*="process-designer"]'))continue;
   if(!slot){panel.hidden=true;break;}
   const fallback=slot.querySelector('[data-native-fallback]');if(fallback)fallback.hidden=Boolean(panel.querySelector('img'));
   heading.textContent='Bagan Direksi (Draw.io)';
   panel.querySelectorAll('a').forEach(a=>{if(/\/pdf\/$/.test(new URL(a.href,location.href).pathname))a.textContent='Lihat PDF prosedur';});slot.appendChild(panel);break;
  }
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();
})();
