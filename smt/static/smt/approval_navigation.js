// A restored page may predate Django's CSRF rotation on login in another tab.
// Reload restored history; never retry a POST or approve automatically.
window.addEventListener('pageshow', function (event) {
    if (event.persisted) window.location.reload();
});
