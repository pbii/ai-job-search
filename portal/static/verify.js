(() => {
  "use strict";

  const uploadInput = document.getElementById("upload");
  const fileLabel = document.getElementById("verify-file-name");
  const existingSelect = document.getElementById("existing");
  const DEFAULT_LABEL = "No file selected";

  if (uploadInput && fileLabel) {
    uploadInput.addEventListener("change", () => {
      const file = uploadInput.files && uploadInput.files[0];
      if (file && file.name) {
        fileLabel.textContent = file.name;
        fileLabel.classList.add("has-file");
        if (existingSelect) existingSelect.value = "";
        document.querySelectorAll("[data-verify-select]").forEach((btn) => {
          btn.classList.remove("is-active");
        });
      } else {
        fileLabel.textContent = DEFAULT_LABEL;
        fileLabel.classList.remove("has-file");
      }
    });
  }

  document.querySelectorAll("[data-verify-select]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const path = btn.getAttribute("data-verify-select") || "";
      if (existingSelect) {
        existingSelect.value = path;
        existingSelect.focus();
      }
      if (uploadInput && uploadInput.value) {
        uploadInput.value = "";
      }
      if (fileLabel) {
        fileLabel.textContent = DEFAULT_LABEL;
        fileLabel.classList.remove("has-file");
      }
      document.querySelectorAll("[data-verify-select]").forEach((other) => {
        other.classList.toggle("is-active", other === btn);
      });
    });
  });

  if (existingSelect) {
    existingSelect.addEventListener("change", () => {
      const current = existingSelect.value;
      document.querySelectorAll("[data-verify-select]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.getAttribute("data-verify-select") === current);
      });
    });
  }
})();
