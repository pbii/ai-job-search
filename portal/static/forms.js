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
    button.dataset.idleLabel = button.textContent.trim();
    button.textContent = button.dataset.busyLabel;
  }
});

window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  document.querySelectorAll('button[data-busy="1"]').forEach((button) => {
    button.removeAttribute("aria-disabled");
    button.removeAttribute("aria-busy");
    delete button.dataset.busy;
    if (button.dataset.idleLabel) {
      button.textContent = button.dataset.idleLabel;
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

  function readCollapsed() {
    try {
      return window.localStorage.getItem(STORAGE_KEY) === "1";
    } catch (error) {
      return false;
    }
  }

  function storeCollapsed(collapsed) {
    try {
      window.localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
    } catch (error) {
      // Storage can be unavailable (private mode); keep the in-memory state.
    }
  }

  let collapsed = readCollapsed();

  function setOpen(open) {
    document.body.classList.toggle("drawer-open", open);
    sidebar.classList.toggle("is-open", open);
    backdrop.hidden = !open;
    if (!desktop.matches) {
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute(
        "aria-label",
        open ? "Tutup navigasi" : "Buka navigasi"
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
      toggle.setAttribute("aria-label", "Buka navigasi");
      syncLinkTitles(false);
      return;
    }
    document.body.classList.toggle("sidebar-collapsed", collapsed);
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute(
      "aria-label",
      collapsed ? "Bentangkan navigasi" : "Ciutkan navigasi"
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
