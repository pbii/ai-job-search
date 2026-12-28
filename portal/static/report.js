(() => {
  "use strict";

  const buttons = Array.from(document.querySelectorAll("[data-copy-target]"));
  if (!buttons.length) return;

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    if (!ok) throw new Error("copy failed");
  }

  buttons.forEach((button) => {
    let resetTimer = 0;
    const label = button.querySelector("[data-copy-label]");
    const defaultLabel = label ? label.textContent : "";

    button.addEventListener("click", async () => {
      const targetId = button.getAttribute("data-copy-target") || "";
      const target = document.getElementById(targetId);
      const status = document.getElementById("md-status");
      if (!target) return;
      const text = (target.textContent || "").trim();
      try {
        await copyText(text);
        if (status) status.textContent = "Markdown copied to clipboard.";
        button.classList.remove("is-confirmed", "is-error-shake");
        void button.offsetWidth;
        button.classList.add("is-confirmed");
        const iconSlot = button.querySelector("svg");
        let originalIcon = null;
        if (iconSlot) {
          originalIcon = iconSlot.cloneNode(true);
          iconSlot.classList.add("icon-swap", "is-swapping");
          const checkSvg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          checkSvg.setAttribute("viewBox", "0 0 24 24");
          checkSvg.setAttribute("fill", "none");
          checkSvg.setAttribute("stroke", "currentColor");
          checkSvg.setAttribute("stroke-width", "2");
          checkSvg.setAttribute("stroke-linecap", "round");
          checkSvg.setAttribute("stroke-linejoin", "round");
          checkSvg.setAttribute("aria-hidden", "true");
          checkSvg.classList.add("kpi-svg", "icon-swap");
          const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
          path.setAttribute("d", "m5 12.5 4.5 4.5L19 7.5");
          path.classList.add("confirm-check-path");
          checkSvg.appendChild(path);
          iconSlot.replaceWith(checkSvg);
        }
        if (label) {
          label.textContent = "Copied";
          if (resetTimer) window.clearTimeout(resetTimer);
          resetTimer = window.setTimeout(() => {
            label.textContent = defaultLabel;
            if (originalIcon) {
              const currentIcon = button.querySelector("svg");
              if (currentIcon) currentIcon.replaceWith(originalIcon);
            }
            button.classList.remove("is-confirmed");
            resetTimer = 0;
          }, 2000);
        }
      } catch (error) {
        if (status) status.textContent = "Copy failed. Try again.";
        button.classList.remove("is-confirmed", "is-error-shake");
        void button.offsetWidth;
        button.classList.add("is-error-shake");
      }
    });
  });
})();
