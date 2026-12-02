(function () {
  const fab = document.querySelector("[data-fab]");
  const modal = document.querySelector("[data-action-modal]");
  if (!fab || !modal) return;

  const dialog = modal.querySelector(".modal-dialog");
  const titleEl = modal.querySelector("[data-modal-title]");
  const descEl = modal.querySelector("[data-modal-desc]");
  const statusEl = modal.querySelector("[data-modal-status]");
  const logEl = modal.querySelector("[data-modal-log]");
  const resultEl = modal.querySelector("[data-modal-result]");
  const closeBtn = modal.querySelector("[data-modal-close]");
  const backdrop = modal.querySelector("[data-modal-backdrop]");
  const toggle = fab.querySelector("[data-fab-toggle]");

  const ACTIONS = {
    expand: {
      label: "Expand",
      description: "Perkaya profil dari dokumen dan sumber publik yang sudah Anda tautkan.",
    },
    upskill: {
      label: "Upskill",
      description: "Petakan skill gap dan susun rencana belajar dari profil serta lowongan.",
    },
  };

  const buttons = {};
  fab.querySelectorAll("[data-action]").forEach((button) => {
    buttons[button.dataset.action] = button;
  });

  const state = {};
  let active = null;
  let restoreFocus = null;

  function csrfToken() {
    const input = document.querySelector('input[name="csrf_token"]');
    return input ? input.value : "";
  }

  function closeFab() {
    if (fab.classList.contains("is-open")) {
      toggle.click();
    }
  }

  function statusLabel(status) {
    return (
      {
        queued: "Menunggu",
        running: "Berjalan",
        done: "Selesai",
        error: "Gagal",
      }[status] || "Memuat"
    );
  }

  function isBusy(job) {
    return !!job && (job.status === "queued" || job.status === "running");
  }

  function button(action) {
    return buttons[action] || null;
  }

  function refreshButton(action) {
    const target = button(action);
    if (!target) return;
    const current = state[action];
    const busy = !!current && (current.starting || isBusy(current.job));
    target.classList.toggle("is-busy", busy);
    target.setAttribute("aria-busy", String(busy));
  }

  function clearResult() {
    resultEl.replaceChildren();
    logEl.textContent = "";
    statusEl.textContent = "";
  }

  function render(job) {
    statusEl.textContent = statusLabel(job && job.status);
    logEl.textContent = ((job && job.log) || []).slice(-15).join("\n");
    resultEl.replaceChildren();
    if (!job) return;

    if (job.status === "done") {
      if (active === "expand") {
        const link = document.createElement("a");
        link.className = "button";
        link.href = "/settings#profil";
        link.textContent = "Lihat profil";
        link.addEventListener("click", closeModal);
        resultEl.append(link);
      } else if (active === "upskill") {
        const path = job.result && job.result.report_path;
        if (path) {
          const link = document.createElement("a");
          link.className = "button";
          link.href = "/download?path=" + encodeURIComponent(path);
          link.textContent = "Unduh laporan";
          resultEl.append(link);
        } else {
          const note = document.createElement("p");
          note.className = "modal-note";
          note.textContent = "Laporan tidak ditemukan untuk proses ini.";
          resultEl.append(note);
        }
      }
    } else if (job.status === "error") {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "button";
      retry.textContent = "Jalankan lagi";
      retry.addEventListener("click", () => {
        delete state[active];
        refreshButton(active);
        start(active);
      });
      const close = document.createElement("button");
      close.type = "button";
      close.className = "button button--secondary";
      close.textContent = "Tutup";
      close.addEventListener("click", closeModal);
      resultEl.append(retry, close);
    }
  }

  function open(action, job) {
    active = action;
    const meta = ACTIONS[action] || { label: action, description: "" };
    titleEl.textContent = meta.label;
    descEl.textContent = meta.description;
    clearResult();
    render(job);
    restoreFocus = button(action) || toggle;
    modal.hidden = false;
    document.body.classList.add("modal-open");
    dialog.focus();
  }

  function closeModal() {
    if (modal.hidden) return;
    modal.hidden = true;
    document.body.classList.remove("modal-open");
    active = null;
    if (restoreFocus && restoreFocus.isConnected) restoreFocus.focus();
    restoreFocus = null;
  }

  function schedule(action) {
    const current = state[action];
    if (!current || !current.jobId) return;
    if (current.timer) window.clearTimeout(current.timer);
    current.timer = window.setTimeout(() => poll(action), 1000);
  }

  function poll(action) {
    const current = state[action];
    if (!current || !current.jobId) return;
    fetch("/api/jobs/" + encodeURIComponent(current.jobId), {
      headers: { Accept: "application/json" },
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((job) => {
        if (!job) {
          schedule(action);
          return;
        }
        current.job = job;
        if (active === action) render(job);
        refreshButton(action);
        if (isBusy(job)) schedule(action);
        else current.timer = null;
      })
      .catch(() => schedule(action));
  }

  function start(action) {
    const current = state[action] || {};
    if (current.starting || isBusy(current.job)) return;
    current.starting = true;
    state[action] = current;
    refreshButton(action);
    fetch("/" + action, {
      method: "POST",
      headers: {
        "X-CSRF-Token": csrfToken(),
        Accept: "application/json",
      },
    })
      .then((response) => {
        if (response.status !== 202) throw new Error("start failed");
        return response.json();
      })
      .then((data) => {
        current.jobId = data.job_id;
        current.job = { id: data.job_id, status: "queued", log: [] };
        open(action, current.job);
        poll(action);
      })
      .catch(() => {
        current.job = {
          status: "error",
          log: [],
          result: { error: "Gagal memulai proses." },
        };
        open(action, current.job);
      })
      .finally(() => {
        current.starting = false;
        refreshButton(action);
      });
  }

  async function openLatestOrStart(action) {
    const current = state[action];
    if (current && current.jobId) {
      open(action, current.job);
      if (isBusy(current.job)) poll(action);
      return;
    }
    try {
      const response = await fetch(
        "/api/jobs/latest?name=" + encodeURIComponent(action),
        { headers: { Accept: "application/json" } }
      );
      if (response.ok) {
        const job = await response.json();
        state[action] = { jobId: job.id, job };
        if (isBusy(job)) poll(action);
        open(action, job);
        return;
      }
    } catch (error) {
      // Fall through and start a new job.
    }
    start(action);
  }

  Object.keys(ACTIONS).forEach((action) => {
    const target = button(action);
    if (!target) return;
    target.addEventListener("click", () => {
      closeFab();
      openLatestOrStart(action);
    });
  });

  closeBtn.addEventListener("click", closeModal);
  backdrop.addEventListener("click", closeModal);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !modal.hidden) {
      event.preventDefault();
      closeModal();
    }
  });

  if (window.location.hash === "#profil") {
    closeModal();
  }
})();
