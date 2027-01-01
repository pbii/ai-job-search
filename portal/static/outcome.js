(() => {
  "use strict";

  const section = document.getElementById("outcome-history");
  const pills = Array.from(document.querySelectorAll("[data-outcome-filter]"));
  const rows = Array.from(document.querySelectorAll("[data-outcome-category]"));
  const countEl = document.getElementById("outcome-result-count");
  const chipsBar = document.getElementById("outcome-active-chips");
  const chipLabel = document.getElementById("outcome-active-chip-label");
  const chipRemove = document.getElementById("outcome-chip-remove");
  const clearButtons = Array.from(document.querySelectorAll("[data-outcome-clear]"));
  const emptyFiltered = document.getElementById("outcome-filter-empty");
  if (!pills.length) return;

  function syncUrl(filter) {
    try {
      const url = new URL(window.location.href);
      if (filter && filter !== "all") {
        url.searchParams.set("filter", filter);
      } else {
        url.searchParams.delete("filter");
      }
      window.history.replaceState(null, "", url.pathname + url.search);
    } catch (_err) {
      // Ignore history API errors.
    }
  }

  function applyFilter(filter, skipUrlSync) {
    const valid = ["all", "offer", "interview", "rejected"];
    const nextFilter = valid.includes(filter) ? filter : "all";
    let activeLabel = "All";
    pills.forEach((pill) => {
      const value = pill.getAttribute("data-outcome-filter") || "all";
      const active = value === nextFilter;
      pill.classList.toggle("is-active", active);
      pill.setAttribute("aria-pressed", active ? "true" : "false");
      if (active) {
        activeLabel = pill.getAttribute("data-filter-label") || value;
      }
    });

    let visible = 0;
    rows.forEach((row) => {
      if (row.dataset.archived === "1") {
        row.hidden = true;
        return;
      }
      const category = row.getAttribute("data-outcome-category") || "";
      const show = nextFilter === "all" || category === nextFilter;
      row.hidden = !show;
      if (show) visible += 1;
    });

    if (countEl) {
      const activeRows = rows.filter((r) => r.dataset.archived !== "1").length;
      countEl.textContent = "Showing " + visible + " of " + activeRows;
    }
    if (chipsBar) {
      const hasFilter = nextFilter !== "all";
      chipsBar.hidden = !hasFilter;
      if (hasFilter && chipLabel) {
        chipLabel.textContent = "Status: " + activeLabel;
      }
    }
    if (emptyFiltered) {
      emptyFiltered.hidden = !(rows.length > 0 && visible === 0);
    }
    if (!skipUrlSync) syncUrl(nextFilter);
  }

  pills.forEach((pill) => {
    pill.addEventListener("click", () => {
      applyFilter(pill.getAttribute("data-outcome-filter") || "all");
    });
  });

  if (chipRemove) {
    chipRemove.addEventListener("click", () => applyFilter("all"));
  }
  clearButtons.forEach((btn) => {
    btn.addEventListener("click", () => applyFilter("all"));
  });

  const initial = section ? (section.getAttribute("data-initial-filter") || "all") : "all";
  if (initial !== "all") {
    applyFilter(initial, true);
  }

  // ===== Bulk archive (safe reversible client-side hide with count confirm & undo) =====
  const bulkToolbar = document.getElementById("outcome-bulk-toolbar");
  const bulkCount = document.getElementById("outcome-bulk-count");
  const bulkArchiveBtn = document.getElementById("outcome-bulk-archive");
  const bulkClearBtn = document.getElementById("outcome-bulk-clear");
  const bulkChecks = () => Array.from(document.querySelectorAll('input[data-bulk-select="outcome"]:checked'));

  function updateBulkToolbar() {
    if (!bulkToolbar) return;
    const count = bulkChecks().length;
    bulkToolbar.hidden = count === 0;
    if (bulkCount) bulkCount.textContent = count + " selected";
  }

  document.addEventListener("change", (event) => {
    const t = event.target;
    if (t instanceof HTMLInputElement && t.matches('input[data-bulk-select="outcome"]')) {
      updateBulkToolbar();
    }
  });

  if (bulkClearBtn) {
    bulkClearBtn.addEventListener("click", () => {
      bulkChecks().forEach((c) => {
        c.checked = false;
      });
      updateBulkToolbar();
    });
  }

  if (bulkArchiveBtn) {
    bulkArchiveBtn.addEventListener("click", () => {
      const checked = bulkChecks();
      if (!checked.length) return;
      if (!window.confirm("Archive " + checked.length + " selected tracker entries?")) return;
      const targetRows = checked
        .map((c) => c.closest(".outcome-row"))
        .filter((el) => el instanceof HTMLElement);
      targetRows.forEach((row) => {
        row.dataset.archived = "1";
        row.hidden = true;
      });
      checked.forEach((c) => {
        c.checked = false;
      });
      updateBulkToolbar();
      const activePill = document.querySelector("[data-outcome-filter].is-active");
      applyFilter(activePill ? activePill.getAttribute("data-outcome-filter") || "all" : "all", true);
      if (window.__portalToast && typeof window.__portalToast.undo === "function") {
        window.__portalToast.undo(
          "Archived " + targetRows.length + " tracker entries.",
          () => {
            targetRows.forEach((row) => {
              delete row.dataset.archived;
            });
            const pill = document.querySelector("[data-outcome-filter].is-active");
            applyFilter(pill ? pill.getAttribute("data-outcome-filter") || "all" : "all", true);
          },
          { durationMs: 5000 }
        );
      }
    });
  }
})();
