"""Fase 4.4b: One-way read-only sync of portal applications to Notion.

Collects per-user tracker and application records, maps them via a single
canonical field mapping (`map_application_to_notion_row`), and pushes them
through the Fase 4.4a `NotionAdapter` interface without ever writing back from
Notion into portal data.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from jobsearch import tracker
from jobsearch.errors import JobSearchError

from . import approvals, saas_db, tenants
from .adapters.notion import NotionAdapter

_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _normalize_date_str(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    match = _DATE_PREFIX_RE.match(text)
    return match.group(1) if match else text[:10]


def map_application_to_notion_row(entry: dict[str, Any]) -> dict[str, Any]:
    """Single canonical field mapping: portal application -> Notion read-only row.

    Both dummy and live Notion providers consume this exact normalized shape so
    swapping providers does not alter sync logic.
    """
    company = " ".join(str(entry.get("company") or "").split()).strip()
    role = " ".join(str(entry.get("role") or "").split()).strip()
    status = " ".join(str(entry.get("status") or "drafted").split()).strip() or "drafted"
    date_val = _normalize_date_str(
        entry.get("date")
        or entry.get("applied_at")
        or entry.get("approved_at")
        or entry.get("updated_at")
        or entry.get("created_at")
    )
    source = str(entry.get("source") or entry.get("url") or "portal").strip() or "portal"
    raw_id = str(entry.get("id") or entry.get("app_id") or "").strip()
    if not raw_id:
        digest = hashlib.sha1(
            f"{company.casefold()}::{role.casefold()}".encode("utf-8")
        ).hexdigest()[:12]
        raw_id = f"app-{digest}"

    return {
        "external_id": raw_id,
        "company": company,
        "role": role,
        "status": status,
        "date": date_val,
        "source": source,
        "read_only": True,
    }


def collect_portal_applications(owner_root: Path, user_id: str) -> list[dict[str, Any]]:
    """Collect read-only snapshot of *user_id*'s tracker and application records."""
    uid = saas_db.validate_user_id(user_id)
    t_root = tenants.tenant_root(owner_root, uid)

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []

    def _upsert(candidate: dict[str, Any], *, prefer_status: bool = False) -> None:
        company = " ".join(str(candidate.get("company") or "").split()).strip()
        role = " ".join(str(candidate.get("role") or "").split()).strip()
        if not company and not role:
            return
        pair = (company.casefold(), role.casefold())
        if pair not in merged:
            merged[pair] = dict(candidate, company=company, role=role)
            order.append(pair)
            return
        cur = merged[pair]
        for key in ("id", "date", "source", "url"):
            if not cur.get(key) and candidate.get(key):
                cur[key] = candidate[key]
        if not cur.get("source") and candidate.get("source"):
            cur["source"] = candidate["source"]
        if prefer_status and candidate.get("status"):
            cur["status"] = candidate["status"]

    try:
        _, tracker_rows = tracker.load_tracker(t_root)
    except JobSearchError:
        tracker_rows = []

    for row in tracker_rows:
        _upsert(
            {
                "company": row.get("company") or "",
                "role": row.get("role") or "",
                "status": row.get("status") or "applied",
                "date": row.get("date") or "",
                "source": row.get("source") or "",
            },
            prefer_status=True,
        )

    for app in approvals.list_applications(t_root, user_id=uid, db_root=owner_root):
        _upsert(
            {
                "id": app.get("id") or "",
                "company": app.get("company") or "",
                "role": app.get("role") or "",
                "status": app.get("status") or "drafted",
                "date": (
                    app.get("applied_at")
                    or app.get("approved_at")
                    or app.get("updated_at")
                    or app.get("created_at")
                    or ""
                ),
                "source": app.get("url") or "portal",
            },
            prefer_status=False,
        )

    rows = [merged[pair] for pair in order]
    rows.sort(
        key=lambda r: (_normalize_date_str(r.get("date")), str(r.get("company") or "").casefold()),
        reverse=True,
    )
    return rows


def sync_applications_to_notion(
    owner_root: Path,
    user_id: str,
    *,
    adapter: NotionAdapter | None = None,
    database_id: str | None = None,
) -> dict[str, Any]:
    """Manually trigger one-way sync (portal -> Notion) for *user_id*.

    Never mutates portal tracker/applications/outcome files. Records last sync
    timestamp, item count, and error (if any) per user in `saas_db`.
    """
    uid = saas_db.validate_user_id(user_id)
    notion = adapter or NotionAdapter()

    apps = collect_portal_applications(owner_root, uid)
    mapped_rows = [map_application_to_notion_row(item) for item in apps]

    try:
        conn_status = notion.status(owner_root=owner_root, user_id=uid)
        if not conn_status.get("connected"):
            raise RuntimeError("Notion belum terhubung. Hubungkan Notion terlebih dahulu.")
        target_db = str(
            database_id or conn_status.get("database_id") or "DUMMY"
        ).strip() or "DUMMY"
        sync_out = notion.sync_applications(
            owner_root=owner_root,
            user_id=uid,
            rows=mapped_rows,
            database_id=target_db,
        )
        stored_rows = sync_out.get("synced_rows")
        if not isinstance(stored_rows, list):
            stored_rows = mapped_rows
        updated = saas_db.record_notion_sync_result(
            owner_root,
            uid,
            sync_status="ok",
            synced_count=len(mapped_rows),
            sync_error="",
            synced_rows=stored_rows,
        )
        return {
            "ok": True,
            "sync_status": "ok",
            "synced_count": len(mapped_rows),
            "error": "",
            "synced_at": updated["last_sync_at"],
            "connection": notion.status(owner_root=owner_root, user_id=uid),
            "rows": stored_rows,
        }
    except Exception as exc:
        err_msg = str(exc) or "Sinkronisasi Notion gagal."
        updated = saas_db.record_notion_sync_result(
            owner_root,
            uid,
            sync_status="error",
            synced_count=0,
            sync_error=err_msg,
        )
        return {
            "ok": False,
            "sync_status": "error",
            "synced_count": 0,
            "error": err_msg,
            "synced_at": updated["last_sync_at"],
            "connection": notion.status(owner_root=owner_root, user_id=uid),
            "rows": updated.get("synced_rows") or [],
        }
