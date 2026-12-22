(() => {
  "use strict";

  const fileInput = document.getElementById("html-file");
  const fileLabel = document.getElementById("html-file-name");
  if (!fileInput || !fileLabel) return;

  const DEFAULT_LABEL = "No file selected";

  fileInput.addEventListener("change", () => {
    const file = fileInput.files && fileInput.files[0];
    if (file && file.name) {
      fileLabel.textContent = file.name;
      fileLabel.classList.add("has-file");
    } else {
      fileLabel.textContent = DEFAULT_LABEL;
      fileLabel.classList.remove("has-file");
    }
  });
})();
