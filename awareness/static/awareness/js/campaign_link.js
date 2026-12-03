/* PRISMA Awareness admin: copy a campaign URL on the current origin. */
(function () {
    'use strict';
    document.addEventListener('click', async function (event) {
        const button = event.target.closest('button[data-awareness-copy]');
        if (!button) return;
        event.preventDefault();
        const url = new URL(button.dataset.awarenessCopy, window.location.href).href;
        const original = button.textContent;
        let copied = false;
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(url);
                copied = true;
            }
        } catch (_) { /* Try legacy clipboard on HTTP or denied permissions. */ }
        if (!copied) {
            const input = document.createElement('textarea');
            input.value = url;
            input.style.position = 'fixed';
            input.style.opacity = '0';
            document.body.appendChild(input);
            try {
                input.select();
                copied = document.execCommand('copy');
            } catch (_) { /* Manual copy below. */ }
            finally { input.remove(); button.focus(); }
        }
        if (copied) {
            button.textContent = 'Tersalin!';
            setTimeout(function () { button.textContent = 'Salin Link'; }, 1500);
        } else {
            window.prompt('Salin URL Awareness berikut:', url);
            button.textContent = original;
        }
    });
}());
