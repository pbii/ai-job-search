(() => {
  "use strict";

  const buttons = Array.from(document.querySelectorAll("[data-period-btn]"));
  const kpiRoot = document.getElementById("overview-kpi");
  const funnelRoot = document.getElementById("pipeline-funnel");
  if (!buttons.length || !kpiRoot) return;

  const PERIOD_LABELS = {
    "7d": "Last 7 days",
    "30d": "Last 30 days",
    all: "All time",
  };

  function setCount(name, rawValue) {
    const el = kpiRoot.querySelector(`[data-count="${name}"]`);
    if (!el) return;
    const val = Number.parseInt(rawValue || "0", 10) || 0;
    el.textContent = String(val);
    el.classList.toggle("stat-value--zero", val === 0);
  }

  function applyPeriod(period) {
    const safePeriod = period === "7d" || period === "30d" ? period : "all";

    buttons.forEach((btn) => {
      const active = btn.dataset.periodBtn === safePeriod;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    const getKpi = (key) => kpiRoot.getAttribute(`data-kpi-${safePeriod}-${key}`) || "0";

    const newVal = getKpi("new");
    const ranked = getKpi("ranked");
    const shortlisted = getKpi("shortlisted");
    const drafted = getKpi("drafted");
    const approved = getKpi("approved");
    const activeApps = getKpi("active");
    const applied = getKpi("applied");
    const interview = getKpi("interview");
    const outcomes = getKpi("outcomes");
    const rate = kpiRoot.getAttribute(`data-kpi-${safePeriod}-rate`);
    const sent = Number.parseInt(getKpi("sent"), 10) || 0;

    setCount("new", newVal);
    setCount("drafted", drafted);
    setCount("active_applications", activeApps);
    setCount("positive_outcomes", outcomes);

    const metaNew = kpiRoot.querySelector('[data-meta="new"]');
    if (metaNew) metaNew.textContent = `${ranked} ranked · ${shortlisted} shortlisted`;
    const metaDrafted = kpiRoot.querySelector('[data-meta="drafted"]');
    if (metaDrafted) metaDrafted.textContent = `${approved} approved`;
    const metaActive = kpiRoot.querySelector('[data-meta="active_applications"]');
    if (metaActive) metaActive.textContent = `${applied} sent · ${interview} interview`;

    const draftPill = kpiRoot.querySelector('[data-pill="drafted"]');
    if (draftPill) {
      draftPill.hidden = (Number.parseInt(drafted, 10) || 0) <= 0;
    }

    const rateEl = kpiRoot.querySelector('[data-rate="response"]');
    if (rateEl) {
      if (sent > 0 && rate !== null && rate !== "") {
        rateEl.textContent = `${rate}% response`;
        rateEl.hidden = false;
      } else {
        rateEl.hidden = true;
      }
    }

    if (funnelRoot) {
      const labelEl = funnelRoot.querySelector("[data-funnel-period-label]");
      if (labelEl) labelEl.textContent = PERIOD_LABELS[safePeriod];

      ["scraped", "ranked", "applied", "interviews"].forEach((stage) => {
        const count = funnelRoot.getAttribute(`data-funnel-${safePeriod}-${stage}`) || "0";
        const pct = Number.parseInt(
          funnelRoot.getAttribute(`data-funnel-${safePeriod}-${stage}-pct`) || "0",
          10
        ) || 0;
        const valEl = funnelRoot.querySelector(`[data-funnel-val="${stage}"]`);
        const barEl = funnelRoot.querySelector(`[data-funnel-bar="${stage}"]`);
        if (valEl) {
          valEl.textContent = stage === "scraped" ? count : `${count} (${pct}%)`;
        }
        if (barEl) {
          barEl.value = Math.max(0, Math.min(100, pct));
        }
      });
    }
  }

  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      applyPeriod(btn.dataset.periodBtn || "all");
    });
  });
})();
