
(function () {
    function normalize(value) {
        return (value || "").replace(/\s+/g, " ").trim();
    }

    function fixMonthCurrent() {
        const allElements = Array.from(document.querySelectorAll("body *"));

        let candidates = allElements.filter(function (element) {
            return /Month\s+Current/i.test(normalize(element.textContent));
        });

        if (!candidates.length) {
            return false;
        }

        // Pilih elemen terkecil yang memuat Month Current.
        candidates.sort(function (a, b) {
            return normalize(a.textContent).length -
                   normalize(b.textContent).length;
        });

        let target = candidates[0];
        let container = target;

        // Jika s.d. berada di sibling/child lain, naik ke parent terdekat.
        for (let level = 0; level < 5 && container; level++) {
            const text = normalize(container.textContent);

            if (
                /Month\s+Current/i.test(text) &&
                /s\s*\.\s*d\s*\.?/i.test(text)
            ) {
                break;
            }

            container = container.parentElement;
        }

        if (!container) {
            return false;
        }

        let changed = false;
        const walker = document.createTreeWalker(
            container,
            NodeFilter.SHOW_TEXT
        );

        const textNodes = [];
        let node;

        while ((node = walker.nextNode())) {
            textNodes.push(node);
        }

        textNodes.forEach(function (textNode) {
            const original = textNode.nodeValue;

            if (/s\s*\.\s*d\s*\.?/i.test(original)) {
                textNode.nodeValue = original
                    .replace(/s\s*\.\s*d\s*\.?\s*/i, "");

                changed = true;
            }
        });

        if (changed) {
            container.setAttribute(
                "data-month-current-clean",
                "true"
            );
            console.info(
                "MONTH_CURRENT_REMOVE_SD_DOM_V2: Month Current diperbaiki"
            );
        }

        return changed;
    }

    function runFix() {
        fixMonthCurrent();

        window.setTimeout(fixMonthCurrent, 250);
        window.setTimeout(fixMonthCurrent, 750);
        window.setTimeout(fixMonthCurrent, 1500);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", runFix);
    } else {
        runFix();
    }
})();
