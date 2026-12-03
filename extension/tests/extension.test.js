"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const browserDetect = require("../src/browser-detect.js");
const fieldMapper = require("../src/field-mapper.js");

const EXT_DIR = path.resolve(__dirname, "..");

function makeMockElement(tagName, attrs, optionsList) {
  const attributes = { ...(attrs || {}) };
  const events = [];
  const el = {
    tagName: tagName.toUpperCase(),
    id: attributes.id || "",
    value: "",
    disabled: Boolean(attributes.disabled),
    options: optionsList || [],
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attributes, name) ? String(attributes[name]) : null;
    },
    setAttribute(name, val) {
      attributes[name] = String(val);
    },
    removeAttribute(name) {
      delete attributes[name];
    },
    hasAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attributes, name);
    },
    closest() {
      return null;
    },
    dispatchEvent(evt) {
      events.push(evt && evt.type);
    },
    _attrs: attributes,
    _events: events,
  };
  return el;
}

function makeMockContainer(controls, extraAttrs, selectorSet) {
  const selectors = new Set(selectorSet || []);
  const attrs = { ...(extraAttrs || {}) };
  const doc = {
    querySelector(selector) {
      return selectors.has(selector) ? {} : null;
    },
    defaultView: undefined,
  };
  controls.forEach((ctrl) => {
    ctrl.ownerDocument = doc;
  });
  return {
    ownerDocument: doc,
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? String(attrs[name]) : null;
    },
    querySelector(selector) {
      return selectors.has(selector) ? {} : null;
    },
    querySelectorAll() {
      return controls;
    },
  };
}

test("browser auto-detection prioritizes runtime.getBrowserInfo for Firefox", async () => {
  const result = await browserDetect.detectBrowser({
    browserRuntime: {
      async getBrowserInfo() {
        return { name: "Firefox", vendor: "Mozilla", version: "128.0" };
      },
    },
    userAgent: "Mozilla/5.0 Chrome/126.0.0.0",
  });
  assert.equal(result.browser, "firefox");
  assert.equal(result.method, "runtime.getBrowserInfo");
  assert.equal(result.version, "128.0");
});

test("browser auto-detection handles moz-extension URL, userAgentData, and userAgent fallback", async () => {
  const viaUrl = await browserDetect.detectBrowser({
    extensionUrl: "moz-extension://1234-abcd/",
  });
  assert.equal(viaUrl.browser, "firefox");
  assert.equal(viaUrl.method, "extensionUrl");

  const viaUad = await browserDetect.detectBrowser({
    userAgentData: {
      brands: [
        { brand: "Not)A;Brand", version: "99" },
        { brand: "Google Chrome", version: "127" },
      ],
    },
  });
  assert.equal(viaUad.browser, "chrome");
  assert.equal(viaUad.method, "navigator.userAgentData");

  const viaEdgeUa = await browserDetect.detectBrowser({
    userAgent: "Mozilla/5.0 Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
  });
  assert.equal(viaEdgeUa.browser, "edge");
  assert.equal(viaEdgeUa.method, "navigator.userAgent");
});

test("detectATS identifies Workday, Greenhouse, Lever, Ashby, Google Forms, and LinkedIn Easy Apply", () => {
  assert.equal(fieldMapper.detectATS("https://acme.wd5.myworkdayjobs.com/en-US/jobs/1").ats, "workday");
  assert.equal(fieldMapper.detectATS("https://boards.greenhouse.io/acme/jobs/42").ats, "greenhouse");
  assert.equal(fieldMapper.detectATS("https://jobs.lever.co/acme/uuid").ats, "lever");
  assert.equal(fieldMapper.detectATS("https://jobs.ashbyhq.com/acme/uuid").ats, "ashby");
  assert.equal(fieldMapper.detectATS("https://docs.google.com/forms/d/e/123/viewform").ats, "google_forms");
  assert.equal(fieldMapper.detectATS("https://www.linkedin.com/jobs/view/999").ats, "linkedin_easy_apply");
});

test("autofillContainer fills known profile fields and leaves unrecognized/empty fields blank", () => {
  const firstName = makeMockElement("input", { type: "text", name: "first_name", placeholder: "First Name" });
  const email = makeMockElement("input", { type: "email", name: "email", "aria-label": "Email Address" });
  const workAuth = makeMockElement(
    "select",
    { name: "work_authorization", "aria-label": "Work Authorization" },
    [
      { value: "", textContent: "-- Choose --" },
      { value: "authorized", textContent: "Authorized without sponsorship" },
      { value: "visa", textContent: "Requires sponsorship" },
    ]
  );
  const salary = makeMockElement("input", { type: "text", name: "salary_expectation", placeholder: "Salary Expectation" });
  const customEssay = makeMockElement("textarea", { name: "why_join", "aria-label": "Why do you want to join our team?" });
  const submitBtn = makeMockElement("input", { type: "submit", value: "Submit" });

  const container = makeMockContainer(
    [firstName, email, workAuth, salary, customEssay, submitBtn],
    { "data-ats": "greenhouse", "data-company": "Acme", "data-role": "Backend Engineer" }
  );

  const profile = {
    identity: {
      first_name: "Sari",
      email: "sari@example.org",
      work_authorization: "Authorized without sponsorship",
      // Intentionally omit salary_expectation to verify we never guess empty profile fields
    },
  };

  const summary = fieldMapper.autofillContainer(container, profile, {
    url: "https://boards.greenhouse.io/acme/jobs/1",
  });

  assert.equal(summary.ats, "greenhouse");
  assert.equal(firstName.value, "Sari");
  assert.equal(firstName.getAttribute("data-jobsearch-filled"), "first_name");
  assert.equal(email.value, "sari@example.org");
  assert.equal(workAuth.value, "authorized");

  // Profile field omitted -> must stay empty and marked unrecognized
  assert.equal(salary.value, "");
  assert.equal(salary.getAttribute("data-jobsearch-unrecognized"), "true");

  // Unknown essay question -> must stay empty and marked unrecognized
  assert.equal(customEssay.value, "");
  assert.equal(customEssay.getAttribute("data-jobsearch-unrecognized"), "true");

  assert.equal(summary.filled.length, 3);
  assert.equal(summary.unrecognized.length, 2);
});

test("manifest has narrow host_permissions and extension contains no auto-submit calls", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(EXT_DIR, "manifest.json"), "utf8"));
  assert.equal(manifest.manifest_version, 3);
  for (const perm of manifest.host_permissions || []) {
    assert.notEqual(perm, "<all_urls>");
    assert.notEqual(perm, "*://*/*");
    assert.notEqual(perm, "http://*/*");
    assert.notEqual(perm, "https://*/*");
  }

  const jsFiles = [
    path.join(EXT_DIR, "background.js"),
    path.join(EXT_DIR, "popup.js"),
    path.join(EXT_DIR, "src", "content.js"),
    path.join(EXT_DIR, "src", "field-mapper.js"),
    path.join(EXT_DIR, "src", "browser-detect.js"),
  ];
  for (const file of jsFiles) {
    const src = fs.readFileSync(file, "utf8");
    assert.equal(/\.submit\s*\(/i.test(src), false, `Forbidden .submit() in ${file}`);
    assert.equal(/\.requestSubmit\s*\(/i.test(src), false, `Forbidden .requestSubmit() in ${file}`);
  }
});
