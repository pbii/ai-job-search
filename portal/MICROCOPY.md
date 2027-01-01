# Portal Microcopy & Layout Standard

This document defines the canonical **English** microcopy standard, glossary, typography hierarchy, and component layout rules for `lamarin.ai` (`portal/templates/*.html`, `portal/static/*.js`, and user-facing strings in `portal/*.py`).

---

## 1. Language Rules

1. **Standard, plain English:** Write short, direct sentences using active voice and common technical terms. Avoid slang, filler words, and marketing fluff.
2. **Concise & dense:** Keep one idea per sentence. Cut any phrase that does not change a user decision.
3. **Button labels (CTA):** **1–3 words**, starting with an active verb (`Save`, `Sign in`, `Sign out`, `Delete`, `Approve`, `Skip`, `Review`, `Verify PDF`, `Prepare draft`). Include `data-busy-label="…"` on async/navigation submit buttons.
4. **Capitalization & brand name:**
   - Use **sentence case** for headings, section titles, labels, placeholders, table headers, and button labels.
   - Keep capitals only for sentence starts, official product/brand names (`lamarin.ai`, `GitHub`, `Gmail`, `Notion`, `LinkedIn`, `Chrome`, `Firefox`), and standard acronyms (`CV`, `PDF`, `URL`, `HTML`, `LLM`, `SERP`, `API`, `ATS`, `STAR`, `ToS`, `CSRF`, `SMTP`, `OAuth`, `ID`, `AI`, `JSON`).
   - Always write the product name as **`lamarin.ai`** (lowercase, with `.ai`).
5. **Punctuation:**
   - Complete sentences (help text, alerts, empty states, notes) end with a period (`.`).
   - Short labels, headings, table headers, and button labels do **not** end with a period.
6. **Error messages (`.alert--error`):** Two parts — what went wrong, then what to do next. Never blame the user or expose internal details (table names, raw error codes, stack traces).
   - Example: `Portal URL is required. Paste a portal search URL first.`
7. **Empty states (`.empty`):** 1–2 factual sentences stating what is missing and the next step.
   - Example: `No application drafts yet. Paste a job URL above to create one.`
8. **Required field marker:** Place `<span class="field-flag" title="Required" aria-hidden="true">*</span>` immediately after the `<label>` text (no space) on required inputs. Omit `(optional)` suffixes on optional fields where not needed.
9. **Numbers & dates:** Use ISO dates (`YYYY-MM-DD`, `YYYY-MM-DD HH:MM`) and standard digits (`5/5`, `8h`, `1–2 min`).

---

## 2. Standard Glossary (One Term, One Concept)

| Concept | Standard Term | Avoid |
|---|---|---|
| Permanent removal of records/account/history | `Delete` | Remove, Erase, Clear all |
| Ending an integration or API token | `Disconnect` / `Revoke` | Remove, Delete |
| Deferring/rejecting a draft or proposal | `Skip` | Dismiss, Ignore |
| Authentication | `Sign in` / `Sign out` | Log in, Login, Log out |
| New account | `Create account` / `Sign up` | Register (in buttons) |
| Saving form edits | `Save` | Submit, Update, Apply |
| Reviewing a draft or proposal | `Review` | Check, Inspect |
| Approving a draft | `Approve` | Confirm, Accept |
| Marking a draft sent manually | `Mark sent` | Mark applied, Submitted |
| PDF layout verification | `Verify PDF` | Check PDF, Validate file |
| Salary lookup | `Salary benchmark` | Salary guide, Wage reference |
| Cover letter | `cover letter` | application letter |
| Job posting URL | `Job URL` | Posting link, Job address |
| Job portal URL | `Portal URL` | Portal address |
| Background job panel | `Job status` | Process status |
| Unconfigured integration / gateway | `Not configured` | Dummy, `(Dummy)`, Fake, Mock gateway |
| Approval mode | `Approve-first` | Auto-apply |
| Ranked favorites | `Shortlist` | Shortlisted, Saved |
| Boolean table values | `Yes` / `No` | True / False |

---

## 3. Before / After Examples

| Before | After |
|---|---|
| `Parameter acuan gaji` | `Salary benchmark parameters` |
| `Cari acuan gaji` | `Look up salary` |
| `Pilih atau unggah PDF` | `Select or upload PDF` |
| `Periksa PDF` | `Verify PDF` |
| `Tambah portal kustom` | `Add custom portal` |
| `URL halaman portal wajib diisi. Tempel URL halaman pencarian portal terlebih dahulu.` | `Portal URL is required. Paste a portal search URL first.` |
| `Belum ada draf lamaran.` | `No application drafts yet. Paste a job URL above to create one.` |
| `Siapkan lamaran baru` | `Prepare application` |
| `Tandai terkirim` | `Mark sent` |
| `Kirim jawaban & dapatkan umpan balik` | `Get feedback` |
| `Mulai Pindai & Buat Peta Kompetensi` | `Scan sources` |
| `Analisis / Perbarui Celah Skill` | `Analyze skill gaps` |

---

## 4. Typography Scale (`portal/static/style.css`)

| Level | Selector | Size | Weight |
|---|---|---|---|
| Hero headline (landing) | `.hero h1` | `clamp(2rem, 6vw, 3.8rem)` | `700` |
| Page title | `.topbar-title` (`h1`), `.auth-card h1` | `clamp(1.24rem, 2.3vw, 1.52rem)` / `clamp(1.55rem, 5vw, 2.1rem)` | `700` |
| Section heading | `.section h2`, `.stat-section-head h2` | `clamp(1.06rem, 1.9vw, 1.24rem)` | `700` |
| Card / fieldset heading | `.card-head h2`, `.form legend` | `1.04rem` / `1rem` | `700` |
| Card subheading | `.card-head h3`, `.section h3` | `0.98rem` | `700` |
| Item subheading | `.section h4` / `.review-subhead` | `0.9rem` / `0.86rem` | `700` |
| Body copy | `body`, `p`, `td`, `li` | `0.925rem` | `500` |
| Button text | `.button` | `0.8125rem` | `600` |
| Form label | `.form label` | `0.8125rem` | `600` |
| Help text & metadata | `.field-help`, `.source-note`, `.card-meta`, `small` | `0.78rem` | `500` |
| Required flag | `.field-flag` | `0.9em` | `700` |

---

## 4B. Layout, Spacing, and Component Proportions

1. **Section and card rhythm (`.section`, `.card`):**
   - The first top-level section in `.content-inner` has no double top margin (`margin-top: 0`).
   - Vertical spacing between top-level sections uses `--space-section` (`1.5rem`).
   - Nested `.card .section` blocks use tighter internal spacing (`margin-top: 1.25rem`).
   - Cards use `--space-card` padding and `.card-head` uses `margin-bottom: 1rem`.
2. **Card-first form symmetry:**
   - Every primary authenticated menu form sits inside `<section class="section card">` with `<div class="card-head"><h2>...</h2></div>` (except `.fab` triggers).
   - For 1-field + 1-button forms (e.g., `Portal URL`, `Job URL`, `Token label`, `Database ID`, `Type DELETE ACCOUNT`), `.form-row--inline` renders the field at 100% width with `.form-actions` right-aligned below.
   - For 2-field + 1-button forms (e.g., `Salary benchmark parameters`, `Filter activity`), use `.field-grid` (50% / 50%) with a separate `.form-actions` row right-aligned below.
   - All standard buttons share one consistent size matching `Verify PDF` (`min-height: 2.375rem`, `padding: var(--button-padding)`).
3. **Table proportions & wrapping:**
   - Tables reset `overflow-wrap: normal` and headers use `white-space: nowrap`.
   - Column classes: `.col-fit`, `.col-status`, `.col-meta`, `.col-prose`, `.col-actions`.
   - Container variants: `.table--compact`, default table, and `.table--wide`.
   - Inline notes under cell statuses use `<div class="table-subnote">`.
4. **Two-card row grids (`.dash-split`, `.scrape-top-grid`, `.integrations-grid`):**
   - Use `display: grid`, `gap: 1.25rem` (`gutter-lg` = `20px`), and `align-items: stretch` so top edges align, heights stretch to the tallest card, and bottom edges line up.
   - Reset `margin-top: 0` on direct `.card--result` / `.card--job` children inside `.dash-split`.
   - Stack vertically (`grid-template-columns: 1fr`) on narrow viewports with the same `1.25rem` gap and no horizontal overflow.

---

## 5. Template Inventory (All 33 Templates)

| # | File | Purpose |
|---|---|---|
| 1 | `portal/templates/base.html` | App shell, sidebar (3 groups), topbar, user menu |
| 2 | `portal/templates/404.html` | Not-found page |
| 3 | `portal/templates/_action_modal.html` | Quick-action dialog modal |
| 4 | `portal/templates/_csrf.html` | Hidden CSRF token input |
| 5 | `portal/templates/_icons.html` | Local SVG icon macros |
| 6 | `portal/templates/_job.html` | Background job status panel |
| 7 | `portal/templates/index.html` | Public landing page |
| 8 | `portal/templates/pricing.html` | Public plan comparison |
| 9 | `portal/templates/login.html` | Sign-in form |
| 10 | `portal/templates/register.html` | Sign-up form |
| 11 | `portal/templates/dashboard.html` | Read-only overview dashboard |
| 12 | `portal/templates/profile.html` | Profile, criteria, stored data, delete account |
| 13 | `portal/templates/expand.html` | Profile expansion workflow |
| 14 | `portal/templates/scrape.html` | Scheduler, adapters, manual HTML import, scraped jobs |
| 15 | `portal/templates/rank.html` | Ranked jobs and fit scores |
| 16 | `portal/templates/salary.html` | Salary benchmark lookup |
| 17 | `portal/templates/verify.html` | PDF verification |
| 18 | `portal/templates/apply.html` | Draft preparation and approve-first queue |
| 19 | `portal/templates/interview.html` | Interview prep guide, answer practice, mock interview |
| 20 | `portal/templates/skill_gaps.html` | Skill gap analysis and learning plan |
| 21 | `portal/templates/outcome.html` | Outcome logging and history |
| 22 | `portal/templates/report.html` | Markdown and offline HTML reports |
| 23 | `portal/templates/portals.html` | Custom portals, adapter catalog, ToS notes |
| 24 | `portal/templates/templates.html` | CV / cover letter template registration |
| 25 | `portal/templates/integrations.html` | Gmail / Notion sync and proposals |
| 26 | `portal/templates/billing.html` | Current plan, quotas, invoices |
| 27 | `portal/templates/settings.html` | Model, search, scheduler, notifications, tokens, Notion, reset |
| 28 | `portal/templates/forgot_password.html` | Password reset request |
| 29 | `portal/templates/reset_password.html` | Set new password via token |
| 30 | `portal/templates/terms.html` | Terms of service |
| 31 | `portal/templates/dev_oauth.html` | Local dev OAuth simulation |
| 32 | `portal/templates/admin.html` | Owner-only global secrets |
| 33 | `portal/templates/activity.html` | Persistent activity log and filters |
| 34 | `portal/templates/_pdf_preview_modal.html` | Shared A4 PDF preview modal with Download and Close controls |
| 35 | `portal/templates/_job_card.html` | Shared job decision card across `/rank`, `/dashboard`, and `/scrape` |

---

## 6. English Identifier Rename Log

All HTML IDs, URL hash anchors, CSS selectors, JS hash checks, and confirmation keywords loaded into the browser DOM were standardized to English. Database tables/columns in `portal/saas_db.py` and Python function names (`def ...`) were already in English.

| Old Identifier | New Identifier | Scope |
|---|---|---|
| `#profil` / `id="profil"` | `#profile` / `id="profile"` | `settings.html`, `base.html`, `setup-actions.js`, `style.css`, `app.py`, tests |
| `#penjadwal` / `id="penjadwal"` | `#scheduler` / `id="scheduler"` | `settings.html`, `scrape.html`, `integrations.html` |
| `#notifikasi` / `id="notifikasi"` | `#notifications` / `id="notifications"` | `settings.html`, `README.md`, tests |
| `#kriteria` / `id="kriteria"` | `#criteria` / `id="criteria"` | `profile.html`, `app.py` |
| `#data-saya` / `id="data-saya"` | `#my-data` / `id="my-data"` | `profile.html` |
| `#isi-dari-cv` / `id="isi-dari-cv"` | `#fill-from-cv` / `id="fill-from-cv"` | `profile.html` |
| `#hapus-akun` / `id="hapus-akun"` | `#delete-account` / `id="delete-account"` | `profile.html`, `app.py` |
| `#lowongan-dinilai` / `id="lowongan-dinilai"` | `#ranked-jobs` / `id="ranked-jobs"` | `rank.html` |
| `#lowongan-ditemukan` / `id="lowongan-ditemukan"` | `#jobs-found` / `id="jobs-found"` | `scrape.html`, `app.py` |
| `#hapus-riwayat` / `id="hapus-riwayat"` | `#delete-history` / `id="delete-history"` | `scrape.html`, `app.py` |
| `#rencana-belajar` / `id="rencana-belajar"` | `#learning-plan` / `id="learning-plan"` | `skill_gaps.html`, `app.py` |
| `#latihan-jawab` / `id="latihan-jawab"` | `#practice` / `id="practice"` | `interview.html`, `app.py` |
| `tab-pertanyaan` / `panel-pertanyaan` | `tab-questions` / `panel-questions` | `interview.html` |
| `tab-tanya` / `panel-tanya` | `tab-ask` / `panel-ask` | `interview.html` |
| `tab-riset` / `panel-riset` | `tab-research` / `panel-research` | `interview.html` |
| `id="cara-kerja"` | `id="how-it-works"` | `index.html` |
| `id="fitur"` | `id="features"` | `index.html` |
| `id="paket"` | `id="plans"` | `index.html`, tests |
| `HAPUS AKUN` | `DELETE ACCOUNT` | `profile.html`, `app.py` |
| `HAPUS` | `DELETE` | `scrape.html`, `app.py` |
