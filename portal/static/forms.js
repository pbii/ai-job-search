document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  if (form.dataset.undoDelete !== undefined) return;
  if (form.dataset.confirmApproved === "1") {
    delete form.dataset.confirmApproved;
    return;
  }
  let confirmMsg = form.dataset.confirm || "";
  let confirmLabel = form.dataset.confirmLabel || "Confirm delete";
  if (form.dataset.confirmScopeSelect) {
    const sel = document.querySelector(form.dataset.confirmScopeSelect);
    if (sel instanceof HTMLSelectElement) {
      const selectedText = sel.options[sel.selectedIndex]?.text || sel.value;
      confirmMsg = "Delete " + selectedText + "? This cannot be undone.";
      confirmLabel = "Delete " + selectedText;
    }
  }
  if (!confirmMsg) return;

  const dialogModal = document.querySelector("[data-confirm-dialog]");
  if (!(dialogModal instanceof HTMLElement)) {
    if (!window.confirm(confirmMsg)) {
      event.preventDefault();
    }
    return;
  }

  event.preventDefault();
  const msgEl = dialogModal.querySelector("[data-confirm-msg]");
  const acceptBtn = dialogModal.querySelector("[data-confirm-accept]");
  const cancelBtns = Array.from(dialogModal.querySelectorAll("[data-confirm-cancel]"));
  const primaryCancel = dialogModal.querySelector("button[data-confirm-cancel]");
  const triggerBtn = document.activeElement instanceof HTMLElement ? document.activeElement : null;

  if (msgEl) msgEl.textContent = confirmMsg;
  if (acceptBtn) acceptBtn.textContent = confirmLabel;
  if (window.__portalModal) {
    const inner = dialogModal.querySelector(".modal-dialog");
    if (inner instanceof HTMLElement) window.__portalModal.setOrigin(inner, triggerBtn);
  }
  dialogModal.hidden = false;
  document.body.classList.add("modal-open");
  if (primaryCancel instanceof HTMLElement) primaryCancel.focus();

  function cleanup() {
    dialogModal.hidden = true;
    document.body.classList.remove("modal-open");
    document.removeEventListener("keydown", onKey);
    cancelBtns.forEach((b) => b.removeEventListener("click", onCancel));
    if (acceptBtn) acceptBtn.removeEventListener("click", onAccept);
  }

  function onCancel() {
    cleanup();
    if (triggerBtn) triggerBtn.focus();
  }

  function onAccept() {
    cleanup();
    form.dataset.confirmApproved = "1";
    if (typeof form.requestSubmit === "function") form.requestSubmit();
    else form.submit();
  }

  function onKey(ev) {
    if (ev.key === "Escape") {
      ev.preventDefault();
      onCancel();
      return;
    }
    if (window.__portalModal) window.__portalModal.trapFocus(dialogModal, ev);
  }

  cancelBtns.forEach((b) => b.addEventListener("click", onCancel));
  if (acceptBtn) acceptBtn.addEventListener("click", onAccept);
  document.addEventListener("keydown", onKey);
});

document.addEventListener("submit", (event) => {
  if (event.defaultPrevented) return;
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  if (form.dataset.submitting === "1") {
    event.preventDefault();
    return;
  }
  const button = form.querySelector('button[type="submit"], button:not([type])');
  if (!button) return;
  form.dataset.submitting = "1";
  form.setAttribute("aria-busy", "true");
  button.setAttribute("aria-disabled", "true");
  button.setAttribute("aria-busy", "true");
  button.dataset.busy = "1";
  if (button.dataset.busyLabel) {
    const label = button.querySelector(".fab-label, .btn-label");
    const target = label || button;
    button.dataset.idleLabel = target.textContent.trim();
    target.textContent = button.dataset.busyLabel;
  }
});

window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  document.querySelectorAll('button[data-busy="1"]').forEach((button) => {
    button.removeAttribute("aria-disabled");
    button.removeAttribute("aria-busy");
    delete button.dataset.busy;
    if (button.dataset.idleLabel) {
      const label = button.querySelector(".fab-label, .btn-label");
      (label || button).textContent = button.dataset.idleLabel;
      delete button.dataset.idleLabel;
    }
    const form = button.closest("form");
    if (form) {
      delete form.dataset.submitting;
      form.removeAttribute("aria-busy");
    }
  });
});

(function () {
  const toggle = document.querySelector("[data-nav-toggle]");
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.querySelector("[data-sidebar-backdrop]");
  if (!toggle || !sidebar || !backdrop) return;

  const desktop = window.matchMedia("(min-width: 769px)");
  const STORAGE_KEY = "jobsearch.portal.sidebarCollapsed";
  const COOKIE_NAME = "sidebar_collapsed";

  function readCollapsed() {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY);
      return stored === null ? null : stored === "1";
    } catch (error) {
      return null;
    }
  }

  function writeCookie(collapsed) {
    document.cookie =
      COOKIE_NAME +
      "=" +
      (collapsed ? "1" : "0") +
      "; path=/; max-age=31536000; SameSite=Lax";
  }

  function storeCollapsed(collapsed) {
    try {
      window.localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
    } catch (error) {
      // Storage can be unavailable (private mode); keep the in-memory state.
    }
    writeCookie(collapsed);
  }

  const stored = readCollapsed();
  let collapsed =
    stored === null
      ? document.body.classList.contains("sidebar-collapsed")
      : stored;
  // Sync the server-rendered cookie from localStorage (migration path).
  if (stored !== null) writeCookie(collapsed);

  function setOpen(open) {
    document.body.classList.toggle("drawer-open", open);
    sidebar.classList.toggle("is-open", open);
    backdrop.hidden = !open;
    if (!desktop.matches) {
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute(
        "aria-label",
        open ? "Close sidebar" : "Open sidebar"
      );
    }
  }

  function syncLinkTitles(isCollapsed) {
    sidebar.querySelectorAll(".nav-link").forEach((link) => {
      const label = link.querySelector(".nav-label");
      if (!label) return;
      if (isCollapsed) {
        link.setAttribute("title", label.textContent.trim());
      } else {
        link.removeAttribute("title");
      }
    });
  }

  function applyDesktopState() {
    if (!desktop.matches) {
      document.body.classList.remove("sidebar-collapsed");
      setOpen(false);
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Open sidebar");
      syncLinkTitles(false);
      return;
    }
    document.body.classList.toggle("sidebar-collapsed", collapsed);
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute(
      "aria-label",
      collapsed ? "Expand sidebar" : "Collapse sidebar"
    );
    syncLinkTitles(collapsed);
  }

  toggle.addEventListener("click", () => {
    if (desktop.matches) {
      collapsed = !collapsed;
      storeCollapsed(collapsed);
      applyDesktopState();
      return;
    }
    setOpen(!sidebar.classList.contains("is-open"));
  });
  backdrop.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(false);
  });
  sidebar.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => setOpen(false));
  });
  desktop.addEventListener("change", () => {
    setOpen(false);
    applyDesktopState();
  });

  applyDesktopState();
})();

(function () {
  const menu = document.querySelector("[data-user-menu]");
  if (!menu) return;
  const toggle = menu.querySelector("[data-user-menu-toggle]");
  const panel = menu.querySelector(".user-menu-panel");
  if (!toggle || !panel) return;

  const items = Array.from(menu.querySelectorAll('[role="menuitem"]'));
  if (!items.length) return;

  let activeIndex = 0;

  function setActive(index) {
    activeIndex = (index + items.length) % items.length;
    items.forEach((item, position) => {
      item.tabIndex = position === activeIndex ? 0 : -1;
    });
  }

  function isOpen() {
    return toggle.getAttribute("aria-expanded") === "true";
  }

  function open() {
    panel.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    setActive(activeIndex);
  }

  function close(restoreFocus) {
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    setActive(activeIndex);
    if (restoreFocus) toggle.focus();
  }

  toggle.addEventListener("click", () => {
    if (isOpen()) {
      close(false);
    } else {
      open();
    }
  });

  items.forEach((item) => {
    item.addEventListener("click", () => close(false));
    item.addEventListener("keydown", (event) => {
      if (event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        item.click();
      }
    });
  });

  panel.addEventListener("keydown", (event) => {
    const current = items.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive(current < 0 ? 0 : current + 1);
      items[activeIndex].focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(current < 0 ? items.length - 1 : current - 1);
      items[activeIndex].focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      setActive(0);
      items[0].focus();
    } else if (event.key === "End") {
      event.preventDefault();
      setActive(items.length - 1);
      items[items.length - 1].focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      close(true);
    } else if (event.key === "Tab") {
      event.preventDefault();
      close(false);
      toggle.focus();
    }
  });

  toggle.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      open();
      setActive(0);
      items[0].focus();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isOpen() && !panel.contains(document.activeElement)) {
      close(true);
    }
  });

  document.addEventListener("click", (event) => {
    if (isOpen() && !menu.contains(event.target)) close(false);
  });

  const navToggle = document.querySelector("[data-nav-toggle]");
  if (navToggle) {
    navToggle.addEventListener("click", () => {
      if (isOpen()) close(false);
    });
  }
})();

(function () {
  const fab = document.querySelector("[data-fab]");
  if (!fab) return;
  const toggle = fab.querySelector("[data-fab-toggle]");
  const actions = fab.querySelector("[data-fab-actions]");
  if (!toggle || !actions) return;
  const items = Array.from(actions.querySelectorAll(".fab-action"));

  function isOpen() {
    return fab.classList.contains("is-open");
  }

  function setOpen(open) {
    fab.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute(
      "aria-label",
      open ? "Close quick actions" : "Open quick actions"
    );
    actions.toggleAttribute("inert", !open);
    actions.setAttribute("aria-hidden", String(!open));
    items.forEach((item) => {
      item.tabIndex = open ? 0 : -1;
    });
  }

  toggle.addEventListener("click", () => setOpen(!isOpen()));
  items.forEach((item) => {
    if (item instanceof HTMLAnchorElement) {
      item.addEventListener("click", () => setOpen(false));
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isOpen()) {
      setOpen(false);
      toggle.focus();
    }
  });
  document.addEventListener("click", (event) => {
    if (isOpen() && !fab.contains(event.target)) setOpen(false);
  });

  setOpen(false);
})();

document.addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target.closest("[data-password-toggle]") : null;
  if (!(target instanceof HTMLButtonElement)) return;
  const controlId = target.getAttribute("aria-controls") || "";
  const input =
    (controlId ? document.getElementById(controlId) : null) ||
    target.closest(".field--password")?.querySelector("input");
  if (!(input instanceof HTMLInputElement)) return;
  const nextVisible = input.type === "password";
  input.type = nextVisible ? "text" : "password";
  target.classList.toggle("is-visible", nextVisible);
  target.setAttribute("aria-pressed", String(nextVisible));
  target.setAttribute(
    "aria-label",
    nextVisible
      ? (target.dataset.hideLabel || "Hide password")
      : (target.dataset.showLabel || "Show password")
  );
});

(function () {
  function submitCardForm(card) {
    const form = card.querySelector("form");
    if (!(form instanceof HTMLFormElement) || form.dataset.submitting === "1") return;
    form.dataset.submitting = "1";
    card.setAttribute("aria-busy", "true");
    form.submit();
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const card = target.closest("[data-card-submit]");
    if (!(card instanceof HTMLElement)) return;
    if (target.closest("a, button, input, select, textarea")) return;
    if (window.getSelection && window.getSelection().toString().trim()) return;
    submitCardForm(card);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const card = target.closest("[data-card-submit]");
    if (!(card instanceof HTMLElement) || target !== card) return;
    event.preventDefault();
    submitCardForm(card);
  });
})();

(function () {
  const FOCUSABLE = [
    "a[href]",
    "button:not([disabled])",
    "input:not([disabled]):not([type='hidden'])",
    "select:not([disabled])",
    "textarea:not([disabled])",
    "[tabindex]:not([tabindex='-1'])",
  ].join(", ");

  function getFocusable(container) {
    return Array.from(container.querySelectorAll(FOCUSABLE)).filter((el) => {
      if (!(el instanceof HTMLElement)) return false;
      if (el.hidden || el.closest("[hidden]")) return false;
      return el.offsetParent !== null || el === document.activeElement;
    });
  }

  function trapFocus(modal, event) {
    if (!modal || modal.hidden || event.key !== "Tab") return;
    const items = getFocusable(modal);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (event.shiftKey) {
      if (active === first || !modal.contains(active)) {
        event.preventDefault();
        last.focus();
      }
    } else if (active === last || !modal.contains(active)) {
      event.preventDefault();
      first.focus();
    }
  }

  function setOrigin(dialog, trigger) {
    if (!(dialog instanceof HTMLElement)) return;
    if (!(trigger instanceof HTMLElement)) {
      dialog.style.removeProperty("--modal-offset-x");
      dialog.style.removeProperty("--modal-offset-y");
      return;
    }
    const rect = trigger.getBoundingClientRect();
    const dx = Math.round(rect.left + rect.width / 2 - window.innerWidth / 2);
    const dy = Math.round(rect.top + rect.height / 2 - window.innerHeight / 2);
    const clamp = (v, lim) => Math.max(-lim, Math.min(lim, v));
    dialog.style.setProperty("--modal-offset-x", clamp(dx * 0.15, 48) + "px");
    dialog.style.setProperty("--modal-offset-y", clamp(dy * 0.15, 40) + "px");
  }

  window.__portalModal = { trapFocus, setOrigin };
})();

(function () {
  const region = document.querySelector("[data-toast-region]");
  if (!region) return;

  const AUTO_DISMISS_MS = 5000;
  const reducedMotion = () =>
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function iconSvg(tone) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.9");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", "12");
    circle.setAttribute("cy", "12");
    circle.setAttribute("r", "9");
    svg.appendChild(circle);
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    if (tone === "success") {
      path.setAttribute("d", "m8.5 12 2.4 2.4 4.6-4.8");
    } else if (tone === "error") {
      path.setAttribute("d", "M12 8v4.5M12 16h.01");
    } else {
      path.setAttribute("d", "M12 11v5M12 8h.01");
    }
    svg.appendChild(path);
    return svg;
  }

  function showToast(content, tone, role) {
    const safeTone = tone === "success" || tone === "error" ? tone : "info";
    const toast = document.createElement("div");
    toast.className = "toast toast--" + safeTone;
    toast.setAttribute("role", role || (safeTone === "error" ? "alert" : "status"));

    const icon = document.createElement("span");
    icon.className = "toast-icon";
    icon.appendChild(iconSvg(safeTone));

    const body = document.createElement("div");
    body.className = "toast-body";
    if (typeof content === "string") {
      body.textContent = content;
    } else if (content instanceof Node) {
      body.appendChild(content);
    }

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "\u00d7";

    let timer = 0;
    let dismissed = false;

    function dismiss() {
      if (dismissed) return;
      dismissed = true;
      if (timer) window.clearTimeout(timer);
      if (reducedMotion()) {
        toast.remove();
        return;
      }
      toast.classList.add("is-dismissing");
      window.setTimeout(() => toast.remove(), 170);
    }

    function startTimer() {
      if (safeTone === "error" || dismissed) return;
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(dismiss, AUTO_DISMISS_MS);
    }

    function pauseTimer() {
      if (timer) {
        window.clearTimeout(timer);
        timer = 0;
      }
    }

    closeBtn.addEventListener("click", dismiss);
    toast.addEventListener("mouseenter", pauseTimer);
    toast.addEventListener("mouseleave", startTimer);
    toast.addEventListener("focusin", pauseTimer);
    toast.addEventListener("focusout", startTimer);

    toast.append(icon, body, closeBtn);
    region.appendChild(toast);
    startTimer();
    return toast;
  }

  function promoteAlerts() {
    const candidates = document.querySelectorAll(
      ".content-inner > .alert, .content-inner > .section:not(.card) > .alert"
    );
    candidates.forEach((el) => {
      if (!(el instanceof HTMLElement)) return;
      if (el.hasAttribute("data-inline-alert")) return;
      if (el.closest(".card, .auth-card")) return;
      const text = (el.textContent || "").trim();
      if (!text) return;
      const tone = el.classList.contains("alert--success")
        ? "success"
        : el.classList.contains("alert--error")
        ? "error"
        : "info";
      const role = el.getAttribute("role") || (tone === "error" ? "alert" : "status");
      const frag = document.createDocumentFragment();
      while (el.firstChild) frag.appendChild(el.firstChild);
      showToast(frag, tone, role);
      el.remove();
    });
  }

  function showUndoToast(message, onUndo, options) {
    const durationMs = (options && options.durationMs) || AUTO_DISMISS_MS;
    const toast = document.createElement("div");
    toast.className = "toast toast--info toast--undo";
    toast.setAttribute("role", "status");

    const icon = document.createElement("span");
    icon.className = "toast-icon";
    icon.appendChild(iconSvg("info"));

    const body = document.createElement("div");
    body.className = "toast-body";
    body.textContent = message;

    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = "Undo";

    let timer = 0;
    let dismissed = false;
    let undone = false;

    function dismiss() {
      if (dismissed) return;
      dismissed = true;
      if (timer) window.clearTimeout(timer);
      if (reducedMotion()) {
        toast.remove();
        return;
      }
      toast.classList.add("is-dismissing");
      window.setTimeout(() => toast.remove(), 170);
    }

    undoBtn.addEventListener("click", () => {
      if (undone || dismissed) return;
      undone = true;
      dismiss();
      if (typeof onUndo === "function") onUndo();
    });

    toast.append(icon, body, undoBtn);
    region.appendChild(toast);
    timer = window.setTimeout(() => {
      dismiss();
      if (!undone && options && typeof options.onCommit === "function") {
        options.onCommit();
      }
    }, durationMs);
    return toast;
  }

  promoteAlerts();
  window.__portalToast = { show: showToast, undo: showUndoToast };
})();

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  if (form.dataset.undoDelete === undefined) return;
  if (event.defaultPrevented) return;
  event.preventDefault();
  const row = form.closest("[data-job-card], article, tr");
  const label = form.dataset.undoLabel || "item";
  if (row instanceof HTMLElement) {
    row.hidden = true;
  }
  const toastApi = window.__portalToast;
  const restore = () => {
    if (row instanceof HTMLElement) row.hidden = false;
  };
  const commit = async () => {
    try {
      const resp = await fetch(form.action, {
        method: (form.method || "post").toUpperCase(),
        body: new FormData(form),
        credentials: "same-origin",
      });
      if (!resp.ok) {
        restore();
        if (toastApi) {
          toastApi.show("Could not delete " + label + ". Please try again.", "error", "alert");
        }
      } else if (row instanceof HTMLElement) {
        row.remove();
      }
    } catch (_err) {
      restore();
      if (toastApi) {
        toastApi.show("Could not delete " + label + ". Check your connection and try again.", "error", "alert");
      }
    }
  };
  if (toastApi && typeof toastApi.undo === "function") {
    toastApi.undo("Deleted " + label + ".", restore, { durationMs: 5000, onCommit: commit });
  } else {
    commit();
  }
});

(function () {
  function showSkeleton(targetSelector) {
    const el = document.querySelector(targetSelector);
    if (el instanceof HTMLElement) el.hidden = false;
  }
  function hideSkeleton(targetSelector) {
    const el = document.querySelector(targetSelector);
    if (el instanceof HTMLElement) el.hidden = true;
  }
  document.addEventListener("click", (event) => {
    const trigger = event.target instanceof Element ? event.target.closest("[data-show-skeleton]") : null;
    if (!trigger) return;
    const sel = trigger.getAttribute("data-show-skeleton");
    if (sel) showSkeleton(sel);
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("[data-job-skeleton], #activity-skeleton, #outcome-skeleton").forEach((el) => {
      if (el instanceof HTMLElement) el.hidden = true;
    });
  });
  window.__portalSkeleton = { show: showSkeleton, hide: hideSkeleton };
})();

(function () {
  "use strict";

  function isEditable(el) {
    if (!(el instanceof HTMLElement)) return false;
    const tag = el.tagName.toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable;
  }

  // ===== Safe list search shortcut (/) =====
  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !isEditable(document.activeElement)) {
      const searchTarget = document.querySelector("[data-list-search], #activity-kind, #company");
      if (searchTarget instanceof HTMLElement) {
        event.preventDefault();
        searchTarget.focus();
      }
    }
  });

  // ===== Row Overflow Menus (Hick's Law) =====
  function closeAllOverflows(except) {
    document.querySelectorAll("[data-overflow-menu]").forEach((wrap) => {
      if (wrap === except) return;
      const btn = wrap.querySelector("[data-overflow-trigger]");
      const menu = wrap.querySelector('[role="menu"]');
      if (btn) btn.setAttribute("aria-expanded", "false");
      if (menu instanceof HTMLElement) menu.hidden = true;
    });
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const trigger = target ? target.closest("[data-overflow-trigger]") : null;
    if (trigger instanceof HTMLButtonElement) {
      const wrap = trigger.closest("[data-overflow-menu]");
      const menu = wrap ? wrap.querySelector('[role="menu"]') : null;
      if (!(wrap && menu instanceof HTMLElement)) return;
      const willOpen = menu.hidden;
      closeAllOverflows(wrap);
      menu.hidden = !willOpen;
      trigger.setAttribute("aria-expanded", String(willOpen));
      if (willOpen) {
        const first = menu.querySelector('a, button:not([disabled])');
        if (first instanceof HTMLElement) first.focus();
      }
      return;
    }
    if (!target || !target.closest("[data-overflow-menu]")) {
      closeAllOverflows(null);
    }
  });

  document.addEventListener("keydown", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const wrap = target ? target.closest("[data-overflow-menu]") : null;
    if (!wrap) return;
    const trigger = wrap.querySelector("[data-overflow-trigger]");
    const menu = wrap.querySelector('[role="menu"]');
    if (!(menu instanceof HTMLElement) || menu.hidden) return;
    const focusables = Array.from(menu.querySelectorAll('a, button:not([disabled])'));
    if (event.key === "Escape") {
      event.preventDefault();
      menu.hidden = true;
      if (trigger instanceof HTMLElement) {
        trigger.setAttribute("aria-expanded", "false");
        trigger.focus();
      }
      return;
    }
    if (!focusables.length) return;
    const current = focusables.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      focusables[(current + 1) % focusables.length].focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      focusables[(current - 1 + focusables.length) % focusables.length].focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      focusables[0].focus();
    } else if (event.key === "End") {
      event.preventDefault();
      focusables[focusables.length - 1].focus();
    }
  });

  // ===== Side-by-Side Job Comparison (2-3 jobs, read-only) =====
  const tray = document.querySelector("[data-compare-tray]");
  const compareModal = document.querySelector("[data-compare-modal]");
  if (tray instanceof HTMLElement && compareModal instanceof HTMLElement) {
    const countEl = tray.querySelector("[data-compare-count]");
    const openBtn = tray.querySelector("[data-compare-open]");
    const clearBtn = tray.querySelector("[data-compare-clear]");
    const tableBody = compareModal.querySelector("[data-compare-body]");
    const tableHead = compareModal.querySelector("[data-compare-head]");
    const closeEls = Array.from(compareModal.querySelectorAll("[data-compare-close]"));
    let lastCompareTrigger = null;

    function selectedChecks() {
      return Array.from(document.querySelectorAll("[data-compare-toggle]:checked"));
    }

    function updateTray() {
      const checks = selectedChecks();
      tray.hidden = checks.length === 0;
      if (countEl) countEl.textContent = checks.length + " of 3 selected";
      if (openBtn instanceof HTMLButtonElement) {
        openBtn.disabled = checks.length < 2;
      }
    }

    function openComparison(trigger) {
      const checks = selectedChecks().slice(0, 3);
      if (checks.length < 2) return;
      lastCompareTrigger = trigger || document.activeElement;
      if (tableHead && tableBody) {
        tableHead.textContent = "";
        tableBody.textContent = "";
        const headRow = document.createElement("tr");
        const corner = document.createElement("th");
        corner.textContent = "Field";
        headRow.appendChild(corner);
        const cards = checks.map((c) => {
          const th = document.createElement("th");
          const title = c.getAttribute("data-compare-title") || "Job";
          const company = c.getAttribute("data-compare-company") || "";
          th.textContent = company ? title + " â€” " + company : title;
          headRow.appendChild(th);
          return c;
        });
        tableHead.appendChild(headRow);
        const fields = [
          ["Salary", "data-compare-salary"],
          ["Work mode", "data-compare-work-mode"],
          ["Location", "data-compare-location"],
          ["Posted", "data-compare-posted"],
          ["Age", "data-compare-age"],
          ["Score", "data-compare-score"],
          ["Match reasons", "data-compare-reasons"],
        ];
        fields.forEach(([label, attr]) => {
          const tr = document.createElement("tr");
          const th = document.createElement("th");
          th.textContent = label;
          tr.appendChild(th);
          cards.forEach((c) => {
            const td = document.createElement("td");
            td.textContent = c.getAttribute(attr) || "Not listed";
            tr.appendChild(td);
          });
          tableBody.appendChild(tr);
        });
      }
      const dialog = compareModal.querySelector(".modal-dialog");
      if (window.__portalModal && dialog instanceof HTMLElement) {
        window.__portalModal.setOrigin(dialog, lastCompareTrigger);
      }
      compareModal.hidden = false;
      document.body.classList.add("modal-open");
      if (dialog instanceof HTMLElement) dialog.focus();
    }

    function closeComparison() {
      if (compareModal.hidden) return;
      compareModal.hidden = true;
      document.body.classList.remove("modal-open");
      if (lastCompareTrigger instanceof HTMLElement) lastCompareTrigger.focus();
      lastCompareTrigger = null;
    }

    document.addEventListener("change", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement) || !target.hasAttribute("data-compare-toggle")) return;
      if (selectedChecks().length > 3) {
        target.checked = false;
        if (window.__portalToast) {
          window.__portalToast.show("You can compare up to 3 jobs at a time.", "info", "status");
        }
      }
      updateTray();
    });

    if (openBtn) openBtn.addEventListener("click", () => openComparison(openBtn));
    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        selectedChecks().forEach((c) => {
          c.checked = false;
        });
        updateTray();
      });
    }
    closeEls.forEach((el) => el.addEventListener("click", closeComparison));
    document.addEventListener("keydown", (event) => {
      if (compareModal.hidden) return;
      if (event.key === "Escape") {
        event.preventDefault();
        closeComparison();
        return;
      }
      if (window.__portalModal) window.__portalModal.trapFocus(compareModal, event);
    });
    updateTray();
  }
})();

(function () {
  "use strict";

  // ===== Local Draft Autosave (never overwrites newer official data, never saves sensitive fields) =====
  function nowTimeLabel() {
    const d = new Date();
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return hh + ":" + mm;
  }

  function initAutosave(form) {
    if (!(form instanceof HTMLFormElement)) return;
    const key = "lamarin.draft." + (form.dataset.autosaveForm || form.action);
    const baseVersion = form.dataset.baseVersion || "0";
    const statusEl = form.querySelector("[data-autosave-status]");
    const discardBtn = form.querySelector("[data-autosave-discard]");
    const barEl = form.querySelector(".autosave-bar");

    function eligibleFields() {
      return Array.from(form.querySelectorAll("input, textarea, select")).filter((el) => {
        if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement)) {
          return false;
        }
        if (!el.name || el.name === "csrf_token") return false;
        if (el.hasAttribute("data-no-autosave")) return false;
        if (el.type === "password" || el.type === "hidden" || el.type === "file") return false;
        return true;
      });
    }

    function readDraft() {
      try {
        const raw = window.localStorage.getItem(key);
        return raw ? JSON.parse(raw) : null;
      } catch (_err) {
        return null;
      }
    }

    function clearDraft() {
      try {
        window.localStorage.removeItem(key);
      } catch (_err) {
        // Ignore storage errors
      }
      if (statusEl) statusEl.textContent = "";
      if (discardBtn instanceof HTMLElement) discardBtn.hidden = true;
    }

    function saveDraft() {
      const values = {};
      eligibleFields().forEach((el) => {
        values[el.name] = el.value;
      });
      const stamp = nowTimeLabel();
      try {
        window.localStorage.setItem(
          key,
          JSON.stringify({ savedAt: stamp, baseVersion: baseVersion, values: values })
        );
      } catch (_err) {
        return;
      }
      if (barEl instanceof HTMLElement) barEl.hidden = false;
      if (statusEl) statusEl.textContent = "Draft saved Â· " + stamp;
      if (discardBtn instanceof HTMLElement) discardBtn.hidden = false;
    }

    // Restore on load ONLY if draft matches current official baseVersion
    const existing = readDraft();
    if (existing && typeof existing === "object") {
      if (String(existing.baseVersion || "0") === String(baseVersion) && existing.values) {
        eligibleFields().forEach((el) => {
          if (Object.prototype.hasOwnProperty.call(existing.values, el.name)) {
            el.value = existing.values[el.name];
          }
        });
        if (barEl instanceof HTMLElement) barEl.hidden = false;
        if (statusEl) statusEl.textContent = "Draft restored from " + (existing.savedAt || "earlier");
        if (discardBtn instanceof HTMLElement) discardBtn.hidden = false;
      } else {
        clearDraft();
        if (barEl instanceof HTMLElement) barEl.hidden = false;
        if (statusEl) statusEl.textContent = "Older local draft discarded (newer saved version found).";
      }
    }

    let timer = 0;
    form.addEventListener("input", () => {
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(saveDraft, 250);
    });
    form.addEventListener("change", saveDraft);
    form.addEventListener("submit", () => {
      clearDraft();
    });

    if (discardBtn) {
      discardBtn.addEventListener("click", () => {
        clearDraft();
        form.reset();
        if (statusEl) statusEl.textContent = "Local draft discarded.";
      });
    }
  }

  document.querySelectorAll("form[data-autosave-form]").forEach(initAutosave);

  // ===== Forgiving Input Normalization on Blur (always visible, never silent) =====
  function showNormNote(input, text) {
    const field = input.closest(".field");
    if (!field) return;
    let note = field.querySelector("[data-norm-note-for='" + CSS.escape(input.id || input.name || "") + "']");
    if (!text) {
      if (note) note.remove();
      return;
    }
    if (!note) {
      note = document.createElement("p");
      note.className = "field-norm-note";
      note.setAttribute("data-norm-note-for", input.id || input.name || "");
      field.appendChild(note);
    }
    note.textContent = text;
  }

  document.addEventListener(
    "blur",
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement)) return;
      const mode = target.dataset.normalize || "";
      if (!mode) return;
      const raw = (target.value || "").trim();
      if (!raw) {
        showNormNote(target, "");
        return;
      }
      if (mode === "url") {
        if (!/^https?:\/\//i.test(raw) && /^[a-z0-9-]+(\.[a-z0-9-]+)+([/?#].*)?$/i.test(raw)) {
          const normalized = "https://" + raw;
          target.value = normalized;
          showNormNote(target, "Normalized to: " + normalized);
        } else {
          showNormNote(target, "");
        }
      } else if (mode === "phone") {
        const cleaned = raw.replace(/[()\-\s]+/g, " ").trim();
        if (cleaned !== raw && /^\+?\d[\d ]{5,}$/.test(cleaned)) {
          target.value = cleaned;
          showNormNote(target, "Normalized to: " + cleaned);
        } else {
          showNormNote(target, "");
        }
      } else if (mode === "salary") {
        const stripped = raw.replace(/(\d)[,\.\s](?=\d{3}\b)/g, "$1").trim();
        if (stripped !== raw && /\d/.test(stripped)) {
          target.value = stripped;
          showNormNote(target, "Formatted as: " + stripped);
        } else {
          showNormNote(target, "");
        }
      }
    },
    true
  );

  // ===== Soft Non-Truncating Character Limit Counters =====
  function initCharCounter(el) {
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) return;
    const limit = Number(el.getAttribute("data-char-limit") || "0");
    if (!limit || limit <= 0) return;
    const field = el.closest(".field");
    if (!field) return;
    let counter = field.querySelector("[data-char-counter-for='" + CSS.escape(el.id || el.name || "") + "']");
    if (!counter) {
      counter = document.createElement("p");
      counter.className = "char-counter";
      counter.setAttribute("data-char-counter-for", el.id || el.name || "");
      counter.setAttribute("aria-live", "polite");
      field.appendChild(counter);
    }

    function update() {
      const len = (el.value || "").length;
      const diff = limit - len;
      counter.classList.remove("is-near-limit", "is-over-limit");
      if (diff < 0) {
        const over = Math.abs(diff);
        counter.textContent = over + " over limit (" + len + " / " + limit + ") â€” shorten before saving";
        counter.classList.add("is-over-limit");
      } else {
        counter.textContent = diff + " characters left (" + len + " / " + limit + ")";
        if (len / limit >= 0.8) {
          counter.classList.add("is-near-limit");
        }
      }
    }

    el.addEventListener("input", update);
    update();
  }

  document.querySelectorAll("[data-char-limit]").forEach(initCharCounter);

  // ===== Non-Locking Stepped Form =====
  document.querySelectorAll("[data-stepper-form]").forEach((form) => {
    const tabs = Array.from(form.querySelectorAll("[data-step-tab]"));
    const panels = Array.from(form.querySelectorAll("[data-step-panel]"));
    const summaryEl = form.querySelector("[data-step-summary]");
    if (!tabs.length || !panels.length) return;
    let current = 1;

    function buildSummary() {
      if (!summaryEl) return;
      summaryEl.textContent = "";
      const fields = [
        ["Name", "prof-name"],
        ["Email", "prof-email"],
        ["Phone", "prof-phone"],
        ["Location", "prof-location"],
        ["Salary expectation", "prof-salary"],
        ["Work status", "prof-status"],
        ["Key skills", "prof-skills"],
        ["GitHub", "prof-github"],
      ];
      fields.forEach(([label, id]) => {
        const input = document.getElementById(id);
        const val = input && "value" in input ? String(input.value || "").trim() : "";
        const wrap = document.createElement("div");
        const dt = document.createElement("dt");
        dt.textContent = label;
        const dd = document.createElement("dd");
        dd.textContent = val || "Not listed";
        wrap.append(dt, dd);
        summaryEl.appendChild(wrap);
      });
    }

    function showStep(stepNum) {
      current = Math.max(1, Math.min(panels.length, stepNum));
      tabs.forEach((tab) => {
        const active = Number(tab.getAttribute("data-step-tab")) === current;
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
      });
      panels.forEach((panel) => {
        const active = Number(panel.getAttribute("data-step-panel")) === current;
        panel.hidden = !active;
      });
      if (current === panels.length) buildSummary();
    }

    tabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        showStep(Number(tab.getAttribute("data-step-tab") || "1"));
      });
    });
    form.querySelectorAll("[data-step-next]").forEach((btn) => {
      btn.addEventListener("click", () => showStep(current + 1));
    });
    form.querySelectorAll("[data-step-prev]").forEach((btn) => {
      btn.addEventListener("click", () => showStep(current - 1));
    });
    showStep(1);
  });

  // ===== Shared Motion Helper (reuses existing CSS keyframes in style.css) =====
  function confirmPulse(el) {
    if (!(el instanceof HTMLElement)) return;
    el.classList.remove("is-confirmed");
    void el.offsetWidth;
    el.classList.add("is-confirmed");
    const done = () => el.classList.remove("is-confirmed");
    el.addEventListener("animationend", done, { once: true });
    window.setTimeout(done, 320);
  }

  function errorShake(el) {
    if (!(el instanceof HTMLElement)) return;
    el.classList.remove("is-error-shake");
    void el.offsetWidth;
    el.classList.add("is-error-shake");
    const done = () => el.classList.remove("is-error-shake");
    el.addEventListener("animationend", done, { once: true });
    window.setTimeout(done, 320);
  }

  function swapIcon(el, nextContent) {
    if (!(el instanceof HTMLElement)) return;
    el.classList.add("is-swapping");
    window.setTimeout(() => {
      if (typeof nextContent === "string") {
        el.textContent = nextContent;
      } else if (nextContent instanceof Node) {
        el.textContent = "";
        el.appendChild(nextContent);
      }
      el.classList.remove("is-swapping");
    }, 140);
  }

  window.__portalMotion = { confirm: confirmPulse, shake: errorShake, swapIcon: swapIcon };
})();

(function () {
  "use strict";

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  const URL_RE = /^https?:\/\/[^\s/$.?#].[^\s]*$/i;

  function fieldLabel(input) {
    if (!(input instanceof HTMLElement)) return "This field";
    const id = input.id;
    let label = id ? document.querySelector('label[for="' + CSS.escape(id) + '"]') : null;
    if (!label) {
      const wrap = input.closest(".field");
      if (wrap) label = wrap.querySelector("label");
    }
    if (!label) return "This field";
    const clone = label.cloneNode(true);
    clone.querySelectorAll(".field-flag, .field-changed-tag, .field-empty-tag").forEach((n) => n.remove());
    const text = (clone.textContent || "").replace(/\s+/g, " ").trim();
    return text || "This field";
  }

  function errorNodeFor(input) {
    const field = input.closest(".field");
    if (!field) return null;
    let el = field.querySelector('[data-field-error-for="' + CSS.escape(input.id || input.name || "") + '"]');
    if (!el && input.id) {
      el = document.getElementById(input.id + "-error");
    }
    return el instanceof HTMLElement ? el : null;
  }

  function setFieldError(input, message) {
    const field = input.closest(".field");
    if (!field) return;
    const key = input.id || input.name || "field";
    let el = errorNodeFor(input);
    if (!message) {
      if (field) field.classList.remove("is-invalid");
      input.removeAttribute("aria-invalid");
      if (el) {
        const described = (input.getAttribute("aria-describedby") || "")
          .split(/\s+/)
          .filter((id) => id && id !== el.id);
        if (described.length) input.setAttribute("aria-describedby", described.join(" "));
        else input.removeAttribute("aria-describedby");
        el.textContent = "";
        el.hidden = true;
      }
      return;
    }
    if (!el) {
      el = document.createElement("p");
      el.className = "field-error";
      el.setAttribute("role", "alert");
      el.id = key + "-error";
      el.setAttribute("data-field-error-for", key);
      field.appendChild(el);
    }
    el.textContent = message;
    el.hidden = false;
    field.classList.add("is-invalid");
    input.setAttribute("aria-invalid", "true");
    if (window.__portalMotion) window.__portalMotion.shake(input);
    const described = new Set(
      (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean)
    );
    described.add(el.id);
    input.setAttribute("aria-describedby", Array.from(described).join(" "));
  }

  function validateField(input) {
    if (!(input instanceof HTMLInputElement || input instanceof HTMLTextAreaElement || input instanceof HTMLSelectElement)) {
      return true;
    }
    if (input.disabled || input.readOnly || input.type === "hidden" || input.type === "file" || input.type === "checkbox") {
      return true;
    }
    const raw = (input.value || "").trim();
    const label = fieldLabel(input);

    if (input.required && !raw) {
      if (input.type === "email") {
        setFieldError(input, label + " is required â€” example: name@company.com.");
      } else {
        setFieldError(input, label + " is required â€” enter a value before submitting.");
      }
      return false;
    }

    if (!raw) {
      setFieldError(input, "");
      return true;
    }

    if (input.type === "email" && !EMAIL_RE.test(raw)) {
      setFieldError(input, label + " is incomplete â€” example: name@company.com.");
      return false;
    }

    if ((input.type === "url" || input.dataset.validate === "url") && !URL_RE.test(raw)) {
      setFieldError(input, label + " must start with https:// â€” example: https://example.com.");
      return false;
    }

    if (input.dataset.validate === "salary" && !/\d/.test(raw)) {
      setFieldError(input, label + " must include a number â€” example: USD 2000/month.");
      return false;
    }

    if (input.type === "number" || input.getAttribute("inputmode") === "numeric") {
      if (!/^-?\d+$/.test(raw)) {
        setFieldError(input, label + " must be a whole number â€” example: 3.");
        return false;
      }
      const num = Number(raw);
      const minAttr = input.getAttribute("min");
      const maxAttr = input.getAttribute("max");
      if (minAttr !== null && minAttr !== "" && num < Number(minAttr)) {
        const range = maxAttr ? "between " + minAttr + " and " + maxAttr : minAttr + " or higher";
        setFieldError(input, label + " must be " + range + ".");
        return false;
      }
      if (maxAttr !== null && maxAttr !== "" && num > Number(maxAttr)) {
        const range = minAttr ? "between " + minAttr + " and " + maxAttr : maxAttr + " or lower";
        setFieldError(input, label + " must be " + range + ".");
        return false;
      }
    }

    const minLen = Number(input.getAttribute("minlength") || "0");
    if (minLen > 0 && raw.length < minLen) {
      setFieldError(input, label + " must be at least " + minLen + " characters.");
      return false;
    }

    if (input.dataset.match) {
      const other = document.querySelector(input.dataset.match);
      if (other instanceof HTMLInputElement && input.value !== other.value) {
        setFieldError(input, label + " does not match â€” enter the exact same value in both fields.");
        return false;
      }
    }

    setFieldError(input, "");
    return true;
  }

  document.addEventListener(
    "blur",
    (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) {
        validateField(target);
      }
    },
    true
  );

  document.addEventListener("input", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) return;
    if (target.getAttribute("aria-invalid") === "true") {
      validateField(target);
    }
  });

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes < 1024) return bytes + " B";
    const kb = bytes / 1024;
    if (kb < 1024) return Math.round(kb) + " KB";
    return (kb / 1024).toFixed(1) + " MB";
  }

  function initDropzone(zone) {
    if (!(zone instanceof HTMLElement)) return;
    const inputId = zone.getAttribute("for") || zone.dataset.inputId || "";
    const input = inputId ? document.getElementById(inputId) : zone.closest(".field")?.querySelector('input[type="file"]');
    if (!(input instanceof HTMLInputElement)) return;

    const nameEl = zone.querySelector(".file-dropzone-name");
    const sizeEl = zone.querySelector(".file-dropzone-meta");
    const rawAccept = (zone.dataset.accept || input.getAttribute("accept") || "").toLowerCase();
    const allowedExts = rawAccept
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s.startsWith("."));
    const maxBytes = Number(zone.dataset.maxBytes || "0");
    const maxLabel = zone.dataset.maxLabel || (maxBytes > 0 ? formatBytes(maxBytes) : "");

    function resetPreview() {
      if (nameEl) {
        nameEl.textContent = "No file selected";
        nameEl.classList.remove("has-file");
      }
      if (sizeEl) sizeEl.textContent = "";
    }

    function applyFile(file) {
      if (!file) {
        resetPreview();
        setFieldError(input, "");
        return;
      }
      const lowerName = (file.name || "").toLowerCase();
      if (allowedExts.length && !allowedExts.some((ext) => lowerName.endsWith(ext))) {
        input.value = "";
        resetPreview();
        setFieldError(
          input,
          "Unsupported file format â€” allowed: " + allowedExts.join(", ") + (maxLabel ? ". Max size: " + maxLabel + "." : ".")
        );
        return;
      }
      if (maxBytes > 0 && file.size > maxBytes) {
        input.value = "";
        resetPreview();
        setFieldError(
          input,
          "File is too large (" + formatBytes(file.size) + ") â€” max size: " + maxLabel + "."
        );
        return;
      }
      setFieldError(input, "");
      if (nameEl) {
        nameEl.textContent = file.name;
        nameEl.classList.add("has-file");
      }
      if (sizeEl) {
        sizeEl.textContent = formatBytes(file.size);
      }
    }

    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      applyFile(file || null);
    });

    ["dragenter", "dragover"].forEach((evName) => {
      zone.addEventListener(evName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        zone.classList.add("is-dragover");
      });
    });

    ["dragleave", "dragend"].forEach((evName) => {
      zone.addEventListener(evName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        zone.classList.remove("is-dragover");
      });
    });

    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      event.stopPropagation();
      zone.classList.remove("is-dragover");
      const files = event.dataTransfer && event.dataTransfer.files;
      if (!files || !files.length) return;
      const file = files[0];
      try {
        const dt = new DataTransfer();
        dt.items.add(file);
        input.files = dt.files;
      } catch (err) {
        // Fallback if DataTransfer is unavailable
      }
      applyFile(file);
    });
  }

  document.querySelectorAll("[data-file-dropzone]").forEach(initDropzone);
  window.__portalForms = { validateField, setFieldError };
})();
