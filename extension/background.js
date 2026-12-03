(function () {
  "use strict";

  const ext = typeof browser !== "undefined" ? browser : chrome;

  async function postSubmission(record) {
    const data = await ext.storage.local.get(["portalUrl", "apiToken"]);
    const portalUrl = String(data.portalUrl || "http://127.0.0.1:8000").replace(/\/+$/, "");
    const apiToken = String(data.apiToken || "").trim();
    if (!apiToken) {
      return { ok: false, error: "Token API belum diset di popup extension." };
    }

    const res = await fetch(`${portalUrl}/api/extension/submission`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${apiToken}`,
      },
      body: JSON.stringify(record),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      return { ok: false, error: body.detail || `HTTP ${res.status}` };
    }
    await ext.storage.local.set({
      lastRecordedSubmission: {
        company: body.company,
        role: body.role,
        date: body.date,
        channel: body.channel,
      },
    });
    return { ok: true, result: body };
  }

  if (ext && ext.runtime && ext.runtime.onMessage) {
    ext.runtime.onMessage.addListener(function (message, _sender, sendResponse) {
      if (!message || message.type !== "RECORD_SUBMISSION") {
        return false;
      }
      postSubmission(message.payload)
        .then(sendResponse)
        .catch((err) => sendResponse({ ok: false, error: String(err) }));
      return true;
    });
  }
})();
