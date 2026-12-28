(function () {
  const container = document.getElementById("activity-list");
  if (!container) return;

  function toneFor(status) {
    const s = String(status || "").toLowerCase();
    if (s === "succeeded" || s === "done" || s === "ok") return "success";
    if (s === "failed" || s === "error") return "danger";
    if (s === "running" || s === "queued") return "warning";
    return "info";
  }

  function applyPillTone(el, status) {
    if (!el) return;
    el.classList.remove(
      "status-pill--success",
      "status-pill--danger",
      "status-pill--warning",
      "status-pill--info",
      "status-pill--neutral"
    );
    el.classList.add("status-pill--" + toneFor(status));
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
    if (statusEl) {
      statusEl.textContent = item.status || "";
      applyPillTone(statusEl, item.status);
    }
    const startedEl = document.getElementById("detail-started");
    if (startedEl) startedEl.textContent = formatTimestamp(item.started_at || item.created_at);
    const finishedEl = document.getElementById("detail-finished");
    if (finishedEl) finishedEl.textContent = item.finished_at ? formatTimestamp(item.finished_at) : "-";
    const durEl = document.getElementById("detail-duration");
    if (durEl) durEl.textContent = item.duration_display || "-";
    const refEl = document.getElementById("detail-reference");
    if (refEl) refEl.textContent = item.job_key || item.job_url || "-";
    const msgEl = document.getElementById("detail-message");
    if (msgEl) msgEl.textContent = item.last_message || "-";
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

  let active = container.dataset.hasActive === "1";
  if (!active) return;

  const kind = container.dataset.kind || "";
  const statusFilter = container.dataset.filterStatus || "";
  const selectedId = container.dataset.selectedId || "";

  function applyStatusTone(el, status) {
    if (!el) return;
    el.classList.remove(
      "activity-status--success",
      "activity-status--danger",
      "activity-status--warning",
      "activity-status--info",
      "activity-status--neutral"
    );
    el.classList.add("activity-status--" + toneFor(status));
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
        const statusWrap = row.querySelector('[data-cell="status"]');
        applyStatusTone(statusWrap, item.status);
        const statusEl = row.querySelector(".activity-status-text");
        if (statusEl) {
          statusEl.textContent = formatStatusLabel(item.status);
        }
        applyIconTone(row.querySelector(".activity-feed-icon"), item.status);
        const durEl = row.querySelector('[data-cell="duration"]');
        if (durEl) durEl.textContent = item.duration_display || "-";
        const msgEl = row.querySelector('[data-cell="message"]');
        if (msgEl) msgEl.textContent = item.last_message || "-";
        const logEl = row.querySelector('[data-cell="log"]');
        if (logEl) logEl.textContent = (item.log || []).join("\n");
      }
      if (payload.selected) {
        const detStatus = document.getElementById("detail-status");
        if (detStatus) {
          detStatus.textContent = payload.selected.status;
          applyPillTone(detStatus, payload.selected.status);
        }
        const detDur = document.getElementById("detail-duration");
        if (detDur) detDur.textContent = payload.selected.duration_display || "-";
        const detMsg = document.getElementById("detail-message");
        if (detMsg) detMsg.textContent = payload.selected.last_message || "-";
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
