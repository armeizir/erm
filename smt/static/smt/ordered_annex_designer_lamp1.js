(() => {
  'use strict';
  const config = JSON.parse(document.getElementById('pd-config').textContent);
  const form = document.getElementById('pd-form');
  const status = document.getElementById('pd-status');
  const wrap = document.getElementById('pd-frame-wrap');
  const open = document.getElementById('pd-open');
  const full = document.getElementById('pd-full');
  let frame, busy = false, pending = null, timer;
  async function save(data) {
    if (busy || pending || !config.can_edit) return;
    busy = true;
    data.set('include_pdf', document.getElementById('pd-include').checked ? '1' : '0');
    data.set('placement', document.getElementById('pd-placement').value);
    data.set('orientation', document.getElementById('pd-orientation').value);
    data.set('version', String(config.version));
    data.set('document_stamp', config.document_stamp);
    data.set('state_sha', config.state_sha);
    data.set('title', document.getElementById('ordered-title').value);
    data.set('note', document.getElementById('ordered-note').value);
    status.textContent = 'Menyimpan diagram…';
    try {
      const response = await fetch(location.pathname, {method:'POST', body:data, credentials:'same-origin'});
      const result = await response.json();
      if (!response.ok || !result.ok) throw Error(result.error || 'Penyimpanan gagal.');
      status.textContent = 'Diagram tersimpan.';
      location.reload();
    } catch (error) { status.textContent = error.message; }
    finally { busy = false; }
  }
  form.addEventListener('submit', event => {
    event.preventDefault();
    const file = document.getElementById('pd-file');
    if (!file || !file.files.length) { status.textContent = 'Pilih file terlebih dahulu.'; return; }
    if (frame && !confirm('Import akan menutup editor setelah berhasil. Lanjutkan?')) return;
    save(new FormData(form));
  });
  const settings = document.getElementById('pd-settings');
  if (settings) settings.addEventListener('click', () => {
    if (frame || pending) { status.textContent = 'Tutup editor dahulu atau gunakan Save.'; return; }
    const data = new FormData(); data.set('csrfmiddlewaretoken', form.elements.csrfmiddlewaretoken.value);
    data.set('xml', config.xml); save(data);
  });
  if (!open) return;
  const editor = new URL(config.editor);
  editor.search = new URLSearchParams({embed:'1',proto:'json',spin:'1',offline:'1',noSaveBtn:config.can_edit?'0':'1',saveAndExit:'0'});
  const origin = editor.origin;
  function send(message) { frame.contentWindow.postMessage(JSON.stringify(message), origin); }
  window.addEventListener('message', event => {
    if (!frame || event.source !== frame.contentWindow || event.origin !== origin || typeof event.data !== 'string') return;
    let msg; try { msg = JSON.parse(event.data); } catch (_) { return; }
    if (!msg || typeof msg !== 'object') return;
    if (msg.event === 'init') {
      send({action:'load',xml:config.xml,autosave:0,title:'Lampiran 1 - Bagan Pemantauan Risiko',noSaveBtn:!config.can_edit});
      status.textContent = config.can_edit ? 'Gunakan Save untuk menyimpan.' : 'Pratinjau: perubahan tidak dapat disimpan.';
    } else if (msg.event === 'save' && config.can_edit && typeof msg.xml === 'string') {
      if (pending || busy) return;
      pending = msg.xml;
      status.textContent = 'Membuat preview PNG…';
      send({action:'export',format:'png',xml:pending,scale:2,border:10});
      timer = setTimeout(() => { pending = null; status.textContent = 'Export PNG gagal atau timeout. Coba Save lagi; data belum berubah.'; }, 60000);
    } else if (msg.event === 'export' && pending && !busy) {
      const xml = pending; pending = null; clearTimeout(timer);
      if (typeof msg.data !== 'string' || !msg.data.startsWith('data:image/png;base64,') || msg.data.length > 11000000) {
        status.textContent = 'Preview PNG gagal atau terlalu besar; data belum berubah.'; return;
      }
      try {
        const raw = atob(msg.data.split(',')[1]);
        const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
        const data = new FormData(); data.set('csrfmiddlewaretoken', form.elements.csrfmiddlewaretoken.value);
        data.set('xml',xml); data.set('preview_png',new Blob([bytes],{type:'image/png'}),'preview.png'); save(data);
      } catch (_) { status.textContent = 'Preview PNG tidak valid; data belum berubah.'; }
    } else if (msg.event === 'exit' && !busy && !pending) {
      if (confirm('Tutup editor? Perubahan yang belum disimpan akan hilang.')) { frame.remove(); frame = null; open.disabled = false; full.hidden = true; }
    }
  });
  open.addEventListener('click', () => {
    if (frame) return;
    if (origin === location.origin) { status.textContent = "Editor harus menggunakan origin terpisah."; return; }
    if (origin === 'https://embed.diagrams.net' && !confirm('Layanan eksternal. Pastikan diagram hanya data dummy. Lanjutkan?')) return;
    frame = document.createElement('iframe');
    frame.title = 'Draw.io editor'; frame.src = editor.href;
    frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-downloads allow-forms');
    frame.style.cssText = 'width:100%;height:75vh;border:1px solid #9baab1;background:white';
    wrap.appendChild(frame); open.disabled = true; full.hidden = false;
    status.textContent = 'Membuka editor Draw.io…';
  });
  full.addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (wrap.requestFullscreen) wrap.requestFullscreen().catch(() => { status.textContent='Fullscreen tidak tersedia.'; });
  });
  // A direct Edit link opens the same configured Draw.io canvas immediately.
  if (new URLSearchParams(location.search).get('open') === '1') {
    open.click();
    const target = frame ? wrap : status;
    if (typeof target.scrollIntoView === 'function') target.scrollIntoView({block:'start'});
  }
})();
