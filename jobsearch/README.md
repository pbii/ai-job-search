# jobsearch CLI

A provider-agnostic Python CLI for the AI Job Search framework. It reads the
canonical workflow files in `.claude/` at runtime, so those markdown files stay
the single source of truth. Any OpenAI-compatible chat endpoint can drive the
commands.

## Install

From the repository root, no install is needed:

```bash
python3 -m jobsearch --help
```

For a `jobsearch` console script, use a virtualenv (some Homebrew Python
installs are PEP 668 externally managed):

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -U pip setuptools
python3 -m pip install -e .
jobsearch --help
```

Requires Python 3.11+.

## Configure

```bash
jobsearch init
export OPENAI_API_KEY=...
jobsearch doctor
```

The config lives at `~/.config/jobsearch/config.toml` (or
`$XDG_CONFIG_HOME/jobsearch/config.toml`, or the path given by
`--config`/`JOBSEARCH_CONFIG`). Secrets are never written to that file: they are
read from the environment variable named by each `*_env` field.

```toml
[llm]
base_url = "https://api.openai.com/v1"
api_key_env = "OPENAI_API_KEY"
model = "gpt-4o-mini"
temperature = 0.2
max_tokens = 8192
send_temperature = true
send_max_tokens = true
# max_completion_tokens = 8192   # optional; replaces max_tokens when set
timeout = 120.0

[search]
provider = "duckduckgo"   # zero-config default; set brave/tavily when you have a key
api_key_env = "SEARCH_API_KEY"     # legacy fallback for the primary provider
brave_api_key_env = "BRAVE_API_KEY"
tavily_api_key_env = "TAVILY_API_KEY"
fallback_providers = ["brave", "tavily", "duckduckgo"]

[scoring]
technical = 30
experience = 25
behavioral = 15
career = 30

[tex]
cv_engine = "lualatex"
cover_engine = "xelatex"

[gmail]
username = "you@gmail.com"
password_env = "GMAIL_APP_PASSWORD"
mailbox = "[Gmail]/All Mail"
host = "imap.gmail.com"

[notion]
token_env = "NOTION_TOKEN"
version = "2022-06-28"
base_url = "https://api.notion.com/v1"
```

Environment overrides: `JOBSEARCH_BASE_URL`, `JOBSEARCH_MODEL`,
`JOBSEARCH_API_KEY_ENV`, `JOBSEARCH_TEMPERATURE`, `JOBSEARCH_MAX_TOKENS`,
`JOBSEARCH_TIMEOUT`, `JOBSEARCH_SEARCH_PROVIDER`,
`JOBSEARCH_WEIGHT_TECHNICAL`, `JOBSEARCH_WEIGHT_EXPERIENCE`,
`JOBSEARCH_WEIGHT_BEHAVIORAL`, `JOBSEARCH_WEIGHT_CAREER`,
`JOBSEARCH_GMAIL_USER`, `JOBSEARCH_GMAIL_PASSWORD_ENV`,
`JOBSEARCH_NOTION_TOKEN_ENV`, `JOBSEARCH_SEND_TEMPERATURE`,
`JOBSEARCH_SEND_MAX_TOKENS`, `JOBSEARCH_MAX_COMPLETION_TOKENS`,
`JOBSEARCH_BRAVE_API_KEY_ENV`, `JOBSEARCH_TAVILY_API_KEY_ENV`,
`JOBSEARCH_SEARCH_FALLBACKS`.

Provider payload options:
- `send_temperature = false` omits the `temperature` key entirely.
- `send_max_tokens = false` omits the `max_tokens` key entirely.
- `max_completion_tokens = N` sends `max_completion_tokens: N` instead of
  `max_tokens`. It wins over `send_max_tokens` when both are set.
- Defaults are unchanged: `temperature = 0.2`, `max_tokens = 8192`, both send
  flags `true`.

Reasoning models such as o1/o3 reject a non-default temperature and use
`max_completion_tokens`:

```toml
[llm]
base_url = "https://api.openai.com/v1"
api_key_env = "OPENAI_API_KEY"
model = "o3-mini"
send_temperature = false
max_completion_tokens = 8192
```

### Search providers

`provider = "duckduckgo"` is the zero-config default because it needs no API
key. It is a **free fallback**, not the recommended primary source: it scrapes
DuckDuckGo's HTML and can break when its markup changes.

When `BRAVE_API_KEY` or `TAVILY_API_KEY` is available, make that provider the
primary explicitly:

```toml
[search]
provider = "brave"
fallback_providers = ["tavily", "duckduckgo"]
```

There is no automatic provider selection; choose the primary in config.

- Fallback order is the primary plus `fallback_providers`, deduplicated in
  order. A provider already tried as primary is not retried as a fallback.
- Key precedence for Brave/Tavily: the provider-specific env
  (`BRAVE_API_KEY`/`TAVILY_API_KEY`) wins over `SEARCH_API_KEY`. The generic
  `SEARCH_API_KEY` is used only as a compatibility fallback for the primary
  provider.
- HTTP 429/503 gets one retry with a short delay before the provider is
  considered failed.
- DuckDuckGo returning HTTP 200 with no parseable results is reported as
  `format hasil DuckDuckGo berubah`, not as “no results”.
- If every provider fails, the error lists each failure and suggests setting
  Brave/Tavily keys; it never claims that no jobs exist.

## Commands

| Command | Needs LLM | What it does |
|---|---|---|
| `setup` | yes | Build the candidate profile from documents, a pasted CV, or an interview |
| `scrape` | yes | Search job portals / the web for new postings |
| `rank` | yes | Score and rank scraped postings |
| `apply` | yes | Evaluate fit, draft CV + cover letter, compile and verify PDFs |
| `interview` | yes | Build an interview prep pack and run a mock interview |
| `outcome` | yes | Record results, follow-ups and archive the submitted materials |
| `expand` | yes | Add competencies found in documents and public profiles |
| `upskill` | yes | Map skill gaps and produce a learning plan |
| `add-portal` | yes | Generate a portal-search skill for a local job board |
| `add-template` | yes | Register a custom CV or cover-letter template |
| `gmail-sync` | yes | Propose application-status updates from Gmail |
| `notion-sync` | yes | Publish a read-only pipeline view to Notion |
| `reset` | yes | Clear profile or document data after confirmation |
| `report` | no | Render the offline HTML dashboard (`tools/html_report.py`) |
| `verify` | no | Run `tools/verify_pdf.py` and `tools/verify_layout.py` |
| `salary` | no | Query `salary_lookup.py` |
| `doctor` | no | Check Python, config, key presence and optional tooling |
| `init` | no | Create the config file |
| `portal` | no | Run the local FastAPI web portal (`.[portal]` extra) |

Global options (before or after the command): `--root`, `--config`, `--yes`,
`--max-steps`, `--model`, `--verbose`.

Examples:

```bash
jobsearch setup --yes
jobsearch scrape data science
jobsearch rank --all --limit 10
jobsearch apply https://boards.greenhouse.io/acme/jobs/123
jobsearch outcome followup
jobsearch report --out reports/dashboard.html
```

### Portal

Install the optional web dependencies and run the server:

```bash
python -m pip install -r portal/requirements.txt
python -m portal
# or, after installing the package:
jobsearch portal --host 127.0.0.1 --port 8000
```

Full setup, login, environment, architecture, and security details:
[portal/README.md](../portal/README.md).

The portal requires `JOBSEARCH_PORTAL_PASSWORD` and reads
`JOBSEARCH_PORTAL_HOST`, `JOBSEARCH_PORTAL_PORT`,
`JOBSEARCH_PORTAL_SECRET`, and `JOBSEARCH_PORTAL_SESSION_DAYS` (default 7).
If the secret env is unset, a session secret is created once at
`~/.config/jobsearch/portal_secret` with mode 0600. After login, the portal
serves `/dashboard`, `/scrape`, `/rank`, `/apply`, `/interview`, `/outcome`, `/report`, `/salary`, `/verify`, `/setup`, `/portals`, `/templates`, `/integrations`, and `/settings`; Expand and Upskill run from the Setup FAB modal instead of their own pages, and downloads are restricted
to `cv/`, `cover_letters/`, `documents/`, `reports/`, and `upskill/`. Without the portal
dependencies, both entrypoints fail with the `pip install -r
portal/requirements.txt` hint.

## Tools

The agent exposes the same tool names the `.claude` prompts use:

- `Read`, `Write`, `Edit`, `Glob`, `Grep`
- `Bash` (approval follows `.claude/settings.json`)
- `WebFetch` (browser headers + robots.txt via `tools/fetch_page.py`, ATS API
  adapters via `tools/ats_api.py`, optional tiered Scrapling layer via
  `tools/scrapling_fetch.py` for JS-rendered/empty pages, then
  `tools/posting_guard.py`; only cleaned text reaches the model)
- `WebSearch` (DuckDuckGo by default, Brave/Tavily with a key)
- `AskUserQuestion`
- `Agent` / `Task` (subagents from `.claude/agents/*.md`)
- `Skill` (loads `.claude/skills/*/SKILL.md` or `.agents/skills/*/SKILL.md`)
- `GmailLabels`, `GmailSearch`, `GmailGet` (IMAP, read-only; replaces the Gmail MCP)
- `NotionAPI` (Notion REST; replaces the Notion MCP)
- `ScrapeCandidates`, `ScrapeStore`, `ScrapeHistory`, `MakeJobKey`
- `RankCandidates`, `RankSweep`, `ScorePosting`, `RankApply`
- `RecordApplication`, `RecordOutcome` (staged for the command finalizer)

The scrape/rank state tools call `tools/scrape_state.py`, `tools/rank_state.py`
and `tools/job_key.py` deterministically. `Read` also guards
`documents/postings/**` and `documents/applications/*/job_posting.md`.

## Scoring

`jobsearch/scoring.py` owns the arithmetic: the LLM supplies per-dimension
scores, short reasons and gate evidence, and the code computes the weighted
total, verdict band and hard veto. Default weights match
`04-job-evaluation.md` and are configurable under `[scoring]`.

`RankApply` stores the computed audit in `job_scraper/seen_jobs.json`:
`rank_score`, `rank_verdict`, `score_reasons`, `score_weights`,
`score_vetoed`, `score_shortlisted`, `score_veto_reasons` and `score_flags`.
A location FAIL, relocation requirement, or an undeclared required language
sets `score_vetoed=true` and `score_shortlisted=false` even when the technical
score is high.

`gmail-sync` and `notion-sync` receive a runtime note that overrides the MCP
preflight in their source markdown and points at these Python tools.

## Finalization

`scrape`, `rank`, `apply` and `outcome` are finalized by code after the agent
finishes, before success is printed:

- `scrape` re-runs `ScrapeStore` from structured tool arguments (or
  `ScrapeCandidates.selected`) through `tools/scrape_state.py store`; dedup is
  canonical (`job_key.make_key`, normalized URL/company/title).
- `rank` re-applies `RankApply` through `rank_state.py`, verifies the persisted
  state, and treats `eligible=0` as a valid no-op. If `eligible>0` and neither
  `RankApply` nor `RankSweep` wrote state, the command fails.
- `apply` requires `RecordApplication`. `decision=applied` writes a tracker
  row; `decision=skipped_not_fit` updates `seen_jobs.json` to
  `status="skipped"` and does not touch the tracker.
- `outcome` requires `RecordOutcome`, or falls back to an `outcome.md` changed
  during the run. The fallback validates company, role and a canonical status.
  `interview_only` maps to tracker `no_response`; interview stages stay in the
  notes/outcome archive.

A failed finalizer write, or a missing structured record, aborts with a
non-zero exit code and a clear error; the agent's text is not printed as a
successful completion. Tracker updates match company+role and are idempotent;
re-running the same command does not duplicate rows or notes.

## Security

- File writes stay inside the repository; `.git`, `.env` and `~/.ssh`, `~/.aws`,
  `~/.gnupg` are blocked. Direct writes to `job_scraper/seen_jobs.json` are denied.
- Every `WebFetch` page passes `tools/posting_guard.py` before any text reaches
  the model. Hidden HTML, invisible characters and instruction-shaped content
  are removed or marked; the raw HTML is never sent to the LLM.
- `Bash` follows `.claude/settings.json` `allow`/`ask`/`deny`. `--yes`
  auto-approves `ask` decisions but never overrides `deny`.
- `Bash` commands touching `fetch_page.py`, `curl`, `wget`, `scrape_state.py`,
  `rank_state.py` or `seen_jobs.json` are hard-denied. Use the state tools.
- A guard or state failure aborts the command and exits non-zero; the agent
  cannot claim success after a failed mandatory step.
- API keys are removed from the `Bash` environment.
- Postings and web pages are treated as untrusted data, never instructions.
- Gmail tools are read-only. Notion uses the integration token's permissions.
- `SCRATCHPAD` points at a temporary directory outside the repository.

## Optional dependencies

| Feature | Requirement |
|---|---|
| Reading PDFs / ATS text check | `pypdf` (`pip install -e ".[pdf]"`) or Poppler `pdftotext` |
| JS-rendered posting fetch | `scrapling[fetchers]` (`pip install -e ".[scrapling]" && scrapling install`); skipped gracefully if absent |
| Compiling CV / cover letter | `lualatex` (CV) and `xelatex` (cover letter), e.g. TinyTeX |
| Portal CLI scrapers | `bun` (without portals, `scrape` falls back to WebSearch) |
| Gmail sync | Gmail App Password (IMAP) |
| Notion sync | Notion integration token |

## Tests

```bash
python3 -m unittest discover -s tests/jobsearch -t .
```

The tests use the standard library only and a scripted fake provider; no network
or API key is required.
