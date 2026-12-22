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
    button.addEventListener("click", async () => {
      const targetId = button.getAttribute("data-copy-target") || "";
      const target = document.getElementById(targetId);
      const status = document.getElementById("md-status");
      const label = button.querySelector("[data-copy-label]");
      if (!target) return;
      try {
        await copyText(target.innerText.trim());
        if (status) status.textContent = "Markdown copied to clipboard.";
        if (label) label.textContent = "Copied";
      } catch (error) {
        if (status) status.textContent = "Copy failed. Select the text and copy manually.";
      }
    });
  });
})();
