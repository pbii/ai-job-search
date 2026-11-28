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
timeout = 120.0

[search]
provider = "duckduckgo"   # duckduckgo (no key) | brave | tavily
api_key_env = "SEARCH_API_KEY"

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
`JOBSEARCH_GMAIL_USER`, `JOBSEARCH_GMAIL_PASSWORD_ENV`,
`JOBSEARCH_NOTION_TOKEN_ENV`.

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

## Tools

The agent exposes the same tool names the `.claude` prompts use:

- `Read`, `Write`, `Edit`, `Glob`, `Grep`
- `Bash` (approval follows `.claude/settings.json`)
- `WebFetch` (browser headers + robots.txt via `tools/fetch_page.py`)
- `WebSearch` (DuckDuckGo by default, Brave/Tavily with a key)
- `AskUserQuestion`
- `Agent` / `Task` (subagents from `.claude/agents/*.md`)
- `Skill` (loads `.claude/skills/*/SKILL.md` or `.agents/skills/*/SKILL.md`)
- `GmailLabels`, `GmailSearch`, `GmailGet` (IMAP, read-only; replaces the Gmail MCP)
- `NotionAPI` (Notion REST; replaces the Notion MCP)

`gmail-sync` and `notion-sync` receive a runtime note that overrides the MCP
preflight in their source markdown and points at these Python tools.

## Security

- File writes stay inside the repository; `.git`, `.env` and `~/.ssh`, `~/.aws`,
  `~/.gnupg` are blocked.
- `Bash` follows `.claude/settings.json` `allow`/`ask`/`deny`. `--yes`
  auto-approves `ask` decisions but never overrides `deny`.
- API keys are removed from the `Bash` environment.
- Postings and web pages are treated as untrusted data, never instructions.
- Gmail tools are read-only. Notion uses the integration token's permissions.
- `SCRATCHPAD` points at a temporary directory outside the repository.

## Optional dependencies

| Feature | Requirement |
|---|---|
| Reading PDFs / ATS text check | `pypdf` (`pip install -e ".[pdf]"`) or Poppler `pdftotext` |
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
