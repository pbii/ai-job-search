(function () {
  "use strict";

  const ext = typeof browser !== "undefined" ? browser : chrome;
  const mapper = globalThis.JobSearchFieldMapper;
  if (!mapper) return;

  let lastAutofill = null;
  let listenerAttached = false;

  function currentPageUrl() {
    return window.location ? window.location.href : "";
  }

  function targetContainer() {
    const atsInfo = mapper.detectATS(currentPageUrl(), document);
    if (!atsInfo) return null;
    const selectorMap = {
      workday: "[data-ats='workday'], form[data-automation-id]",
      greenhouse: "[data-ats='greenhouse'], form#application_form",
      lever: "[data-ats='lever'], form.application-form",
      ashby: "[data-ats='ashby'], form[data-ashby-application-form]",
      google_forms: "[data-ats='google_forms'], form[action*='docs.google.com/forms']",
      linkedin_easy_apply: "[data-ats='linkedin_easy_apply'], .jobs-easy-apply-modal, form[data-easy-apply]",
    };
    const sel = selectorMap[atsInfo.ats];
    return (sel && document.querySelector(sel)) || document.querySelector("form") || document.body;
  }

  function buildSubmissionRecord(formEl) {
    const meta = mapper.extractJobMetadata(currentPageUrl(), formEl || document.body);
    const filledKeys = lastAutofill && Array.isArray(lastAutofill.filled)
      ? lastAutofill.filled.map((item) => item.label)
      : [];
    return {
      url: meta.url,
      company: meta.company,
      role: meta.role,
      ats: (lastAutofill && lastAutofill.ats) || (mapper.detectATS(currentPageUrl(), document) || {}).ats || "",
      date: new Date().toISOString().slice(0, 10),
      filled_summary: filledKeys,
    };
  }

  async function queueOrSendSubmission(record) {
    try {
      const response = await ext.runtime.sendMessage({
        type: "RECORD_SUBMISSION",
        payload: record,
      });
      if (response && response.ok) {
        return response;
      }
    } catch (_err) {
      // Fall back to storage.local queue if background worker is unavailable.
    }
    try {
      const stored = await ext.storage.local.get("pendingSubmissions");
      const queue = Array.isArray(stored.pendingSubmissions) ? stored.pendingSubmissions : [];
      queue.push(record);
      await ext.storage.local.set({ pendingSubmissions: queue });
    } catch (_err) {
      // Ignore storage failures when extension context is invalidated.
    }
    return { ok: false, queued: true };
  }

  function attachPassiveSubmitListener() {
    if (listenerAttached) return;
    listenerAttached = true;
    // Approve-first guard: observe only user-triggered form submissions; never trigger submit programmatically.
    document.addEventListener(
      "submit",
      function (event) {
        const formEl = event.target;
        const record = buildSubmissionRecord(formEl);
        if (record.url) {
          void queueOrSendSubmission(record);
        }
      },
      true
    );
  }

  attachPassiveSubmitListener();

  if (ext && ext.runtime && ext.runtime.onMessage) {
    ext.runtime.onMessage.addListener(function (message, _sender, sendResponse) {
      if (!message || typeof message.type !== "string") return false;

      if (message.type === "GET_PAGE_STATUS") {
        const url = currentPageUrl();
        const atsInfo = mapper.detectATS(url, document);
        const container = targetContainer();
        const meta = mapper.extractJobMetadata(url, container || document.body);
        sendResponse({
          supported: Boolean(atsInfo),
          ats: atsInfo ? atsInfo.ats : null,
          atsLabel: atsInfo ? atsInfo.label : "",
          url: url,
          company: meta.company,
          role: meta.role,
          lastAutofill: lastAutofill,
        });
        return false;
      }

      if (message.type === "AUTOFILL_PAGE") {
        const container = targetContainer();
        if (!container) {
          sendResponse({
            ok: false,
            error: "Formulir ATS yang didukung tidak ditemukan di halaman ini.",
          });
          return false;
        }
        const summary = mapper.autofillContainer(container, message.profile || {}, {
          url: currentPageUrl(),
          document: document,
        });
        const meta = mapper.extractJobMetadata(currentPageUrl(), container);
        lastAutofill = {
          ats: summary.ats,
          atsLabel: summary.atsLabel,
          url: meta.url,
          company: meta.company,
          role: meta.role,
          filled: summary.filled,
          unrecognized: summary.unrecognized,
          filledAt: new Date().toISOString(),
        };
        sendResponse({ ok: true, summary: lastAutofill });
        return false;
      }

      return false;
    });
  }
})();
