# Live LLM smoke test

This procedure proves the real LLM-backed path end to end:

```text
scrape -> rank -> apply
```

It is a manual, opt-in test. It uses a real provider and a real posting URL, so it
costs real tokens and network time. CI and the normal test suite do not run it.

The script never sends an application. It stops after `/apply` records the
application as `drafted` in the tracker.

## What it does

`scripts/live_smoke_test.py`:

1. Copies the working repository to a temporary directory.
2. Resets only the temporary copy's mutable pipeline state:
   `job_scraper/`, `job_search_tracker.csv`, and `documents/applications/`.
   The working repository is not modified.
3. Runs the existing `jobsearch` CLI in the temporary copy:
   `scrape`, then `rank --limit 1`, then `apply`.
4. Asserts the state files each command writes:
   - `job_scraper/seen_jobs.json` has exactly one scraped entry and the URL matches.
   - The same entry has a numeric `rank_score`, `score_weights`,
     `score_shortlisted`, and a `guard` verdict.
   - `job_search_tracker.csv` has exactly one row with status `drafted`.
   - The CV PDF is exactly 2 pages and the cover letter PDF is exactly 1 page.
   - Both PDFs pass `verify_pdf.py --pages` and `verify_layout.py`.
   - The archived posting exists under `documents/applications/<company>_<role>/`
     and contains a `## posting_guard` section with no hidden markup or invisible
     characters.
5. Prints evidence for each step, including the score, tracker row, PDF paths,
   verification output, and guard verdict.

Scrape does not persist a guard verdict itself. The script therefore verifies
the guard on the same posting through the `guard` field that `rank` stores in
`seen_jobs.json` and the cleaned `job_posting.md` archive written by `apply`.

## Prerequisites

- Python 3.11+ and the normal `jobsearch` setup.
- A real API key already configured through the existing jobsearch mechanism:
  export the environment variable named by `llm.api_key_env` in your config
  (`OPENAI_API_KEY` by default). Do not put the key in a file, command argument,
  or this document.
- One stable, real job posting URL that is still open. Provide it as the script
  argument or through `JOBSEARCH_SMOKE_POSTING_URL`.
- LaTeX with both `lualatex` and `xelatex` on `PATH`.
- Poppler with both `pdftotext` and `pdfinfo` on `PATH`, so
  `verify_layout.py` can perform the layout check.
- A working provider endpoint and model in your jobsearch config.

The script checks the key env, LaTeX, and Poppler before making any LLM call. It
prints the key variable name, never the key value.

The stock templates are assumed. If you have an active custom template that
uses a different compiler or page limit, run the same procedure manually or
update the assertions for that template.

## Run

From the repository root:

```bash
export OPENAI_API_KEY='...'
python scripts/live_smoke_test.py 'https://example.com/jobs/12345'
```

Or:

```bash
export JOBSEARCH_SMOKE_POSTING_URL='https://example.com/jobs/12345'
python scripts/live_smoke_test.py
```

To keep the successful temporary copy for inspection:

```bash
python scripts/live_smoke_test.py --keep-temp 'https://example.com/jobs/12345'
```

`/apply` may ask for confirmation before drafting. Keep the script running in a
terminal and answer the prompt. `--yes` is passed to the CLI for tool approvals,
but it deliberately does not bypass the workflow's content decision.

## Expected output

The temporary path is printed first. Each step then prints its evidence.

### Step a: scrape

```text
[a] scrape
  seen_jobs.json: 1 entry
  key: <company>_<role>
  title: ...
  company: ...
  url: ...
  token (scrape): tidak dilaporkan provider
```

The script fails here if `seen_jobs.json` does not contain exactly one entry, if
the supplied URL is not the stored URL, or if the CLI exits non-zero.

### Step b: rank

```text
[b] rank
  key: <company>_<role>
  rank_score: 78
  rank_verdict: ...
  score_shortlisted: True
  score_weights: {...}
  guard: clean
  token (rank): tidak dilaporkan provider
```

The score is read from the state written by the CLI finalizer, which replaces
the model's claimed score with `jobsearch/scoring.py`'s weighted result.

### Step c: apply

```text
[c] apply
  verified: cv/main_<company>_<role>.pdf -> 2 page(s), layout clean
    Verified cv/main_<company>_<role>.pdf (extractor: ..., pages: 2)
    layout: clean
  verified: cover_letters/cover_<company>_<role>.pdf -> 1 page(s), layout clean
    Verified cover_letters/cover_<company>_<role>.pdf (extractor: ..., pages: 1)
    layout: clean
  tracker: 1 baris, status drafted
  company/role: ... / ...
  cv_file: ...
  cover_letter_file: ...
  archive: documents/applications/<company>_<role>/job_posting.md
  posting_guard: ...
  token (apply): tidak dilaporkan provider
```

The script fails if the tracker has zero or more than one row, if the row is not
`drafted`, if either PDF is missing or has the wrong page count, if layout
verification is not clean, or if the posting archive lacks the guard section.

### Step d: token cost

The provider may return token usage, but the current `jobsearch` CLI does not
expose it to command output. In that case each step prints:

```text
token (<step>): tidak dilaporkan provider
```

If a future CLI/provider starts printing prompt/input and completion/output
tokens, the script reports them instead.

## Reading failures

The script exits non-zero at the first failed step and prints a line like:

```text
SMOKE FAIL [rank]: entry 'acme_ml_engineer' berstatus 'unreachable', bukan 'ranked'
```

The message names the step and the last relevant evidence. On failure the
temporary repo is kept and its path is printed, so you can inspect:

- `job_scraper/seen_jobs.json`
- `job_search_tracker.csv`
- `documents/applications/*/job_posting.md`
- generated `cv/` and `cover_letters/` files
- the captured command output in the failure report

On success the temporary repo is deleted unless `--keep-temp` was passed.

Common failures:

- **Prerequisite:** missing API key env, missing `lualatex`/`xelatex`, or missing
  Poppler tools.
- **Scrape:** the URL was not stored, the posting was unreachable, or the scrape
  workflow returned zero or multiple jobs. Use one open posting URL and retry.
- **Rank:** the posting was marked `unreachable` or `expired`, the finalizer did
  not store a score, or the guard verdict is absent.
- **Apply:** the model decided `skipped_not_fit` (no tracker row), PDF compilation
  failed, page counts/layout failed, or the posting archive/guard evidence is
  missing.

## Cost warning

This is not a free test. `scrape`, `rank`, and especially `apply` make real LLM
requests, and `apply` may use multiple steps and subagents. The script stops at
the first failed step to limit spend, but a successful run can still consume a
meaningful amount of tokens. Run it with a small, stable posting and your normal
model configuration.

## Safety notes

- The API key is read only from the environment variable already configured for
  `jobsearch`. The script never writes it to disk or prints it.
- The script resets only the temporary copy's pipeline state. Your working
  `seen_jobs.json`, tracker, documents, CVs, and cover letters are untouched.
- The script never calls an email, portal-submit, or application-send channel.
  The only write to the tracker is the normal `/apply` result at status
  `drafted`.
- Posting text remains untrusted. The workflow's existing `posting_guard`
  cleaning is exercised, and the script rejects archived postings that still
  contain hidden HTML, invisible characters, or hidden-content markers.

## Fetch escalation order & optional Scrapling layer

When fetching a live posting URL, `WebFetch` follows this escalation order (see `.claude/skills/job-application-assistant/09-web-research.md`):

1. Offline `manual_html` cache (if the user already imported the posting HTML).
2. Installed portal CLI `detail` command (when matching an installed portal skill).
3. Public ATS API adapter (`tools/ats_api.py` — Greenhouse, Lever, Ashby, Workable; respects `robots.txt`, runs `posting_guard`).
4. Lightweight HTML fetch (`tools/fetch_page.py`, `robots.txt` enforced on every hop) + **JSON-LD** `JobPosting` extraction.
5. **Optional Scrapling layer (`tools/scrapling_fetch.py`, `source: "scrapling"`)** — only for pages that are JS-rendered, empty, or title-only after ATS API and JSON-LD extraction (never for already-readable static pages, `robots.txt` refusals, or detected challenge pages). It runs `robots_check.gate()` first, escalates `Fetcher` (lightweight HTTP) -> `DynamicFetcher` (headless browser) with a bounded per-page timeout (`JOBSEARCH_SCRAPLING_TIMEOUT`, default `30s`), and passes rendered HTML through `posting_guard`.
6. Bounded `__NEXT_DATA__` fallback -> `WebSearch` for the employer's canonical careers URL -> manual HTML ingest (`jobsearch ingest-html` / `/scrape#manual-html`) -> mark `unreachable`.

Optional install:

```bash
pip install -e ".[scrapling]"
scrapling install
```

Limitations: Scrapling helps with JS-rendered ATS pages and simple bot checks. It does **not** bypass active anti-bot challenges or CAPTCHAs, and does **not** use rotating proxies. If Scrapling or its browser binaries are not installed, the layer is skipped with a clear message and the portal continues starting and running normally.
