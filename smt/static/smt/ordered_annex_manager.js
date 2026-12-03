(() => {
 'use strict';
 const body=document.getElementById('annex-order-rows');
 if(body) body.addEventListener('click',event=>{
  const button=event.target.closest('[data-order-up],[data-order-down]');if(!button)return;
  const row=button.closest('[data-order-row]');if(!row)return;
  if(button.hasAttribute('data-order-up')&&row.previousElementSibling)body.insertBefore(row,row.previousElementSibling);
  else if(button.hasAttribute('data-order-down')&&row.nextElementSibling)body.insertBefore(row.nextElementSibling,row);
  [...body.querySelectorAll('[data-order-row]')].forEach((tr,i)=>tr.querySelector('input[type=number]').value=String(i+1));
  const status=document.getElementById('annex-order-status');if(status)status.textContent='Susunan diubah. Klik Simpan Urutan untuk menerapkan ke menu dan PDF.';
 });
 const mode=document.getElementById('id_mode');
 if(mode){const show=()=>document.querySelectorAll('[data-annex-mode]').forEach(el=>el.hidden=el.dataset.annexMode!==mode.value);mode.addEventListener('change',show);show();}
})();
