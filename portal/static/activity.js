(function () {
  const container = document.getElementById("activity-list");
  if (!container) return;

  let active = container.dataset.hasActive === "1";
  if (!active) return;

  const kind = container.dataset.kind || "";
  const statusFilter = container.dataset.filterStatus || "";
  const selectedId = container.dataset.selectedId || "";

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
        const statusEl = row.querySelector(".activity-status-text");
        if (statusEl) {
          statusEl.textContent = item.status;
          applyPillTone(statusEl, item.status);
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
