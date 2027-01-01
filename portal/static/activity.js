(function () {
  const container = document.getElementById("activity-list");
  if (!container) return;

  function toneFor(statusOrTone) {
    const s = String(statusOrTone || "").toLowerCase();
    if (s === "success" || s === "danger" || s === "warning" || s === "info" || s === "neutral") {
      return s;
    }
    if (s === "succeeded" || s === "done" || s === "ok") return "success";
    if (s === "failed" || s === "error") return "danger";
    if (s === "running" || s === "queued") return "warning";
    return "info";
  }

  function applyPillTone(el, statusOrTone) {
    if (!el) return;
    el.classList.remove(
      "status-pill--success",
      "status-pill--danger",
      "status-pill--warning",
      "status-pill--info",
      "status-pill--neutral"
    );
    el.classList.add("status-pill--" + toneFor(statusOrTone));
  }

  function formatTimestamp(raw) {
    const s = String(raw || "").trim();
    if (!s) return "-";
    return s.slice(0, 19).replace("T", " ");
  }

  const detailPanels = Array.from(
    container.querySelectorAll("details.activity-details")
  );
  for (const panel of detailPanels) {
    panel.addEventListener("toggle", () => {
      if (!panel.open) return;
      for (const other of detailPanels) {
        if (other !== panel && other.open) other.open = false;
      }
    });
  }

  const detailModal = document.getElementById("activity-detail");
  let lastViewedId = detailModal ? (detailModal.dataset.activityId || "") : "";

  function markLastViewed(id) {
    lastViewedId = String(id || "");
    const rows = container.querySelectorAll(".activity-feed-row");
    for (const row of rows) {
      row.classList.toggle(
        "is-last-viewed",
        Boolean(lastViewedId) && row.dataset.rowActivityId === lastViewedId
      );
    }
  }

  function syncUrlId(id) {
    const url = new URL(window.location.href);
    if (id) {
      url.searchParams.set("id", id);
    } else {
      url.searchParams.delete("id");
    }
    window.history.replaceState(null, "", url.pathname + url.search);
  }

  function populateDetailModal(item) {
    if (!detailModal || !item) return;
    detailModal.dataset.activityId = String(item.id || "");
    detailModal.dataset.activityStatus = String(item.status || "");
    const titleEl = document.getElementById("activity-detail-title");
    if (titleEl) titleEl.textContent = "Details: " + (item.name || "");
    const statusEl = document.getElementById("detail-status");
    const itemTone = item.status_tone || item.status;
    if (statusEl) {
      statusEl.textContent = item.outcome_label || item.status || "";
      applyPillTone(statusEl, itemTone);
    }
    const startedEl = document.getElementById("detail-started");
    if (startedEl) startedEl.textContent = item.started_display || formatTimestamp(item.started_at || item.created_at);
    const finishedEl = document.getElementById("detail-finished");
    if (finishedEl) finishedEl.textContent = item.finished_display || (item.finished_at ? formatTimestamp(item.finished_at) : "-");
    const durEl = document.getElementById("detail-duration");
    if (durEl) durEl.textContent = item.duration_display || "-";
    const stageEl = document.getElementById("detail-stage");
    if (stageEl) stageEl.textContent = item.last_stage || "-";
    const refEl = document.getElementById("detail-reference");
    if (refEl) refEl.textContent = item.job_key || item.job_url || "-";
    const msgEl = document.getElementById("detail-message");
    if (msgEl) msgEl.textContent = item.last_message || "-";
    const reasonEl = document.getElementById("detail-reason");
    if (reasonEl) {
      if (item.failure_reason) {
        reasonEl.textContent = item.failure_reason;
        reasonEl.hidden = false;
      } else {
        reasonEl.textContent = "";
        reasonEl.hidden = true;
      }
    }
    const logEl = document.getElementById("detail-log");
    if (logEl) logEl.textContent = (item.log || []).join("\n");
    const logDetails = detailModal.querySelector("details.job-log");
    if (logDetails) logDetails.open = true;
  }

  function closeDetailModal() {
    if (!detailModal || detailModal.hidden) return;
    detailModal.hidden = true;
    document.body.classList.remove("modal-open");
    syncUrlId(null);
    if (lastViewedId) {
      const trigger = container.querySelector(
        '[data-open-activity-detail="' + CSS.escape(lastViewedId) + '"]'
      );
      if (trigger) trigger.focus();
    }
  }

  if (detailModal) {
    if (!detailModal.hidden) {
      document.body.classList.add("modal-open");
      const dialog = detailModal.querySelector(".modal-dialog");
      if (dialog) dialog.focus();
      if (lastViewedId) markLastViewed(lastViewedId);
    }

    const closeControls = detailModal.querySelectorAll("[data-activity-modal-close]");
    for (const control of closeControls) {
      control.addEventListener("click", (event) => {
        event.preventDefault();
        closeDetailModal();
      });
    }

    document.addEventListener("keydown", (event) => {
      if (detailModal.hidden) return;
      if (event.key === "Escape") {
        event.preventDefault();
        closeDetailModal();
        return;
      }
      if (window.__portalModal) window.__portalModal.trapFocus(detailModal, event);
    });

    const openTriggers = container.querySelectorAll("[data-open-activity-detail]");
    for (const trigger of openTriggers) {
      trigger.addEventListener("click", async (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
          return;
        }
        const id = trigger.dataset.openActivityDetail;
        if (!id) return;
        event.preventDefault();
        markLastViewed(id);
        try {
          const response = await fetch("/api/activities/" + encodeURIComponent(id), {
            headers: { Accept: "application/json" }
          });
          if (!response.ok) {
            window.location.href = trigger.href;
            return;
          }
          const item = await response.json();
          populateDetailModal(item);
          const dialog = detailModal.querySelector(".modal-dialog");
          if (window.__portalModal) window.__portalModal.setOrigin(dialog, trigger);
          detailModal.hidden = false;
          document.body.classList.add("modal-open");
          syncUrlId(id);
          if (dialog) dialog.focus();
        } catch (error) {
          window.location.href = trigger.href;
        }
      });
    }
  }

  const filterForm = document.querySelector('form[action="/activity"]');
  const skeletonEl = document.getElementById("activity-skeleton");
  const estimateEl = document.getElementById("activity-filter-estimate");
  if (filterForm) {
    if (skeletonEl) {
      filterForm.addEventListener("submit", () => {
        skeletonEl.hidden = false;
      });
    }
    let countsMap = {};
    try {
      countsMap = JSON.parse(filterForm.getAttribute("data-kind-status-counts") || "{}");
    } catch (_err) {
      countsMap = {};
    }
    const totalCount = Number(filterForm.getAttribute("data-total-count") || "0");
    const kindSelect = document.getElementById("activity-kind");
    const statusSelect = document.getElementById("activity-status");
    const updateEstimate = () => {
      if (!estimateEl) return;
      const k = kindSelect instanceof HTMLSelectElement ? kindSelect.value : "";
      const s = statusSelect instanceof HTMLSelectElement ? statusSelect.value.toLowerCase() : "";
      const est = countsMap[k + "|" + s] || 0;
      estimateEl.textContent = "Estimated: " + est + " of " + totalCount + " entries";
    };
    if (kindSelect) kindSelect.addEventListener("change", updateEstimate);
    if (statusSelect) statusSelect.addEventListener("change", updateEstimate);
  }

  // ===== Bulk archive (safe reversible client-side hide with count confirm & undo) =====
  const bulkToolbar = document.getElementById("activity-bulk-toolbar");
  const bulkCount = document.getElementById("activity-bulk-count");
  const bulkArchiveBtn = document.getElementById("activity-bulk-archive");
  const bulkClearBtn = document.getElementById("activity-bulk-clear");
  const bulkChecks = () => Array.from(document.querySelectorAll('input[data-bulk-select="activity"]:checked'));

  function updateBulkToolbar() {
    if (!bulkToolbar) return;
    const count = bulkChecks().length;
    bulkToolbar.hidden = count === 0;
    if (bulkCount) bulkCount.textContent = count + " selected";
  }

  document.addEventListener("change", (event) => {
    const t = event.target;
    if (t instanceof HTMLInputElement && t.matches('input[data-bulk-select="activity"]')) {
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
      if (!window.confirm("Archive " + checked.length + " selected activity entries?")) return;
      const rows = checked
        .map((c) => c.closest(".activity-feed-row"))
        .filter((el) => el instanceof HTMLElement);
      rows.forEach((row) => {
        row.hidden = true;
      });
      checked.forEach((c) => {
        c.checked = false;
      });
      updateBulkToolbar();
      if (window.__portalToast && typeof window.__portalToast.undo === "function") {
        window.__portalToast.undo(
          "Archived " + rows.length + " activity entries.",
          () => {
            rows.forEach((row) => {
              row.hidden = false;
            });
          },
          { durationMs: 5000 }
        );
      }
    });
  }

  let active = container.dataset.hasActive === "1";
  if (!active) return;

  const kind = container.dataset.kind || "";
  const statusFilter = container.dataset.filterStatus || "";
  const selectedId = container.dataset.selectedId || "";

  function applyStatusTone(el, statusOrTone) {
    if (!el) return;
    const tone = toneFor(statusOrTone);
    el.classList.remove(
      "activity-status--success",
      "activity-status--danger",
      "activity-status--warning",
      "activity-status--info",
      "activity-status--neutral",
      "status-pill--success",
      "status-pill--danger",
      "status-pill--warning",
      "status-pill--info",
      "status-pill--neutral"
    );
    el.classList.add("activity-status--" + tone);
    el.classList.add("status-pill--" + tone);
  }

  function formatStatusLabel(status) {
    const s = String(status || "").trim();
    if (!s) return "-";
    return s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
  }

  function applyIconTone(el, status) {
    if (!el) return;
    el.classList.remove(
      "activity-feed-icon--success",
      "activity-feed-icon--danger",
      "activity-feed-icon--warning",
      "activity-feed-icon--info",
      "activity-feed-icon--neutral"
    );
    el.classList.add("activity-feed-icon--" + toneFor(status));
  }

  async function poll() {
    const params = new URLSearchParams();
    if (kind) params.set("kind", kind);
    if (statusFilter) params.set("status", statusFilter);
    if (selectedId) params.set("id", selectedId);
    try {
      const response = await fetch("/api/activities?" + params.toString(), {
        headers: { Accept: "application/json" }
      });
      if (!response.ok) return;
      const payload = await response.json();
      const items = payload.activities || [];
      for (const item of items) {
        const row = document.getElementById("act-" + item.id);
        if (!row) continue;
        const itemTone = item.status_tone || item.status;
        row.dataset.statusTone = toneFor(itemTone);
        const statusWrap = row.querySelector('[data-cell="status"]');
        applyStatusTone(statusWrap, itemTone);
        const statusEl = row.querySelector(".activity-status-text");
        if (statusEl) {
          statusEl.textContent = item.outcome_label || formatStatusLabel(item.status);
        }
        applyIconTone(row.querySelector(".activity-feed-icon"), itemTone);
        const durEl = row.querySelector('[data-cell="duration"]');
        if (durEl) durEl.textContent = item.duration_display || "-";
        const finEl = row.querySelector('[data-cell="finished"]');
        if (finEl) finEl.textContent = item.finished_display || (item.finished_at ? formatTimestamp(item.finished_at) : "-");
        const stageEl = row.querySelector('[data-cell="stage"]');
        if (stageEl && item.last_stage) stageEl.textContent = item.last_stage;
        const msgEl = row.querySelector('[data-cell="message"]');
        if (msgEl) msgEl.textContent = item.last_message || "-";
        const logEl = row.querySelector('[data-cell="log"]');
        if (logEl) logEl.textContent = (item.log || []).join("\n");
      }
      if (payload.selected) {
        const detTone = payload.selected.status_tone || payload.selected.status;
        const detStatus = document.getElementById("detail-status");
        if (detStatus) {
          detStatus.textContent = payload.selected.outcome_label || payload.selected.status;
          applyPillTone(detStatus, detTone);
        }
        const detFin = document.getElementById("detail-finished");
        if (detFin) detFin.textContent = payload.selected.finished_display || "-";
        const detDur = document.getElementById("detail-duration");
        if (detDur) detDur.textContent = payload.selected.duration_display || "-";
        const detStage = document.getElementById("detail-stage");
        if (detStage) detStage.textContent = payload.selected.last_stage || "-";
        const detMsg = document.getElementById("detail-message");
        if (detMsg) detMsg.textContent = payload.selected.last_message || "-";
        const detReason = document.getElementById("detail-reason");
        if (detReason) {
          if (payload.selected.failure_reason) {
            detReason.textContent = payload.selected.failure_reason;
            detReason.hidden = false;
          } else {
            detReason.textContent = "";
            detReason.hidden = true;
          }
        }
        const detLog = document.getElementById("detail-log");
        if (detLog) detLog.textContent = (payload.selected.log || []).join("\n");
      }
      active = Boolean(payload.has_active);
      if (!active) {
        const note = document.getElementById("activity-polling-note");
        if (note) note.textContent = "All jobs finished.";
        return;
      }
    } catch (error) {
      // Keep current display and retry on next tick.
    }
    window.setTimeout(poll, 1500);
  }

  window.setTimeout(poll, 1200);
})();
