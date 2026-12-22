(() => {
  "use strict";

  const pills = Array.from(document.querySelectorAll("[data-outcome-filter]"));
  const rows = Array.from(document.querySelectorAll("[data-outcome-category]"));
  if (!pills.length) return;

  function applyFilter(filter) {
    pills.forEach((pill) => {
      const active = pill.getAttribute("data-outcome-filter") === filter;
      pill.classList.toggle("is-active", active);
      pill.setAttribute("aria-pressed", active ? "true" : "false");
    });
    rows.forEach((row) => {
      const category = row.getAttribute("data-outcome-category") || "";
      row.hidden = filter !== "all" && category !== filter;
    });
  }

  pills.forEach((pill) => {
    pill.addEventListener("click", () => {
      applyFilter(pill.getAttribute("data-outcome-filter") || "all");
    });
  });
})();
