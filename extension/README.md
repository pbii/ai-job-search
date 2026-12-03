# AI Job Search — Browser Autofill Extension (Chrome + Firefox MV3)

Single-codebase **WebExtensions (Manifest V3)** assistant for Chrome and Firefox. It syncs structured candidate profile fields from your local AI Job Search Portal, autofills supported ATS forms on click, leaves unrecognized fields blank for manual review, and records submissions in `job_search_tracker.csv` (`channel = "extension"`) **only after you manually click Submit**.

> **Approve-First Rule:** This extension **never** auto-submits applications, **never** calls `.submit()` or `.requestSubmit()`, **never** clicks Submit on your behalf, and **never** guesses answers for unknown or empty profile fields.

---

## Architecture & Browser Compatibility

- **Single codebase (`extension/`):**
  - `manifest.json` (MV3)
  - `src/browser-detect.js` — runtime browser auto-detection (`browser.runtime.getBrowserInfo()` -> `navigator.userAgentData` -> `navigator.userAgent`)
  - `src/field-mapper.js` — ATS detection + deterministic field matching (`data-jobsearch-unrecognized="true"` for unmatched fields)
  - `src/content.js` / `src/content.css` — form autofill + passive user-submit listener
  - `background.js` — forwards recorded submissions to `POST /api/extension/submission`
  - `popup.html` / `popup.css` / `popup.js` — token sync, ATS badge, filled/unrecognized review summary, pending queue flush
  - `harness/` — local mock test forms for all 6 supported ATS platforms

### Chrome vs Firefox MV3 differences (why it works in both)

1. **Background scripts vs Service Worker:**
   - Chrome MV3 requires `"background": { "service_worker": "background.js" }` and rejects `"scripts"` in MV3.
   - Firefox MV3 (v121+) accepts `service_worker` or supports `browser_specific_settings.gecko`, though older temporary add-on setups differ in background lifecycle.
   - To guarantee identical behavior in both browsers without two manifests, `content.js` falls back to queueing submissions in `storage.local` (`pendingSubmissions`) whenever `runtime.sendMessage` cannot reach a background worker, and `popup.js` can flush them directly to `POST /api/extension/submission`.
2. **Runtime auto-detection:**
   - `browser-detect.js` checks capability APIs first (`browser.runtime.getBrowserInfo()` on Firefox, `moz-extension://` URL check, `navigator.userAgentData.brands` on Chromium/Chrome/Edge, and `navigator.userAgent` fallback) — never hardcoded browser assumptions.

---

## Minimal Permissions

- `permissions`: `["storage", "activeTab"]`
- `host_permissions` (strictly scoped — **never `<all_urls>` or `*://*/*`**):
  - `https://*.myworkdayjobs.com/*`, `https://*.workday.com/*` (Workday)
  - `https://boards.greenhouse.io/*`, `https://job-boards.greenhouse.io/*` (Greenhouse)
  - `https://jobs.lever.co/*` (Lever)
  - `https://jobs.ashbyhq.com/*` (Ashby)
  - `https://docs.google.com/forms/*` (Google Forms)
  - `https://www.linkedin.com/jobs/*` (LinkedIn Easy Apply)
  - `http://127.0.0.1/*`, `http://localhost/*` (local portal + local test harness)

---

## Setup & Unpacked Installation (Local Testing)

### 1. Start the portal and generate an API token

1. Start the local portal (`python -m portal`).
2. Open `/settings#extension-tokens`, enter an optional device label (e.g. `Chrome Laptop`), and click **Buat token**.
3. Copy the one-time Bearer token shown in the banner (stored scrypt-hashed in `job_scraper/extension_tokens.json`).

### 2. Load in Google Chrome / Chromium / Edge

1. Open `chrome://extensions`.
2. Enable **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select the `extension/` folder of this repo.
4. Pin **AI Job Search Autofill**, paste your portal URL (`http://127.0.0.1:8000`) + Bearer token, and click **Simpan & Sinkron**.

### 3. Load in Mozilla Firefox

1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…**.
3. Select `extension/manifest.json`.
4. Open the extension popup, verify the browser badge detects **Firefox**, enter your portal URL + Bearer token, and click **Simpan & Sinkron**.

---

## Manual Verification with the Local ATS Harness

Serve the `extension/` directory over localhost (or open via a local static server so `http://127.0.0.1/*harness*` matches):

```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory extension
```

Then visit `http://127.0.0.1:8765/harness/index.html` and test all 6 ATS tabs:

- [ ] **Workday / Greenhouse / Lever / Ashby / Google Forms / LinkedIn Easy Apply** forms detect properly.
- [ ] Recognized fields (Name, Email, Phone, LinkedIn, Work Authorization, Salary Expectation if present in profile, Availability, Skills) populate cleanly and get a green outline (`data-jobsearch-filled`).
- [ ] Unrecognized or profile-empty fields (custom essays, referral badge, unknown screening inputs) stay **blank** and are highlighted orange (`data-jobsearch-unrecognized="true"`).
- [ ] Popup lists both **Terisi** and **Perlu Diisi Manual** counts and never clicks Submit automatically.
- [ ] Clicking **Submit Manual …** yourself records the submission into `job_search_tracker.csv` with `channel = "extension"` and `status = "applied"`.

---

## Store Preparation Draft (Not Submitted)

> Per project constraints, this extension is **not submitted** to Chrome Web Store or Mozilla Add-ons (AMO). Below are the ready-to-use metadata & privacy notes for future submission:

- **Short description (<= 132 chars):**
  `Approve-first ATS form autofill synced with your local AI Job Search Portal. Highlights manual fields and never auto-submits.`
- **Privacy policy outline:**
  1. All candidate profile data stays locally on your machine between the local portal (`127.0.0.1`/`localhost`) and `browser.storage.local`.
  2. No telemetry, analytics, ads, or third-party data sharing.
  3. Clicking **Keluar** removes the Bearer token and cached minimal profile fields from `storage.local`.
  4. API tokens can be revoked anytime from `/settings#extension-tokens`.
