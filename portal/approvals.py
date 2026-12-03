"""Persistent approve-first application state for the local portal.

Tracks applications through ``drafted`` -> ``approved`` -> ``applied`` /
``skipped`` in ``job_scraper/apply_approvals.json`` and synchronizes manual
submissions and skips with ``jobsearch.tracker`` and ``jobsearch.workflow_state``.
The portal never submits applications or sends emails automatically.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jobsearch import tracker, workflow_state
from jobsearch.errors import JobSearchError

from . import billing, saas_db


class QuotaExceededError(ValueError):
    """Raised when a user's monthly application quota is exhausted and the item is queued."""

STATE_RELATIVE_PATH = Path("job_scraper") / "apply_approvals.json"
VALID_STATUSES = ("drafted", "approved", "applied", "skipped")
_FINAL_TRACKER_STATUSES = set(tracker.FINAL_STATUSES) | {"no response", "offer declined"}
_FORWARD_TRACKER_STATUSES = {
    "applied",
    "interview",
    "offer",
    "hired",
    "rejected",
    "no_response",
    "no response",
    "offer_declined",
    "offer declined",
}

_LOCK = threading.Lock()

_SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[redacted-key]"),
    (
        re.compile(r"(api[_-]?key|token|password|secret)\s*[:=]\s*\S+", re.IGNORECASE),
        r"\1=[redacted]",
    ),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[redacted-email]",
    ),
)

_TAILORING_HEADING_RE = re.compile(
    r"^#{2,4}\s*(?:Key Tailoring Decisions|Keputusan Tailoring|Tailoring Decisions)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
_NEXT_HEADING_RE = re.compile(r"^#{1,4}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_text(value: Any) -> str:
    return unicodedata.normalize("NFC", str(value or "").strip()).casefold()


def _sanitize_text(value: Any, *, max_len: int = 300) -> str:
    cleaned = " ".join(str(value or "").split())
    if not cleaned:
        return ""
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def make_app_id(company: str, role: str) -> str:
    """Return a deterministic, URL-safe identifier for a company+role pair."""
    base = re.sub(r"[^a-z0-9]+", "-", f"{company}-{role}".lower()).strip("-")
    base = base[:48].strip("-") or "application"
    digest = hashlib.sha1(
        f"{_norm_text(company)}\0{_norm_text(role)}".encode("utf-8")
    ).hexdigest()[:8]
    return f"{base}-{digest}"


def extract_tailoring_decisions(
    text: str,
    *,
    explicit: Any = None,
    notes: str = "",
    limit: int = 5,
) -> list[str]:
    """Extract 3-5 sanitized tailoring decision bullets from an apply run."""
    items: list[str] = []
    if isinstance(explicit, list):
        for raw in explicit:
            cleaned = _sanitize_text(raw, max_len=240)
            if cleaned and cleaned not in items:
                items.append(cleaned)
            if len(items) >= limit:
                return items

    body = str(text or "")
    match = _TAILORING_HEADING_RE.search(body)
    section = ""
    if match:
        rest = body[match.end() :]
        next_heading = _NEXT_HEADING_RE.search(rest)
        section = rest[: next_heading.start()] if next_heading else rest
    else:
        section = body

    for line in section.splitlines():
        bullet = _BULLET_RE.match(line)
        if not bullet:
            continue
        cleaned = _sanitize_text(bullet.group(1), max_len=240)
        if cleaned and cleaned not in items:
            items.append(cleaned)
        if len(items) >= limit:
            break

    if not items and notes:
        for chunk in str(notes).split("|"):
            cleaned = _sanitize_text(chunk, max_len=240)
            if cleaned and cleaned.lower() != "redrafted" and cleaned not in items:
                items.append(cleaned)
            if len(items) >= limit:
                break

    return items[:limit]


def state_path(root: Path) -> Path:
    return Path(root) / STATE_RELATIVE_PATH


def _load_raw(root: Path) -> dict[str, dict[str, Any]]:
    path = state_path(root)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    apps = payload.get("applications") if isinstance(payload, dict) else None
    if not isinstance(apps, dict):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for app_id, entry in apps.items():
        if isinstance(app_id, str) and isinstance(entry, dict):
            normalized = _normalize_entry(app_id, entry)
            if normalized is not None:
                result[app_id] = normalized
    return result


def _normalize_entry(app_id: str, entry: dict[str, Any]) -> dict[str, Any] | None:
    company = _sanitize_text(entry.get("company"), max_len=200)
    role = _sanitize_text(entry.get("role"), max_len=200)
    if not company or not role:
        return None
    status = str(entry.get("status") or "drafted").strip().lower()
    if status not in VALID_STATUSES:
        status = "drafted"
    decisions = [
        _sanitize_text(item, max_len=240)
        for item in (entry.get("tailoring_decisions") or [])
        if _sanitize_text(item, max_len=240)
    ][:5]
    raw_fit = entry.get("fit_rating")
    fit_rating: int | float | str | None = None
    if isinstance(raw_fit, (int, float)) and not isinstance(raw_fit, bool):
        fit_rating = raw_fit
    elif isinstance(raw_fit, str) and raw_fit.strip():
        fit_rating = _sanitize_text(raw_fit, max_len=32)
    url = str(entry.get("url") or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = ""
    return {
        "id": app_id,
        "company": company,
        "role": role,
        "url": url,
        "status": status,
        "cv_file": str(entry.get("cv_file") or "").strip(),
        "cover_letter_file": str(entry.get("cover_letter_file") or "").strip(),
        "fit_rating": fit_rating,
        "tailoring_decisions": decisions,
        "revision_note": _sanitize_text(entry.get("revision_note"), max_len=300),
        "created_at": str(entry.get("created_at") or "").strip() or None,
        "updated_at": str(entry.get("updated_at") or "").strip() or None,
        "approved_at": str(entry.get("approved_at") or "").strip() or None,
        "applied_at": str(entry.get("applied_at") or "").strip() or None,
        "skipped_at": str(entry.get("skipped_at") or "").strip() or None,
    }


def _save_raw(root: Path, applications: dict[str, dict[str, Any]]) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "applications": applications}
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".apply_approvals.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _tracker_rows(root: Path) -> list[dict[str, str]]:
    try:
        _, rows = tracker.load_tracker(Path(root))
    except JobSearchError:
        return []
    return rows


def _latest_matching_tracker_row(
    rows: list[dict[str, str]],
    company: str,
    role: str,
) -> dict[str, str] | None:
    target = (_norm_text(company), _norm_text(role))
    matches = [
        row
        for row in rows
        if (_norm_text(row.get("company")), _norm_text(row.get("role"))) == target
    ]
    if not matches:
        return None
    for row in reversed(matches):
        status = str(row.get("status") or "").strip().casefold()
        if status not in _FINAL_TRACKER_STATUSES:
            return row
    return matches[-1]


def _entry_from_tracker_row(row: dict[str, str]) -> dict[str, Any] | None:
    company = _sanitize_text(row.get("company"), max_len=200)
    role = _sanitize_text(row.get("role"), max_len=200)
    if not company or not role:
        return None
    row_status = str(row.get("status") or "").strip().casefold()
    if row_status != "drafted":
        return None
    app_id = make_app_id(company, role)
    source = str(row.get("source") or "").strip()
    if source and not source.startswith(("http://", "https://")):
        source = ""
    day = str(row.get("date") or "").strip()
    stamp = f"{day}T00:00:00Z" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None
    return {
        "id": app_id,
        "company": company,
        "role": role,
        "url": source,
        "status": "drafted",
        "cv_file": str(row.get("cv_file") or "").strip(),
        "cover_letter_file": str(row.get("cover_letter_file") or "").strip(),
        "fit_rating": _sanitize_text(row.get("fit_rating"), max_len=32) or None,
        "tailoring_decisions": extract_tailoring_decisions("", notes=row.get("notes", "")),
        "revision_note": "",
        "created_at": stamp,
        "updated_at": stamp,
        "approved_at": None,
        "applied_at": None,
        "skipped_at": None,
    }


def _reconciled_map(root: Path) -> dict[str, dict[str, Any]]:
    stored = _load_raw(root)
    rows = _tracker_rows(root)
    merged: dict[str, dict[str, Any]] = {}

    for app_id, entry in stored.items():
        current = dict(entry)
        matched = _latest_matching_tracker_row(rows, current["company"], current["role"])
        if matched is not None:
            tracker_status = str(matched.get("status") or "").strip().casefold()
            if (
                current["status"] in {"drafted", "approved"}
                and tracker_status in _FORWARD_TRACKER_STATUSES
            ):
                current["status"] = "applied"
                if not current.get("applied_at"):
                    day = str(matched.get("date") or "").strip()
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                        current["applied_at"] = f"{day}T00:00:00Z"
        merged[app_id] = current

    for row in rows:
        synthesized = _entry_from_tracker_row(row)
        if synthesized is not None and synthesized["id"] not in merged:
            merged[synthesized["id"]] = synthesized

    return merged


def _sync_entry_to_db(
    db_root: Path,
    user_id: str,
    entry: dict[str, Any],
) -> None:
    uid = saas_db.validate_user_id(user_id)
    if saas_db.get_user(db_root, uid) is None:
        if uid != saas_db.OWNER_USER_ID:
            return
        saas_db.ensure_owner(db_root, password="direct-unit-test-placeholder")
    with saas_db._connect(db_root) as conn:
        conn.execute(
            """
            INSERT INTO applications (
                id, user_id, company, role, url, status, cv_file,
                cover_letter_file, fit_rating, tailoring_decisions_json,
                revision_note, created_at, updated_at, approved_at,
                applied_at, skipped_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, id) DO UPDATE SET
                company=excluded.company,
                role=excluded.role,
                url=excluded.url,
                status=excluded.status,
                cv_file=excluded.cv_file,
                cover_letter_file=excluded.cover_letter_file,
                fit_rating=excluded.fit_rating,
                tailoring_decisions_json=excluded.tailoring_decisions_json,
                revision_note=excluded.revision_note,
                updated_at=excluded.updated_at,
                approved_at=excluded.approved_at,
                applied_at=excluded.applied_at,
                skipped_at=excluded.skipped_at
            """,
            (
                str(entry["id"]),
                uid,
                str(entry.get("company") or ""),
                str(entry.get("role") or ""),
                str(entry.get("url") or ""),
                str(entry.get("status") or "drafted"),
                str(entry.get("cv_file") or ""),
                str(entry.get("cover_letter_file") or ""),
                None if entry.get("fit_rating") is None else str(entry.get("fit_rating")),
                json.dumps(entry.get("tailoring_decisions") or [], ensure_ascii=False),
                str(entry.get("revision_note") or ""),
                str(entry.get("created_at") or _utc_now()),
                str(entry.get("updated_at") or _utc_now()),
                entry.get("approved_at"),
                entry.get("applied_at"),
                entry.get("skipped_at"),
            ),
        )
    for doc_type, rel_file in (
        ("cv", str(entry.get("cv_file") or "").strip()),
        ("cover_letter", str(entry.get("cover_letter_file") or "").strip()),
    ):
        if rel_file:
            saas_db.record_document(
                db_root,
                uid,
                doc_type=doc_type,
                file_path=rel_file,
                app_id=str(entry["id"]),
            )


def _quota_flags_map(db_root: Path, user_id: str) -> dict[str, tuple[bool, str]]:
    if not saas_db.db_path(db_root).is_file():
        return {}
    uid = saas_db.validate_user_id(user_id)
    with saas_db._connect(db_root) as conn:
        rows = conn.execute(
            "SELECT id, queued_for_quota, quota_reason FROM applications WHERE user_id = ?",
            (uid,),
        ).fetchall()
    return {
        str(row["id"]): (bool(row["queued_for_quota"]), str(row["quota_reason"] or ""))
        for row in rows
    }


def list_applications(
    root: Path,
    *,
    status_filter: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Return persisted application review records ordered newest-first."""
    saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    with _LOCK:
        merged = list(_reconciled_map(Path(root)).values())

    quota_flags = _quota_flags_map(store_root, user_id)
    for item in merged:
        queued, reason = quota_flags.get(str(item.get("id") or ""), (False, ""))
        item["queued_for_quota"] = queued
        item["quota_reason"] = reason

    if status_filter and status_filter in VALID_STATUSES:
        merged = [item for item in merged if item["status"] == status_filter]

    order = {"drafted": 0, "approved": 1, "applied": 2, "skipped": 3}
    merged.sort(key=lambda item: str(item.get("company") or "").casefold())
    merged.sort(
        key=lambda item: str(item.get("updated_at") or item.get("created_at") or ""),
        reverse=True,
    )
    merged.sort(key=lambda item: order.get(item["status"], 9))
    return merged


def get_application(
    root: Path,
    app_id: str,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any] | None:
    saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    with _LOCK:
        entry = _reconciled_map(Path(root)).get(app_id)
    if entry is None:
        return None
    queued, reason = _quota_flags_map(store_root, user_id).get(app_id, (False, ""))
    entry["queued_for_quota"] = queued
    entry["quota_reason"] = reason
    return entry


def status_counts(
    root: Path,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
) -> dict[str, int]:
    counts = {status: 0 for status in VALID_STATUSES}
    for item in list_applications(root, user_id=user_id):
        status = item.get("status")
        if status in counts:
            counts[status] += 1
    return counts


def record_draft(
    root: Path,
    *,
    company: str,
    role: str,
    url: str = "",
    cv_file: str = "",
    cover_letter_file: str = "",
    fit_rating: Any = None,
    tailoring_decisions: list[str] | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Persist a newly drafted application with explicit initial status ``drafted``."""
    clean_company = _sanitize_text(company, max_len=200)
    clean_role = _sanitize_text(role, max_len=200)
    if not clean_company or not clean_role:
        raise ValueError("company dan role wajib diisi")
    root_path = Path(root)
    store_root = Path(db_root or root)
    app_id = make_app_id(clean_company, clean_role)
    now = _utc_now()
    clean_url = str(url or "").strip()
    if clean_url and not clean_url.startswith(("http://", "https://")):
        clean_url = ""
    decisions = [
        _sanitize_text(item, max_len=240)
        for item in (tailoring_decisions or [])
        if _sanitize_text(item, max_len=240)
    ][:5]

    with _LOCK:
        stored = _load_raw(root_path)
        existing = stored.get(app_id)
        created_at = existing.get("created_at") if existing else now
        entry = {
            "id": app_id,
            "company": clean_company,
            "role": clean_role,
            "url": clean_url or (existing.get("url", "") if existing else ""),
            "status": "drafted",
            "cv_file": str(cv_file or "").strip(),
            "cover_letter_file": str(cover_letter_file or "").strip(),
            "fit_rating": fit_rating,
            "tailoring_decisions": decisions,
            "revision_note": "",
            "created_at": created_at or now,
            "updated_at": now,
            "approved_at": None,
            "applied_at": None,
            "skipped_at": None,
        }
        stored[app_id] = entry
        _save_raw(root_path, stored)
        _sync_entry_to_db(store_root, user_id, entry)
        return dict(entry)


def _load_target_for_mutation(
    root_path: Path, app_id: str
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    stored = _load_raw(root_path)
    entry = stored.get(app_id)
    if entry is None:
        reconciled = _reconciled_map(root_path).get(app_id)
        if reconciled is None:
            raise LookupError("lamaran tidak ditemukan")
        entry = reconciled
    return stored, dict(entry)


def approve_application(
    root: Path,
    app_id: str,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Explicitly approve a drafted application (approve-first gate)."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        stored, entry = _load_target_for_mutation(root_path, app_id)
        current = entry["status"]
        if current == "approved":
            stored[app_id] = entry
            _save_raw(root_path, stored)
            _sync_entry_to_db(store_root, user_id, entry)
        elif current != "drafted":
            raise ValueError(
                f"Hanya draf berstatus 'drafted' yang bisa disetujui (status saat ini: {current})."
            )
        else:
            now = _utc_now()
            entry["status"] = "approved"
            entry["approved_at"] = now
            entry["updated_at"] = now
            stored[app_id] = entry
            _save_raw(root_path, stored)
            _sync_entry_to_db(store_root, user_id, entry)

    if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
        allowed, _ = billing.can_send_application(store_root, user_id)
        if not allowed:
            reason = billing.queue_application_for_quota(store_root, user_id, app_id)
            entry["queued_for_quota"] = True
            entry["quota_reason"] = reason
        else:
            entry["queued_for_quota"] = False
            entry["quota_reason"] = ""
    return entry


def _is_http_url(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _mark_seen_skipped(root_path: Path, entry: dict[str, Any]) -> None:
    seen_file = root_path / "job_scraper" / "seen_jobs.json"
    if not seen_file.is_file() and not _is_http_url(entry.get("url", "")):
        return
    record = {
        "company": entry["company"],
        "role": entry["role"],
        "title": entry["role"],
        "url": entry.get("url", ""),
    }
    try:
        workflow_state.mark_job_skipped(root_path, record)
    except JobSearchError:
        # Drafts created without a valid URL or absent from seen_jobs.json still
        # skip cleanly in the approval state and tracker.
        return


def skip_application(
    root: Path,
    app_id: str,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Mark a drafted or approved application as skipped."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        stored, entry = _load_target_for_mutation(root_path, app_id)
        current = entry["status"]
        if current == "skipped":
            stored[app_id] = entry
            _save_raw(root_path, stored)
            _sync_entry_to_db(store_root, user_id, entry)
            return entry
        if current == "applied":
            raise ValueError("Lamaran yang sudah terkirim tidak dapat dilewati.")
        now = _utc_now()
        entry["status"] = "skipped"
        entry["skipped_at"] = now
        entry["updated_at"] = now
        stored[app_id] = entry
        _save_raw(root_path, stored)
        _sync_entry_to_db(store_root, user_id, entry)

    _mark_seen_skipped(root_path, entry)
    matched = _latest_matching_tracker_row(
        _tracker_rows(root_path), entry["company"], entry["role"]
    )
    if matched is not None and str(matched.get("status") or "").strip().casefold() in {
        "drafted"
    }:
        tracker.upsert_outcome(
            root_path,
            {
                "company": entry["company"],
                "role": entry["role"],
                "status": "withdrawn",
                "notes": "dilewati di portal",
            },
        )
    return entry


def record_skipped_from_apply(
    root: Path,
    *,
    company: str,
    role: str,
    url: str = "",
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any] | None:
    """Sync a skipped_not_fit apply decision if company and role are available."""
    clean_company = _sanitize_text(company, max_len=200)
    clean_role = _sanitize_text(role, max_len=200)
    if not clean_company or not clean_role:
        return None
    root_path = Path(root)
    store_root = Path(db_root or root)
    app_id = make_app_id(clean_company, clean_role)
    now = _utc_now()
    clean_url = str(url or "").strip()
    if clean_url and not clean_url.startswith(("http://", "https://")):
        clean_url = ""
    with _LOCK:
        stored = _load_raw(root_path)
        existing = stored.get(app_id)
        entry = {
            "id": app_id,
            "company": clean_company,
            "role": clean_role,
            "url": clean_url or (existing.get("url", "") if existing else ""),
            "status": "skipped",
            "cv_file": existing.get("cv_file", "") if existing else "",
            "cover_letter_file": existing.get("cover_letter_file", "") if existing else "",
            "fit_rating": existing.get("fit_rating") if existing else None,
            "tailoring_decisions": existing.get("tailoring_decisions", []) if existing else [],
            "revision_note": "",
            "created_at": (existing.get("created_at") if existing else None) or now,
            "updated_at": now,
            "approved_at": None,
            "applied_at": None,
            "skipped_at": now,
        }
        stored[app_id] = entry
        _save_raw(root_path, stored)
        _sync_entry_to_db(store_root, user_id, entry)
        return dict(entry)


def request_changes(
    root: Path,
    app_id: str,
    notes: str = "",
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Return an application to ``drafted`` with an optional revision note."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    clean_notes = _sanitize_text(notes, max_len=300)
    with _LOCK:
        stored, entry = _load_target_for_mutation(root_path, app_id)
        if entry["status"] == "applied":
            raise ValueError("Lamaran yang sudah terkirim tidak dapat direvisi.")
        now = _utc_now()
        entry["status"] = "drafted"
        entry["approved_at"] = None
        entry["skipped_at"] = None
        entry["revision_note"] = clean_notes
        entry["updated_at"] = now
        stored[app_id] = entry
        _save_raw(root_path, stored)
        _sync_entry_to_db(store_root, user_id, entry)
        return entry


def mark_applied(
    root: Path,
    app_id: str,
    *,
    notes: str = "",
    applied_date: str = "",
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Mark an approved application as manually sent (``applied``)."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        stored, entry = _load_target_for_mutation(root_path, app_id)
        current = entry["status"]
        if current == "applied":
            stored[app_id] = entry
            _save_raw(root_path, stored)
            _sync_entry_to_db(store_root, user_id, entry)
            return entry
        if current != "approved":
            raise ValueError(
                "Setujui draf terlebih dahulu sebelum menandai lamaran terkirim."
            )
        if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
            allowed, _ = billing.can_send_application(store_root, user_id)
            if not allowed:
                _sync_entry_to_db(store_root, user_id, entry)
                reason = billing.queue_application_for_quota(store_root, user_id, app_id)
                raise QuotaExceededError(reason)
        now = _utc_now()
        entry["status"] = "applied"
        entry["applied_at"] = now
        entry["updated_at"] = now
        stored[app_id] = entry
        _save_raw(root_path, stored)
        _sync_entry_to_db(store_root, user_id, entry)

    if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
        billing.record_usage(store_root, user_id, applications_sent=1)
        with saas_db._connect(store_root) as conn:
            conn.execute(
                "UPDATE applications SET queued_for_quota = 0, quota_reason = '' WHERE user_id = ? AND id = ?",
                (user_id, app_id),
            )

    day = str(applied_date or "").strip() or date.today().isoformat()
    note_text = _sanitize_text(notes, max_len=200) or "dikirim manual setelah persetujuan portal"
    tracker.upsert_outcome(
        root_path,
        {
            "company": entry["company"],
            "role": entry["role"],
            "status": "applied",
            "date": day,
            "notes": note_text,
        },
    )
    return entry
