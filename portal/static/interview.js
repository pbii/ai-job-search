(() => {
  "use strict";

  const tablist = document.querySelector("[data-interview-tablist]");
  if (tablist) {
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = tabs
      .map((tab) => {
        const id = tab.getAttribute("aria-controls");
        return id ? document.getElementById(id) : null;
      })
      .filter(Boolean);

    function activateTab(nextTab, focusTab = false) {
      const targetId = nextTab.getAttribute("aria-controls");
      tabs.forEach((tab) => {
        const isSelected = tab === nextTab;
        tab.setAttribute("aria-selected", isSelected ? "true" : "false");
        tab.setAttribute("tabindex", isSelected ? "0" : "-1");
        tab.classList.toggle("is-active", isSelected);
      });
      panels.forEach((panel) => {
        panel.hidden = panel.id !== targetId;
      });
      if (focusTab) nextTab.focus();
    }

    const initialTab =
      tabs.find((tab) => tab.getAttribute("aria-selected") === "true") || tabs[0];
    if (initialTab) activateTab(initialTab, false);

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => activateTab(tab, false));
      tab.addEventListener("keydown", (event) => {
        let nextIndex = -1;
        if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
        else if (event.key === "ArrowLeft")
          nextIndex = (index - 1 + tabs.length) % tabs.length;
        else if (event.key === "Home") nextIndex = 0;
        else if (event.key === "End") nextIndex = tabs.length - 1;
        if (nextIndex >= 0) {
          event.preventDefault();
          activateTab(tabs[nextIndex], true);
        }
      });
    });
  }

  const genDetails = document.getElementById("interview-gen-details");
  const appSelect = document.getElementById("application");
  const stageInput = document.getElementById("stage");
  const dateInput = document.getElementById("date");
  const formatInput = document.getElementById("format");
  const interviewersInput = document.getElementById("interviewers");

  function openGeneratorWithData(btn) {
    if (!genDetails) return;
    const appIndex = btn.getAttribute("data-app-index");
    if (appSelect && appIndex !== null && appIndex !== "") {
      appSelect.value = appIndex;
    }
    const stageVal = btn.getAttribute("data-stage");
    const dateVal = btn.getAttribute("data-date");
    const formatVal = btn.getAttribute("data-format");
    const interviewersVal = btn.getAttribute("data-interviewers");

    if (stageInput && stageVal !== null) stageInput.value = stageVal;
    if (dateInput && dateVal !== null) dateInput.value = dateVal;
    if (formatInput && formatVal !== null) formatInput.value = formatVal;
    if (interviewersInput && interviewersVal !== null) {
      interviewersInput.value = interviewersVal;
    }

    genDetails.open = true;
    genDetails.scrollIntoView({ behavior: "smooth", block: "start" });
    window.setTimeout(() => {
      if (stageInput && !stageInput.value) stageInput.focus({ preventScroll: true });
      else if (dateInput) dateInput.focus({ preventScroll: true });
    }, 180);
  }

  document.querySelectorAll("[data-interview-fill]").forEach((btn) => {
    btn.addEventListener("click", () => openGeneratorWithData(btn));
  });

  document.querySelectorAll("[data-interview-gen-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!genDetails) return;
      genDetails.open = true;
      genDetails.scrollIntoView({ behavior: "smooth", block: "start" });
      window.setTimeout(() => {
        if (appSelect) appSelect.focus({ preventScroll: true });
      }, 180);
    });
  });

  const noteForm = document.querySelector("[data-interview-note-form]");
  if (noteForm) {
    const noteInput = noteForm.querySelector("textarea[name='notes']");
    const statusEl = noteForm.querySelector("[data-note-status]");
    const csrfInput = noteForm.querySelector('input[name="csrf_token"]');
    const noteUrl = noteForm.getAttribute("data-note-url");
    let noteTimer = null;
    let savedValue = noteInput ? noteInput.value : "";
    let saving = false;

    function setNoteStatus(text, isError = false) {
      if (!statusEl) return;
      statusEl.textContent = text;
      statusEl.classList.toggle("is-error", isError);
    }

    async function saveNotes() {
      if (!noteInput || !noteUrl || saving) return;
      saving = true;
      setNoteStatus("Saving…");
      try {
        const response = await fetch(noteUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfInput ? csrfInput.value : "",
          },
          body: JSON.stringify({ notes: noteInput.value }),
        });
        if (!response.ok) throw new Error("save failed");
        savedValue = noteInput.value;
        setNoteStatus("Auto-saved");
      } catch (error) {
        setNoteStatus("Save failed. Try again.", true);
      } finally {
        saving = false;
        if (noteInput.value !== savedValue) {
          window.setTimeout(saveNotes, 150);
        }
      }
    }

    if (noteInput) {
      noteInput.addEventListener("input", () => {
        setNoteStatus("Unsaved changes");
        window.clearTimeout(noteTimer);
        noteTimer = window.setTimeout(saveNotes, 700);
      });
    }

    noteForm.addEventListener("submit", (event) => {
      if (!noteUrl) return;
      event.preventDefault();
      window.clearTimeout(noteTimer);
      saveNotes();
    });
  }
})();
