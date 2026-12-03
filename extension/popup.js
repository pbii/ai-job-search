(function () {
  "use strict";

  const ext = typeof browser !== "undefined" ? browser : chrome;
  const DEFAULT_PORTAL_URL = "http://127.0.0.1:8000";

  const els = {
    browserBadge: document.getElementById("browser-badge"),
    authStatus: document.getElementById("auth-status"),
    portalUrl: document.getElementById("portal-url"),
    apiToken: document.getElementById("api-token"),
    syncBtn: document.getElementById("sync-btn"),
    logoutBtn: document.getElementById("logout-btn"),
    profileSummary: document.getElementById("profile-summary"),
    atsBadge: document.getElementById("ats-badge"),
    pageMeta: document.getElementById("page-meta"),
    fillBtn: document.getElementById("fill-btn"),
    summaryCard: document.getElementById("summary-card"),
    summaryCounts: document.getElementById("summary-counts"),
    filledCount: document.getElementById("filled-count"),
    filledList: document.getElementById("filled-list"),
    unrecognizedCount: document.getElementById("unrecognized-count"),
    unrecognizedList: document.getElementById("unrecognized-list"),
    pendingCard: document.getElementById("pending-card"),
    pendingNote: document.getElementById("pending-note"),
    flushBtn: document.getElementById("flush-btn"),
    statusMsg: document.getElementById("status-msg"),
  };

  let cachedProfile = null;

  function setStatus(text) {
    els.statusMsg.textContent = text || "";
  }

  function renderProfileState(profile) {
    cachedProfile = profile || null;
    if (!profile || !profile.identity) {
      els.authStatus.textContent = "Belum sinkron";
      els.authStatus.classList.remove("pill--ok");
      els.profileSummary.textContent = "Profil belum disinkronkan atau masih template kosong.";
      return;
    }
    const name = profile.identity.name || profile.identity.email || "Kandidat";
    const fieldCount = Object.keys(profile.identity).length;
    els.authStatus.textContent = "Tersambung";
    els.authStatus.classList.add("pill--ok");
    els.profileSummary.textContent = `Profil aktif: ${name} (${fieldCount} field identitas).`;
  }

  function renderSummary(summary) {
    if (!summary) {
      els.summaryCard.hidden = true;
      return;
    }
    els.summaryCard.hidden = false;
    const filled = Array.isArray(summary.filled) ? summary.filled : [];
    const unrecognized = Array.isArray(summary.unrecognized) ? summary.unrecognized : [];
    els.summaryCounts.textContent =
      `ATS: ${summary.atsLabel || summary.ats}. Periksa kembali lalu klik Submit sendiri di halaman.`;
    els.filledCount.textContent = String(filled.length);
    els.unrecognizedCount.textContent = String(unrecognized.length);

    els.filledList.replaceChildren();
    for (const item of filled) {
      const li = document.createElement("li");
      li.textContent = `${item.label}: ${item.value}`;
      els.filledList.appendChild(li);
    }

    els.unrecognizedList.replaceChildren();
    for (const item of unrecognized) {
      const li = document.createElement("li");
      li.textContent = item.label;
      els.unrecognizedList.appendChild(li);
    }
  }

  async function activeTab() {
    const tabs = await ext.tabs.query({ active: true, currentWindow: true });
    return tabs && tabs[0] ? tabs[0] : null;
  }

  async function refreshPending() {
    const stored = await ext.storage.local.get("pendingSubmissions");
    const queue = Array.isArray(stored.pendingSubmissions) ? stored.pendingSubmissions : [];
    if (!queue.length) {
      els.pendingCard.hidden = true;
      return;
    }
    els.pendingCard.hidden = false;
    els.pendingNote.textContent = `${queue.length} catatan submit manual menunggu dikirim ke tracker.`;
  }

  async function flushPendingSubmissions() {
    const stored = await ext.storage.local.get(["portalUrl", "apiToken", "pendingSubmissions"]);
    const queue = Array.isArray(stored.pendingSubmissions) ? stored.pendingSubmissions : [];
    const portalUrl = String(stored.portalUrl || DEFAULT_PORTAL_URL).replace(/\/+$/, "");
    const token = String(stored.apiToken || "").trim();
    if (!queue.length || !token) return;

    const remaining = [];
    let sent = 0;
    for (const item of queue) {
      try {
        const res = await fetch(`${portalUrl}/api/extension/submission`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify(item),
        });
        if (res.ok) {
          sent += 1;
        } else {
          remaining.push(item);
        }
      } catch (_err) {
        remaining.push(item);
      }
    }
    await ext.storage.local.set({ pendingSubmissions: remaining });
    await refreshPending();
    if (sent > 0) {
      setStatus(`${sent} catatan lamaran berhasil dicatat ke portal.`);
    } else {
      setStatus("Gagal mengirim antrean catatan ke portal.");
    }
  }

  async function syncProfile() {
    const portalUrl = String(els.portalUrl.value || DEFAULT_PORTAL_URL).trim().replace(/\/+$/, "");
    const token = String(els.apiToken.value || "").trim();
    if (!token) {
      setStatus("Masukkan token API dari Settings portal terlebih dahulu.");
      return;
    }
    setStatus("Menyinkronkan profil…");
    try {
      const res = await fetch(`${portalUrl}/api/profile`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setStatus(data.detail || `Gagal sinkron (${res.status})`);
        return;
      }
      await ext.storage.local.set({
        portalUrl: portalUrl,
        apiToken: token,
        profile: data,
      });
      renderProfileState(data);
      setStatus("Profil berhasil disinkronkan.");
      await refreshActiveTab();
    } catch (err) {
      setStatus(`Tidak bisa menghubungi portal: ${err.message || err}`);
    }
  }

  async function logout() {
    await ext.storage.local.remove(["apiToken", "profile"]);
    els.apiToken.value = "";
    renderProfileState(null);
    els.fillBtn.disabled = true;
    setStatus("Token & profil lokal dihapus.");
  }

  async function refreshActiveTab() {
    const tab = await activeTab();
    if (!tab || !tab.id) {
      els.atsBadge.textContent = "Tidak ada tab";
      els.fillBtn.disabled = true;
      return;
    }
    try {
      const status = await ext.tabs.sendMessage(tab.id, { type: "GET_PAGE_STATUS" });
      if (status && status.supported) {
        els.atsBadge.textContent = status.atsLabel || status.ats;
        els.atsBadge.classList.add("pill--ok");
        const metaParts = [status.company, status.role].filter(Boolean);
        els.pageMeta.textContent = metaParts.length
          ? `Lowongan terdeteksi: ${metaParts.join(" — ")}`
          : `Formulir ${status.atsLabel || status.ats} siap diisi.`;
        els.fillBtn.disabled = !cachedProfile;
        if (status.lastAutofill) {
          renderSummary(status.lastAutofill);
        }
      } else {
        els.atsBadge.textContent = "Bukan ATS";
        els.atsBadge.classList.remove("pill--ok");
        els.fillBtn.disabled = true;
      }
    } catch (_err) {
      els.atsBadge.textContent = "Tidak aktif di halaman ini";
      els.atsBadge.classList.remove("pill--ok");
      els.fillBtn.disabled = true;
    }
  }

  async function autofillCurrentTab() {
    if (!cachedProfile) {
      setStatus("Sinkronkan profil terlebih dahulu.");
      return;
    }
    const tab = await activeTab();
    if (!tab || !tab.id) return;
    setStatus("Mengisi field yang dikenali…");
    try {
      const response = await ext.tabs.sendMessage(tab.id, {
        type: "AUTOFILL_PAGE",
        profile: cachedProfile,
      });
      if (!response || !response.ok) {
        setStatus((response && response.error) || "Gagal mengisi formulir.");
        return;
      }
      renderSummary(response.summary);
      setStatus(
        `Selesai mengisi ${response.summary.filled.length} field. Tinjau ulang & tekan Submit sendiri.`
      );
    } catch (err) {
      setStatus(`Tidak bisa mengisi tab: ${err.message || err}`);
    }
  }

  async function init() {
    if (globalThis.JobSearchBrowserDetect) {
      const browserInfo = await globalThis.JobSearchBrowserDetect.detectBrowser();
      els.browserBadge.textContent = browserInfo.version
        ? `${browserInfo.label} ${browserInfo.version.split(".")[0]}`
        : browserInfo.label;
    }

    const stored = await ext.storage.local.get(["portalUrl", "apiToken", "profile"]);
    if (stored.portalUrl) els.portalUrl.value = stored.portalUrl;
    if (stored.apiToken) els.apiToken.value = stored.apiToken;
    renderProfileState(stored.profile || null);

    await refreshPending();
    await refreshActiveTab();

    els.syncBtn.addEventListener("click", syncProfile);
    els.logoutBtn.addEventListener("click", logout);
    els.fillBtn.addEventListener("click", autofillCurrentTab);
    els.flushBtn.addEventListener("click", flushPendingSubmissions);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
