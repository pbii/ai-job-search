(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.JobSearchFieldMapper = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const ATS_SPECS = [
    {
      ats: "workday",
      label: "Workday",
      priority: 1,
      hostRe: /(^|\.)myworkdayjobs\.com$|(^|\.)workday\.com$/i,
      selector: "[data-ats='workday'], form[data-automation-id], [data-automation-id='applyManually']",
    },
    {
      ats: "greenhouse",
      label: "Greenhouse",
      priority: 2,
      hostRe: /^(boards|job-boards)\.greenhouse\.io$/i,
      selector: "[data-ats='greenhouse'], form#application_form[action*='greenhouse']",
    },
    {
      ats: "lever",
      label: "Lever",
      priority: 3,
      hostRe: /^jobs\.lever\.co$/i,
      selector: "[data-ats='lever'], form.application-form, input[name^='cards[']",
    },
    {
      ats: "ashby",
      label: "Ashby",
      priority: 4,
      hostRe: /^jobs\.ashbyhq\.com$/i,
      selector: "[data-ats='ashby'], form[data-ashby-application-form], input[name^='_systemfield_']",
    },
    {
      ats: "google_forms",
      label: "Google Forms",
      priority: 5,
      hostRe: /^docs\.google\.com$/i,
      pathRe: /^\/forms\//i,
      selector: "[data-ats='google_forms'], form[action*='docs.google.com/forms']",
    },
    {
      ats: "linkedin_easy_apply",
      label: "LinkedIn Easy Apply",
      priority: 6,
      hostRe: /(^|\.)linkedin\.com$/i,
      pathRe: /^\/jobs\//i,
      selector: "[data-ats='linkedin_easy_apply'], .jobs-easy-apply-modal, form[data-easy-apply]",
    },
  ];

  const SKIP_INPUT_TYPES = new Set([
    "hidden",
    "submit",
    "button",
    "reset",
    "image",
    "file",
    "password",
  ]);

  const FIELD_RULES = [
    {
      key: "first_name",
      label: "Nama depan",
      re: /\b(first[\s_-]?name|given[\s_-]?name|fname|nama\s*depan)\b/i,
      value: (p) => p.identity && p.identity.first_name,
    },
    {
      key: "last_name",
      label: "Nama belakang",
      re: /\b(last[\s_-]?name|family[\s_-]?name|surname|lname|nama\s*belakang)\b/i,
      value: (p) => p.identity && p.identity.last_name,
    },
    {
      key: "name",
      label: "Nama lengkap",
      re: /\b(full[\s_-]?name|candidate[\s_-]?name|your\s*name|nama\s*lengkap)\b|^name$|_systemfield_name/i,
      value: (p) => p.identity && p.identity.name,
    },
    {
      key: "email",
      label: "Email",
      re: /\b(e[-_\s]?mail|alamat\s*email)\b|_systemfield_email/i,
      value: (p) => p.identity && p.identity.email,
    },
    {
      key: "phone",
      label: "Nomor telepon",
      re: /\b(phone|telephone|mobile|cell|no\.?\s*hp|telepon)\b|_systemfield_phone/i,
      value: (p) => p.identity && p.identity.phone,
    },
    {
      key: "linkedin",
      label: "Profil LinkedIn",
      re: /\b(linkedin|urls\[linkedin\])\b/i,
      value: (p) => p.identity && p.identity.linkedin,
    },
    {
      key: "github",
      label: "Profil GitHub",
      re: /\b(github|urls\[github\])\b/i,
      value: (p) => p.identity && p.identity.github,
    },
    {
      key: "website",
      label: "Portofolio / Website",
      re: /\b(website|portfolio|personal\s*site|urls\[portfolio\])\b/i,
      value: (p) =>
        p.identity &&
        (p.identity.website || p.identity.portfolio || p.identity.github || p.identity.linkedin),
    },
    {
      key: "city",
      label: "Kota",
      re: /\b(city|kota)\b/i,
      value: (p) => p.identity && (p.identity.city || p.identity.location),
    },
    {
      key: "country",
      label: "Negara",
      re: /\b(country|negara)\b/i,
      value: (p) => p.identity && p.identity.country,
    },
    {
      key: "location",
      label: "Lokasi",
      re: /\b(location|current[\s_-]?location|address|domisili)\b/i,
      value: (p) => p.identity && p.identity.location,
    },
    {
      key: "work_authorization",
      label: "Izin kerja",
      re: /\b(work\s*authori[sz]ation|authori[sz]ed\s*to\s*work|visa\s*sponsorship|require\s*sponsorship|izin\s*kerja)\b/i,
      value: (p) => p.identity && p.identity.work_authorization,
    },
    {
      key: "salary_expectation",
      label: "Ekspektasi gaji",
      re: /\b(salary\s*expectation|expected\s*salary|desired\s*salary|compensation\s*expectation|ekspektasi\s*gaji)\b/i,
      value: (p) => p.identity && p.identity.salary_expectation,
    },
    {
      key: "availability",
      label: "Ketersediaan / Notice period",
      re: /\b(availability|notice\s*period|start\s*date|earliest\s*start|ketersediaan|kapan\s*mulai)\b/i,
      value: (p) => p.identity && p.identity.availability,
    },
    {
      key: "current_company",
      label: "Perusahaan saat ini",
      re: /\b(current[\s_-]?company|most[\s_-]?recent[\s_-]?company|current[\s_-]?employer)\b/i,
      value: (p) =>
        Array.isArray(p.experience) && p.experience[0] ? p.experience[0].company : "",
    },
    {
      key: "current_title",
      label: "Jabatan saat ini",
      re: /\b(current[\s_-]?title|current[\s_-]?role|job[\s_-]?title)\b/i,
      value: (p) =>
        Array.isArray(p.experience) && p.experience[0] ? p.experience[0].title : "",
    },
    {
      key: "school",
      label: "Institusi pendidikan",
      re: /\b(school|university|institution|alma\s*mater|universitas)\b/i,
      value: (p) =>
        Array.isArray(p.education) && p.education[0] ? p.education[0].institution : "",
    },
    {
      key: "degree",
      label: "Gelar / Pendidikan",
      re: /\b(degree|education\s*level|gelar)\b/i,
      value: (p) =>
        Array.isArray(p.education) && p.education[0] ? p.education[0].degree : "",
    },
    {
      key: "skills",
      label: "Keahlian teknis",
      re: /\b(skills|technical\s*skills|key\s*skills|keahlian)\b/i,
      value: (p) =>
        p.skills && Array.isArray(p.skills.all) && p.skills.all.length
          ? p.skills.all.join(", ")
          : "",
    },
  ];

  function detectATS(url, doc) {
    let parsedHost = "";
    let parsedPath = "";
    try {
      const parsed = new URL(String(url || "http://127.0.0.1/"));
      parsedHost = parsed.hostname || "";
      parsedPath = parsed.pathname || "";
    } catch (_err) {
      parsedHost = "";
      parsedPath = "";
    }

    for (const spec of ATS_SPECS) {
      if (spec.hostRe && spec.hostRe.test(parsedHost)) {
        if (!spec.pathRe || spec.pathRe.test(parsedPath)) {
          return { ats: spec.ats, label: spec.label, priority: spec.priority };
        }
      }
      if (doc && typeof doc.querySelector === "function" && doc.querySelector(spec.selector)) {
        return { ats: spec.ats, label: spec.label, priority: spec.priority };
      }
    }
    return null;
  }

  function normalizeText(value) {
    return String(value || "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function findFieldLabel(el, container) {
    if (!el) return "";
    const parts = [];
    const doc = el.ownerDocument || (container && container.ownerDocument) || null;
    if (el.id && doc && typeof doc.querySelector === "function") {
      try {
        const linked = doc.querySelector(`label[for="${el.id.replace(/"/g, '\\"')}"]`);
        if (linked && linked.textContent) parts.push(linked.textContent);
      } catch (_err) {
        // Ignore unusual IDs.
      }
    }
    if (typeof el.closest === "function") {
      const parentLabel = el.closest("label");
      if (parentLabel && parentLabel.textContent) {
        parts.push(parentLabel.textContent);
      }
      const gformContainer = el.closest("[role='listitem'], .Qr7Oae, .field");
      if (gformContainer && typeof gformContainer.querySelector === "function") {
        const heading = gformContainer.querySelector(".M7eMe, label, .fb-dash-form-element__label");
        if (heading && heading.textContent) parts.push(heading.textContent);
      }
    }
    if (el.getAttribute) {
      const aria = el.getAttribute("aria-label");
      if (aria) parts.push(aria);
      const placeholder = el.getAttribute("placeholder");
      if (placeholder) parts.push(placeholder);
      const autoId = el.getAttribute("data-automation-id");
      if (autoId) parts.push(autoId);
      const nameAttr = el.getAttribute("name");
      if (nameAttr) parts.push(nameAttr);
      const idAttr = el.getAttribute("id");
      if (idAttr) parts.push(idAttr);
    }
    const unique = [];
    for (const item of parts) {
      const clean = normalizeText(item);
      if (clean && !unique.includes(clean)) unique.push(clean);
    }
    return unique[0] || "";
  }

  function buildSearchHaystack(el, label) {
    const tokens = [label];
    if (el && el.getAttribute) {
      for (const attr of ["name", "id", "placeholder", "aria-label", "data-automation-id", "autocomplete"]) {
        const val = el.getAttribute(attr);
        if (val) tokens.push(val);
      }
    }
    return normalizeText(tokens.join(" "));
  }

  function resolveFieldMatch(haystack, profile) {
    const safeProfile = profile || {};
    for (const rule of FIELD_RULES) {
      if (!rule.re.test(haystack)) continue;
      const raw = rule.value(safeProfile);
      const text = raw == null ? "" : String(raw).trim();
      if (!text) {
        return {
          matched: false,
          key: rule.key,
          reason: "profile_field_empty",
        };
      }
      return {
        matched: true,
        key: rule.key,
        ruleLabel: rule.label,
        value: text,
      };
    }
    return {
      matched: false,
      key: "",
      reason: "unrecognized",
    };
  }

  function applyValueToElement(el, value, doc) {
    const tag = String(el.tagName || "").toUpperCase();
    if (tag === "SELECT") {
      const wanted = normalizeText(value).toLowerCase();
      const options = Array.from(el.options || []);
      const found = options.find((opt) => {
        const optVal = normalizeText(opt.value).toLowerCase();
        const optText = normalizeText(opt.textContent || opt.label).toLowerCase();
        return optVal === wanted || optText === wanted || (wanted && optText.includes(wanted));
      });
      if (!found) {
        return false;
      }
      el.value = found.value;
    } else {
      el.value = value;
    }

    if (doc && typeof doc.defaultView !== "undefined" && typeof Event === "function") {
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
    return true;
  }

  function autofillContainer(container, profile, options) {
    const opts = options || {};
    const url = opts.url || "";
    const doc = (container && container.ownerDocument) || opts.document || null;
    const atsInfo = detectATS(url, container) || detectATS(url, doc);
    const controls = container && typeof container.querySelectorAll === "function"
      ? Array.from(container.querySelectorAll("input, textarea, select"))
      : [];

    const filled = [];
    const unrecognized = [];

    for (const el of controls) {
      const tag = String(el.tagName || "").toUpperCase();
      const type = String((el.getAttribute && el.getAttribute("type")) || "").toLowerCase();
      if (tag === "INPUT" && SKIP_INPUT_TYPES.has(type)) {
        continue;
      }
      if (type === "checkbox" || type === "radio") {
        // Explicit consent/unknown choice controls are left for manual user action.
        continue;
      }
      if (el.disabled || (el.hasAttribute && el.hasAttribute("readonly"))) {
        continue;
      }

      const label = findFieldLabel(el, container) || "Unknown field";
      const haystack = buildSearchHaystack(el, label);
      const resolved = resolveFieldMatch(haystack, profile);

      if (!resolved.matched) {
        if (el.removeAttribute) el.removeAttribute("data-jobsearch-filled");
        if (el.setAttribute) el.setAttribute("data-jobsearch-unrecognized", "true");
        unrecognized.push({
          label: label,
          key: resolved.key || "",
          reason: resolved.reason,
        });
        continue;
      }

      const applied = applyValueToElement(el, resolved.value, doc);
      if (!applied) {
        if (el.removeAttribute) el.removeAttribute("data-jobsearch-filled");
        if (el.setAttribute) el.setAttribute("data-jobsearch-unrecognized", "true");
        unrecognized.push({
          label: label,
          key: resolved.key,
          reason: "option_not_matched",
        });
        continue;
      }

      if (el.removeAttribute) el.removeAttribute("data-jobsearch-unrecognized");
      if (el.setAttribute) el.setAttribute("data-jobsearch-filled", resolved.key);
      filled.push({
        key: resolved.key,
        label: label,
        value: resolved.value,
      });
    }

    return {
      ats: atsInfo ? atsInfo.ats : "generic",
      atsLabel: atsInfo ? atsInfo.label : "ATS Form",
      filled: filled,
      unrecognized: unrecognized,
    };
  }

  function extractJobMetadata(url, container) {
    let company = "";
    let role = "";
    if (container && container.getAttribute) {
      company = normalizeText(container.getAttribute("data-company") || "");
      role = normalizeText(container.getAttribute("data-role") || "");
    }
    const doc = (container && container.ownerDocument) || (typeof document !== "undefined" ? document : null);
    if (doc) {
      if (!company) {
        const companyEl = doc.querySelector("[data-company], .company-name");
        if (companyEl) {
          company = normalizeText(
            (companyEl.getAttribute && companyEl.getAttribute("data-company")) || companyEl.textContent
          );
        }
      }
      if (!role) {
        const roleEl = doc.querySelector("[data-role], h2.role-title, h1");
        if (roleEl) {
          role = normalizeText(
            (roleEl.getAttribute && roleEl.getAttribute("data-role")) || roleEl.textContent
          );
        }
      }
    }
    return {
      url: String(url || ""),
      company: company,
      role: role,
    };
  }

  return {
    ATS_SPECS: ATS_SPECS,
    FIELD_RULES: FIELD_RULES,
    detectATS: detectATS,
    resolveFieldMatch: resolveFieldMatch,
    autofillContainer: autofillContainer,
    extractJobMetadata: extractJobMetadata,
  };
});
