(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.JobSearchBrowserDetect = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  function classifyBrand(rawName) {
    const lower = String(rawName || "").toLowerCase();
    if (!lower) return "";
    if (lower.includes("firefox")) return "firefox";
    if (lower.includes("edge") || lower.includes("edg")) return "edge";
    if (lower.includes("brave")) return "brave";
    if (lower.includes("opera") || lower.includes("opr")) return "opera";
    if (lower.includes("chrome")) return "chrome";
    if (lower.includes("chromium")) return "chromium";
    if (lower.includes("safari")) return "safari";
    return "";
  }

  function detectFromUserAgentData(userAgentData) {
    if (!userAgentData || !Array.isArray(userAgentData.brands)) {
      return null;
    }
    const meaningful = userAgentData.brands.filter(
      (entry) => entry && entry.brand && !/not.?a.?brand/i.test(entry.brand)
    );
    const priorityOrder = ["edge", "brave", "opera", "chrome", "chromium", "firefox"];
    for (const target of priorityOrder) {
      const match = meaningful.find((entry) => classifyBrand(entry.brand) === target);
      if (match) {
        return {
          browser: target,
          label: match.brand,
          version: String(match.version || ""),
          engine: target === "firefox" ? "gecko" : "blink",
          method: "navigator.userAgentData",
        };
      }
    }
    return null;
  }

  function detectFromUserAgent(userAgent) {
    const ua = String(userAgent || "");
    if (!ua) {
      return {
        browser: "unknown",
        label: "Unknown Browser",
        version: "",
        engine: "unknown",
        method: "fallback",
      };
    }

    const patterns = [
      { re: /Firefox\/([0-9.]+)/i, browser: "firefox", label: "Firefox", engine: "gecko" },
      { re: /Edg\/([0-9.]+)/i, browser: "edge", label: "Microsoft Edge", engine: "blink" },
      { re: /OPR\/([0-9.]+)/i, browser: "opera", label: "Opera", engine: "blink" },
      { re: /Chrome\/([0-9.]+)/i, browser: "chrome", label: "Chrome", engine: "blink" },
      { re: /Chromium\/([0-9.]+)/i, browser: "chromium", label: "Chromium", engine: "blink" },
      { re: /Version\/([0-9.]+).*Safari/i, browser: "safari", label: "Safari", engine: "webkit" },
    ];
    for (const spec of patterns) {
      const match = ua.match(spec.re);
      if (match) {
        return {
          browser: spec.browser,
          label: spec.label,
          version: match[1] || "",
          engine: spec.engine,
          method: "navigator.userAgent",
        };
      }
    }
    return {
      browser: "unknown",
      label: "Unknown Browser",
      version: "",
      engine: "unknown",
      method: "navigator.userAgent",
    };
  }

  function detectBrowserSync(env) {
    const ctx = env || {};
    const nav =
      ctx.navigator ||
      (typeof navigator !== "undefined" ? navigator : {});
    const extensionUrl =
      ctx.extensionUrl ||
      (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.getURL
        ? chrome.runtime.getURL("")
        : typeof browser !== "undefined" && browser.runtime && browser.runtime.getURL
          ? browser.runtime.getURL("")
          : "");

    if (String(extensionUrl).startsWith("moz-extension://")) {
      return {
        browser: "firefox",
        label: "Firefox",
        version: "",
        engine: "gecko",
        method: "extensionUrl",
      };
    }

    const uadResult = detectFromUserAgentData(ctx.userAgentData || nav.userAgentData);
    if (uadResult) {
      return uadResult;
    }

    return detectFromUserAgent(ctx.userAgent != null ? ctx.userAgent : nav.userAgent);
  }

  async function detectBrowser(env) {
    const ctx = env || {};
    const browserRuntime =
      ctx.browserRuntime ||
      (typeof browser !== "undefined" && browser.runtime ? browser.runtime : null);

    if (browserRuntime && typeof browserRuntime.getBrowserInfo === "function") {
      try {
        const info = await browserRuntime.getBrowserInfo();
        if (info && info.name) {
          const browserKey = classifyBrand(info.name) || info.name.toLowerCase();
          return {
            browser: browserKey,
            label: info.name,
            version: String(info.version || ""),
            engine: browserKey === "firefox" ? "gecko" : "unknown",
            method: "runtime.getBrowserInfo",
          };
        }
      } catch (_err) {
        // Fall through cleanly to navigator checks when runtime.getBrowserInfo is blocked.
      }
    }

    return detectBrowserSync(ctx);
  }

  return {
    detectBrowser: detectBrowser,
    detectBrowserSync: detectBrowserSync,
    detectFromUserAgentData: detectFromUserAgentData,
    detectFromUserAgent: detectFromUserAgent,
  };
});
