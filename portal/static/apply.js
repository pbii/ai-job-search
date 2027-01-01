(() => {
  "use strict";

  const prefersReducedMotion = () =>
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const previewedApps = new Set();

  function renderApplySkeleton(container) {
    if (!container) return;
    const stages = [
      { key: "cv", label: "Build CV", detail: "Drafting tailored CV from your profile…" },
      { key: "cover", label: "Build cover letter", detail: "Waiting to draft cover letter" },
      { key: "verify", label: "Verify PDF", detail: "Waiting to verify compiled PDF" },
      { key: "save", label: "Save as drafted", detail: "Waiting to save draft (never auto-sent)" },
    ];
    const items = stages
      .map(
        (stage, idx) =>
          `<li class="scrape-stage scrape-stage--${idx === 0 ? "running" : "waiting"}" data-stage="${stage.key}" data-stage-state="${idx === 0 ? "running" : "waiting"}"${idx === 0 ? ' aria-current="step"' : ""}>` +
          `<span class="scrape-stage-dot" aria-hidden="true"></span>` +
          `<div class="scrape-stage-body">` +
          `<div class="scrape-stage-row">` +
          `<span class="scrape-stage-label">${stage.label}</span>` +
          `<span class="scrape-stage-status" data-stage-status-label>${idx === 0 ? "Running" : "Waiting"}</span>` +
          `</div>` +
          `<p class="scrape-stage-detail">${stage.detail}</p>` +
          (idx === 0 ? '<span class="scrape-stage-skeleton-bar" aria-hidden="true"></span>' : "") +
          `</div></li>`
      )
      .join("");

    container.innerHTML =
      `<div class="scrape-stages-wrap" data-apply-stages data-client-skeleton="1" data-overall-status="running">` +
      `<div class="scrape-stages-head">` +
      `<span class="scrape-stages-title">Draft preparation stages</span>` +
      `<span class="status-pill status-pill--warning" data-stages-status-pill>Running</span>` +
      `</div>` +
      `<ol class="scrape-stages" aria-label="Application draft stages">${items}</ol>` +
      `</div>`;
  }

  function clearClientSkeletons() {
    document.querySelectorAll('[data-client-skeleton="1"]').forEach((node) => {
      node.remove();
    });
  }

  // Doherty (<400 ms): instant busy state + 4-stage skeleton on submit.
  document.addEventListener("submit", (event) => {
    if (event.defaultPrevented) return;
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const rawAction = form.getAttribute("action") || "";
    const isApplyStart = rawAction === "/apply";
    const isRevise = /^\/apply\/[^/]+\/revise$/.test(rawAction);
    const isApplyDecision = /^\/apply\/[^/]+\/(approve|skip|mark-applied)$/.test(rawAction);
    if (!isApplyStart && !isRevise && !isApplyDecision) return;

    const btn = form.querySelector('button[type="submit"], button:not([type])');
    if (btn) {
      btn.setAttribute("aria-busy", "true");
    }

    if (isApplyStart || isRevise) {
      const panel = document.getElementById("job-panel");
      if (panel) panel.hidden = true;
      renderApplySkeleton(document.getElementById("apply-live-stages"));
    }
  });

  // Preview gate: once user opens the PDF preview modal for an approved draft,
  // promote "Mark sent" to primary and demote "Preview PDF" to secondary (1 primary max).
  function unlockSendGate(appId) {
    if (!appId) return;
    previewedApps.add(appId);
    const card = document.querySelector(`.apply-row[data-app-id="${CSS.escape(appId)}"]`);
    if (!card) return;

    const sendBtn = card.querySelector(`[data-send-gate="${CSS.escape(appId)}"]`);
    if (sendBtn) {
      sendBtn.classList.remove("button--secondary");
      sendBtn.setAttribute("data-preview-unlocked", "1");
    }

    card.querySelectorAll(`[data-pdf-preview-trigger][data-pdf-app-id="${CSS.escape(appId)}"]`).forEach((btn) => {
      if (!btn.classList.contains("button--secondary")) {
        btn.classList.add("button--secondary");
      }
    });

    const note = card.querySelector(`[data-send-gate-note="${CSS.escape(appId)}"]`);
    if (note) {
      note.textContent = "Preview opened. Submit manually, then mark sent.";
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target instanceof Element ? event.target.closest("[data-pdf-preview-trigger]") : null;
    if (!(trigger instanceof HTMLElement)) return;
    trigger.setAttribute("aria-busy", "true");
    const appId = trigger.getAttribute("data-pdf-app-id") || "";
    if (appId) {
      unlockSendGate(appId);
    }
    window.setTimeout(() => {
      trigger.removeAttribute("aria-busy");
    }, 350);
  });

  // Retry helper: prefill URL on Prepare form and focus submit button.
  document.addEventListener("click", (event) => {
    const retry = event.target instanceof Element ? event.target.closest("[data-retry-url]") : null;
    if (!(retry instanceof HTMLElement)) return;
    const targetUrl = (retry.getAttribute("data-retry-url") || "").trim();
    const urlInput = document.getElementById("url");
    if (urlInput instanceof HTMLInputElement && targetUrl) {
      urlInput.value = targetUrl;
    }
    const form = urlInput ? urlInput.closest("form") : document.querySelector('form[action="/apply"]');
    if (form instanceof HTMLElement) {
      event.preventDefault();
      form.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "start",
      });
      const focusTarget = form.querySelector('button[type="submit"]') || urlInput;
      if (focusTarget instanceof HTMLElement) {
        window.setTimeout(() => focusTarget.focus({ preventScroll: true }), prefersReducedMotion() ? 0 : 120);
      }
    }
  });

  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    clearClientSkeletons();
    document.querySelectorAll('[data-pdf-preview-trigger][aria-busy="true"]').forEach((btn) => {
      btn.removeAttribute("aria-busy");
    });
    const panel = document.getElementById("job-panel");
    if (panel) panel.hidden = false;
  });

  // Live 4-stage sync while job.js updates #job-status and #job-log.
  function syncApplyStagesFromDom() {
    const panel = document.getElementById("job-panel");
    if (!panel) return;
    const statusEl = document.getElementById("job-status");
    const logEl = document.getElementById("job-log");
    const wrap = panel.querySelector("[data-apply-stages]");
    if (!statusEl || !wrap) return;

    const jobStatus = (statusEl.textContent || "").trim().toLowerCase();
    const lowLog = (logEl ? logEl.textContent || "" : "").toLowerCase();
    let statusMap;

    if (jobStatus === "running") {
      if (/recordapplication|drafted|save|simpan/.test(lowLog)) {
        statusMap = { cv: "done", cover: "done", verify: "done", save: "running" };
      } else if (/verify|verifikasi|pdf|compile|latex|xelatex|pdflatex/.test(lowLog)) {
        statusMap = { cv: "done", cover: "done", verify: "running", save: "waiting" };
      } else if (/cover letter|cover_letter|surat lamaran/.test(lowLog)) {
        statusMap = { cv: "done", cover: "running", verify: "waiting", save: "waiting" };
      } else {
        statusMap = { cv: "running", cover: "waiting", verify: "waiting", save: "waiting" };
      }
    } else if (jobStatus === "done") {
      statusMap = { cv: "done", cover: "done", verify: "done", save: "done" };
    } else {
      return;
    }

    const labelMap = { waiting: "Waiting", running: "Running", done: "Done", failed: "Failed" };
    wrap.setAttribute("data-overall-status", jobStatus);
    const pill = wrap.querySelector("[data-stages-status-pill]");
    if (pill) {
      pill.textContent = jobStatus === "done" ? "Done" : "Running";
      pill.className = "status-pill status-pill--" + (jobStatus === "done" ? "success" : "warning");
    }
    wrap.querySelectorAll(".scrape-stage").forEach((li) => {
      const key = li.getAttribute("data-stage");
      if (!key || !statusMap[key]) return;
      const next = statusMap[key];
      li.className = "scrape-stage scrape-stage--" + next;
      li.setAttribute("data-stage-state", next);
      if (next === "running") {
        li.setAttribute("aria-current", "step");
      } else {
        li.removeAttribute("aria-current");
      }
      const lbl = li.querySelector("[data-stage-status-label]");
      if (lbl) lbl.textContent = labelMap[next];
    });
  }

  const jobPanel = document.getElementById("job-panel");
  if (jobPanel && "MutationObserver" in window) {
    const observer = new MutationObserver(syncApplyStagesFromDom);
    const statusEl = document.getElementById("job-status");
    const logEl = document.getElementById("job-log");
    if (statusEl) observer.observe(statusEl, { childList: true, characterData: true, subtree: true });
    if (logEl) observer.observe(logEl, { childList: true, characterData: true, subtree: true });
  }
})();
