
document.addEventListener("DOMContentLoaded", function () {
    const labels = [
        "Mode: Residual",
        "Lihat Inheren",
        "Dashboard Direksi",
        "Postur Keuangan RKAP",
        "Mode TV",
        "Detail RCC",
        "Strategy–Risk Map",
        "Strategy-Risk Map",
        "Strategy—Risk Map"
    ];

    function normalizedText(element) {
        return (element.textContent || "")
            .replace(/\s+/g, " ")
            .trim();
    }

    function findControl(label) {
        const candidates = Array.from(
            document.querySelectorAll("a, button, span, div")
        ).filter(function (element) {
            return normalizedText(element) === label;
        });

        if (!candidates.length) return null;

        candidates.sort(function (a, b) {
            return a.children.length - b.children.length;
        });

        return candidates[0].closest("a, button") || candidates[0];
    }

    function findVisualButton(element) {
        let current = element;

        for (let i = 0; current && i < 5; i++, current = current.parentElement) {
            const style = window.getComputedStyle(current);
            const rect = current.getBoundingClientRect();

            const borderWidth =
                parseFloat(style.borderTopWidth || 0) +
                parseFloat(style.borderRightWidth || 0) +
                parseFloat(style.borderBottomWidth || 0) +
                parseFloat(style.borderLeftWidth || 0);

            if (
                rect.height >= 35 &&
                rect.height <= 100 &&
                borderWidth > 0
            ) {
                return current;
            }
        }

        return element;
    }

    const found = [];

    labels.forEach(function (label) {
        const control = findControl(label);

        if (!control) return;

        const visualButton = findVisualButton(control);

        if (!found.some(function (item) {
            return item.box === visualButton;
        })) {
            found.push({
                label: label,
                control: control,
                box: visualButton
            });
        }
    });

    if (found.length < 6) {
        console.warn("Navigasi tidak lengkap:", found.length);
        return;
    }

    function commonAncestor(elements) {
        let ancestor = elements[0].parentElement;

        while (ancestor && ancestor !== document.body) {
            if (elements.every(function (element) {
                return ancestor.contains(element);
            })) {
                return ancestor;
            }

            ancestor = ancestor.parentElement;
        }

        return null;
    }

    const boxes = found.map(function (item) {
        return item.box;
    });

    const container = commonAncestor(boxes);

    if (container) {
        container.style.setProperty("display", "flex", "important");
        container.style.setProperty("flex-direction", "row", "important");
        container.style.setProperty("flex-wrap", "nowrap", "important");
        container.style.setProperty("align-items", "center", "important");
        container.style.setProperty("align-content", "center", "important");
        container.style.setProperty("justify-content", "flex-start", "important");
        container.style.setProperty("gap", "10px", "important");
        container.style.setProperty("overflow-x", "auto", "important");
        container.style.setProperty("overflow-y", "hidden", "important");

        boxes.forEach(function (box) {
            let directChild = box;

            while (
                directChild.parentElement &&
                directChild.parentElement !== container
            ) {
                directChild = directChild.parentElement;
            }

            directChild.style.setProperty("margin-top", "0", "important");
            directChild.style.setProperty("margin-bottom", "0", "important");
            directChild.style.setProperty("align-self", "center", "important");
            directChild.style.setProperty("flex", "0 0 auto", "important");
        });
    }

    const referenceItem =
        found.find(function (item) {
            return item.label === "Lihat Inheren";
        }) || found[0];

    const referenceHeight = Math.round(
        referenceItem.box.getBoundingClientRect().height
    );

    found.forEach(function (item) {
        const box = item.box;
        const control = item.control;

        box.style.setProperty(
            "height",
            referenceHeight + "px",
            "important"
        );
        box.style.setProperty(
            "min-height",
            referenceHeight + "px",
            "important"
        );
        box.style.setProperty(
            "max-height",
            referenceHeight + "px",
            "important"
        );
        box.style.setProperty("margin-top", "0", "important");
        box.style.setProperty("margin-bottom", "0", "important");
        box.style.setProperty("display", "inline-flex", "important");
        box.style.setProperty("align-items", "center", "important");
        box.style.setProperty("justify-content", "center", "important");
        box.style.setProperty("vertical-align", "middle", "important");
        box.style.setProperty("box-sizing", "border-box", "important");

        control.style.setProperty("display", "inline-flex", "important");
        control.style.setProperty("align-items", "center", "important");
        control.style.setProperty("justify-content", "center", "important");
        control.style.setProperty("height", "100%", "important");
        control.style.setProperty("margin", "0", "important");
        control.style.setProperty("padding-top", "0", "important");
        control.style.setProperty("padding-bottom", "0", "important");
        control.style.setProperty("line-height", "1.15", "important");
        control.style.setProperty("text-decoration", "none", "important");
    });
});
