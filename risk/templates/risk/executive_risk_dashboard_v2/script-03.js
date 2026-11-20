
document.addEventListener("DOMContentLoaded", function () {
    const labels = new Set([
        "Mode: Residual",
        "Lihat Inheren",
        "Dashboard Direksi",
        "Postur Keuangan RKAP",
        "Mode TV",
        "Detail RCC",
        "Strategy–Risk Map",
        "Strategy-Risk Map",
        "Strategy—Risk Map"
    ]);

    const controls = [];

    document.querySelectorAll("a, button, span, div").forEach(function (node) {
        const text = (node.textContent || "").replace(/\s+/g, " ").trim();

        if (!labels.has(text)) return;

        const control = node.closest("a, button") || node;

        if (!controls.includes(control)) {
            controls.push(control);
        }
    });

    if (controls.length < 6) {
        console.warn("Navigasi tidak lengkap:", controls.length);
        return;
    }

    function commonParent(nodes) {
        let current = nodes[0].parentElement;

        while (current && current !== document.body) {
            if (nodes.every(function (node) {
                return current.contains(node);
            })) {
                return current;
            }

            current = current.parentElement;
        }

        return null;
    }

    const container = commonParent(controls);

    if (!container) {
        console.warn("Container navigasi tidak ditemukan.");
        return;
    }

    container.classList.add("nav-force-row");

    controls.forEach(function (control) {
        control.classList.add("nav-force-item");

        /* Pindahkan item ke level container yang sama jika dibungkus elemen kecil. */
        let directItem = control;

        while (
            directItem.parentElement &&
            directItem.parentElement !== container &&
            directItem.parentElement.children.length === 1
        ) {
            directItem = directItem.parentElement;
        }

        directItem.classList.add("nav-force-item");
    });
});
