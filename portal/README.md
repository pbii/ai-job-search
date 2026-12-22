# Portal

Local FastAPI web portal for the AI Job Search workflows. It is a single-user
UI over the same `jobsearch` CLI and state files, not a separate workflow
engine.

## Requirements

- Python 3.11+
- Portal dependencies: `fastapi`, `uvicorn`, `jinja2`, `itsdangerous`,
  `python-multipart`, and `httpx`

```bash
python -m pip install -r portal/requirements.txt
```

If the package is installed with the optional extra, this provides the same
dependencies:

```bash
python -m pip install -e ".[portal]"
```

## Run

Set a portal password, then start the server:

```bash
export JOBSEARCH_PORTAL_PASSWORD='choose-a-strong-password'
python -m portal
```

After installing the package, the same server is available through the CLI:

```bash
jobsearch portal --host 127.0.0.1 --port 8000
```

`--host` and `--port` override the environment defaults. Open
`http://127.0.0.1:8000/login` and sign in with the value of
`JOBSEARCH_PORTAL_PASSWORD`. The session lasts for `JOBSEARCH_PORTAL_SESSION_DAYS`
(7 days by default). Use the `Keluar` (logout) link to clear it.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `JOBSEARCH_PORTAL_PASSWORD` | required | Login password. Startup fails if it is empty. |
| `JOBSEARCH_PORTAL_SECRET` | generated file | Signs session cookies. If unset, a secret is created once at `~/.config/jobsearch/portal_secret` with mode 0600. |
| `JOBSEARCH_PORTAL_HOST` | `127.0.0.1` | Bind address. `--host` overrides it. |
| `JOBSEARCH_PORTAL_PORT` | `8000` | Bind port. `--port` overrides it. |
| `JOBSEARCH_PORTAL_SESSION_DAYS` | `7` | Session lifetime in days. |
| `JOBSEARCH_PORTAL_SECURE_COOKIES` | `false` | Set to `true` behind HTTPS so the session cookie gets the `Secure` flag. |
| `JOBSEARCH_CONFIG` | user config path | Optional jobsearch config file used by the portal's settings and integration pages. |
| `JOBSEARCH_SCRAPE_INTERVAL_HOURS` | `3` | Default scrape refresh interval in hours (`1`–`12`). |
| `JOBSEARCH_GMAIL_SYNC_ENABLED` | `false` | Enable periodic background Gmail sync (`true`/`false`). |
| `JOBSEARCH_GMAIL_SYNC_INTERVAL_HOURS` | `6` | Default Gmail sync interval in hours (`1`–`24`). |
| `JOBSEARCH_NOTIFY_EMAIL` | `""` | Optional recipient email for opt-in portal notifications. |
| `JOBSEARCH_NOTIFY_NEW_JOBS` | `false` | Send summary email on scheduled scrape new jobs (`true`/`false`). |
| `JOBSEARCH_NOTIFY_DRAFT_READY` | `false` | Send email when an apply draft reaches `drafted` (`true`/`false`). |
| `JOBSEARCH_NOTIFY_SCRAPE_ERROR` | `false` | Send email when scheduled scrape fails or hits rate limits (`true`/`false`). |
| `JOBSEARCH_NOTIFY_GMAIL_PROPOSALS` | `false` | Send email when Gmail sync produces new pending proposals (`true`/`false`). |
| `JOBSEARCH_GOOGLE_CLIENT_ID` | `""` | Google OAuth 2.0 client ID (`GOOGLE_CLIENT_ID` alias supported; callback `http://127.0.0.1:8000/auth/google/callback`). |
| `JOBSEARCH_GOOGLE_CLIENT_SECRET` | `""` | Google OAuth 2.0 client secret (`GOOGLE_CLIENT_SECRET` alias supported). |
| `JOBSEARCH_GITHUB_CLIENT_ID` | `""` | GitHub OAuth client ID (`GITHUB_CLIENT_ID` alias supported; callback `http://127.0.0.1:8000/auth/github/callback`). |
| `JOBSEARCH_GITHUB_CLIENT_SECRET` | `""` | GitHub OAuth client secret (`GITHUB_CLIENT_SECRET` alias supported). |
| `JOBSEARCH_PORTAL_ADMIN_EMAILS` | `""` | Comma-separated emails that also get owner/admin access (in addition to `users.is_owner`). |
| `JOBSEARCH_PORTAL_DEV_MODE` | `false` | Local-development-only auth simulator (`true` enables clickable local password reset link preview without SMTP and local Google/GitHub sign-in simulation on loopback hosts when `JOBSEARCH_PORTAL_SECURE_COOKIES=false`). |

Secrets and API keys used by the underlying workflows are read from the same
environment variables as `jobsearch` (for example `OPENAI_API_KEY`). By
default they come from the environment; the owner/admin can also set them from
`/admin` (see below). Values saved from the web are stored in
`admin_secrets.json` next to the config file (default
`~/.config/jobsearch/admin_secrets.json`, mode `0600`) and take precedence over
environment variables for the portal process. The standalone `jobsearch` CLI
still reads only the environment.

## Admin secrets (web)

Accounts with `users.is_owner` (the owner/admin) see an **Admin** link and can
manage these global secrets at `/admin`:

| Logical name | Config environment variable |
|---|---|
| `llm_api_key` | `llm.api_key_env` (`OPENAI_API_KEY` by default) |
| `brave_api_key` | `search.brave_api_key_env` (`BRAVE_API_KEY`) |
| `tavily_api_key` | `search.tavily_api_key_env` (`TAVILY_API_KEY`) |
| `gmail_app_password` | `gmail.password_env` (`GMAIL_APP_PASSWORD`) |
| `notion_token` | `notion.token_env` (`NOTION_TOKEN`) |

Values are written atomically to `admin_secrets.json` (mode `0600`) and applied
to the running process immediately, so background jobs and schedulers pick
them up without a restart. Blank fields keep the existing value; each saved
secret can be removed with its **Hapus** button. `JOBSEARCH_ADMIN_SECRETS_FILE`
overrides the file location.

Non-owner accounts get `404` for `/admin`. The page never renders a saved
secret in full; it only shows a masked suffix and whether the value comes from
the admin file or the environment.

## Architecture

The portal is a thin shell over `jobsearch/`. Pages read existing state and
submit background jobs; the CLI and finalizers own the actual workflow rules and
writes.

Reused from `jobsearch/`:

- `jobsearch.cli.execute_agent_command` for scrape, rank, apply, interview,
  setup, expand, upskill, portals, templates, sync, and reset jobs. Expand and
  Upskill have no standalone pages; both run from the Setup FAB modal and
  return a background job id.
- `jobsearch.finalize` for outcome/tracker updates.
- `jobsearch.deterministic` for report, salary, and PDF verification commands.
- `jobsearch.tracker` and `jobsearch.workflow_state` for dashboard, pipeline,
  rank, and application views.
- `jobsearch.config` for loading, validating, and saving configuration.
- `jobsearch.scoring` for profile language checks during profile edits.
- `jobsearch.agent_tools.files` for guarded profile writes.
- `jobsearch.repo.find_root` for repo discovery when no root is supplied.

Portal modules:

- `app.py` defines routes and wires middleware.
- `approvals.py` persists the approve-first application review state
  (`drafted` → `approved` → `applied` / `skipped`) in
  `job_scraper/apply_approvals.json` and syncs manual submissions/skips with
  `jobsearch.tracker` and `jobsearch.workflow_state`.
- `auth.py` hashes the password, verifies logins, and rate-limits failures.
- `csrf.py` issues and checks per-session CSRF tokens.
- `gmail_proposals.py` normalizes non-interactive `gmail-sync` proposals in `gmail_sync/proposals.json`, enforces Step 5/conflict guards, and executes deterministic Step 7a (`job_search_tracker.csv` + `outcome.md`) and Step 8 (`gmail_sync/state.json`) writes on explicit approval or skip.
- `gmail_scheduler.py` provides the optional (default OFF) periodic trigger for `gmail-sync`.
- `headers.py` adds security headers and the report-specific CSP exception.
- `notifier.py` sends opt-in email notifications exclusively to the user via Gmail SMTP STARTTLS and tracks sent event keys in `job_scraper/notifications_sent.json`.
- `paths.py` is the single file-path allowlist resolver.
- `pipeline.py` adapts the CLI, finalizers, and deterministic tools to
  background jobs.
- `profile.py` reads and edits the two allowed profile files.
- `saas_db.py` manages multi-user accounts (`scrypt` password hashes), tenant
  isolation (`user_id` on every data table), structured profile versioning,
  per-user search criteria (default `"Remote ASEAN (junior/mid)"`), owner
  legacy-data migration (`user-1`), and full account deletion.
- `tenants.py` resolves and initializes isolated per-user workspace directories
  under `job_scraper/tenants/<user_id>` (while `user-1` keeps the root
  workspace).
- `billing.py` & `plans.json` implement data-driven SaaS plans (`Gratis`: 5
  lamaran/bulan, 1 sumber, refresh 8 jam; `Pro`: 50 lamaran/bulan, semua
  sumber, refresh 2 jam), 7-day Pro trial without credit card, monthly usage
  metering (`applications_sent`, `llm_tokens`, `serp_queries`), quota
  enforcement (queued on exhaustion, never auto-sent), immediate upgrade,
  end-of-period downgrade/cancel, and invoice history.
- `payment_gateway.py` defines `PaymentGatewayAdapter` and currently wires
  `DummyPaymentGateway` (no-op local adapter; live Midtrans/Xendit/Stripe
  pending configuration).
- `adapters/` implements the unified multi-portal adapter contract (`PortalAdapter`
  in `adapters/base.py`: `search`, `detail`, JSON output, `enabled` toggle, raw capture
  persistence):
  - Adapter 1: `SerpDorkAdapter` (dork SERP + polite detail fetch via `robots_check.py` / `fetch_page.py`).
  - Adapter 2: `LinkedInPublicAdapter` (public guest listings + explicit personal-use / ToS warning; marks login/CAPTCHA `butuh_manual` without bypassing, auto-deactivates cleanly on HTTP 999 / access closure).
  - Adapter 3: `RemotiveAdapter` (Remotive public API with attribution link-back, 24h delay notice, and rate limit).
  - Cross-portal dedup (`adapters/dedup.py` using `tools/job_key.py`, URL normalization, fuzzy match) and plan-aware selection (`adapters/registry.py`: Gratis = Adapter 1 only; Pro/Trial = all adapters).
  integration is deferred).
- `state_views.py` turns tracker and workflow state into page data.
- `jobs.py` runs in-memory background jobs and keeps their logs.
- `scheduler.py` persists the periodic scrape schedule, enforces single-run
  locking and rate-limit backoff, and dispatches `pipeline.run_scrape`.
- `secret.py` resolves or creates the session secret.
- `server.py` handles startup, dependency checks, and bind warnings.

## Periodic Scrape Scheduler

The portal runs an automatic background scheduler (`portal/scheduler.py`) that
periodically triggers the existing `/scrape` workflow (`pipeline.run_scrape` ->
`jobsearch.cli.execute_agent_command` + `finalize_scrape`) without duplicating
scrape, dedup, or scoring logic.

- **Interval**: defaults to `3` hours and is configurable between `1` and `12`
  hours in `/settings` (`[schedule].interval_hours` in `config.toml`, or
  `JOBSEARCH_SCRAPE_INTERVAL_HOURS`). Minimum `1` hour is enforced to respect
  search-provider rate limits.
- **Persistence**: scheduler state (`enabled`, `interval_hours`, `last_run_at`,
  `next_run_at`, `last_status`, `last_new_count`, `rate_limit_strikes`,
  `backoff_until`) is stored atomically in `job_scraper/scrape_scheduler.json`
  (gitignored, no personal data or credentials).
- **Concurrency lock**: an in-process mutex plus `fcntl.flock` on
  `job_scraper/scrape_scheduler.lock` ensures two scrapes never run at the same
  time; overlapping ticks or triggers skip safely.
- **Rate-limit backoff**: HTTP 429 / rate-limit failures increment backoff
  exponentially (`interval * 2^strikes`, capped at 24 hours) and reset once a
  scrape succeeds.
- **Controls & status**: `/scrape` displays the scheduler status, last run time,
  next scheduled run, last new-job count, and **Jalankan sekarang** /
  **Hentikan** (or **Aktifkan**) controls. `GET /api/scrape/scheduler` returns
  the same status as JSON.

## Approve-First Apply & Review

The portal never submits job applications or sends emails on the candidate's
behalf. Every tailored CV and cover letter requires explicit human review and
approval before manual submission outside the portal:

- **Start from Rank or `/apply`**: each ranked/shortlisted row on `/rank`
  includes a **Siapkan lamaran** action that starts `/apply` directly with
  that job's URL. Manual URL entry on `/apply` remains supported.
- **Draft & tailoring summary**: after `apply` finishes, the draft starts in
  status `drafted` (never `approved` by default). `/apply` displays CV and
  cover letter download links, on-demand previews, and the 3–5 extracted
  tailoring decisions.
- **Explicit review controls**:
  - `POST /apply/{app_id}/approve` moves `drafted` → `approved`.
  - `POST /apply/{app_id}/skip` moves `drafted` / `approved` → `skipped` (and
    marks the posting `skipped` in `seen_jobs.json`).
  - `POST /apply/{app_id}/revise` records a change note, returns the item to
    `drafted`, and re-runs `apply` when a posting URL is available.
  - `POST /apply/{app_id}/mark-applied` (only enabled after `approved`) marks
    a manually submitted application as `applied` and updates
    `job_search_tracker.csv`.
- **Persistence & privacy**: review state is stored atomically in
  `job_scraper/apply_approvals.json` (gitignored). Personal data (CV text,
  emails, API keys) is never written to the approval state file or logs;
  document previews are read on demand through `portal/paths.py`.
- **JSON endpoints**: `GET /api/applications` and
  `GET /api/applications/{app_id}` return persisted review records behind
  session authentication.

## Attention Dashboard & Email Notifications

- **Attention Dashboard (`/dashboard`)**: In addition to pipeline and
  application counts, the dashboard surfaces:
  - **Status scrape**: last run time, next scheduled run, last new-job count, and
    scheduler status (`done`/`error`/`rate_limited`), linking to `/scrape#scheduler`.
  - **Antrean approval**: `drafted` applications waiting for review, each linking
    directly to `/apply#review-<id>`.
  - **Perhatian**: active postings approaching the 14-day freshness window
    (computed from `posted_date` in `seen_jobs.json`) and drafts waiting 2+ days.
  - **Aktivitas terakhir**: recent scrape, approval, and tracker events read
    from existing state files.
- **Opt-in Email Notifications (`portal/notifier.py`)**: All notification
  triggers are **OFF by default** and configured in `/settings#notifications`
  (`recipient_email`, `notify_new_jobs`, `notify_draft_ready`,
  `notify_scrape_error`).
  - Uses Python stdlib `smtplib` + `email` over `smtp.gmail.com:587` (STARTTLS)
    with the same `GMAIL_APP_PASSWORD` credential configured for Gmail IMAP.
  - Sends **only** to `recipient_email` (never to employers/companies) and
    contains only public listing metadata and portal links.
  - Deduplicates sent events in `job_scraper/notifications_sent.json`
    (gitignored, containing only event keys and UTC timestamps—no emails or
    secrets).
  - SMTP errors are sanitized, logged without secrets, and never fail scrape or
    apply jobs.

## Gmail Sync (Approve-First)

- **Non-interactive proposal capture**: Running `gmail-sync` from
  `/integrations` (or the optional scheduler) runs the agent non-interactively
  with `RecordOutcome`, `Bash`, and direct writes to `job_search_tracker.csv` /
  `outcome.md` / `gmail_sync/state.json` blocked. Classified updates are
  written as structured JSON to `gmail_sync/proposals.json` (gitignored under
  `gmail_sync/`).
- **Portal review (`/integrations#gmail-proposals`)**: Pending proposals are
  surfaced on `/dashboard` (count + link) and reviewed per item on
  `/integrations`:
  - **Setujui & simpan** (`POST /integrations/gmail/{id}/approve`) updates
    `job_search_tracker.csv` (with commas, double quotes, and line breaks
    stripped from subjects per Step 7a), creates/updates
    `documents/applications/<company>_<role>/outcome.md` (ticking matching
    stage checkboxes and appending verbatim source notes), and marks the
    `message_id` processed in `gmail_sync/state.json`. For rows leaving
    `drafted`, an optional submission date input lets the user supply the real
    application date.
  - **Lewati** (`POST /integrations/gmail/{id}/skip`) leaves the tracker and
    `outcome.md` untouched while marking the `message_id` processed in
    `gmail_sync/state.json`.
- **Hard guards**: `hired` and `offer_declined` are never proposed from email,
  and signals contradicting a `Final` tracker status (or a conflicting offer)
  are routed to manual resolution via `/outcome`.
- **Optional schedule & notification**: Disabled by default; configurable in
  `/settings` (`gmail_sync_enabled`, `gmail_sync_interval_hours`, and
  `notify_gmail_proposals`).

## Browser extension API (approve-first)

The portal exposes Bearer-authenticated endpoints for the WebExtensions browser
autofill extension (`../extension/README.md`):

- **Token management (`/settings#extension-tokens`)**: `POST /settings/tokens`
  creates a random API token stored as a salted scrypt hash in
  `job_scraper/extension_tokens.json` (gitignored). The plaintext token is shown
  once via session flash; `POST /settings/tokens/{id}/revoke` invalidates it
  immediately.
- **`GET /api/profile`** (`portal/profile_parser.py`): requires
  `Authorization: Bearer <token>` (session cookies alone are rejected with 401).
  Parses `.claude/skills/job-application-assistant/01-candidate-profile.md` (with
  `CLAUDE.md` fallback), strips HTML comments, and omits template placeholders
  such as `[YOUR_NAME]` or `[optional]`.
- **`POST /api/extension/submission`** (`portal/extension_api.py`): requires
  `Authorization: Bearer <token>`. Records a manual user submission (`url`,
  `company`, `role`, `date`, `filled_summary`/`summary`) into
  `job_search_tracker.csv` with `channel="extension"` and `status="applied"`. It
  never submits applications or sends emails automatically.

## UI

The portal uses a Spark-style admin layout: a fixed dark-green sidebar on the
left, a light content area on the right, a sticky topbar with the page title and
logout button, and white cards on a `#F4F6F5` background. At `768px` and below
the sidebar becomes an off-canvas drawer opened from the topbar hamburger; the
drawer closes from its backdrop, Escape, a navigation link, or a resize back to
desktop.

Design tokens live as CSS variables in `portal/static/style.css`:

- Font: self-hosted Plus Jakarta Sans from `portal/static/fonts/`, body
  `0.925rem`, weight `500`, letter-spacing `-0.01em`. There is no font CDN.
- Sidebar: `#051C12`, `#072F1F`, `#1A3E30`, muted `#879A91`.
- Content: `#F4F6F5`, cards `#FFFFFF`, borders `#E9EFEF`, text `#0B130F`,
  muted `#6C7E75`, lime accent `#B4F105`.
- Status: green `#22C55E`, orange `#F97316`, red `#EF4444` with matching pale
  backgrounds.
- Radius `6/10/14/18/24px` plus pill controls.

Reusable components:

- `card`, `card-head`, `card-meta`, `card--result`, `card--job`
- `stat-grid`, `stat-card`, `stat-label`, `stat-value`, `stat-delta`
- `table-wrap` with striped/hover rows
- `button` plus `button--secondary`, `button--danger`
- `form`, `alert` plus `alert--info/error/success`
- `code-block`, `code-block--dark`, `code-block--log`
- `modal` with `modal-dialog`, `modal-status`, `modal-log`, and `modal-result`
  (Setup FAB actions Expand/Upskill)

All styling stays in `portal/static/style.css`; templates contain no inline
styles. The generated `/report/view` dashboard keeps its separate CSP exception
for inline style and script.

## Live LLM smoke test

The portal exercises the same CLI workflows with deterministic tests. To verify
the real provider path for scrape → rank → apply against one posting without
changing the working repo, use the manual procedure in
[../docs/live-smoke-test.md](../docs/live-smoke-test.md). It costs real tokens and
is not run by CI.

## Security defaults

Binding to `0.0.0.0`, `::`, or `*` prints an explicit warning at startup. Do not
expose the portal directly to a network. Run it only behind a reverse proxy with
TLS; the proxy should terminate HTTPS and forward only to localhost. Set
`JOBSEARCH_PORTAL_SECURE_COOKIES=true` in that setup.

- All POST forms require a per-session CSRF token in a hidden field or the
  `X-CSRF-Token` header. Missing/wrong token → 403.
- Session cookies are HttpOnly and `SameSite=lax`. They are not marked Secure by
  default so localhost over HTTP works.
- Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, and a CSP limited to self-hosted assets
  (`default-src 'self'; script-src 'self'`). JavaScript is loaded from
  `portal/static/`, not inline.
- The generated report at `/report/view` is the only CSP exception: its
  self-contained dashboard uses inline `<style>` and a theme/filter `<script>`,
  so that response allows `'unsafe-inline'` for script and style. Every other
  portal page keeps the strict CSP without inline script.
- File parameters are resolved centrally by `portal/paths.py`: downloads may
  only come from `cv/`, `cover_letters/`, `documents/`, and `reports/`; verify
  only from `cv/` and `cover_letters/`; profile edits only the two profile
  files. Absolute paths, traversal, and symlinks escaping the repo/allowlist
  return 404.
- Secrets are not logged or shown in error pages. Login attempts do not write
  the submitted password to logs.
