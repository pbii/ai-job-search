(function () {
  const panel = document.getElementById("job-panel");
  if (!panel) return;
  const id = panel.dataset.jobId;
  const status = document.getElementById("job-status");
  const log = document.getElementById("job-log");

  document.querySelectorAll('form button[type="submit"]').forEach((button) => {
    button.disabled = true;
    button.setAttribute("aria-disabled", "true");
  });

  async function poll() {
    try {
      const response = await fetch("/api/jobs/" + encodeURIComponent(id), {
        headers: {"Accept": "application/json"}
      });
      if (!response.ok) return;
      const job = await response.json();
      status.textContent = job.status;
      if (log) log.textContent = (job.log || []).join("\n");
      if (job.status === "done" || job.status === "error") {
        window.location.reload();
        return;
      }
    } catch (error) {
      // Keep last known state and retry.
    }
    window.setTimeout(poll, 1000);
  }
  window.setTimeout(poll, 500);
})();
