(() => {
  'use strict';
  const config = JSON.parse(document.getElementById('pd-config').textContent);
  const form = document.getElementById('pd-form');
  const status = document.getElementById('pd-status');
  const wrap = document.getElementById('pd-frame-wrap');
  const open = document.getElementById('pd-open');
  const full = document.getElementById('pd-full');
  let frame, busy = false, pending = null, timer, regenerateMode = false, loadTimer;
  let regenerate;
  async function save(data) {
    if (busy || pending || !config.can_edit) return;
    busy = true;
    data.set('include_pdf', document.getElementById('pd-include').checked ? '1' : '0');
    data.set('placement', document.getElementById('pd-placement').value);
    data.set('orientation', document.getElementById('pd-orientation').value);
    data.set('version', String(config.version));
    data.set('document_stamp', config.document_stamp);
    status.textContent = 'Menyimpan diagram…';
    try {
      const response = await fetch(location.pathname, {method:'POST', body:data, credentials:'same-origin'});
      const result = await response.json();
      if (!response.ok || !result.ok) throw Error(result.error || 'Penyimpanan gagal.');
      status.textContent = 'Diagram tersimpan.';
      location.replace(location.pathname);
    } catch (error) { if (regenerateMode) closeFrame(); status.textContent = error.message; }
    finally { busy = false; }
  }
  form.addEventListener('submit', event => {
    event.preventDefault();
    const file = document.getElementById('pd-file');
    if (regenerateMode) return;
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
  if (config.can_edit && config.version > 0) {
    regenerate = document.createElement('button');
    regenerate.type = 'button';
    regenerate.textContent = 'Regenerate Preview PNG';
    regenerate.title = 'Render ulang master tersimpan, tanpa mengubah isi diagram';
    open.insertAdjacentElement('afterend', regenerate);
    regenerate.addEventListener('click', () => {
      if (busy || pending || regenerateMode) return;
      if (!confirm('Buat ulang preview dari master tersimpan? Perubahan editor yang belum disimpan akan hilang. Jika preview berubah, dokumen kembali Draft dan perlu verifikasi ulang.')) return;
      if (frame) closeFrame();
      openFrame(true);
    });
  }
  function closeFrame() {
    clearTimeout(loadTimer);
    clearTimeout(timer);
    if (frame) frame.remove();
    frame = null; pending = null; regenerateMode = false;
    open.disabled = false; full.hidden = true;
    if (regenerate) regenerate.disabled = false;
  }
  function startExport(xml) {
    if (busy || pending) return;
    pending = xml;
    status.textContent = 'Membuat preview PNG dari master Draw.io…';
    send({action:'export',format:'xmlpng',xml:pending,scale:2,border:10,transparent:false,background:'#ffffff'});
    timer = setTimeout(() => {
      pending = null;
      if (regenerateMode) closeFrame();
      status.textContent = 'Export PNG gagal atau timeout. Data belum berubah. Coba lagi.';
    }, 60000);
  }
  window.addEventListener('message', event => {
    if (!frame || event.source !== frame.contentWindow || event.origin !== origin || typeof event.data !== 'string') return;
    let msg; try { msg = JSON.parse(event.data); } catch (_) { return; }
    if (!msg || typeof msg !== 'object') return;
    if (msg.event === 'init') {
      send({action:'load',xml:config.xml,autosave:0,title:'PRISMA Process Designer',noSaveBtn:!config.can_edit});
      status.textContent = regenerateMode ? 'Memuat master tersimpan untuk render ulang…' : (config.can_edit ? 'Gunakan Save untuk menyimpan.' : 'Pratinjau: perubahan tidak dapat disimpan.');
    } else if (msg.event === 'load' && regenerateMode && !pending && !busy) {
      clearTimeout(loadTimer);
      startExport(config.xml);
    } else if (msg.event === 'save' && config.can_edit && !regenerateMode && typeof msg.xml === 'string') {
      if (pending || busy) return;
      startExport(msg.xml);
    } else if (msg.event === 'export' && pending && !busy) {
      const xml = pending; pending = null; clearTimeout(timer);
      if (typeof msg.data !== 'string' || !msg.data.startsWith('data:image/png;base64,') || msg.data.length > 11000000) {
        if (regenerateMode) closeFrame();
        status.textContent = 'Preview PNG gagal atau terlalu besar; data belum berubah.'; return;
      }
      try {
        const raw = atob(msg.data.split(',')[1]);
        const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
        const data = new FormData(); data.set('csrfmiddlewaretoken', form.elements.csrfmiddlewaretoken.value);
        data.set('xml',xml);
        data.set('preview_protocol','xmlpng');
        if (regenerateMode) data.set('regenerate_preview','1');
        data.set('preview_png',new Blob([bytes],{type:'image/png'}),'preview.png'); save(data);
      } catch (_) { if (regenerateMode) closeFrame(); status.textContent = 'Preview PNG tidak valid; data belum berubah.'; }
    } else if (msg.event === 'exit' && !busy && !pending) {
      if (regenerateMode || confirm('Tutup editor? Perubahan yang belum disimpan akan hilang.')) closeFrame();
    }
  });
  function openFrame(regenerateOnly = false) {
    if (frame || busy || pending) return;
    if (origin === location.origin) { status.textContent = "Editor harus menggunakan origin terpisah."; return; }
    if (origin === 'https://embed.diagrams.net' && !confirm('Layanan eksternal. Pastikan diagram hanya data dummy. Lanjutkan?')) return;
    regenerateMode = regenerateOnly;
    frame = document.createElement('iframe');
    frame.title = 'Draw.io editor'; frame.src = editor.href;
    frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-downloads allow-forms');
    frame.style.cssText = 'width:100%;height:75vh;border:1px solid #9baab1;background:white';
    if (regenerateMode) {
      frame.style.pointerEvents = 'none';
      frame.tabIndex = -1;
      frame.setAttribute('inert', '');
      loadTimer = setTimeout(() => { closeFrame(); status.textContent = 'Editor tidak selesai memuat master. Data belum berubah.'; }, 60000);
    }
    wrap.appendChild(frame); open.disabled = true; full.hidden = regenerateMode;
    if (regenerate) regenerate.disabled = regenerateMode;
    status.textContent = 'Membuka editor Draw.io…';
  }
  open.addEventListener('click', () => openFrame(false));
  full.addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (wrap.requestFullscreen) wrap.requestFullscreen().catch(() => { status.textContent='Fullscreen tidak tersedia.'; });
  });
})();
