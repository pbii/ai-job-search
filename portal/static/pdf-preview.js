(() => {
  "use strict";

  const modal = document.querySelector("[data-pdf-modal]");
  if (!modal) return;

  const dialogEl = modal.querySelector(".modal-dialog");
  const titleEl = modal.querySelector("[data-pdf-title]");
  const downloadEl = modal.querySelector("[data-pdf-download]");
  const frameEl = modal.querySelector("[data-pdf-frame]");
  const stageEl = modal.querySelector("[data-pdf-stage]");
  const skeletonEl = modal.querySelector("[data-pdf-skeleton]");
  const errorEl = modal.querySelector("[data-pdf-error]");
  const closeBtn = modal.querySelector("button[data-pdf-close]");
  const closeControls = Array.from(modal.querySelectorAll("[data-pdf-close]"));

  let lastTrigger = null;
  let loadToken = 0;

  function showError() {
    if (skeletonEl) skeletonEl.hidden = true;
    if (stageEl) {
      stageEl.classList.remove("is-loading");
      stageEl.hidden = true;
    }
    if (errorEl) errorEl.hidden = false;
  }

  function showPreview(inlineUrl) {
    if (skeletonEl) skeletonEl.hidden = true;
    if (errorEl) errorEl.hidden = true;
    if (stageEl) {
      stageEl.classList.remove("is-loading");
      stageEl.hidden = false;
    }
    if (frameEl) {
      frameEl.setAttribute("src", inlineUrl);
    }
  }

  function buildTitle(trigger) {
    const company = (trigger.getAttribute("data-pdf-company") || "").trim();
    const role = (trigger.getAttribute("data-pdf-role") || "").trim();
    const docType = (trigger.getAttribute("data-pdf-doc-type") || "Document").trim();
    const owner = [company, role].filter(Boolean).join(" — ");
    return owner ? `${owner} (${docType})` : docType;
  }

  async function openModal(trigger) {
    const path = (trigger.getAttribute("data-pdf-path") || "").trim();
    if (!path) return;

    lastTrigger = trigger;
    const token = ++loadToken;
    const title = buildTitle(trigger);
    const encoded = encodeURIComponent(path);
    const downloadUrl = `/download?path=${encoded}`;
    const inlineUrl = `/download?path=${encoded}&inline=1`;

    if (titleEl) titleEl.textContent = title;
    if (frameEl) {
      frameEl.setAttribute("title", title);
      frameEl.removeAttribute("src");
    }
    if (downloadEl) {
      downloadEl.setAttribute("href", downloadUrl);
      downloadEl.setAttribute("aria-label", `Download ${title}`);
    }
    if (errorEl) errorEl.hidden = true;
    if (skeletonEl) skeletonEl.hidden = false;
    if (stageEl) {
      stageEl.hidden = true;
      stageEl.classList.add("is-loading");
    }

    if (window.__portalModal) window.__portalModal.setOrigin(dialogEl, trigger);
    modal.hidden = false;
    document.body.classList.add("modal-open");
    if (closeBtn instanceof HTMLElement) {
      closeBtn.focus();
    }

    try {
      const resp = await fetch(inlineUrl, { method: "GET", credentials: "same-origin" });
      if (token !== loadToken || modal.hidden) return;
      if (!resp.ok) {
        showError();
        return;
      }
      showPreview(inlineUrl);
    } catch (_err) {
      if (token !== loadToken || modal.hidden) return;
      showError();
    }
  }

  function closeModal() {
    if (modal.hidden) return;
    loadToken += 1;
    modal.hidden = true;
    document.body.classList.remove("modal-open");
    if (frameEl) frameEl.removeAttribute("src");
    if (skeletonEl) skeletonEl.hidden = true;
    if (errorEl) errorEl.hidden = true;
    if (stageEl) stageEl.hidden = false;
    if (lastTrigger instanceof HTMLElement) {
      lastTrigger.focus();
    }
    lastTrigger = null;
  }

  if (frameEl) {
    frameEl.addEventListener("error", () => {
      if (!modal.hidden) showError();
    });
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("[data-pdf-preview-trigger]") : null;
    if (!(target instanceof HTMLElement)) return;
    event.preventDefault();
    openModal(target);
  });

  closeControls.forEach((el) => {
    el.addEventListener("click", closeModal);
  });

  document.addEventListener("keydown", (event) => {
    if (modal.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeModal();
      return;
    }
    if (window.__portalModal) window.__portalModal.trapFocus(modal, event);
  });
})();
