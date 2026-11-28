"""Read-only views over the state owned by the CLI."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from jobsearch import tracker, workflow_state
from jobsearch.errors import JobSearchError

PIPELINE_KEYS = ("new", "ranked", "shortlisted")
APPLICATION_KEYS = ("applied", "interview", "offer", "hired", "rejected", "no_response")
DOWNLOAD_DIRS = ("cv", "cover_letters", "documents", "reports")


def load_seen(root: Path) -> dict:
    try:
        _, seen = workflow_state.load_state(root)
    except JobSearchError:
        return {}
    return seen if isinstance(seen, dict) else {}


def load_tracker_rows(root: Path) -> list[dict]:
    try:
        _, rows = tracker.load_tracker(root)
    except JobSearchError:
        return []
    return rows


def _tracker_status(row: dict) -> str:
    try:
        return tracker.map_outcome_status(row.get("status"))
    except ValueError:
        return ""


def dashboard(root: Path) -> dict:
    seen = load_seen(root)
    rows = load_tracker_rows(root)
    counts = {key: 0 for key in PIPELINE_KEYS + APPLICATION_KEYS}

    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status in ("new", "ranked"):
            counts[status] += 1
        if status == "ranked" and entry.get("score_shortlisted") is True:
            counts["shortlisted"] += 1

    for row in rows:
        status = _tracker_status(row)
        if status in APPLICATION_KEYS:
            counts[status] += 1

    latest = sorted(
        rows,
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )[:5]
    return {"counts": counts, "latest": latest}


def scrape_rows(root: Path) -> list[dict]:
    seen = load_seen(root)
    rows = []
    for key, entry in seen.items():
        if not isinstance(entry, dict):
            continue
        rows.append(
            {
                "key": key,
                "portal": entry.get("portal") or "-",
                "title": entry.get("title") or "-",
                "company": entry.get("company") or "-",
                "fit": entry.get("fit") or "-",
                "status": entry.get("status") or "-",
                "url": entry.get("url") or "",
            }
        )
    rows.sort(
        key=lambda row: (str(row.get("status")), str(row.get("title")).casefold())
    )
    return rows


def rank_rows(root: Path, shortlisted_only: bool = False) -> list[dict]:
    seen = load_seen(root)
    rows = []
    for key, entry in seen.items():
        if not isinstance(entry, dict) or entry.get("status") != "ranked":
            continue
        shortlisted = entry.get("score_shortlisted") is True
        if shortlisted_only and not shortlisted:
            continue
        rows.append(
            {
                "key": key,
                "title": entry.get("title") or "-",
                "company": entry.get("company") or "-",
                "score": entry.get("rank_score"),
                "verdict": entry.get("rank_verdict") or "-",
                "reasons": entry.get("score_reasons") or {},
                "veto_reasons": entry.get("score_veto_reasons") or [],
                "shortlisted": shortlisted,
                "url": entry.get("url") or "",
            }
        )
    rows.sort(
        key=lambda row: (row["score"] if isinstance(row["score"], (int, float)) else -1),
        reverse=True,
    )
    return rows


def safe_download_path(root: Path, raw_path: str) -> Path | None:
    if not raw_path or raw_path.startswith(("/", "\\")):
        return None
    if ".." in PurePosixPath(raw_path).parts:
        return None
    try:
        candidate = (root / raw_path).resolve()
    except OSError:
        return None
    for directory in DOWNLOAD_DIRS:
        try:
            base = (root / directory).resolve()
        except OSError:
            continue
        if candidate.is_relative_to(base) and candidate.is_file():
            return candidate
    return None


def tracker_applications(root: Path) -> list[dict]:
    rows = load_tracker_rows(root)
    rows.sort(
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )
    return rows


def outcome_history(root: Path, limit: int = 8) -> list[dict]:
    rows = load_tracker_rows(root)
    rows.sort(
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )
    return rows[: max(0, limit)]


def pdf_options(root: Path) -> list[dict]:
    options = []
    for directory in ("cv", "cover_letters"):
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.pdf")):
            options.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "name": path.name,
                }
            )
    return options


def safe_pdf_path(root: Path, raw_path: str) -> Path | None:
    if not raw_path or raw_path.startswith(("/", "\\")):
        return None
    if ".." in PurePosixPath(raw_path).parts:
        return None
    try:
        candidate = (root / raw_path).resolve()
    except OSError:
        return None
    for directory in ("cv", "cover_letters"):
        try:
            base = (root / directory).resolve()
        except OSError:
            continue
        if candidate.is_relative_to(base) and candidate.is_file():
            return candidate
    return None


def portal_skills(root: Path) -> list[dict]:
    rows = []
    for relative in (".claude/skills", ".agents/skills"):
        base = root / relative
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*/SKILL.md")):
            text = ""
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                pass
            rows.append(
                {
                    "name": path.parent.name,
                    "source": relative,
                    "path": path.relative_to(root).as_posix(),
                    "description": _frontmatter_value(text, "description"),
                }
            )
    return rows


def _frontmatter_value(text: str, key: str) -> str:
    if not text.startswith("---"):
        return ""
    for line in text.split("---", 2)[1].splitlines():
        if line.strip().startswith(f"{key}:"):
            return line.split(":", 1)[1].strip()
    return ""


def template_manifests(root: Path) -> list[dict]:
    base = root / "templates"
    if not base.is_dir():
        return []
    active_text = ""
    for relative in (
        ".claude/skills/job-application-assistant/05-cv-templates.md",
        ".claude/skills/job-application-assistant/06-cover-letter-templates.md",
    ):
        try:
            active_text += (root / relative).read_text(encoding="utf-8")
        except OSError:
            pass
    rows = []
    for path in sorted(base.glob("*/*/TEMPLATE.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        name = path.parent.name
        rows.append(
            {
                "name": name,
                "type": path.parent.parent.name,
                "path": path.relative_to(root).as_posix(),
                "active": name in active_text,
            }
        )
    return rows


def integration_status(cfg) -> dict:
    if cfg is None:
        return {"gmail": False, "notion": False}
    return {
        "gmail": bool(cfg.gmail.username and cfg.gmail_password()),
        "notion": bool(cfg.notion_token()),
    }
