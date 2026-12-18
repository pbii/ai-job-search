#!/usr/bin/env python3
"""Live LLM smoke test for scrape -> rank -> apply on one real posting URL.

The script never edits the working repository. It copies the repo to a temporary
directory, resets that copy's mutable pipeline state, and runs the existing
``jobsearch`` CLI there. The real API key is read only through the normal config
environment variable; it is never written to disk or printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TEMP_PREFIX = "jobsearch-live-smoke-"
IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".DS_Store",
    ".env",
    ".env.*",
)
REQUIRED_TOOLS = ("lualatex", "xelatex", "pdftotext", "pdfinfo")
HIDDEN_MARKERS = (
    "<!--",
    "<script",
    "<style",
    "display:none",
    "display: none",
    "aria-hidden=\"true\"",
)
INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
TOKEN_PATTERN = re.compile(
    r"(?is)\"?((?:prompt|input)_tokens)\"?\s*[:=]\s*(\d+).*?"
    r"\"?((?:completion|output)_tokens)\"?\s*[:=]\s*(\d+)"
)


class SmokeFailure(RuntimeError):
    def __init__(self, step: str, message: str, evidence: str = "") -> None:
        super().__init__(message)
        self.step = step
        self.evidence = evidence


def fail(step: str, message: str, evidence: str = "") -> None:
    raise SmokeFailure(step, message, evidence)


def tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.splitlines()[-lines:])


def normalize_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            parsed.query,
            "",
        )
    )


def cli_environment() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(REPO_ROOT) + (os.pathsep + existing if existing else "")
    )
    env.setdefault("NO_COLOR", "1")
    return env


def cli_command(root: Path, args: list[str]) -> list[str]:
    return [sys.executable, "-m", "jobsearch", "--root", str(root), *args]


def run_cli(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cli_command(root, args),
        cwd=str(root),
        env=cli_environment(),
        capture_output=True,
        text=True,
    )


def run_cli_streaming(root: Path, args: list[str]) -> tuple[int, str]:
    process = subprocess.Popen(
        cli_command(root, args),
        cwd=str(root),
        env=cli_environment(),
        stdin=None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    lines: deque[str] = deque(maxlen=120)
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end="", flush=True)
        lines.append(line.rstrip("\n"))
    return process.wait(), "\n".join(lines)


def prepare_config_environment() -> None:
    raw = os.environ.get("JOBSEARCH_CONFIG")
    if raw and not Path(raw).expanduser().is_absolute():
        os.environ["JOBSEARCH_CONFIG"] = str(
            (Path.cwd() / raw).expanduser().resolve()
        )


def check_prerequisites() -> None:
    from jobsearch.config import load as load_config
    from jobsearch.errors import JobSearchError

    try:
        cfg = load_config(os.environ.get("JOBSEARCH_CONFIG") or None)
    except JobSearchError as exc:
        fail("prerequisite", f"config jobsearch tidak bisa dibaca: {exc}")
    if not cfg.api_key():
        fail(
            "prerequisite",
            f"API key LLM belum diset di env {cfg.llm.api_key_env}.",
            f"Set {cfg.llm.api_key_env} lewat environment seperti biasa untuk jobsearch.",
        )
    missing = [name for name in REQUIRED_TOOLS if shutil.which(name) is None]
    if missing:
        fail(
            "prerequisite",
            "tool wajib tidak ditemukan di PATH: " + ", ".join(missing),
            "Install LaTeX (lualatex + xelatex) dan Poppler (pdftotext + pdfinfo).",
        )


def copy_repo(destination: Path) -> Path:
    root = destination / "repo"
    shutil.copytree(REPO_ROOT, root, ignore=IGNORE)
    shutil.rmtree(root / "job_scraper", ignore_errors=True)
    (root / "job_scraper").mkdir(parents=True, exist_ok=True)
    (root / "job_search_tracker.csv").unlink(missing_ok=True)
    shutil.rmtree(root / "documents" / "applications", ignore_errors=True)
    return root


def load_seen(root: Path) -> dict:
    path = root / "job_scraper" / "seen_jobs.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail("state", f"tidak bisa membaca {path}: {exc}")
    seen = data.get("seen") if isinstance(data, dict) and "seen" in data else data
    if not isinstance(seen, dict):
        fail("state", f"{path} bukan state JSON yang valid")
    return seen


def entry_for_url(seen: dict, url: str, step: str = "scrape") -> tuple[str, dict]:
    target = normalize_url(url)
    for key, entry in seen.items():
        if not isinstance(entry, dict):
            continue
        if normalize_url(str(entry.get("url") or "")) == target:
            return str(key), entry
    fail(
        step,
        f"URL posting tidak ditemukan di seen_jobs.json: {url}",
        "Isi seen_jobs.json: " + json.dumps(seen, ensure_ascii=False)[:1500],
    )


def report_tokens(step: str, output: str) -> None:
    match = TOKEN_PATTERN.search(output)
    if match:
        print(
            f"  token ({step}): in={match.group(2)} out={match.group(4)} "
            f"({match.group(1)}/{match.group(3)})"
        )
    else:
        print(f"  token ({step}): tidak dilaporkan provider")


def step_scrape(root: Path, url: str) -> tuple[str, dict]:
    print("\n[a] scrape")
    result = run_cli(root, ["--yes", "scrape", url])
    output = result.stdout + result.stderr
    if result.returncode != 0:
        fail("scrape", f"jobsearch scrape gagal (exit {result.returncode})", tail(output))
    seen = load_seen(root)
    if len(seen) != 1:
        fail(
            "scrape",
            f"seen_jobs.json harus berisi tepat 1 entry, ditemukan {len(seen)}",
            json.dumps(seen, ensure_ascii=False, indent=2)[:2500],
        )
    key, entry = entry_for_url(seen, url)
    if entry.get("status") != "new":
        fail(
            "scrape",
            f"entry hasil scrape berstatus {entry.get('status')!r}, bukan 'new'",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    print("  seen_jobs.json: 1 entry")
    print(f"  key: {key}")
    print(f"  title: {entry.get('title')}")
    print(f"  company: {entry.get('company')}")
    print(f"  url: {entry.get('url')}")
    if "posting_guard" in output.lower() or "posting guard" in output.lower():
        for line in output.splitlines():
            if "posting_guard" in line.lower() or "posting guard" in line.lower():
                print(f"  guard log: {line.strip()}")
    else:
        print(
            "  guard log: scrape tidak mencetak verdict guard; guard diverifikasi "
            "dari field rank dan arsip apply di langkah berikutnya"
        )
    report_tokens("scrape", output)
    return key, entry


def step_ingest_html(root: Path, html_file: Path, url: str = "") -> tuple[str, dict]:
    print("\n[a] ingest-html")
    cli_args = ["ingest-html", str(html_file)]
    if url:
        cli_args.extend(["--url", url])
    result = run_cli(root, cli_args)
    output = result.stdout + result.stderr
    if result.returncode != 0:
        fail("scrape", f"jobsearch ingest-html gagal (exit {result.returncode})", tail(output))
    seen = load_seen(root)
    if len(seen) != 1:
        fail(
            "scrape",
            f"seen_jobs.json harus berisi tepat 1 entry, ditemukan {len(seen)}",
            json.dumps(seen, ensure_ascii=False, indent=2)[:2500],
        )
    if url:
        key, entry = entry_for_url(seen, url)
    else:
        raw_key, raw_entry = next(iter(seen.items()))
        key, entry = str(raw_key), raw_entry
    if entry.get("status") != "new":
        fail(
            "scrape",
            f"entry hasil ingest-html berstatus {entry.get('status')!r}, bukan 'new'",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    if entry.get("source") != "manual_html":
        fail(
            "scrape",
            f"entry hasil ingest-html bersource {entry.get('source')!r}, bukan 'manual_html'",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    print("  seen_jobs.json: 1 entry (manual_html)")
    print(f"  key: {key}")
    print(f"  title: {entry.get('title')}")
    print(f"  company: {entry.get('company')}")
    print(f"  url: {entry.get('url')}")
    print(f"  guard: {entry.get('guard')}")
    return key, entry


def step_rank(root: Path, url: str) -> dict:
    print("\n[b] rank")
    result = run_cli(root, ["--yes", "rank", "--limit", "1"])
    output = result.stdout + result.stderr
    if result.returncode != 0:
        fail("rank", f"jobsearch rank gagal (exit {result.returncode})", tail(output))
    seen = load_seen(root)
    key, entry = entry_for_url(seen, url, "rank")
    if entry.get("status") != "ranked":
        fail(
            "rank",
            f"entry {key!r} berstatus {entry.get('status')!r}, bukan 'ranked'",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    score = entry.get("rank_score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        fail(
            "rank",
            f"rank_score tidak tersimpan sebagai angka: {score!r}",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    if "score_shortlisted" not in entry:
        fail(
            "rank",
            "score_shortlisted tidak tersimpan di seen_jobs.json",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    if not isinstance(entry.get("score_weights"), dict):
        fail(
            "rank",
            "score_weights tidak tersimpan; skor bukan dari scoring.py",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    guard = entry.get("guard")
    if not isinstance(guard, str) or not guard.strip():
        fail(
            "rank",
            "field guard tidak tersimpan; posting_guard tidak terbukti berjalan",
            json.dumps(entry, ensure_ascii=False, indent=2),
        )
    print(f"  key: {key}")
    print(f"  rank_score: {score}")
    print(f"  rank_verdict: {entry.get('rank_verdict')}")
    print(f"  score_shortlisted: {entry.get('score_shortlisted')}")
    print(f"  score_weights: {entry.get('score_weights')}")
    print(f"  guard: {guard}")
    report_tokens("rank", output)
    return entry


def tracker_rows(root: Path) -> list[dict[str, str]]:
    from jobsearch import tracker

    _, rows = tracker.load_tracker(root)
    return rows


def pdf_from_tracker_path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = root / path
    if path.suffix.lower() != ".pdf":
        path = path.with_suffix(".pdf")
    if not path.is_file():
        fail("apply", f"PDF hasil apply tidak ditemukan: {path}")
    return path


def verify_pdf(root: Path, pdf: Path, pages: int) -> str:
    relative = pdf.relative_to(root).as_posix()
    result = run_cli(root, ["verify", relative, "--pages", str(pages)])
    output = result.stdout + result.stderr
    if result.returncode != 0:
        fail(
            "apply",
            f"verifikasi PDF gagal untuk {relative} (exit {result.returncode})",
            tail(output),
        )
    if not re.search(rf"pages:\s+{pages}\b", output):
        fail(
            "apply",
            f"verify_pdf tidak melaporkan tepat {pages} halaman untuk {relative}",
            tail(output),
        )
    if "layout: clean" not in output:
        fail(
            "apply",
            f"verify_layout tidak melaporkan layout bersih untuk {relative}",
            tail(output),
        )
    print(f"  verified: {relative} -> {pages} page(s), layout clean")
    for line in output.splitlines():
        if line.startswith("Verified ") or line.startswith("layout:"):
            print(f"    {line.strip()}")
    return output


def check_guard_archive(root: Path) -> str:
    archives = sorted((root / "documents" / "applications").glob("*/job_posting.md"))
    if len(archives) != 1:
        fail(
            "apply",
            f"harus ada tepat 1 arsip posting baru, ditemukan {len(archives)}",
            "\n".join(str(path) for path in archives),
        )
    archive = archives[0]
    text = archive.read_text(encoding="utf-8", errors="replace")
    if "## posting_guard" not in text:
        fail(
            "apply",
            f"{archive} tidak memuat bagian ## posting_guard",
            tail(text),
        )
    lowered = text.lower()
    found = [marker for marker in HIDDEN_MARKERS if marker in lowered]
    if found:
        fail(
            "apply",
            "arsip posting masih memuat markup/payload tersembunyi: "
            + ", ".join(found),
            tail(text),
        )
    if INVISIBLE_CHARS.search(text):
        fail(
            "apply",
            "arsip posting masih memuat karakter tak terlihat setelah guard",
            tail(text),
        )
    section = text.split("## posting_guard", 1)[1]
    guard_lines = [line.strip() for line in section.splitlines() if line.strip()][:4]
    print(f"  archive: {archive.relative_to(root).as_posix()}")
    print("  posting_guard: " + " | ".join(guard_lines))
    return "\n".join(guard_lines)


def step_apply(root: Path, url: str) -> None:
    print("\n[c] apply")
    before = tracker_rows(root)
    if before:
        fail(
            "apply",
            f"tracker temp harus kosong sebelum apply, ditemukan {len(before)} baris",
            json.dumps(before, ensure_ascii=False, indent=2),
        )

    code, output = run_cli_streaming(root, ["--yes", "apply", url])
    if code != 0:
        fail("apply", f"jobsearch apply gagal (exit {code})", tail(output))

    rows = tracker_rows(root)
    if len(rows) != 1:
        fail(
            "apply",
            f"tracker harus bertambah tepat 1 baris, ditemukan {len(rows)}",
            json.dumps(rows, ensure_ascii=False, indent=2),
        )
    row = rows[0]
    if row.get("status") != "drafted":
        fail(
            "apply",
            f"baris tracker berstatus {row.get('status')!r}, bukan 'drafted'",
            json.dumps(row, ensure_ascii=False, indent=2),
        )
    for field in ("company", "role", "cv_file", "cover_letter_file"):
        if not row.get(field):
            fail(
                "apply",
                f"kolom tracker {field} kosong setelah apply",
                json.dumps(row, ensure_ascii=False, indent=2),
            )

    cv_pdf = pdf_from_tracker_path(root, row["cv_file"])
    cover_pdf = pdf_from_tracker_path(root, row["cover_letter_file"])
    cv_output = verify_pdf(root, cv_pdf, 2)
    cover_output = verify_pdf(root, cover_pdf, 1)
    guard = check_guard_archive(root)

    print("  tracker: 1 baris, status drafted")
    print(f"  company/role: {row.get('company')} / {row.get('role')}")
    print(f"  cv_file: {row.get('cv_file')} -> {cv_pdf.relative_to(root).as_posix()}")
    print(
        f"  cover_letter_file: {row.get('cover_letter_file')} -> "
        f"{cover_pdf.relative_to(root).as_posix()}"
    )
    print(f"  guard: {guard}")
    report_tokens("apply", output + "\n" + cv_output + "\n" + cover_output)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Live LLM smoke test: scrape (or --html-file ingest) -> rank -> apply on one posting.",
    )
    parser.add_argument(
        "url",
        nargs="?",
        help="URL posting nyata; bisa juga dari JOBSEARCH_SMOKE_POSTING_URL (opsional jika --html-file memuat canonical/og:url)",
    )
    parser.add_argument(
        "--html-file",
        type=Path,
        default=None,
        help="file HTML lowongan lokal untuk jalur ingest-html sebagai pengganti tahap scrape",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="pertahankan salinan repo temp setelah run sukses",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    url = (args.url or os.environ.get("JOBSEARCH_SMOKE_POSTING_URL", "")).strip()
    html_file: Path | None = None
    if args.html_file is not None:
        html_file = args.html_file.expanduser().resolve()
        if not html_file.is_file():
            print(
                f"SMOKE FAIL [prerequisite]: file HTML tidak ditemukan: {html_file}",
                file=sys.stderr,
            )
            return 2
        if url and not url.startswith(("http://", "https://")):
            print(
                f"SMOKE FAIL [prerequisite]: URL harus http(s): {url!r}",
                file=sys.stderr,
            )
            return 2
    else:
        if not url:
            print(
                "SMOKE FAIL [prerequisite]: berikan 1 URL posting sebagai argumen, "
                "set JOBSEARCH_SMOKE_POSTING_URL, atau gunakan --html-file.",
                file=sys.stderr,
            )
            return 2
        if not url.startswith(("http://", "https://")):
            print(
                f"SMOKE FAIL [prerequisite]: URL harus http(s): {url!r}",
                file=sys.stderr,
            )
            return 2

    prepare_config_environment()
    try:
        check_prerequisites()
    except SmokeFailure as exc:
        print(f"SMOKE FAIL [{exc.step}]: {exc}", file=sys.stderr)
        if exc.evidence:
            print("Last evidence:\n" + exc.evidence, file=sys.stderr)
        return 2

    temporary = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    keep = bool(args.keep_temp)
    try:
        print(f"temp repo: {temporary / 'repo'}")
        if html_file is not None:
            print(f"html file: {html_file}")
        if url:
            print(f"posting: {url}")
        root = copy_repo(temporary)
        if html_file is not None:
            _, entry = step_ingest_html(root, html_file, url)
            target_url = str(entry.get("url") or url)
        else:
            step_scrape(root, url)
            target_url = url
        step_rank(root, target_url)
        step_apply(root, target_url)
        print("\nLIVE SMOKE PASS")
        print("  exactly 1 posting; application recorded as drafted, not sent")
        print("  work repo state was not modified")
        return 0
    except SmokeFailure as exc:
        keep = True
        print(f"\nSMOKE FAIL [{exc.step}]: {exc}", file=sys.stderr)
        if exc.evidence:
            print("Last evidence:\n" + exc.evidence, file=sys.stderr)
        print(f"temp repo dipertahankan untuk inspeksi: {temporary / 'repo'}", file=sys.stderr)
        return 1
    finally:
        if not keep:
            shutil.rmtree(temporary, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
