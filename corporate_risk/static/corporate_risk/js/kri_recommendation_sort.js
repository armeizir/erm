"use strict";

document.querySelectorAll("[data-br-sort-table]").forEach(function (table) {
    const header = table.querySelector("[data-br-sort-recommendation]");
    const body = table.tBodies[0];

    if (!header || !body) return;

    const button = header.querySelector(".br-sort-button");
    const icon = header.querySelector(".br-sort-icon");
    const fallback = header.querySelector(".br-sort-fallback");

    if (!button || !icon || !fallback) return;

    const rows = Array.from(body.rows)
        .filter(function (row) {
            return row.querySelector(".br-after");
        })
        .map(function (row, index) {
            return {
                row: row,
                index: index,
                value: row.querySelector(".br-after").textContent.trim()
            };
        });

    if (rows.length < 2) return;

    const collator = new Intl.Collator("id", {
        numeric: true,
        sensitivity: "base"
    });

    fallback.hidden = true;
    button.hidden = false;

    button.addEventListener("click", function () {
        const ascending =
            header.getAttribute("aria-sort") !== "ascending";

        const direction = ascending ? 1 : -1;

        const sorted = rows.slice().sort(function (a, b) {
            return direction * collator.compare(a.value, b.value)
                || a.index - b.index;
        });

        sorted.forEach(function (item) {
            body.appendChild(item.row);
        });

        header.setAttribute(
            "aria-sort",
            ascending ? "ascending" : "descending"
        );

        icon.textContent = ascending ? "↑" : "↓";

        const nextAction = ascending
            ? "Urutkan rekomendasi Z–A"
            : "Urutkan rekomendasi A–Z";

        button.setAttribute("aria-label", nextAction);
        button.title = nextAction;
    });
});
