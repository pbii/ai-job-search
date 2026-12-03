(function () {
  "use strict";

  const SAMPLE_PROFILE = {
    identity: {
      name: "Budi Santoso",
      first_name: "Budi",
      last_name: "Santoso",
      email: "budi.santoso@example.org",
      phone: "+62-812-0000-1111",
      location: "Jakarta, Indonesia",
      city: "Jakarta",
      country: "Indonesia",
      linkedin: "https://www.linkedin.com/in/budi-santoso",
      github: "https://github.com/budisantoso",
      work_authorization: "WNI - Authorized without sponsorship",
      salary_expectation: "IDR 25,000,000 / bulan",
      availability: "2 weeks notice",
    },
    education: [
      {
        degree: "S1 Ilmu Komputer",
        period: "2016 - 2020",
        institution: "Universitas Indonesia",
      },
    ],
    experience: [
      {
        title: "Senior Backend Engineer",
        company: "PT Contoh Teknologi",
        period: "2022 - Sekarang",
      },
    ],
    skills: {
      all: ["Python", "FastAPI", "PostgreSQL", "Docker"],
    },
  };

  let activeTab = "workday";

  function switchTab(tabKey) {
    activeTab = tabKey;
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-tab") === tabKey);
    });
    document.querySelectorAll(".ats-panel").forEach((panel) => {
      panel.hidden = panel.getAttribute("data-ats") !== tabKey;
    });
  }

  function runSampleAutofill() {
    const mapper = globalThis.JobSearchFieldMapper;
    const panel = document.querySelector(`.ats-panel[data-ats="${activeTab}"]`);
    if (!mapper || !panel) return;
    const result = mapper.autofillContainer(panel, SAMPLE_PROFILE, {
      url: window.location.href,
      document: document,
    });
    const filledNames = result.filled.map((item) => `${item.label} -> ${item.value}`).join("\n");
    const unrecognizedNames = result.unrecognized.map((item) => `- ${item.label} (${item.reason})`).join("\n");
    document.getElementById("harness-summary").textContent =
      `ATS: ${result.atsLabel} (${result.ats})\n` +
      `Terisi (${result.filled.length}):\n${filledNames || "(tidak ada)"}\n\n` +
      `Tidak dikenal / dibiarkan kosong (${result.unrecognized.length}):\n${unrecognizedNames || "(tidak ada)"}`;
  }

  function resetAllForms() {
    document.querySelectorAll(".ats-form").forEach((form) => {
      form.reset();
    });
    document.querySelectorAll("[data-jobsearch-filled], [data-jobsearch-unrecognized]").forEach((el) => {
      el.removeAttribute("data-jobsearch-filled");
      el.removeAttribute("data-jobsearch-unrecognized");
    });
    document.getElementById("harness-summary").textContent = "Semua formulir direset.";
  }

  async function init() {
    if (globalThis.JobSearchBrowserDetect) {
      const info = await globalThis.JobSearchBrowserDetect.detectBrowser();
      document.getElementById("harness-browser").textContent =
        `${info.label}${info.version ? " " + info.version.split(".")[0] : ""} (${info.method})`;
    }

    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });

    document.querySelectorAll(".ats-form").forEach((form) => {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const ats = form.getAttribute("data-ats");
        const company = form.getAttribute("data-company");
        const role = form.getAttribute("data-role");
        const timestamp = new Date().toISOString();
        const logEl = document.getElementById("submit-log");
        logEl.textContent =
          `[${timestamp}] Submit manual oleh user pada ${ats}: ${role} — ${company}\n` +
          (logEl.textContent === "Belum ada submit manual." ? "" : logEl.textContent);
      });
    });

    document.getElementById("run-sample-autofill").addEventListener("click", runSampleAutofill);
    document.getElementById("reset-forms").addEventListener("click", resetAllForms);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
