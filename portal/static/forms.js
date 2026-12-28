document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
    event.preventDefault();
  }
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

  promoteAlerts();
  window.__portalToast = { show: showToast };
})();
