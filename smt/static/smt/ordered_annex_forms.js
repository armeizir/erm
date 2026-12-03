(() => {
 'use strict';
 document.querySelectorAll('[data-add-annex-row]').forEach(button => button.addEventListener('click', () => {
   const prefix=button.dataset.addAnnexRow;
   const total=document.getElementById('id_'+prefix+'-TOTAL_FORMS');
   const max=document.getElementById('id_'+prefix+'-MAX_NUM_FORMS');
   const n=Number(total.value);
   if (n>=Number(max.value)) { button.disabled=true;return; }
   const template=document.getElementById('empty-'+prefix);
   const holder=document.createElement('template');holder.innerHTML=template.innerHTML.replace(/__prefix__/g,String(n));
   const keep=holder.content.querySelector('input[name$="-keep"]');if(keep)keep.value='1';
   document.getElementById('rows-'+prefix).appendChild(holder.content);
   total.value=String(n+1);
 }));
})();
