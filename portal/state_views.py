"""Read-only views over the state owned by the CLI."""

from __future__ import annotations

import unicodedata
from pathlib import Path

from jobsearch import tracker, workflow_state
from jobsearch.errors import JobSearchError

from . import approvals
from .paths import VERIFY_DIRS, resolve_repo_path

PIPELINE_KEYS = ("new", "ranked", "shortlisted")
APPROVAL_KEYS = ("drafted", "approved", "skipped")
APPLICATION_KEYS = ("applied", "interview", "offer", "hired", "rejected", "no_response")
PREVIEW_MAX_CHARS = 12_000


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


def _norm_pair(company: object, role: object) -> tuple[str, str]:
    c = unicodedata.normalize("NFC", str(company or "").strip()).casefold()
    r = unicodedata.normalize("NFC", str(role or "").strip()).casefold()
    return c, r


def _approval_index(root: Path) -> tuple[dict[str, dict], dict[tuple[str, str], dict]]:
    by_url: dict[str, dict] = {}
    by_pair: dict[tuple[str, str], dict] = {}
    for item in approvals.list_applications(root):
        url = str(item.get("url") or "").strip().rstrip("/")
        if url and url not in by_url:
            by_url[url] = item
        pair = _norm_pair(item.get("company"), item.get("role"))
        if pair != ("", "") and pair not in by_pair:
            by_pair[pair] = item
    return by_url, by_pair


def dashboard(root: Path) -> dict:
    seen = load_seen(root)
    rows = load_tracker_rows(root)
    counts = {key: 0 for key in PIPELINE_KEYS + APPROVAL_KEYS + APPLICATION_KEYS}

    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status in ("new", "ranked"):
            counts[status] += 1
        if status == "ranked" and entry.get("score_shortlisted") is True:
            counts["shortlisted"] += 1

    for key, value in approvals.status_counts(root).items():
        if key in APPROVAL_KEYS:
            counts[key] = value

    for row in rows:
        status = _tracker_status(row)
        if status in APPLICATION_KEYS:
            counts[status] += 1

    _, by_pair = _approval_index(root)
    latest_raw = sorted(
        rows,
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )[:5]
    latest = []
    for row in latest_raw:
        item = dict(row)
        matched = by_pair.get(_norm_pair(item.get("company"), item.get("role")))
        if matched is not None:
            raw_status = str(item.get("status") or "").strip().casefold()
            if (raw_status == "drafted" and matched["status"] == "approved") or (
                raw_status in {"drafted", "withdrawn"} and matched["status"] == "skipped"
            ):
                item["status"] = matched["status"]
        latest.append(item)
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
    by_url, by_pair = _approval_index(root)
    rows = []
    for key, entry in seen.items():
        if not isinstance(entry, dict) or entry.get("status") != "ranked":
            continue
        shortlisted = entry.get("score_shortlisted") is True
        if shortlisted_only and not shortlisted:
            continue
        url = str(entry.get("url") or "").strip()
        title = entry.get("title") or "-"
        company = entry.get("company") or "-"
        matched = by_url.get(url.rstrip("/")) if url else None
        if matched is None:
            matched = by_pair.get(_norm_pair(company, title))
        rows.append(
            {
                "key": key,
                "title": title,
                "company": company,
                "score": entry.get("rank_score"),
                "verdict": entry.get("rank_verdict") or "-",
                "reasons": entry.get("score_reasons") or {},
                "veto_reasons": entry.get("score_veto_reasons") or [],
                "shortlisted": shortlisted,
                "url": url,
                "app_id": matched["id"] if matched else None,
                "app_status": matched["status"] if matched else None,
            }
        )
    rows.sort(
        key=lambda row: (row["score"] if isinstance(row["score"], (int, float)) else -1),
        reverse=True,
    )
    return rows


def _preview_text(path: Path | None) -> tuple[str, str]:
    if path is None:
        return "", ""
    if path.suffix.lower() == ".pdf":
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(str(path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
            if text:
                if len(text) > PREVIEW_MAX_CHARS:
                    text = text[:PREVIEW_MAX_CHARS] + "\n… [dipotong]"
                return text, ""
        except Exception:  # noqa: BLE001 - graceful fallback when pypdf unavailable/unreadable
            pass
        return "", "Pratinjau teks PDF tidak tersedia; gunakan tombol unduh atau Verify."
    try:
        data = path.read_bytes()
    except OSError:
        return "", "File tidak dapat dibaca."
    if b"\x00" in data[:4096]:
        return "", "Pratinjau tidak tersedia untuk file biner."
    text = data.decode("utf-8", errors="replace").strip()
    if len(text) > PREVIEW_MAX_CHARS:
        text = text[:PREVIEW_MAX_CHARS] + "\n… [dipotong]"
    return text, ""


def _pdf_counterpart(root: Path, raw_path: str) -> str | None:
    if not raw_path:
        return None
    candidate_rel = Path(raw_path).with_suffix(".pdf").as_posix()
    if candidate_rel == raw_path:
        return None
    resolved = resolve_repo_path(root, candidate_rel, allowed_dirs=VERIFY_DIRS)
    return candidate_rel if resolved is not None else None


def apply_review_items(
    root: Path,
    *,
    status_filter: str | None = None,
) -> list[dict]:
    items = approvals.list_applications(root, status_filter=status_filter)
    result = []
    for item in items:
        entry = dict(item)
        cv_rel = entry.get("cv_file") or ""
        cover_rel = entry.get("cover_letter_file") or ""
        cv_resolved = (
            resolve_repo_path(root, cv_rel, allowed_dirs=VERIFY_DIRS) if cv_rel else None
        )
        cover_resolved = (
            resolve_repo_path(root, cover_rel, allowed_dirs=VERIFY_DIRS)
            if cover_rel
            else None
        )
        cv_preview, cv_note = _preview_text(cv_resolved)
        cover_preview, cover_note = _preview_text(cover_resolved)
        entry["cv_exists"] = cv_resolved is not None
        entry["cover_exists"] = cover_resolved is not None
        entry["cv_pdf"] = _pdf_counterpart(root, cv_rel)
        entry["cover_letter_pdf"] = _pdf_counterpart(root, cover_rel)
        entry["cv_preview"] = cv_preview
        entry["cv_preview_note"] = cv_note
        entry["cover_preview"] = cover_preview
        entry["cover_preview_note"] = cover_note
        updated = str(entry.get("updated_at") or entry.get("created_at") or "")
        entry["date_display"] = updated[:10] if len(updated) >= 10 else "-"
        result.append(entry)
    return result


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
