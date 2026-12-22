"""Plan-aware portal adapter registry and multi-portal scrape orchestrator."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from portal import billing, saas_db

from ._tools import load_tool_module
from .base import (
    STATUS_BLOCKED_ROBOTS,
    STATUS_DISABLED,
    STATUS_ERROR,
    STATUS_EXPIRED,
    STATUS_MANUAL,
    STATUS_OK,
    PortalAdapter,
)
from .dedup import canonical_job_key, dedupe_cross_portal, normalize_url
from .http_client import PerAdapterRateLimiter, PoliteHttpClient
from .linkedin_public import LinkedInPublicAdapter
from .remotive import RemotiveAdapter
from .serp_dork import SerpDorkAdapter


def build_default_adapters(
    *,
    rate_limiter: PerAdapterRateLimiter | None = None,
    transport=None,
    serp_search_fn=None,
    enforce_robots: bool = True,
) -> list[PortalAdapter]:
    """Instantiate Adapters 1..3 sharing one PerAdapterRateLimiter (independent per adapter)."""
    limiter = rate_limiter or PerAdapterRateLimiter()
    return [
        SerpDorkAdapter(
            http_client=PoliteHttpClient(
                adapter_name=SerpDorkAdapter.name,
                transport=transport,
                rate_limiter=limiter,
                enforce_robots=enforce_robots,
            ),
            search_fn=serp_search_fn,
        ),
        LinkedInPublicAdapter(
            http_client=PoliteHttpClient(
                adapter_name=LinkedInPublicAdapter.name,
                transport=transport,
                rate_limiter=limiter,
                enforce_robots=enforce_robots,
            ),
        ),
        RemotiveAdapter(
            http_client=PoliteHttpClient(
                adapter_name=RemotiveAdapter.name,
                transport=transport,
                rate_limiter=limiter,
                enforce_robots=enforce_robots,
            ),
        ),
    ]


def _resolve_plan_limit(root: Path, user_id: str) -> tuple[dict[str, Any], int | None]:
    if saas_db.get_user(root, user_id) is None:
        plans = billing.load_plans()
        pro_plan = plans.get("pro", {"id": "pro", "name": "Pro", "portal_sources_limit": None})
        return pro_plan, pro_plan.get("portal_sources_limit")
    summary = billing.get_billing_summary(root, user_id)
    plan = summary["plan"]
    limit = plan.get("portal_sources_limit")
    return plan, (int(limit) if limit is not None else None)


def adapter_catalog(
    root: Path,
    user_id: str,
    *,
    adapters: list[PortalAdapter] | None = None,
) -> list[dict[str, Any]]:
    """Return metadata for all built-in adapters annotated with plan eligibility."""
    pool = sorted(
        list(adapters if adapters is not None else build_default_adapters()),
        key=lambda a: int(a.adapter_tier),
    )
    plan, limit = _resolve_plan_limit(root, user_id)
    rows: list[dict[str, Any]] = []
    for index, adapter in enumerate(pool, start=1):
        allowed_for_plan = True if limit is None else index <= limit
        meta = adapter.metadata()
        meta["allowed_for_plan"] = allowed_for_plan
        meta["plan_id"] = plan.get("id")
        meta["plan_name"] = plan.get("name")
        if not allowed_for_plan:
            meta["plan_lock_reason"] = (
                f"Paket {plan.get('name', 'Gratis')} hanya mengaktifkan {limit} sumber lowongan "
                "(Adapter 1). Upgrade ke Pro untuk membuka Adapter 2 & 3."
            )
        else:
            meta["plan_lock_reason"] = None
        rows.append(meta)
    return rows


def adapters_for_plan(
    root: Path,
    user_id: str,
    *,
    adapters: list[PortalAdapter] | None = None,
) -> list[PortalAdapter]:
    """Select ONLY the adapters allowed by *user_id*'s active billing plan (Gratis=1, Pro/Trial=all)."""
    pool = sorted(
        list(adapters if adapters is not None else build_default_adapters()),
        key=lambda a: int(a.adapter_tier),
    )
    _, limit = _resolve_plan_limit(root, user_id)
    if limit is not None:
        return pool[: max(0, limit)]
    return pool


def store_raw_capture(root: Path, job_key: str, raw_capture: dict[str, Any]) -> str:
    """Atomically store a raw posting capture under <root>/job_scraper/raw_postings/<job_key>.json."""
    target_dir = Path(root) / "job_scraper" / "raw_postings"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_key = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(job_key))[:140]
    target = target_dir / f"{safe_key or 'posting'}.json"
    fd, tmp_name = tempfile.mkstemp(prefix=".raw_", suffix=".json", dir=str(target_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(
            json.dumps(raw_capture, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return target.relative_to(Path(root)).as_posix()


def _save_seen_atomic(state_path: Path, doc: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".seen_", suffix=".json", dir=str(state_path.parent)
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, state_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def run_multi_portal_scrape(
    root: Path,
    user_id: str,
    *,
    owner_root: Path | None = None,
    query: str | None = None,
    location: str | None = None,
    jobage_days: int | None = None,
    fetch_details: bool = True,
    limit_per_adapter: int = 20,
    adapters: list[PortalAdapter] | None = None,
    tracker_pairs_override: set[tuple[str, str]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run plan-scoped multi-portal scrape with detail fetches, raw capture, and cross-portal dedup."""
    work_root = Path(root)
    store_root = Path(owner_root or work_root)
    billing.enforce_scrape_quota(store_root, user_id)
    now_dt = now or datetime.now(timezone.utc)
    today_iso = now_dt.strftime("%Y-%m-%d")
    found_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    criteria = (
        saas_db.get_criteria(store_root, user_id)
        if saas_db.get_user(store_root, user_id) is not None
        else dict(saas_db.EMPTY_CRITERIA)
    )
    roles = criteria.get("roles") or ["Software Engineer"]
    skills = criteria.get("skills") or []
    locations = criteria.get("locations") or []
    effective_query = (
        query.strip()
        if isinstance(query, str) and query.strip()
        else " ".join([str(roles[0]), *([str(skills[0])] if skills else [])]).strip()
    )
    effective_location = (
        location.strip()
        if isinstance(location, str) and location.strip()
        else (str(locations[0]) if locations else ("Remote" if criteria.get("remote_only") else ""))
    )
    effective_jobage = int(jobage_days or criteria.get("fresh_days") or 14)

    pool = sorted(
        list(adapters if adapters is not None else build_default_adapters()),
        key=lambda a: int(a.adapter_tier),
    )
    plan, limit = _resolve_plan_limit(store_root, user_id)
    selected = pool[: max(0, limit)] if limit is not None else pool
    selected_names = {a.name for a in selected}
    skipped_by_plan = [a.name for a in pool if a.name not in selected_names]

    adapter_map = {a.name: a for a in selected}
    portal_reports: list[dict[str, Any]] = []
    all_hits: list[dict[str, Any]] = []
    serp_calls = 0

    for adapter in selected:
        if not adapter.enabled:
            portal_reports.append(
                {
                    "portal": adapter.name,
                    "display_name": adapter.display_name,
                    "status": STATUS_DISABLED,
                    "count": 0,
                    "warning": adapter.disabled_reason or "Adapter nonaktif.",
                    "tos_notice": adapter.tos_notice,
                }
            )
            continue

        resp = adapter.search(
            effective_query,
            location=effective_location,
            jobage_days=effective_jobage,
            page=1,
            limit=limit_per_adapter,
        )
        if adapter.source_type == "serp":
            serp_calls += 1

        resp_dict = resp.to_dict()
        meta = resp_dict["meta"]
        hits = resp_dict["results"]
        all_hits.extend(hits)
        portal_reports.append(
            {
                "portal": adapter.name,
                "display_name": adapter.display_name,
                "status": meta.get("status", STATUS_OK),
                "count": len(hits),
                "warning": meta.get("warning"),
                "manual_reason": meta.get("manual_reason"),
                "tos_notice": meta.get("tos_notice") or adapter.tos_notice,
            }
        )

    rank_state = load_tool_module("rank_state")
    seen_path = work_root / "job_scraper" / "seen_jobs.json"
    if seen_path.is_file():
        doc, existing_seen = rank_state.load_state(seen_path)
    else:
        doc = {"seen": {}}
        existing_seen = doc["seen"]

    if tracker_pairs_override is not None:
        t_pairs = set(tracker_pairs_override)
    else:
        t_pairs = rank_state.tracker_pairs(work_root / "job_search_tracker.csv")

    unique_items, dedup_stats = dedupe_cross_portal(
        all_hits,
        existing_seen=existing_seen,
        tracker_pairs=t_pairs,
    )

    added_keys: list[str] = []
    updated_keys: list[str] = []
    stored_entries: list[dict[str, Any]] = []
    butuh_manual_items: list[dict[str, Any]] = []
    raw_captures: list[dict[str, Any]] = []

    for item in unique_items:
        portal_name = str(item.get("portal") or "")
        adapter = adapter_map.get(portal_name)
        hit_url = str(item.get("url") or "").strip()
        hit_query = str(item.get("query") or effective_query)
        detail_obj = None
        if fetch_details and adapter is not None and hit_url:
            detail_obj = adapter.detail(hit_url, query=hit_query)

        detail_dict = detail_obj.to_dict() if detail_obj is not None else {}
        detail_status = detail_dict.get("status") or item.get("status") or STATUS_OK
        final_title = detail_dict.get("title") or item.get("title") or "-"
        final_company = detail_dict.get("company") or item.get("company")
        final_location = detail_dict.get("location") or item.get("location")
        final_date = detail_dict.get("date") or item.get("date")
        final_url = detail_dict.get("canonical_url") or item.get("canonical_url") or hit_url
        emp_type = detail_dict.get("employment_type") or item.get("employment_type")

        key = canonical_job_key(final_company, final_title, final_url)
        if detail_status in (STATUS_MANUAL, STATUS_BLOCKED_ROBOTS):
            stored_status = STATUS_MANUAL
        elif detail_status == STATUS_EXPIRED or detail_dict.get("is_active") is False:
            stored_status = STATUS_EXPIRED
        else:
            stored_status = "new"

        raw_capture = (
            detail_obj.to_raw_capture().to_dict()
            if detail_obj is not None
            else {
                "url": hit_url,
                "canonical_url": normalize_url(hit_url) or hit_url,
                "raw_html": "",
                "raw_text": str((item.get("raw") or {}).get("snippet") or (item.get("raw") or {}).get("description") or ""),
                "found_at": item.get("found_at") or found_iso,
                "portal": portal_name,
                "source": item.get("source") or portal_name,
                "query": hit_query,
            }
        )
        raw_rel_path = store_raw_capture(work_root, key, raw_capture)
        raw_captures.append({"key": key, "path": raw_rel_path, **raw_capture})

        entry = {
            "title": final_title,
            "company": final_company,
            "location": final_location,
            "url": final_url,
            "original_url": hit_url,
            "first_seen": today_iso,
            "found_at": raw_capture["found_at"],
            "posted_date": final_date,
            "deadline": detail_dict.get("deadline"),
            "employment_type": emp_type,
            "fit": "medium",
            "status": stored_status,
            "portal": portal_name,
            "source": "api" if portal_name == "remotive" else ("cli" if portal_name != "serp_dork" else "websearch"),
            "sources": list(item.get("sources") or [portal_name]),
            "also_found_on": list(item.get("also_found_on") or []),
            "query": hit_query,
            "manual_reason": detail_dict.get("manual_reason") or item.get("manual_reason"),
            "raw_capture_path": raw_rel_path,
            "tos_notice": detail_dict.get("tos_notice") or (adapter.tos_notice if adapter else ""),
        }

        refresh_key = str(item.get("_refresh_key") or "").strip()
        target_key = refresh_key or key
        if target_key in existing_seen and refresh_key:
            existing_entry = existing_seen[target_key]
            entry["first_seen"] = existing_entry.get("first_seen") or today_iso
            raw_capture = (
                detail_obj.to_raw_capture().to_dict()
                if detail_obj is not None
                else raw_capture
            )
            raw_rel_path = store_raw_capture(work_root, target_key, raw_capture)
            entry["raw_capture_path"] = raw_rel_path
            existing_seen[target_key] = entry
            updated_keys.append(target_key)
        elif key not in existing_seen:
            existing_seen[key] = entry
            added_keys.append(key)
        stored_entries.append({"key": target_key, **entry})
        if stored_status == STATUS_MANUAL:
            butuh_manual_items.append({"key": target_key, **entry})

        if saas_db.get_user(store_root, user_id) is not None:
            saas_db.upsert_scraped_job(store_root, user_id, target_key, entry)

    if added_keys or updated_keys:
        _save_seen_atomic(seen_path, doc)

    if selected and saas_db.get_user(store_root, user_id) is not None:
        billing.record_usage(
            store_root, user_id, serp_queries=max(1, serp_calls)
        )

    return {
        "plan": {
            "id": plan.get("id"),
            "name": plan.get("name"),
            "portal_sources_limit": limit,
        },
        "query": effective_query,
        "location": effective_location,
        "allowed_adapters": [a.name for a in selected],
        "skipped_by_plan": skipped_by_plan,
        "portal_reports": portal_reports,
        "dedup_stats": dedup_stats,
        "added": added_keys,
        "updated": updated_keys,
        "new_jobs": len(added_keys),
        "entries": stored_entries,
        "butuh_manual_items": butuh_manual_items,
        "raw_captures": raw_captures,
    }
