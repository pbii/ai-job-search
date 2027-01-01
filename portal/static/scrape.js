(() => {
  "use strict";

  const fileInput = document.getElementById("html-file");
  const fileLabel = document.getElementById("html-file-name");
  const DEFAULT_FILE_LABEL = "No file selected";

  if (fileInput && fileLabel) {
    fileInput.addEventListener("change", () => {
      const file = fileInput.files && fileInput.files[0];
      if (file && file.name) {
        fileLabel.textContent = file.name;
        fileLabel.classList.add("has-file");
      } else {
        fileLabel.textContent = DEFAULT_FILE_LABEL;
        fileLabel.classList.remove("has-file");
      }
    });
  }

  const prefersReducedMotion = () =>
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function renderSkeleton(container, config) {
    if (!container) return;
    const stages = config.stages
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
      `<div class="scrape-stages-wrap" data-scrape-stages data-client-skeleton="1" data-context="${config.context}" data-overall-status="running">` +
      `<div class="scrape-stages-head">` +
      `<span class="scrape-stages-title">${config.heading}</span>` +
      `<span class="status-pill status-pill--warning" data-stages-status-pill>Running</span>` +
      `</div>` +
      `<ol class="scrape-stages" aria-label="${config.ariaLabel}">${stages}</ol>` +
      `</div>`;
  }

  function clearClientSkeletons() {
    document.querySelectorAll('[data-client-skeleton="1"]').forEach((node) => {
      node.remove();
    });
  }

  const SCRAPE_SKELETON = {
    context: "scrape",
    heading: "Process stages",
    ariaLabel: "Scrape process stages",
    stages: [
      { key: "fetch", label: "Fetch page", detail: "Starting request and checking available fetch layers…" },
      { key: "guard", label: "Check content", detail: "Waiting to validate posting content" },
      { key: "store", label: "Save results", detail: "Waiting to save deduplicated jobs" },
    ],
  };

  const INGEST_SKELETON = {
    context: "ingest",
    heading: "Import progress",
    ariaLabel: "Manual HTML import stages",
    stages: [
      { key: "fetch", label: "Read HTML", detail: "Reading uploaded file or pasted markup…" },
      { key: "guard", label: "Check content", detail: "Waiting for posting guard validation" },
      { key: "store", label: "Save results", detail: "Waiting to save job" },
    ],
  };

  const SCRAPE_ACTIONS = [
    "/scrape",
    "/scrape/scheduler/run",
    "/scrape/adapters",
  ];

  // Doherty (<400 ms): render stage skeleton synchronously on submit before navigation completes.
  document.addEventListener("submit", (event) => {
    if (event.defaultPrevented) return;
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const rawAction = form.getAttribute("action") || "";
    const isIngest = rawAction === "/scrape/ingest-html";
    const isScrape =
      SCRAPE_ACTIONS.includes(rawAction) ||
      /^\/scrape\/jobs\/[^/]+\/process$/.test(rawAction);
    if (!isIngest && !isScrape) return;

    const btn = form.querySelector('button[type="submit"], button:not([type])');
    if (btn) {
      btn.setAttribute("aria-busy", "true");
    }

    if (isIngest) {
      openScrapeModal("manual-html");
      renderSkeleton(document.getElementById("ingest-live-stages"), INGEST_SKELETON);
    } else {
      const panel = document.getElementById("job-panel");
      if (panel) panel.hidden = true;
      renderSkeleton(document.getElementById("scrape-live-stages"), SCRAPE_SKELETON);
    }
  });

  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    clearClientSkeletons();
    const panel = document.getElementById("job-panel");
    if (panel) panel.hidden = false;
  });

  // Accessible modal controller for FAB tools (Upload HTML, Delete all history).
  let activeModal = null;
  let lastModalTrigger = null;

  function closeFabMenu() {
    const fab = document.querySelector("[data-fab]");
    if (!fab || !fab.classList.contains("is-open")) return;
    const toggle = fab.querySelector("[data-fab-toggle]");
    const actions = fab.querySelector("[data-fab-actions]");
    fab.classList.remove("is-open");
    if (toggle) {
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Open quick actions");
    }
    if (actions) {
      actions.setAttribute("inert", "");
      actions.setAttribute("aria-hidden", "true");
      actions.querySelectorAll(".fab-action").forEach((el) => {
        el.tabIndex = -1;
      });
    }
  }

  function openScrapeModal(modalId, options) {
    const modal = document.querySelector(`[data-scrape-modal="${modalId}"]`);
    if (!(modal instanceof HTMLElement)) return false;
    const opts = options || {};
    closeFabMenu();
    if (activeModal && activeModal !== modal) {
      activeModal.hidden = true;
    }
    activeModal = modal;
    lastModalTrigger = opts.trigger instanceof HTMLElement ? opts.trigger : document.activeElement;
    const dialog = modal.querySelector(".modal-dialog");
    if (window.__portalModal && dialog instanceof HTMLElement) {
      window.__portalModal.setOrigin(dialog, lastModalTrigger);
    }
    modal.hidden = false;
    document.body.classList.add("modal-open");
    if (opts.prefillUrl) {
      const urlInput = modal.querySelector("#ingest-url");
      if (urlInput instanceof HTMLInputElement && !urlInput.value.trim()) {
        urlInput.value = opts.prefillUrl;
      }
    }
    window.setTimeout(() => {
      const focusTarget = opts.focusSelector
        ? modal.querySelector(opts.focusSelector)
        : modal.querySelector('input:not([type="hidden"]):not(.sr-only), textarea, button[data-scrape-modal-close]');
      if (focusTarget instanceof HTMLElement) {
        if (focusTarget.classList.contains("sr-only")) {
          const dropzone = focusTarget.closest(".field")?.querySelector(".file-dropzone");
          if (dropzone instanceof HTMLElement) dropzone.focus();
          focusTarget.click();
        } else {
          focusTarget.focus({ preventScroll: true });
        }
      } else if (dialog instanceof HTMLElement) {
        dialog.focus({ preventScroll: true });
      }
    }, 0);
    return true;
  }

  function closeScrapeModal(modal) {
    if (!(modal instanceof HTMLElement) || modal.hidden) return;
    modal.hidden = true;
    if (activeModal === modal) activeModal = null;
    if (!document.querySelector(".modal:not([hidden])")) {
      document.body.classList.remove("modal-open");
    }
    if (lastModalTrigger instanceof HTMLElement) {
      lastModalTrigger.focus({ preventScroll: true });
    }
    lastModalTrigger = null;
  }

  document.addEventListener("click", (event) => {
    const opener = event.target instanceof Element ? event.target.closest("[data-scrape-modal-open]") : null;
    if (opener instanceof HTMLElement) {
      event.preventDefault();
      openScrapeModal(opener.getAttribute("data-scrape-modal-open"), { trigger: opener });
      return;
    }
    const closer = event.target instanceof Element ? event.target.closest("[data-scrape-modal-close]") : null;
    if (closer instanceof HTMLElement) {
      const modal = closer.closest("[data-scrape-modal]");
      if (modal instanceof HTMLElement) {
        event.preventDefault();
        closeScrapeModal(modal);
      }
    }
  });

  document.addEventListener("keydown", (event) => {
    if (!activeModal || activeModal.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeScrapeModal(activeModal);
      return;
    }
    if (window.__portalModal) {
      window.__portalModal.trapFocus(activeModal, event);
    }
  });

  document.querySelectorAll('[data-scrape-modal][data-auto-open="1"]:not([hidden])').forEach((modal) => {
    activeModal = modal;
    document.body.classList.add("modal-open");
    const dialog = modal.querySelector(".modal-dialog");
    if (dialog instanceof HTMLElement) dialog.focus({ preventScroll: true });
  });

  // Actionable error buttons: open enclosing modal or scroll to target, prefill URL, and focus.
  document.addEventListener("click", (event) => {
    const trigger = event.target instanceof Element ? event.target.closest("[data-focus-target]") : null;
    if (!(trigger instanceof HTMLElement)) return;
    const selector = trigger.getAttribute("data-focus-target");
    if (!selector) return;

    const prefillUrl = trigger.getAttribute("data-prefill-url") || "";
    const target = document.querySelector(selector);
    if (!(target instanceof HTMLElement)) return;

    const modal = target.closest("[data-scrape-modal]");
    if (modal instanceof HTMLElement) {
      event.preventDefault();
      openScrapeModal(modal.getAttribute("data-scrape-modal"), {
        trigger,
        focusSelector: selector,
        prefillUrl,
      });
      return;
    }

    if (prefillUrl) {
      const urlInput = document.getElementById("ingest-url");
      if (urlInput instanceof HTMLInputElement && !urlInput.value.trim()) {
        urlInput.value = prefillUrl;
      }
    }

    event.preventDefault();
    const disclosure = target.closest("details");
    if (disclosure instanceof HTMLDetailsElement) {
      disclosure.open = true;
    }
    const scrollContainer = target.closest("section, article") || target;
    scrollContainer.scrollIntoView({
      behavior: prefersReducedMotion() ? "auto" : "smooth",
      block: "start",
    });
    window.setTimeout(() => {
      if (target.classList.contains("sr-only")) {
        const dropzone = target.closest(".field")?.querySelector(".file-dropzone");
        if (dropzone instanceof HTMLElement) {
          dropzone.focus();
        }
        target.click();
      } else {
        target.focus({ preventScroll: true });
      }
    }, prefersReducedMotion() ? 0 : 120);
  });

  // Live stage tracker sync: observe #job-status and #job-log updated by job.js.
  function detectLayers(logText) {
    const low = (logText || "").toLowerCase();
    const found = [];
    const add = (label) => {
      if (!found.includes(label)) found.push(label);
    };
    if (/ats_api|ats api|greenhouse|lever|ashby/.test(low)) add("ATS API");
    if (/jsonld|json-ld|json_ld/.test(low)) add("JSON-LD");
    if (/scrapling|fetch_page/.test(low)) add("Scrapling");
    if (low.includes("webfetch")) add("WebFetch");
    if (/manual_html|ingest_html/.test(low)) add("Manual HTML");
    return found;
  }

  function syncStagesFromJobDom() {
    const panel = document.getElementById("job-panel");
    if (!panel) return;
    const statusEl = document.getElementById("job-status");
    const logEl = document.getElementById("job-log");
    const stagesWrap = panel.querySelector("[data-scrape-stages]");
    if (!statusEl || !stagesWrap) return;

    const jobStatus = (statusEl.textContent || "").trim().toLowerCase();
    const logText = logEl ? logEl.textContent || "" : "";
    const lowLog = logText.toLowerCase();

    let statusMap = { fetch: "waiting", guard: "waiting", store: "waiting" };
    if (jobStatus === "running") {
      if (/store|simpan|dedup|tahap 2 \(apply\)|apply/.test(lowLog)) {
        statusMap = { fetch: "done", guard: "done", store: "running" };
      } else if (/posting_guard|guard|tahap 1 \(rank\)|verifikasi|menilai/.test(lowLog)) {
        statusMap = { fetch: "done", guard: "running", store: "waiting" };
      } else {
        statusMap = { fetch: "running", guard: "waiting", store: "waiting" };
      }
    } else if (jobStatus === "done") {
      statusMap = { fetch: "done", guard: "done", store: "done" };
    } else {
      return;
    }

    const labelMap = { waiting: "Waiting", running: "Running", done: "Done", failed: "Failed" };
    stagesWrap.setAttribute("data-overall-status", jobStatus);
    const pill = stagesWrap.querySelector("[data-stages-status-pill]");
    if (pill) {
      pill.textContent = jobStatus === "done" ? "Done" : "Running";
      pill.className = "status-pill status-pill--" + (jobStatus === "done" ? "success" : "warning");
    }

    const layers = detectLayers(logText);
    stagesWrap.querySelectorAll(".scrape-stage").forEach((li) => {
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
      const statusText = li.querySelector("[data-stage-status-label]");
      if (statusText) statusText.textContent = labelMap[next];

      if (key === "fetch" && layers.length) {
        let layersEl = li.querySelector("[data-stage-layers]");
        if (!layersEl) {
          layersEl = document.createElement("div");
          layersEl.className = "scrape-stage-layers";
          layersEl.setAttribute("data-stage-layers", "");
          layersEl.setAttribute("aria-label", "Fetch layers");
          const body = li.querySelector(".scrape-stage-body");
          if (body) body.appendChild(layersEl);
        }
        layersEl.innerHTML = layers
          .map((l) => `<span class="scrape-layer-chip">${l}</span>`)
          .join("");
      }
    });
  }

  const jobPanel = document.getElementById("job-panel");
  if (jobPanel && "MutationObserver" in window) {
    const observer = new MutationObserver(syncStagesFromJobDom);
    const statusEl = document.getElementById("job-status");
    const logEl = document.getElementById("job-log");
    if (statusEl) observer.observe(statusEl, { childList: true, characterData: true, subtree: true });
    if (logEl) observer.observe(logEl, { childList: true, characterData: true, subtree: true });
  }
})();
