
document.addEventListener("DOMContentLoaded", function () {
  if (document.querySelector(".outlook-panel-pro > .outlook-status-badge-v1")) return;
  const headings = Array.from(
    document.querySelectorAll("h1, h2, h3, h4, h5, h6")
  );

  const heading = headings.find(function (node) {
    return node.textContent
      .replace(/\s+/g, " ")
      .trim()
      .toUpperCase()
      .includes("PROYEKSI DAMPAK DESEMBER 2026");
  });

  if (!heading) {
    console.warn("Outlook Status: judul Outlook Dampak 2026 tidak ditemukan.");
    return;
  }

  let panel = heading.parentElement;

  while (panel && panel.tagName !== "BODY") {
    const text = panel.textContent
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();

    if (
      text.includes("best case") &&
      text.includes("baseline") &&
      text.includes("worst case")
    ) {
      break;
    }

    panel = panel.parentElement;
  }

  if (!panel || panel.tagName === "BODY") {
    console.warn("Outlook Status: panel outlook tidak ditemukan.");
    return;
  }

  const outlookText = panel.textContent
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();

  let status = "AMAN";
  let statusClass = "status-aman";

  if (
    outlookText.includes("melebihi tolerance") ||
    outlookText.includes("melewati tolerance")
  ) {
    status = "BAHAYA";
    statusClass = "status-bahaya";
  } else if (
    outlookText.includes("melewati risk appetite") ||
    outlookText.includes("melebihi risk appetite")
  ) {
    status = "HATI-HATI";
    statusClass = "status-waspada";
  }

  panel.style.position = "relative";

  const badge = document.createElement("div");
  badge.className = "outlook-status-badge-v1 " + statusClass;
  badge.setAttribute("aria-label", "Outlook Status 2026: " + status);

  const value = document.createElement("span");
  value.className = "outlook-status-value";
  value.textContent = status;

  badge.appendChild(value);
  panel.appendChild(badge);

  // OUTLOOK_HEADER_ALIGN_V1
  const statusFontSize = window.getComputedStyle(value).fontSize;

  heading.style.fontSize = statusFontSize;
  heading.style.lineHeight = "1.15";
  heading.style.marginTop = "0";
  heading.style.marginBottom = "0";

  if (!window.matchMedia("(max-width: 900px)").matches) {
    window.requestAnimationFrame(function () {
      const panelRect = panel.getBoundingClientRect();
      const headingRect = heading.getBoundingClientRect();
      const badgeRect = badge.getBoundingClientRect();

      const alignedTop =
        headingRect.top -
        panelRect.top +
        ((headingRect.height - badgeRect.height) / 2);

      badge.style.top = Math.max(10, alignedTop) + "px";
    });
  }

  // OUTLOOK_SCENARIO_OFFSET_V1
  const scenarioNames = ["Best Case", "Baseline", "Worst Case"];
  const scenarioOffset = window.matchMedia("(max-width: 900px)").matches
    ? "12px"
    : "48px";

  scenarioNames.forEach(function (scenarioName) {
    const titleNode = Array.from(panel.querySelectorAll("*")).find(
      function (node) {
        return node.textContent
          .replace(/\s+/g, " ")
          .trim()
          .toLowerCase() === scenarioName.toLowerCase();
      }
    );

    if (!titleNode) {
      console.warn(
        "Outlook Status: judul skenario tidak ditemukan:",
        scenarioName
      );
      return;
    }

    let scenarioCard = titleNode;

    while (scenarioCard && scenarioCard !== panel) {
      const cardText = scenarioCard.textContent
        .replace(/\s+/g, " ")
        .trim()
        .toLowerCase();

      if (
        cardText.includes(scenarioName.toLowerCase()) &&
        cardText.includes("rp") &&
        (
          cardText.includes("risk appetite") ||
          cardText.includes("tolerance")
        )
      ) {
        break;
      }

      scenarioCard = scenarioCard.parentElement;
    }

    if (scenarioCard && scenarioCard !== panel) {
      scenarioCard.style.marginTop = scenarioOffset;
    }
  });
});
