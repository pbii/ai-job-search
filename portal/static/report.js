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
        if (label) {
          label.textContent = "Copied";
          if (resetTimer) window.clearTimeout(resetTimer);
          resetTimer = window.setTimeout(() => {
            label.textContent = defaultLabel;
            resetTimer = 0;
          }, 2000);
        }
      } catch (error) {
        if (status) status.textContent = "Copy failed. Try again.";
      }
    });
  });
})();
