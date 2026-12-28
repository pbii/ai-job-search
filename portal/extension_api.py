"""Backend recording helper for browser extension manual submissions."""

from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jobsearch import tracker

from . import approvals, billing, saas_db, state_views

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_SUMMARY_CHARS = 300
_SUBMISSION_LOCKS_GUARD = threading.Lock()
_SUBMISSION_LOCKS: dict[str, threading.Lock] = {}


def _user_submission_lock(user_id: str) -> threading.Lock:
    key = str(user_id or saas_db.OWNER_USER_ID)
    with _SUBMISSION_LOCKS_GUARD:
        lock = _SUBMISSION_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SUBMISSION_LOCKS[key] = lock
        return lock


def _valid_http_url(raw: object) -> str:
    value = str(raw or "").strip()
    if not value:
        raise ValueError("url lowongan wajib diisi.")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("url lowongan harus berupa URL http/https yang valid.")
    return value


def _normalize_date(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        return date.today().isoformat()
    if not _ISO_DATE_RE.fullmatch(text):
        raise ValueError("format tanggal harus YYYY-MM-DD.")
    date.fromisoformat(text)
    return text


def _normalize_summary(payload: dict[str, Any]) -> str:
    raw = payload.get("filled_summary")
    if raw is None:
        raw = payload.get("summary")
    if isinstance(raw, list):
        parts = [tracker._clean(item) for item in raw]
        text = ", ".join(part for part in parts if part)
    else:
        text = tracker._clean(raw or "")
    ats = tracker._clean(payload.get("ats") or "")
    prefix = f"[{ats}] " if ats else ""
    combined = f"{prefix}{text}" if text else f"{prefix}dikirim manual via extension".strip()
    if len(combined) > _MAX_SUMMARY_CHARS:
        combined = combined[: _MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return combined


def _lookup_job_metadata(root: Path, url: str) -> tuple[str, str]:
    normalized = url.strip().rstrip("/")
    seen = state_views.load_seen(root)
    if not seen:
        for candidate_path in (root / "job_scraper" / "seen_jobs.json", root / "seen_jobs.json"):
            if candidate_path.is_file():
                try:
                    import json

                    raw = json.loads(candidate_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        seen = raw.get("jobs") if isinstance(raw.get("jobs"), dict) else raw
                        break
                except (OSError, ValueError):
                    pass
    if isinstance(seen, dict):
        entry = seen.get(url) or seen.get(normalized)
        if not isinstance(entry, dict):
            for candidate_key, candidate in seen.items():
                if not isinstance(candidate, dict):
                    continue
                cand_url = str(candidate.get("url") or candidate_key).strip().rstrip("/")
                if cand_url == normalized:
                    entry = candidate
                    break
        if isinstance(entry, dict):
            company = tracker._clean(entry.get("company") or "")
            role = tracker._clean(entry.get("role") or entry.get("title") or "")
            if company or role:
                return company, role

    for app_entry in approvals.list_applications(root):
        if str(app_entry.get("url") or "").strip().rstrip("/") == normalized:
            company = tracker._clean(app_entry.get("company") or "")
            role = tracker._clean(app_entry.get("role") or "")
            if company or role:
                return company, role

    for row in state_views.load_tracker_rows(root):
        if str(row.get("source") or "").strip().rstrip("/") == normalized:
            company = tracker._clean(row.get("company") or "")
            role = tracker._clean(row.get("role") or "")
            if company or role:
                return company, role

    return "", ""


def record_submission(
    root: Path,
    payload: dict[str, Any],
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Record a user-submitted ATS application into ``job_search_tracker.csv``.

    Never submits applications or sends email. Always tags ``channel="extension"``
    and ``status="applied"`` unless monthly quota is exhausted (in which case it
    queues the item without marking it applied).
    """
    if not isinstance(payload, dict):
        raise ValueError("payload JSON tidak valid.")
    url = _valid_http_url(payload.get("url"))
    submitted_date = _normalize_date(payload.get("date"))
    company = tracker._clean(payload.get("company") or "")
    role = tracker._clean(payload.get("role") or "")
    if not company or not role:
        found_company, found_role = _lookup_job_metadata(root, url)
        company = company or found_company
        role = role or found_role
    if not company or not role:
        raise ValueError(
            "company dan role wajib diisi jika URL belum dikenal di tracker/seen_jobs."
        )

    store_root = Path(db_root or root)
    notes = _normalize_summary(payload)
    with _user_submission_lock(user_id):
        if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
            allowed, _ = billing.can_send_application(store_root, user_id)
            if not allowed:
                queued_draft = approvals.record_draft(
                    root,
                    company=company,
                    role=role,
                    url=url,
                    user_id=user_id,
                    db_root=store_root,
                )
                reason = billing.queue_application_for_quota(
                    store_root, user_id, queued_draft["id"]
                )
                raise approvals.QuotaExceededError(reason)

        result = tracker.upsert_outcome(
            root,
            {
                "company": company,
                "role": role,
                "status": "applied",
                "date": submitted_date,
                "channel": "extension",
                "source": url,
                "notes": notes,
            },
            today=submitted_date,
        )
        if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
            billing.record_usage(store_root, user_id, applications_sent=1)

    header, rows = tracker.load_tracker(root)
    matches = tracker._matches(rows, company, role)
    if matches:
        idx = next(
            (i for i in matches if tracker._status(rows[i].get("status")) not in tracker.FINAL_STATUSES),
            matches[0],
        )
        row = rows[idx]
        changed = False
        if row.get("channel") != "extension":
            row["channel"] = "extension"
            changed = True
        if not row.get("source"):
            row["source"] = url
            changed = True
        if not row.get("date"):
            row["date"] = submitted_date
            changed = True
        if changed:
            tracker._write_tracker(root, header, rows)
            result["action"] = "updated"
        result["row"] = row

    return {
        "ok": True,
        "action": result["action"],
        "channel": "extension",
        "status": "applied",
        "company": company,
        "role": role,
        "url": url,
        "date": submitted_date,
        "notes": notes,
        "row": result["row"],
    }
