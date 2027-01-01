"""Read-only views over the state owned by the CLI."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from jobsearch import history, tracker, workflow_state
from jobsearch.errors import JobSearchError

from . import approvals, billing, gmail_proposals, saas_db
from .paths import VERIFY_DIRS, resolve_repo_path

PIPELINE_KEYS = ("new", "ranked", "shortlisted")
APPROVAL_KEYS = ("drafted", "approved", "skipped")
APPLICATION_KEYS = ("applied", "interview", "offer", "hired", "rejected", "no_response")
PREVIEW_MAX_CHARS = 12_000
FRESH_WINDOW_DAYS = 14
FRESH_WARN_AGE_DAYS = 10
DRAFT_STALE_DAYS = 2
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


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


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) >= 10 and _ISO_DATE_RE.fullmatch(text[:10]):
        text = text[:10]
    if not _ISO_DATE_RE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _company_initials(company: object) -> str:
    text = re.sub(r"[^A-Za-z0-9\s]", " ", str(company or "")).strip()
    parts = [part for part in text.split() if part]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _fit_tone(rating: Any) -> str:
    if rating is None:
        return "neutral"
    text = str(rating).strip().rstrip("%")
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return "neutral"
    try:
        value = float(match.group(0))
    except ValueError:
        return "neutral"
    if value > 10:
        if value >= 85:
            return "success"
        if value >= 70:
            return "warning"
        return "neutral"
    if value >= 4:
        return "success"
    if value >= 3:
        return "warning"
    return "neutral"


def _status_tone(status: str) -> str:
    slug = str(status or "").strip().casefold()
    if slug in {"offer", "hired", "approved", "shortlisted", "shortlist"}:
        return "success"
    if slug in {"interview", "new", "ranked"}:
        return "info"
    if (
        slug in {"drafted", "applied", "queued", "running"}
        or slug.startswith(("queued", "running"))
    ):
        return "warning"
    if (
        slug in {"rejected", "unreachable", "disqualified"}
        or slug.startswith(("failed", "gagal", "error"))
    ):
        return "danger"
    return "neutral"


def _score_tone(raw_score: Any, veto_reasons: list[Any] | None = None) -> tuple[int, str]:
    if isinstance(raw_score, (int, float)):
        score_pct = max(0, min(100, round(float(raw_score))))
    else:
        score_pct = 0
    if veto_reasons:
        return score_pct, "danger"
    if isinstance(raw_score, (int, float)) and raw_score >= 80:
        return score_pct, "success"
    if isinstance(raw_score, (int, float)) and raw_score >= 60:
        return score_pct, "warning"
    return score_pct, "neutral"


def _clean_fact_text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    text = " ".join(str(value).split()).strip()
    return "" if text in {"", "-", "null", "None", "unknown"} else text


def _extract_top_reasons(entry: dict[str, Any], *, limit: int = 3) -> list[str]:
    items: list[str] = []

    def _push(text: str) -> None:
        cleaned = " ".join(str(text or "").split()).strip()
        if not cleaned or cleaned in items or len(items) >= limit:
            return
        items.append(cleaned[:120] + ("…" if len(cleaned) > 120 else ""))

    for veto in entry.get("score_veto_reasons") or []:
        _push(f"Flag: {veto}")

    reasons = entry.get("score_reasons")
    if isinstance(reasons, dict):
        for dim, val in reasons.items():
            txt = _clean_fact_text(val)
            if txt:
                _push(f"{str(dim).strip()}: {txt}")
    elif isinstance(reasons, list):
        for val in reasons:
            txt = _clean_fact_text(val)
            if txt:
                _push(txt)

    if len(items) < limit:
        for hl in entry.get("highlights") or []:
            txt = _clean_fact_text(hl)
            if txt:
                _push(txt)

    if len(items) < limit:
        lang_gate = _clean_fact_text(entry.get("language_gate")).lower()
        lang_note = _clean_fact_text(entry.get("language_note"))
        if lang_note and lang_gate in {"warn", "fail", "flag"}:
            _push(f"Language: {lang_note}")

    return items


def build_job_card_facts(
    entry: dict[str, Any] | None,
    *,
    title: str = "",
    company: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """Extract honest, explicit decision facts from an existing job entry without guessing."""
    src = entry if isinstance(entry, dict) else {}
    current_day = today or date.today()

    resolved_title = _clean_fact_text(title or src.get("title")) or "-"
    resolved_company = _clean_fact_text(company or src.get("company")) or "-"

    salary_val = ""
    for key in ("salary", "salary_range", "compensation", "pay", "pay_range"):
        salary_val = _clean_fact_text(src.get(key))
        if salary_val:
            break
    salary_known = bool(salary_val)

    mode_val = ""
    for key in ("work_mode", "remote_mode", "work_arrangement", "workplace_type"):
        mode_val = _clean_fact_text(src.get(key))
        if mode_val:
            break
    if not mode_val and src.get("remote") is True:
        mode_val = "Remote"
    work_mode_known = bool(mode_val)

    location_val = _clean_fact_text(src.get("location"))
    location_known = bool(location_val)

    # Strict rule: ONLY read posted_date. Never fall back to first_seen / scrape date.
    posted_raw = _clean_fact_text(src.get("posted_date"))
    posted_dt = _parse_iso_date(posted_raw)
    if posted_dt is not None:
        age_days = max(0, (current_day - posted_dt).days)
        if age_days == 0:
            age_label = "Posted today"
        elif age_days == 1:
            age_label = "Posted 1 day ago"
        else:
            age_label = f"Posted {age_days} days ago"
        is_stale = (current_day - posted_dt).days > FRESH_WINDOW_DAYS
        if is_stale:
            fresh_tone = "danger"
            fresh_badge = f"Past {FRESH_WINDOW_DAYS}-day window"
        elif age_days >= FRESH_WARN_AGE_DAYS:
            fresh_tone = "warning"
            fresh_badge = ""
        else:
            fresh_tone = "success"
            fresh_badge = ""
        posted_known = True
        posted_display = posted_raw
    else:
        age_days = None
        age_label = ""
        is_stale = False
        fresh_tone = "neutral"
        fresh_badge = ""
        posted_known = False
        posted_display = "Date not listed"

    raw_score = src.get("rank_score")
    veto_reasons = list(src.get("score_veto_reasons") or [])
    score_pct, score_tone = _score_tone(raw_score, veto_reasons)
    score_reasons_top = _extract_top_reasons(src, limit=3)

    return {
        "title": resolved_title,
        "company": resolved_company,
        "initials": _company_initials(resolved_company),
        "salary_known": salary_known,
        "salary_display": salary_val if salary_known else "Salary not listed",
        "work_mode_known": work_mode_known,
        "work_mode_display": mode_val if work_mode_known else "Work mode not listed",
        "location_known": location_known,
        "location_display": location_val if location_known else "Location not listed",
        "posted_known": posted_known,
        "posted_date": posted_raw if posted_known else None,
        "posted_display": posted_display,
        "age_days": age_days,
        "age_label": age_label,
        "is_stale": is_stale,
        "fresh_tone": fresh_tone,
        "fresh_badge": fresh_badge,
        "score": raw_score if isinstance(raw_score, (int, float)) else None,
        "score_pct": score_pct,
        "score_tone": score_tone,
        "score_reasons_top": score_reasons_top,
        "reasons": src.get("score_reasons") or {},
        "veto_reasons": veto_reasons,
    }


def _seen_entry_date(entry: dict) -> date | None:
    for key in ("date_found", "first_seen", "scored_at", "updated_at", "created_at", "date"):
        parsed = _parse_iso_date(entry.get(key))
        if parsed is not None:
            return parsed
    return None


def _approval_item_date(item: dict) -> date | None:
    for key in ("updated_at", "created_at"):
        parsed = _parse_iso_date(item.get(key))
        if parsed is not None:
            return parsed
    return None


def _compute_funnel(
    seen: dict,
    rows: list[dict],
    *,
    cutoff: date | None = None,
) -> dict[str, int]:
    scraped = 0
    ranked = 0
    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        if cutoff is not None:
            dt = _seen_entry_date(entry)
            if dt is not None and dt < cutoff:
                continue
        scraped += 1
        if entry.get("status") == "ranked":
            ranked += 1

    sent_statuses = {"applied", "interview", "offer", "hired", "rejected", "no_response"}
    interview_statuses = {"interview", "offer", "hired"}
    applied = 0
    interviews = 0
    for row in rows:
        if cutoff is not None:
            dt = _parse_iso_date(row.get("date"))
            if dt is not None and dt < cutoff:
                continue
        st = _tracker_status(row)
        if st in sent_statuses:
            applied += 1
        if st in interview_statuses:
            interviews += 1

    def _pct(num: int, denom: int) -> int:
        if denom <= 0 or num <= 0:
            return 0
        return min(100, max(1, round((num / denom) * 100)))

    return {
        "scraped": scraped,
        "scraped_pct": 100 if scraped > 0 else 0,
        "ranked": ranked,
        "ranked_pct": _pct(ranked, scraped),
        "applied": applied,
        "applied_pct": _pct(applied, scraped if scraped >= applied else applied),
        "interviews": interviews,
        "interviews_pct": _pct(interviews, applied if applied >= interviews else interviews),
    }


def _compute_period_kpis(
    seen: dict,
    rows: list[dict],
    approval_items: list[dict],
    *,
    cutoff: date | None = None,
) -> dict[str, int]:
    new_jobs = 0
    ranked = 0
    shortlisted = 0
    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        if cutoff is not None:
            dt = _seen_entry_date(entry)
            if dt is not None and dt < cutoff:
                continue
        status = entry.get("status")
        if status == "new":
            new_jobs += 1
        elif status == "ranked":
            ranked += 1
            if entry.get("score_shortlisted") is True:
                shortlisted += 1

    drafted = 0
    approved = 0
    for item in approval_items:
        if cutoff is not None:
            dt = _approval_item_date(item)
            if dt is not None and dt < cutoff:
                continue
        status = item.get("status")
        if status == "drafted":
            drafted += 1
        elif status == "approved":
            approved += 1

    applied = 0
    interview = 0
    offer = 0
    hired = 0
    rejected = 0
    no_response = 0
    for row in rows:
        if cutoff is not None:
            dt = _parse_iso_date(row.get("date"))
            if dt is not None and dt < cutoff:
                continue
        st = _tracker_status(row)
        if st == "applied":
            applied += 1
        elif st == "interview":
            interview += 1
        elif st == "offer":
            offer += 1
        elif st == "hired":
            hired += 1
        elif st == "rejected":
            rejected += 1
        elif st == "no_response":
            no_response += 1

    sent_total = applied + interview + offer + hired + rejected + no_response
    responded = interview + offer + hired
    response_rate = round((responded / sent_total) * 100) if sent_total > 0 else 0

    return {
        "new_jobs": new_jobs,
        "ranked": ranked,
        "shortlisted": shortlisted,
        "pending_review": drafted,
        "approved": approved,
        "active_applications": applied + interview,
        "applied": applied,
        "interview": interview,
        "positive_outcomes": offer + hired,
        "response_rate": response_rate,
        "sent_total": sent_total,
    }


def _connected_portals(store_root: Path, user_id: str) -> list[dict[str, Any]]:
    short_labels = {
        "serp_dork": "SERP Dork",
        "linkedin_public": "LinkedIn",
        "remotive": "Remotive",
    }
    try:
        from .adapters import registry as adapter_registry

        catalog = adapter_registry.adapter_catalog(store_root, user_id)
    except Exception:  # noqa: BLE001
        return []
    portals: list[dict[str, Any]] = []
    for meta in catalog:
        name = str(meta.get("name") or "")
        label = short_labels.get(name) or str(meta.get("display_name") or name)
        portals.append(
            {
                "name": name,
                "label": label,
                "allowed": bool(meta.get("allowed_for_plan", True)),
                "enabled": bool(meta.get("enabled", True)),
            }
        )
    return portals


def _format_activity_time(raw: str | None) -> str:
    if not raw:
        return "-"
    text = raw.strip()
    if len(text) >= 16 and "T" in text:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
            return parsed.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
    return text[:10] if len(text) >= 10 else text


def _default_scrape_status() -> dict[str, Any]:
    return {
        "enabled": True,
        "interval_hours": 3,
        "badge_status": "active",
        "badge_label": "active",
        "last_status": "idle",
        "last_status_label": "never",
        "last_run_display": "Never",
        "next_run_display": "-",
        "next_run_relative": "in ~3 hours",
        "last_result_display": "No results yet",
        "last_new_count": None,
        "last_run_at": None,
    }


def _attention_items(
    seen: dict,
    approval_items: list[dict],
    tracker_pairs: set[tuple[str, str]],
    by_url: dict[str, dict],
    by_pair: dict[tuple[str, str], dict],
    today: date,
) -> list[dict[str, Any]]:
    items: list[tuple[int, dict[str, Any]]] = []

    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status not in {"new", "ranked", "unreachable"}:
            continue
        title = str(entry.get("title") or "-").strip() or "-"
        company = str(entry.get("company") or "-").strip() or "-"
        pair = _norm_pair(company, title)
        if pair in tracker_pairs:
            continue
        url = str(entry.get("url") or "").strip()
        matched_app = by_url.get(url.rstrip("/")) if url else None
        if matched_app is None:
            matched_app = by_pair.get(pair)
        if matched_app is not None and matched_app.get("status") in {"applied", "skipped"}:
            continue

        posted_raw = entry.get("posted_date")
        posted_dt = _parse_iso_date(posted_raw)
        if posted_dt is None:
            continue
        age_days = (today - posted_dt).days
        if age_days < FRESH_WARN_AGE_DAYS:
            continue
        remaining = FRESH_WINDOW_DAYS - age_days
        if remaining > 0:
            badge_status = "medium"
            badge_label = f"{remaining}d left"
            detail = f"Approaching 14-day freshness limit (posted {posted_raw})"
        elif remaining == 0:
            badge_status = "medium"
            badge_label = "last day"
            detail = f"14 days since posted ({posted_raw})"
        else:
            badge_status = "expired"
            badge_label = f"{-remaining}d overdue"
            detail = f"Past 14-day freshness limit (posted {posted_raw})"

        items.append(
            (
                remaining,
                {
                    "kind": "freshness",
                    "title": f"{title} — {company}",
                    "detail": detail,
                    "badge_status": badge_status,
                    "badge_label": badge_label,
                    "href": "/rank" if status == "ranked" else "/scrape",
                    "action_label": "View in Rank" if status == "ranked" else "View in Scrape",
                },
            )
        )

    for draft in approval_items:
        if draft.get("status") != "drafted":
            continue
        stamp = str(draft.get("updated_at") or draft.get("created_at") or "").strip()
        draft_dt = _parse_iso_date(stamp[:10])
        if draft_dt is None:
            continue
        wait_days = (today - draft_dt).days
        if wait_days < DRAFT_STALE_DAYS:
            continue
        items.append(
            (
                -wait_days,
                {
                    "kind": "stale_draft",
                    "title": f"{draft.get('role') or '-'} — {draft.get('company') or '-'}",
                    "detail": f"Draft waiting for review ({wait_days} days)",
                    "badge_status": "drafted",
                    "badge_label": f"waiting {wait_days}d",
                    "href": f"/apply#review-{draft['id']}",
                    "action_label": "Review draft",
                },
            )
        )

    items.sort(key=lambda pair: (pair[0], pair[1]["title"].casefold()))
    return [entry for _, entry in items]


def _recent_activity(
    scrape_status: dict[str, Any],
    approval_items: list[dict],
    tracker_rows: list[dict],
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    events: list[tuple[str, dict[str, Any]]] = []

    last_run_at = scrape_status.get("last_run_at")
    last_status = scrape_status.get("last_status")
    if isinstance(last_run_at, str) and last_run_at.strip() and last_status != "idle":
        title_map = {
            "done": "Scrape finished",
            "error": "Scrape failed",
            "rate_limited": "Scrape rate-limited",
            "running": "Scrape running",
        }
        events.append(
            (
                last_run_at,
                {
                    "title": title_map.get(str(last_status), "Scrape"),
                    "detail": str(scrape_status.get("last_result_display") or "-"),
                    "status": str(last_status or "idle"),
                    "time_display": _format_activity_time(last_run_at),
                    "href": "/scrape#scheduler",
                },
            )
        )

    for item in approval_items:
        app_id = item.get("id")
        role = item.get("role") or "-"
        company = item.get("company") or "-"
        status = item.get("status") or "drafted"
        stamp = (
            item.get("applied_at")
            or item.get("approved_at")
            or item.get("skipped_at")
            or item.get("updated_at")
            or item.get("created_at")
        )
        if not stamp:
            continue
        label_map = {
            "drafted": "Draft created",
            "approved": "Draft approved",
            "applied": "Marked sent",
            "skipped": "Application skipped",
        }
        events.append(
            (
                str(stamp),
                {
                    "title": label_map.get(status, f"Status: {status}"),
                    "detail": f"{role} — {company}",
                    "status": status,
                    "time_display": _format_activity_time(str(stamp)),
                    "href": f"/apply#review-{app_id}" if app_id else "/apply",
                },
            )
        )

    for row in tracker_rows:
        status = _tracker_status(row)
        day = str(row.get("date") or "").strip()
        if not status or not day or status == "drafted":
            continue
        company = str(row.get("company") or "-").strip() or "-"
        role = str(row.get("role") or "-").strip() or "-"
        events.append(
            (
                f"{day}T00:00:00Z",
                {
                    "title": f"Outcome: {status}",
                    "detail": f"{role} — {company}",
                    "status": status,
                    "time_display": day,
                    "href": "/outcome",
                },
            )
        )

    events.sort(key=lambda pair: pair[0], reverse=True)
    deduped: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for _, event in events:
        marker = (event["title"], event["detail"])
        if marker in seen_pairs:
            continue
        seen_pairs.add(marker)
        deduped.append(event)
        if len(deduped) >= limit:
            break
    return deduped


def pipeline_counts(
    root: Path,
    *,
    seen: dict | None = None,
    rows: list[dict] | None = None,
    approval_items: list[dict] | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, int]:
    """Compute canonical 12-status pipeline and application counts for a workspace."""
    seen_data = seen if seen is not None else load_seen(root)
    tracker_rows = rows if rows is not None else load_tracker_rows(root)
    store_root = Path(db_root or root)
    items = (
        approval_items
        if approval_items is not None
        else approvals.list_applications(root, user_id=user_id, db_root=store_root)
    )
    counts = {key: 0 for key in PIPELINE_KEYS + APPROVAL_KEYS + APPLICATION_KEYS}

    for entry in seen_data.values():
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status in ("new", "ranked"):
            counts[status] += 1
        if status == "ranked" and entry.get("score_shortlisted") is True:
            counts["shortlisted"] += 1

    for item in items:
        status = item.get("status")
        if status in APPROVAL_KEYS:
            counts[status] += 1

    for row in tracker_rows:
        status = _tracker_status(row)
        if status in APPLICATION_KEYS:
            counts[status] += 1

    return counts


def dashboard(
    root: Path,
    *,
    scheduler_status: dict[str, Any] | None = None,
    today: date | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict:
    seen = load_seen(root)
    rows = load_tracker_rows(root)
    current_day = today or date.today()
    store_root = Path(db_root or root)
    approval_items = approvals.list_applications(
        root, user_id=user_id, db_root=store_root
    )
    counts = pipeline_counts(
        root,
        seen=seen,
        rows=rows,
        approval_items=approval_items,
        user_id=user_id,
        db_root=store_root,
    )

    tracker_pairs: set[tuple[str, str]] = set()
    for row in rows:
        pair = _norm_pair(row.get("company"), row.get("role"))
        if pair != ("", ""):
            tracker_pairs.add(pair)

    summary_kpi = {
        "new_jobs": counts["new"],
        "pending_review": counts["drafted"],
        "active_applications": counts["applied"] + counts["interview"],
        "positive_outcomes": counts["offer"] + counts["hired"],
    }

    by_url, by_pair = _approval_index(root)
    seen_by_url: dict[str, dict] = {}
    seen_by_pair: dict[tuple[str, str], dict] = {}
    new_today = 0
    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        url_key = str(entry.get("url") or "").strip().rstrip("/")
        if url_key and url_key not in seen_by_url:
            seen_by_url[url_key] = entry
        pair_key = _norm_pair(entry.get("company"), entry.get("title"))
        if pair_key != ("", "") and pair_key not in seen_by_pair:
            seen_by_pair[pair_key] = entry
        if entry.get("status") == "new" and _seen_entry_date(entry) == current_day:
            new_today += 1

    latest_raw = sorted(
        rows,
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )[:5]
    latest = []
    for row in latest_raw:
        item = dict(row)
        pair_key = _norm_pair(item.get("company"), item.get("role"))
        matched = by_pair.get(pair_key)
        seen_match = seen_by_pair.get(pair_key)
        if matched is not None:
            raw_status = str(item.get("status") or "").strip().casefold()
            if (raw_status == "drafted" and matched["status"] == "approved") or (
                raw_status in {"drafted", "withdrawn"} and matched["status"] == "skipped"
            ):
                item["status"] = matched["status"]
        item["status_tone"] = _status_tone(str(item.get("status") or ""))
        item["portal"] = str((seen_match or {}).get("portal") or "")
        item["fit_rating"] = (
            matched.get("fit_rating") if matched is not None else None
        ) or (seen_match or {}).get("rank_score")
        cv_links = document_links(root, str(item.get("cv_file") or ""))
        cover_links = document_links(root, str(item.get("cover_letter_file") or ""))
        item["cv_preview_path"] = cv_links["preview_path"]
        item["cv_blocked"] = cv_links["blocked"]
        item["cv_download_path"] = cv_links["download_path"]
        item["cover_preview_path"] = cover_links["preview_path"]
        item["cover_blocked"] = cover_links["blocked"]
        item["cover_download_path"] = cover_links["download_path"]
        item["fit_tone"] = _fit_tone(item["fit_rating"])
        latest.append(item)

    scrape_status = scheduler_status or _default_scrape_status()
    approval_queue = []
    for item in approval_items:
        if item.get("status") != "drafted":
            continue
        url_key = str(item.get("url") or "").strip().rstrip("/")
        pair_key = _norm_pair(item.get("company"), item.get("role"))
        seen_match = (seen_by_url.get(url_key) if url_key else None) or seen_by_pair.get(pair_key)
        fit_val = item.get("fit_rating")
        facts = build_job_card_facts(
            seen_match,
            title=str(item.get("role") or ""),
            company=str(item.get("company") or ""),
            today=current_day,
        )
        score_val = facts["score"] if facts["score"] is not None else fit_val
        score_pct, score_tone = _score_tone(score_val, facts["veto_reasons"])
        approval_queue.append(
            {
                **facts,
                "id": item["id"],
                "role": item["role"],
                "fit_rating": fit_val,
                "fit_tone": _fit_tone(fit_val),
                "score": score_val if isinstance(score_val, (int, float)) else None,
                "score_pct": score_pct,
                "score_tone": score_tone,
                "portal": str((seen_match or {}).get("portal") or ""),
                "location": str((seen_match or {}).get("location") or ""),
                "status_label": "Drafted",
                "status_tone": _status_tone("drafted"),
                "date_display": str(
                    item.get("updated_at") or item.get("created_at") or ""
                )[:10]
                or "-",
                "href": f"/apply#review-{item['id']}",
            }
        )

    sent_total = (
        counts["applied"]
        + counts["interview"]
        + counts["offer"]
        + counts["hired"]
        + counts["rejected"]
        + counts["no_response"]
    )
    responded_total = counts["interview"] + counts["offer"] + counts["hired"]
    response_rate = round((responded_total / sent_total) * 100) if sent_total > 0 else None

    top_offer_company = ""
    for row in sorted(rows, key=lambda r: str(r.get("date") or ""), reverse=True):
        if _tracker_status(row) in {"offer", "hired"} and row.get("company"):
            top_offer_company = str(row["company"])
            break

    cutoff_7d = current_day - timedelta(days=6)
    cutoff_30d = current_day - timedelta(days=29)
    funnel = {
        "all": _compute_funnel(seen, rows, cutoff=None),
        "30d": _compute_funnel(seen, rows, cutoff=cutoff_30d),
        "7d": _compute_funnel(seen, rows, cutoff=cutoff_7d),
    }
    period_kpis = {
        "all": _compute_period_kpis(seen, rows, approval_items, cutoff=None),
        "30d": _compute_period_kpis(seen, rows, approval_items, cutoff=cutoff_30d),
        "7d": _compute_period_kpis(seen, rows, approval_items, cutoff=cutoff_7d),
    }
    connected_portals = _connected_portals(store_root, user_id)
    attention_items = _attention_items(
        seen,
        approval_items,
        tracker_pairs,
        by_url,
        by_pair,
        current_day,
    )
    gmail_pending = gmail_proposals.pending_count(root)
    gmail_conflicts = len(gmail_proposals.list_conflicts(root))
    if gmail_pending > 0:
        attention_items.insert(
            0,
            {
                "kind": "gmail_proposals",
                "title": "Gmail Sync proposals pending review",
                "detail": f"{gmail_pending} status updates from Gmail need approval",
                "badge_status": "drafted",
                "badge_label": "needs review",
                "href": "/integrations#gmail-proposals",
                "action_label": "Review proposals",
            },
        )
    recent_activity = _recent_activity(scrape_status, approval_items, rows)

    billing_summary = None
    if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
        billing_summary = billing.get_billing_summary(store_root, user_id)
        if billing_summary["quota"]["quota_exhausted"]:
            attention_items.insert(
                0,
                {
                    "kind": "quota_exhausted",
                    "title": "Monthly application quota reached",
                    "detail": billing_summary["quota"]["quota_banner"],
                    "badge_status": "rejected",
                    "badge_label": "quota full",
                    "href": "/billing",
                    "action_label": "Manage quota",
                },
            )

    if len(approval_queue) > 0:
        next_action = {
            "label": "Review approval queue",
            "href": "/apply?status=drafted",
            "badge": f"{len(approval_queue)} pending",
        }
    elif not scrape_status.get("last_run_at") and len(seen) == 0:
        next_action = {
            "label": "Find jobs",
            "href": "/scrape",
            "badge": "Not scraped yet",
        }
    elif counts["new"] > 0 and counts["ranked"] == 0:
        next_action = {
            "label": "Rank jobs",
            "href": "/rank",
            "badge": f"{counts['new']} new",
        }
    else:
        next_action = {
            "label": "Prepare application",
            "href": "/apply",
            "badge": "Ready",
        }

    return {
        "counts": counts,
        "summary_kpi": summary_kpi,
        "latest": latest,
        "scrape_status": scrape_status,
        "approval_queue": approval_queue,
        "attention_items": attention_items,
        "recent_activity": recent_activity,
        "gmail_pending_count": gmail_pending,
        "gmail_conflicts_count": gmail_conflicts,
        "billing": billing_summary,
        "next_action": next_action,
        "funnel": funnel,
        "period_kpis": period_kpis,
        "new_today": new_today,
        "response_rate": response_rate,
        "top_offer_company": top_offer_company,
        "connected_portals": connected_portals,
    }


def _detect_fetch_layers(log_lines: list[str], result: dict[str, Any], job_name: str) -> list[str]:
    blob = "\n".join(str(line) for line in log_lines).lower()
    source_blob = str(result.get("source") or "").lower()
    combined = f"{blob}\n{source_blob}"
    layers: list[str] = []

    def _add(label: str) -> None:
        if label not in layers:
            layers.append(label)

    if any(k in combined for k in ("ats_api", "ats api", "greenhouse", "lever", "ashby")):
        _add("ATS API")
    if any(k in combined for k in ("jsonld", "json-ld", "json_ld")):
        _add("JSON-LD")
    if any(k in combined for k in ("scrapling", "fetch_page")):
        _add("Scrapling")
    if "webfetch" in combined:
        _add("WebFetch")
    if job_name == "ingest_html" or "manual_html" in combined or "ingest_html" in combined:
        _add("Manual HTML")
    if not layers and any(k in combined for k in ("adapter", "multi-portal", "remotive", "linkedin", "serp")):
        for token, label in (
            ("remotive", "Remotive API"),
            ("linkedin", "LinkedIn"),
            ("serp", "SERP"),
        ):
            if token in combined:
                _add(label)
        if not layers:
            _add("Adapters")
    return layers


def _clean_error_text(message: str) -> str:
    text = " ".join(str(message or "").split()).strip()
    for prefix in ("ERROR:", "FAILED:"):
        if text.upper().startswith(prefix):
            text = text[len(prefix) :].strip()
    return text[:400]


def classify_scrape_error(
    message: str,
    *,
    context: str = "scrape",
    url: str = "",
) -> dict[str, Any]:
    """Return structured {stage, what, why, actions} with actionable next steps."""
    raw = _clean_error_text(message)
    low = raw.lower()
    prefill = str(url or "").strip()

    manual_action: dict[str, Any] = {
        "label": "Import HTML manually",
        "href": "#manual-html",
        "focus_target": "#html-text",
        "role": "secondary",
    }
    if prefill:
        manual_action["prefill_url"] = prefill

    retry_action: dict[str, Any] = {
        "label": "Try again",
        "href": "#scheduler",
        "focus_target": "#scheduler button[type='submit']",
        "role": "secondary",
    }

    # 1. Quota / billing limit
    if any(k in low for k in ("kuota", "quota", "limit reached", "upgrade")):
        return {
            "stage": "store",
            "what": "Scrape quota reached.",
            "why": raw or "Your current plan has reached its scrape limit for this period.",
            "actions": [
                {"label": "View billing", "href": "/billing", "role": "secondary"},
            ],
        }

    # 2. robots.txt refusal
    if any(k in low for k in ("robots.txt", "blocked_robots", "robots")):
        return {
            "stage": "fetch",
            "what": "Automated fetch was blocked by robots.txt.",
            "why": raw or "This site disallows automated crawling, so lamarin.ai stopped without bypassing it.",
            "actions": [manual_action],
        }

    # 3. Challenge / anti-bot / Cloudflare / CAPTCHA
    if any(k in low for k in ("challenge", "anti-bot", "cloudflare", "captcha", "turnstile", "datadome")):
        return {
            "stage": "guard" if context == "ingest" else "fetch",
            "what": "Job page returned a challenge or anti-bot screen.",
            "why": raw or "Automated access was stopped by site verification before the job text could be read.",
            "actions": [manual_action],
        }

    # 4. File format / size > 5 MB
    if any(k in low for k in ("5 mb", "melebihi batas", "unsupported file format", "ukuran file", "ukuran teks")):
        return {
            "stage": "guard",
            "what": "HTML input could not be accepted.",
            "why": raw or "Save only the job posting page (under 5 MB) as a .html or .htm file.",
            "actions": [
                {
                    "label": "Choose HTML file",
                    "href": "#manual-html",
                    "focus_target": "#html-file",
                    "role": "secondary",
                },
                {
                    "label": "Paste HTML",
                    "href": "#manual-html",
                    "focus_target": "#html-text",
                    "role": "ghost",
                },
            ],
        }

    # 5. Missing or invalid URL
    if any(k in low for k in ("canonical", "og:url", "url posting tidak valid", "url lowongan tidak ditemukan", "url wajib")):
        return {
            "stage": "fetch",
            "what": "Job URL is missing or invalid.",
            "why": raw or "Provide a complete http:// or https:// job posting URL for deduplication.",
            "actions": [
                {
                    "label": "Add job URL",
                    "href": "#manual-html",
                    "focus_target": "#ingest-url",
                    "role": "secondary",
                },
            ],
        }

    # 6. Empty HTML / missing posting body
    if any(k in low for k in ("kosong", "empty", "no_text", "guard", "tidak memuat teks", "markup is required")):
        return {
            "stage": "guard",
            "what": "Job posting content could not be verified.",
            "why": raw or "The page was empty or did not contain enough job posting text.",
            "actions": [
                {
                    "label": "Paste HTML",
                    "href": "#manual-html",
                    "focus_target": "#html-text",
                    "role": "secondary",
                    **({"prefill_url": prefill} if prefill else {}),
                },
                {
                    "label": "Choose HTML file",
                    "href": "#manual-html",
                    "focus_target": "#html-file",
                    "role": "ghost",
                },
            ],
        }

    # 7. Timeout / network / unreachable
    if any(k in low for k in ("timeout", "timed out", "connection", "unreachable", "network", "dns", "502", "503", "504", "429")):
        return {
            "stage": "fetch",
            "what": "Fetching the job page timed out or failed to connect.",
            "why": raw or "The target site did not respond in time.",
            "actions": [
                retry_action,
                {**manual_action, "role": "ghost"},
            ],
        }

    # 8. Storage / DB write errors
    if any(k in low for k in ("store", "simpan", "database", "sqlite", "write", "disk", "seen_jobs")):
        return {
            "stage": "store",
            "what": "Could not save the scraped results.",
            "why": raw or "Saving to the job list did not finish cleanly.",
            "actions": [retry_action],
        }

    # 9. Non-generic fallback — always includes a concrete recovery action
    stage = "guard" if context == "ingest" else "fetch"
    if context == "ingest":
        actions = [
            {
                "label": "Paste HTML",
                "href": "#manual-html",
                "focus_target": "#html-text",
                "role": "secondary",
            },
            {
                "label": "Choose HTML file",
                "href": "#manual-html",
                "focus_target": "#html-file",
                "role": "ghost",
            },
        ]
    else:
        actions = [retry_action, {**manual_action, "role": "ghost"}]
    return {
        "stage": stage,
        "what": "Step could not complete.",
        "why": raw or "The process stopped before finishing this step.",
        "actions": actions,
    }


def _extract_job_error_message(job: dict[str, Any]) -> str:
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    if result.get("error"):
        return str(result["error"])
    for line in reversed(list(job.get("log") or [])):
        text = str(line or "").strip()
        if text.upper().startswith(("ERROR:", "FAILED:")):
            return text
    if job.get("last_message"):
        return str(job["last_message"])
    return "The step stopped unexpectedly."


_STAGE_STATUS_LABELS = {
    "waiting": "Waiting",
    "running": "Running",
    "done": "Done",
    "failed": "Failed",
}


def build_scrape_stages(
    job: dict[str, Any] | None = None,
    *,
    ingest_error: str | None = None,
    ingest_message: str | None = None,
    ingest_url: str = "",
) -> dict[str, Any] | None:
    """Derive 3 ordered stages (fetch -> guard -> store) from existing job or ingest state."""
    if ingest_error:
        err = classify_scrape_error(ingest_error, context="ingest", url=ingest_url)
        failed_key = err["stage"]
        order = ("fetch", "guard", "store")
        failed_idx = order.index(failed_key) if failed_key in order else 1
        meta = [
            ("fetch", "Read HTML", "Manual HTML input"),
            ("guard", "Check content", "Posting guard validation"),
            ("store", "Save results", "Deduplicate and save job"),
        ]
        stages = []
        for idx, (key, label, detail) in enumerate(meta):
            if idx < failed_idx:
                st = "done"
            elif idx == failed_idx:
                st = "failed"
            else:
                st = "waiting"
            stages.append(
                {
                    "key": key,
                    "label": label,
                    "detail": detail if st != "failed" else "",
                    "status": st,
                    "status_label": _STAGE_STATUS_LABELS[st],
                    "layers": ["Manual HTML"] if key == "fetch" else [],
                    "error": err if st == "failed" else None,
                }
            )
        return {
            "context": "ingest",
            "heading": "Import progress",
            "aria_label": "Manual HTML import stages",
            "overall_status": "error",
            "status_label": "Failed",
            "status_tone": "danger",
            "stages": stages,
        }

    if ingest_message:
        stages = [
            {
                "key": "fetch",
                "label": "Read HTML",
                "detail": "Manual HTML input",
                "status": "done",
                "status_label": _STAGE_STATUS_LABELS["done"],
                "layers": ["Manual HTML"],
                "error": None,
            },
            {
                "key": "guard",
                "label": "Check content",
                "detail": "Posting guard passed",
                "status": "done",
                "status_label": _STAGE_STATUS_LABELS["done"],
                "layers": [],
                "error": None,
            },
            {
                "key": "store",
                "label": "Save results",
                "detail": ingest_message,
                "status": "done",
                "status_label": _STAGE_STATUS_LABELS["done"],
                "layers": [],
                "error": None,
            },
        ]
        return {
            "context": "ingest",
            "heading": "Import progress",
            "aria_label": "Manual HTML import stages",
            "overall_status": "done",
            "status_label": "Done",
            "status_tone": "success",
            "stages": stages,
        }

    if not job:
        return None

    job_status = str(job.get("status") or "queued").lower()
    job_name = str(job.get("name") or "scrape").lower()
    log_lines = [str(line) for line in (job.get("log") or [])]
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    layers = _detect_fetch_layers(log_lines, result, job_name)
    job_url = str(job.get("job_url") or result.get("job_url") or "").strip()
    log_blob = "\n".join(log_lines).lower()

    status_map = {"fetch": "waiting", "guard": "waiting", "store": "waiting"}
    error_obj: dict[str, Any] | None = None
    overall_label = "Waiting"
    overall_tone = "neutral"

    if job_status == "queued":
        overall_label = "Queued"
        overall_tone = "warning"
    elif job_status == "running":
        overall_label = "Running"
        overall_tone = "warning"
        if any(k in log_blob for k in ("store", "simpan", "dedup", "tahap 2 (apply)", "apply")):
            status_map = {"fetch": "done", "guard": "done", "store": "running"}
        elif any(k in log_blob for k in ("guard", "tahap 1 (rank)", "verifikasi", "menilai")):
            status_map = {"fetch": "done", "guard": "running", "store": "waiting"}
        else:
            status_map = {"fetch": "running", "guard": "waiting", "store": "waiting"}
    elif job_status == "done":
        overall_label = "Done"
        overall_tone = "success"
        status_map = {"fetch": "done", "guard": "done", "store": "done"}
    elif job_status == "error":
        overall_label = "Failed"
        overall_tone = "danger"
        raw_err = _extract_job_error_message(job)
        error_obj = classify_scrape_error(raw_err, context="scrape", url=job_url)
        explicit_stage = str(result.get("stage") or "").lower()
        if explicit_stage == "rank":
            # A rank failure after fetch/guard usually reflects fetch/guard extraction errors unless classified as store.
            failed_key = error_obj["stage"]
        elif explicit_stage == "apply":
            failed_key = "store"
        else:
            failed_key = error_obj["stage"]
        order = ("fetch", "guard", "store")
        failed_idx = order.index(failed_key) if failed_key in order else 0
        for idx, key in enumerate(order):
            if idx < failed_idx:
                status_map[key] = "done"
            elif idx == failed_idx:
                status_map[key] = "failed"
            else:
                status_map[key] = "waiting"
        error_obj["stage"] = failed_key

    # Check if adapter report returned any blocked_robots / error warnings while overall status is done.
    portal_reports = result.get("portal_reports") if isinstance(result.get("portal_reports"), list) else []
    fetch_detail = "Collecting posting data"
    if layers:
        fetch_detail = "Layer: " + ", ".join(layers)
    elif portal_reports:
        fetch_detail = f"{len(portal_reports)} source(s) checked"

    guard_detail = "Checking posting content with posting guard"
    if status_map["guard"] == "done":
        guard_detail = "Content checks complete"

    store_detail = "Saving deduplicated jobs"
    if status_map["store"] == "done":
        new_jobs = result.get("new_jobs")
        if new_jobs is not None:
            store_detail = f"{new_jobs} new job(s) saved"
        else:
            store_detail = "Results saved"

    details = {"fetch": fetch_detail, "guard": guard_detail, "store": store_detail}
    labels = {"fetch": "Fetch page", "guard": "Check content", "store": "Save results"}

    stages = []
    for key in ("fetch", "guard", "store"):
        st = status_map[key]
        stages.append(
            {
                "key": key,
                "label": labels[key],
                "detail": details[key] if st != "failed" else "",
                "status": st,
                "status_label": _STAGE_STATUS_LABELS[st],
                "layers": layers if key == "fetch" else [],
                "error": error_obj if st == "failed" else None,
            }
        )

    return {
        "context": job_name,
        "heading": "Process stages",
        "aria_label": "Scrape process stages",
        "overall_status": job_status,
        "status_label": overall_label,
        "status_tone": overall_tone,
        "stages": stages,
    }


def scrape_rows(
    root: Path,
    *,
    owner_root: Path | None = None,
    user_id: str | None = None,
) -> list[dict]:
    seen = load_seen(root)
    by_url_app, by_pair_app = _approval_index(root)
    tracked_pairs, tracked_urls = history.tracked_identities(root)
    act_by_key: dict[str, dict] = {}
    act_by_url: dict[str, dict] = {}
    if owner_root is not None and user_id:
        try:
            if saas_db.get_user(owner_root, user_id) is not None:
                act_by_key, act_by_url = saas_db.latest_activities_by_job_key(
                    owner_root, user_id
                )
        except Exception:  # noqa: BLE001
            act_by_key, act_by_url = {}, {}

    rows = []
    for key, entry in seen.items():
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        norm_url = url.rstrip("/")
        title = entry.get("title") or "-"
        company = entry.get("company") or "-"
        raw_status = str(entry.get("status") or "-")
        matched_app = by_url_app.get(norm_url) if norm_url else None
        if matched_app is None:
            matched_app = by_pair_app.get(_norm_pair(company, title))
        act = act_by_key.get(key) or (act_by_url.get(norm_url) if norm_url else None)
        shortlisted = entry.get("score_shortlisted") is True

        if act and act.get("status") in ("queued", "running"):
            display_status = f"{act['status']} ({act['name']})"
            status_reason = act.get("last_message") or ""
        elif matched_app and matched_app.get("status") in ("drafted", "approved", "applied"):
            display_status = str(matched_app["status"])
            score = entry.get("rank_score")
            status_reason = f"Score {score}" if score is not None else ""
        elif (
            act
            and act.get("status") == "failed"
            and act.get("name") in ("process_job", "apply", "rank")
        ):
            res_obj = act.get("result") if isinstance(act.get("result"), dict) else {}
            failed_stage = str(res_obj.get("failed_stage") or res_obj.get("stage") or act.get("name"))
            display_status = f"failed ({failed_stage})"
            status_reason = str(act.get("last_message") or entry.get("last_fetch_error") or "")
        elif raw_status == "ranked" and shortlisted:
            display_status = "shortlisted"
            score = entry.get("rank_score")
            verdict = entry.get("rank_verdict") or "-"
            status_reason = f"Score {score} · {verdict}" if score is not None else verdict
        elif raw_status == "ranked":
            display_status = "ranked"
            res_obj = act.get("result") if (act and isinstance(act.get("result"), dict)) else {}
            if res_obj.get("outcome") == "not_shortlisted":
                status_reason = str(res_obj.get("reason") or act.get("last_message") or "")
            else:
                score = entry.get("rank_score")
                status_reason = (
                    f"Score {score} · not shortlisted"
                    if score is not None
                    else "Not shortlisted"
                )
        else:
            display_status = raw_status
            status_reason = str(
                entry.get("last_fetch_error") or entry.get("manual_reason") or ""
            )

        in_progress = bool(act and act.get("status") in ("queued", "running"))
        already_drafted = bool(
            matched_app and matched_app.get("status") in ("drafted", "approved", "applied")
        )
        can_process = raw_status in ("new", "ranked", "unreachable") and not already_drafted and not in_progress
        tracker_protected = history.is_entry_tracked(entry, tracked_pairs, tracked_urls)
        delete_confirm = (
            f"Delete history for '{title}' ({company})? "
            "This cannot be undone."
        )
        if tracker_protected:
            delete_confirm += (
                " This job is linked to a tracker entry or draft; "
                "those records are kept."
            )

        facts = build_job_card_facts(entry, title=str(title), company=str(company))
        rows.append(
            {
                **facts,
                "key": key,
                "portal": entry.get("portal") or "-",
                "source": entry.get("source") or "-",
                "sources": entry.get("sources") or ([entry["portal"]] if entry.get("portal") else []),
                "also_found_on": entry.get("also_found_on") or [],
                "title": title,
                "company": company,
                "fit": entry.get("fit") or "-",
                "status": display_status,
                "status_label": display_status,
                "status_tone": _status_tone(display_status),
                "raw_status": raw_status,
                "status_reason": status_reason,
                "manual_reason": entry.get("manual_reason") or "",
                "raw_capture_path": entry.get("raw_capture_path") or "",
                "url": url,
                "shortlisted": shortlisted,
                "rank_score": entry.get("rank_score"),
                "activity_id": act["id"] if act else None,
                "activity_status": act["status"] if act else None,
                "app_id": matched_app["id"] if matched_app else None,
                "app_status": matched_app["status"] if matched_app else None,
                "can_process": can_process,
                "tracker_protected": tracker_protected,
                "delete_confirm": delete_confirm,
            }
        )
    rows.sort(
        key=lambda row: (str(row.get("raw_status")), str(row.get("title")).casefold())
    )
    return rows


def rank_summary(root: Path) -> dict[str, Any]:
    seen = load_seen(root)
    total = 0
    shortlisted = 0
    high_fit = 0
    scores: list[float] = []
    for entry in seen.values():
        if not isinstance(entry, dict) or entry.get("status") != "ranked":
            continue
        total += 1
        if entry.get("score_shortlisted") is True:
            shortlisted += 1
        raw_score = entry.get("rank_score")
        if isinstance(raw_score, (int, float)):
            scores.append(float(raw_score))
            if raw_score >= 80:
                high_fit += 1
    avg_score = round(sum(scores) / len(scores)) if scores else None
    if avg_score is None:
        avg_tone = "neutral"
        avg_label = ""
    elif avg_score >= 80:
        avg_tone = "success"
        avg_label = "Strong fit"
    elif avg_score >= 60:
        avg_tone = "warning"
        avg_label = "Moderate fit"
    else:
        avg_tone = "neutral"
        avg_label = "Low fit"
    return {
        "total": total,
        "shortlisted": shortlisted,
        "high_fit": high_fit,
        "avg_score": avg_score,
        "avg_tone": avg_tone,
        "avg_label": avg_label,
    }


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
        raw_score = entry.get("rank_score")
        veto_reasons = entry.get("score_veto_reasons") or []
        matched = by_url.get(url.rstrip("/")) if url else None
        if matched is None:
            matched = by_pair.get(_norm_pair(company, title))
        if isinstance(raw_score, (int, float)):
            score_pct = max(0, min(100, round(float(raw_score))))
        else:
            score_pct = 0
        if veto_reasons:
            score_tone = "danger"
        elif isinstance(raw_score, (int, float)) and raw_score >= 80:
            score_tone = "success"
        elif isinstance(raw_score, (int, float)) and raw_score >= 60:
            score_tone = "warning"
        else:
            score_tone = "neutral"
        facts = build_job_card_facts(entry, title=str(title), company=str(company))
        verdict = entry.get("rank_verdict") or "-"
        if matched and matched.get("status"):
            status_label = str(matched["status"])
        elif veto_reasons:
            status_label = "Disqualified"
        elif shortlisted:
            status_label = "Shortlist"
        elif verdict and verdict != "-":
            status_label = str(verdict)
        else:
            status_label = "Ranked"
        rows.append(
            {
                **facts,
                "key": key,
                "title": title,
                "company": company,
                "portal": str(entry.get("portal") or ""),
                "location": str(entry.get("location") or ""),
                "verdict": verdict,
                "status_label": status_label,
                "status_tone": _status_tone(
                    "disqualified"
                    if veto_reasons
                    else (
                        matched["status"]
                        if (matched and matched.get("status"))
                        else ("shortlist" if shortlisted else "ranked")
                    )
                ),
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
                    text = text[:PREVIEW_MAX_CHARS] + "\n… [truncated]"
                return text, ""
        except Exception:  # noqa: BLE001 - graceful fallback when pypdf unavailable/unreadable
            pass
        return "", "PDF text preview unavailable; use Download or Verify."
    try:
        data = path.read_bytes()
    except OSError:
        return "", "File could not be read."
    if b"\x00" in data[:4096]:
        return "", "Preview unavailable for binary files."
    text = data.decode("utf-8", errors="replace").strip()
    if len(text) > PREVIEW_MAX_CHARS:
        text = text[:PREVIEW_MAX_CHARS] + "\n… [truncated]"
    return text, ""


def _pdf_counterpart(root: Path, raw_path: str) -> str | None:
    if not raw_path:
        return None
    candidate_rel = Path(raw_path).with_suffix(".pdf").as_posix()
    if candidate_rel == raw_path:
        return None
    resolved = resolve_repo_path(root, candidate_rel, allowed_dirs=VERIFY_DIRS)
    return candidate_rel if resolved is not None else None

def document_links(root: Path, raw_path: str) -> dict[str, Any]:
    """Classify a generated document for safe preview/download controls."""
    raw = str(raw_path or "").strip()
    if not raw:
        return {
            "exists": False,
            "is_tex": False,
            "pdf_path": None,
            "preview_path": None,
            "download_path": None,
            "blocked": False,
        }
    resolved = resolve_repo_path(root, raw, allowed_dirs=VERIFY_DIRS)
    suffix = Path(raw).suffix.lower()
    is_tex = suffix == ".tex"
    pdf_counterpart = _pdf_counterpart(root, raw)
    preview_path = pdf_counterpart or (
        raw if resolved is not None and suffix == ".pdf" else None
    )
    download_path = pdf_counterpart or (
        raw if resolved is not None and not is_tex else None
    )
    return {
        "exists": resolved is not None,
        "is_tex": is_tex,
        "pdf_path": preview_path,
        "preview_path": preview_path,
        "download_path": download_path,
        "blocked": is_tex and not pdf_counterpart,
    }


def _apply_status_meta(status: str) -> tuple[str, str]:
    slug = str(status or "").strip().casefold()
    if slug == "drafted":
        return "Draft, not sent", "warning"
    if slug == "approved":
        return "Approved, ready to send", "info"
    if slug == "applied":
        return "Sent", "success"
    if slug == "skipped":
        return "Skipped", "neutral"
    label = slug.capitalize() if slug else "Draft, not sent"
    return label, _status_tone(slug)


def classify_apply_error(
    message: str,
    *,
    url: str = "",
    app_id: str = "",
) -> dict[str, Any]:
    """Return actionable apply failure metadata with draft-safety reassurance."""
    raw = _clean_error_text(message)
    low = raw.lower()
    reassurance = "Any previously saved draft remains safe and has not been lost."

    retry_action: dict[str, Any] = {
        "label": "Try again",
        "href": "#url",
        "retry_url": str(url or "").strip(),
        "role": "secondary",
    }

    if any(k in low for k in ("kuota", "quota", "limit reached", "upgrade")):
        return {
            "stage": "save",
            "what": "Draft could not be saved due to plan quota.",
            "why": raw or "Your plan has reached its application limit for this period.",
            "reassurance": reassurance,
            "actions": [
                {"label": "View billing", "href": "/billing", "role": "secondary"},
            ],
        }

    if any(k in low for k in ("pdf", "verify", "verifikasi", "latex", "xelatex", "pdflatex", "compile")):
        actions = [retry_action]
        if app_id:
            actions.append({"label": "Open draft", "href": f"#review-{app_id}", "role": "ghost"})
        return {
            "stage": "verify",
            "what": "PDF verification did not pass.",
            "why": raw or "The compiled PDF could not be verified automatically.",
            "reassurance": reassurance,
            "actions": actions,
        }

    if any(k in low for k in ("cover letter", "cover_letter", "surat lamaran")):
        return {
            "stage": "cover",
            "what": "Cover letter drafting did not complete.",
            "why": raw or "The cover letter step stopped before finishing.",
            "reassurance": reassurance,
            "actions": [retry_action],
        }

    if any(k in low for k in ("timeout", "timed out", "connection", "rate limit", "429", "502", "503", "504", "llm")):
        return {
            "stage": "cv",
            "what": "Drafting timed out or the model did not respond.",
            "why": raw or "The model request timed out before finishing the draft.",
            "reassurance": reassurance,
            "actions": [retry_action],
        }

    return {
        "stage": "cv",
        "what": "Draft preparation did not complete.",
        "why": raw or "The process stopped before saving a new draft.",
        "reassurance": reassurance,
        "actions": [retry_action],
    }


def build_apply_stages(
    job: dict[str, Any] | None,
    *,
    url: str = "",
) -> dict[str, Any] | None:
    """Derive 4 sequential stages (cv -> cover -> verify -> save) from existing job state."""
    if not job:
        return None
    job_status = str(job.get("status") or "queued").lower()
    log_lines = [str(line) for line in (job.get("log") or [])]
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    job_url = str(job.get("job_url") or result.get("url") or url or "").strip()
    app_id = str(result.get("app_id") or "").strip()
    log_blob = "\n".join(log_lines).lower()

    order = ("cv", "cover", "verify", "save")
    status_map = {key: "waiting" for key in order}
    error_obj: dict[str, Any] | None = None
    overall_label = "Queued"
    overall_tone = "warning"

    if job_status == "queued":
        overall_label = "Queued"
        overall_tone = "warning"
    elif job_status == "running":
        overall_label = "Running"
        overall_tone = "warning"
        if any(k in log_blob for k in ("recordapplication", "drafted", "save", "simpan")):
            status_map = {"cv": "done", "cover": "done", "verify": "done", "save": "running"}
        elif any(k in log_blob for k in ("verify", "verifikasi", "pdf", "compile", "latex", "xelatex", "pdflatex")):
            status_map = {"cv": "done", "cover": "done", "verify": "running", "save": "waiting"}
        elif any(k in log_blob for k in ("cover letter", "cover_letter", "surat lamaran")):
            status_map = {"cv": "done", "cover": "running", "verify": "waiting", "save": "waiting"}
        else:
            status_map = {"cv": "running", "cover": "waiting", "verify": "waiting", "save": "waiting"}
    elif job_status == "done":
        overall_label = "Done"
        overall_tone = "success"
        status_map = {key: "done" for key in order}
    elif job_status == "error":
        overall_label = "Failed"
        overall_tone = "danger"
        raw_err = _extract_job_error_message(job)
        error_obj = classify_apply_error(raw_err, url=job_url, app_id=app_id)
        failed_key = error_obj["stage"] if error_obj["stage"] in order else "cv"
        failed_idx = order.index(failed_key)
        for idx, key in enumerate(order):
            if idx < failed_idx:
                status_map[key] = "done"
            elif idx == failed_idx:
                status_map[key] = "failed"
            else:
                status_map[key] = "waiting"

    labels = {
        "cv": "Build CV",
        "cover": "Build cover letter",
        "verify": "Verify PDF",
        "save": "Save as drafted",
    }
    details = {
        "cv": "Tailoring CV from your profile",
        "cover": "Drafting role-specific cover letter",
        "verify": "Checking compiled PDF layout",
        "save": "Saved as draft, not sent (approve-first)",
    }
    stages = []
    for key in order:
        st = status_map[key]
        stages.append(
            {
                "key": key,
                "label": labels[key],
                "detail": details[key] if st != "failed" else "",
                "status": st,
                "status_label": _STAGE_STATUS_LABELS[st],
                "error": error_obj if st == "failed" else None,
            }
        )
    return {
        "heading": "Draft preparation stages",
        "aria_label": "Application draft stages",
        "overall_status": job_status,
        "status_label": overall_label,
        "status_tone": overall_tone,
        "stages": stages,
    }


def apply_review_items(
    root: Path,
    *,
    status_filter: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> list[dict]:
    items = approvals.list_applications(
        root,
        status_filter=status_filter,
        user_id=user_id,
        db_root=db_root,
    )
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
        cv_links = document_links(root, cv_rel)
        cover_links = document_links(root, cover_rel)
        entry["cv_exists"] = cv_resolved is not None
        entry["cover_exists"] = cover_resolved is not None
        entry["cv_pdf"] = _pdf_counterpart(root, cv_rel) or (
            cv_rel if (cv_resolved is not None and cv_rel.lower().endswith(".pdf")) else None
        )
        entry["cover_letter_pdf"] = _pdf_counterpart(root, cover_rel) or (
            cover_rel if (cover_resolved is not None and cover_rel.lower().endswith(".pdf")) else None
        )
        entry["cv_download_path"] = cv_links["download_path"]
        entry["cv_blocked"] = cv_links["blocked"]
        entry["cover_download_path"] = cover_links["download_path"]
        entry["cover_blocked"] = cover_links["blocked"]
        entry["cv_preview"] = cv_preview
        entry["cv_preview_note"] = cv_note
        entry["cover_preview"] = cover_preview
        entry["cover_preview_note"] = cover_note
        status_label, status_tone = _apply_status_meta(str(entry.get("status") or ""))
        entry["status_label"] = status_label
        entry["status_tone"] = status_tone
        updated = str(entry.get("updated_at") or entry.get("created_at") or "")
        entry["date_display"] = updated[:10] if len(updated) >= 10 else "-"
        result.append(entry)
    return result


def tracker_applications(root: Path) -> list[dict]:
    rows = [dict(row) for row in load_tracker_rows(root)]
    for row in rows:
        row["status_tone"] = _status_tone(str(row.get("status") or ""))
    rows.sort(
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )
    return rows


def outcome_history(root: Path, limit: int = 8) -> list[dict]:
    rows = [dict(row) for row in load_tracker_rows(root)]
    for row in rows:
        row["status_tone"] = _status_tone(str(row.get("status") or ""))
    rows.sort(
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )
    return rows[: max(0, limit)]


def _format_file_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    kb = size_bytes / 1024
    if kb < 1024:
        return f"{round(kb)} KB"
    return f"{kb / 1024:.1f} MB"


def _pdf_page_count(path: Path) -> int | None:
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        return len(reader.pages)
    except Exception:  # noqa: BLE001
        return None


def pdf_options(root: Path) -> list[dict]:
    options = []
    for directory in ("cv", "cover_letters"):
        base = root / directory
        if not base.is_dir():
            continue
        folder_label = "CV" if directory == "cv" else "Cover letter"
        for path in sorted(base.glob("*.pdf")):
            try:
                size_bytes = path.stat().st_size
                size_label = _format_file_size(size_bytes)
            except OSError:
                size_bytes = 0
                size_label = ""
            options.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "name": path.name,
                    "folder": folder_label,
                    "size_bytes": size_bytes,
                    "size_label": size_label,
                    "pages": _pdf_page_count(path),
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
            val = line.split(":", 1)[1].strip()
            if val in {">", ">-", "|", "|-"}:
                return ""
            return val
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


def salary_overview(root: Path, *, company: str = "", city: str = "") -> dict[str, Any]:
    """Read real metadata and companies from salary_data.json without fabricating benchmarks."""
    import json

    path = root / "salary_data.json"
    if not path.is_file():
        return {
            "has_dataset": False,
            "baseline": None,
            "index_label": "Index",
            "total_companies": 0,
            "peers": [],
            "matched": None,
        }
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "has_dataset": False,
            "baseline": None,
            "index_label": "Index",
            "total_companies": 0,
            "peers": [],
            "matched": None,
        }
    if not isinstance(raw, dict):
        return {
            "has_dataset": False,
            "baseline": None,
            "index_label": "Index",
            "total_companies": 0,
            "peers": [],
            "matched": None,
        }
    meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    baseline = meta.get("index_baseline")
    index_label = str(meta.get("index_label") or "Index").strip() or "Index"
    companies = raw.get("companies") if isinstance(raw.get("companies"), list) else []

    peers: list[dict[str, Any]] = []
    matched: dict[str, Any] | None = None
    target_c = company.strip().casefold()
    target_city = city.strip().casefold()

    for entry in companies:
        if not isinstance(entry, dict):
            continue
        c_name = str(entry.get("company") or "").strip()
        if not c_name:
            continue
        c_city = str(entry.get("city") or "").strip()
        cats = entry.get("categories") if isinstance(entry.get("categories"), dict) else {}
        primary_cat = cats.get("all_employees") if isinstance(cats.get("all_employees"), dict) else None
        if primary_cat is None and cats:
            first_val = next(iter(cats.values()), None)
            if isinstance(first_val, dict):
                primary_cat = first_val
        idx_val = primary_cat.get("index") if primary_cat else None
        cnt_val = primary_cat.get("count") if primary_cat else None
        cat_rows: list[dict[str, Any]] = []
        for cat_key, cat_data in cats.items():
            if not isinstance(cat_data, dict):
                continue
            c_idx = cat_data.get("index")
            c_cnt = cat_data.get("count")
            pct = 0
            if isinstance(c_idx, (int, float)) and isinstance(baseline, (int, float)) and baseline > 0:
                # Center baseline at ~60% so above-baseline indices show clearly within 0..100
                pct = max(8, min(100, round((float(c_idx) / (float(baseline) * 1.4)) * 100)))
            cat_rows.append(
                {
                    "key": str(cat_key).replace("_", " ").capitalize(),
                    "index": c_idx,
                    "count": c_cnt,
                    "pct": pct,
                    "tone": (
                        "success"
                        if isinstance(c_idx, (int, float))
                        and isinstance(baseline, (int, float))
                        and c_idx >= baseline
                        else "neutral"
                    ),
                }
            )
        item = {
            "company": c_name,
            "initials": _company_initials(c_name),
            "city": c_city,
            "index": idx_val,
            "count": cnt_val,
            "categories": cat_rows,
        }
        peers.append(item)
        if target_c and (target_c in c_name.casefold() or c_name.casefold() in target_c):
            if not target_city or target_city in c_city.casefold() or matched is None:
                matched = item

    return {
        "has_dataset": True,
        "baseline": baseline,
        "index_label": index_label,
        "total_companies": len(peers),
        "peers": peers[:6],
        "matched": matched,
    }


def integration_status(cfg) -> dict:
    if cfg is None:
        return {"gmail": False, "notion": False}
    return {
        "gmail": bool(cfg.gmail.username and cfg.gmail_password()),
        "notion": bool(cfg.notion_token()),
    }


def system_check_summary(
    cfg: Any,
    doctor: dict[str, Any] | None,
    *,
    scheduler: dict[str, Any] | None = None,
    config_error: str | None = None,
) -> dict[str, str]:
    """Build an honest UI summary for the Settings 'System check' card."""
    rc = doctor.get("returncode", 1) if isinstance(doctor, dict) else 1
    if config_error or rc != 0:
        return {
            "status": "needs_attention",
            "label": "needs attention",
            "tone": "warning",
            "icon": "alert_circle",
            "summary": "Could not load system configuration. Review the check output below.",
        }

    cfg_exists = bool(cfg is not None and getattr(cfg, "path", None) and cfg.path.exists())
    has_api_key = bool(cfg is not None and cfg.api_key())
    key_env = getattr(getattr(cfg, "llm", None), "api_key_env", "API key") if cfg is not None else "API key"

    if not cfg_exists and not has_api_key:
        return {
            "status": "not_configured",
            "label": "not configured",
            "tone": "warning",
            "icon": "alert_circle",
            "summary": "No config file or LLM API key found yet.",
        }
    if not cfg_exists:
        return {
            "status": "not_configured",
            "label": "not configured",
            "tone": "warning",
            "icon": "alert_circle",
            "summary": "No config file created yet (using defaults).",
        }
    if not has_api_key:
        return {
            "status": "not_configured",
            "label": "not configured",
            "tone": "warning",
            "icon": "alert_circle",
            "summary": f"LLM API key is not set ({key_env}). Set it to enable AI workflows.",
        }

    sched_state = "on" if (scheduler and scheduler.get("enabled")) else "off"
    return {
        "status": "configured",
        "label": "configured",
        "tone": "success",
        "icon": "check_circle",
        "summary": f"Config and LLM API key are set. Scrape scheduler: {sched_state}.",
    }


_MULTI_PORTAL_SCRAPE_RE = re.compile(
    r"^Scrape multi-portal \(([^)]+)\):\s*(\d+)\s*baru,\s*(\d+)\s*duplikat(?:/ter-dedup)?$",
    re.IGNORECASE,
)


_SAFE_JOB_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ACTIVITY_WORKFLOW_LINKS: dict[str, tuple[str, str]] = {
    "scrape": ("/scrape", "Open scrape"),
    "ingest_html": ("/scrape", "Open scrape"),
    "process_job": ("/scrape", "Open scrape"),
    "rank": ("/rank", "Open rank"),
    "apply": ("/apply", "Open apply"),
    "cv_upload": ("/profile", "Open profile"),
    "verify": ("/verify", "Open verify"),
    "salary": ("/salary", "Open salary"),
    "interview": ("/interview", "Open interview"),
    "skill_gaps": ("/skill-gaps", "Open skill gaps"),
    "upskill": ("/skill-gaps", "Open skill gaps"),
    "gmail_sync": ("/integrations", "Open integrations"),
    "notion_sync": ("/integrations", "Open integrations"),
    "report": ("/report", "Open report"),
}


def _activity_status_tone(status: str) -> str:
    slug = str(status or "").strip().casefold()
    if slug in {"succeeded", "done", "ok"}:
        return "success"
    return _status_tone(slug)


def _format_activity_timestamp(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "-"
    return text[:16].replace("T", " ")


def _extract_activity_stage(act: dict[str, Any], result: dict[str, Any] | None, log_lines: list[str]) -> str:
    if result:
        failed_stage = str(result.get("failed_stage") or "").strip()
        if failed_stage:
            return failed_stage
        explicit_stage = str(result.get("stage") or "").strip()
        if explicit_stage:
            return explicit_stage
        stages = result.get("stages")
        if isinstance(stages, list) and stages:
            last = stages[-1]
            if isinstance(last, dict):
                label = str(last.get("label") or last.get("name") or last.get("key") or "").strip()
                if label:
                    return label
            elif str(last).strip():
                return str(last).strip()
    for line in reversed(log_lines):
        text = str(line or "").strip()
        if not text:
            continue
        lower = text.casefold()
        if lower.startswith(("stage:", "tahap:")):
            return text.split(":", 1)[1].strip() or text
        if lower.startswith("failed (") and ")" in text:
            return text[text.find("(") + 1 : text.find(")")].strip()
    if str(act.get("status") or "").strip().casefold() in {"succeeded", "done", "ok"}:
        if result and result.get("approval_status"):
            return str(result.get("approval_status")).strip()
        if result and result.get("outcome"):
            return str(result.get("outcome")).strip()
    return ""


def _extract_activity_failure_reason(
    act: dict[str, Any],
    result: dict[str, Any] | None,
    log_lines: list[str],
    *,
    is_failed: bool,
) -> str:
    if not is_failed:
        return ""
    if result:
        err = str(result.get("error") or "").strip()
        if err:
            return err
    raw_msg = str(act.get("last_message") or "").strip()
    if raw_msg:
        return raw_msg
    for line in reversed(log_lines):
        text = str(line or "").strip()
        if text.upper().startswith(("FAILED:", "ERROR:", "TERPUTUS:")):
            return text
    return ""


def _build_activity_next_action(
    act: dict[str, Any],
    *,
    is_failed: bool,
) -> dict[str, Any] | None:
    if not is_failed:
        return None
    job_key = str(act.get("job_key") or "").strip()
    if job_key and _SAFE_JOB_KEY_RE.match(job_key):
        return {
            "label": "Retry job",
            "href": f"/scrape/jobs/{job_key}/process",
            "method": "post",
            "is_primary": True,
        }
    name_slug = str(act.get("name") or "").strip().casefold()
    link = _ACTIVITY_WORKFLOW_LINKS.get(name_slug)
    if link:
        return {
            "label": link[1],
            "href": link[0],
            "method": "get",
            "is_primary": True,
        }
    return None


def _parse_salary_sort_value(raw: Any) -> float | None:
    text = str(raw or "").strip()
    if not text or "not listed" in text.casefold():
        return None
    cleaned = text.replace(",", "").replace("_", "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*([kKmMbB]?)", cleaned)
    if not match:
        return None
    val = float(match.group(1))
    suffix = match.group(2).casefold()
    if suffix == "k":
        val *= 1_000
    elif suffix == "m":
        val *= 1_000_000
    elif suffix == "b":
        val *= 1_000_000_000
    return val


SORT_LABELS: dict[str, str] = {
    "newest": "Newest posted ↓",
    "score_desc": "Highest score ↓",
    "salary_desc": "Highest salary ↓",
}


def sort_job_rows(rows: list[dict], sort_key: str) -> list[dict]:
    """Sort job rows transparently, keeping entries without the sorted value at the bottom."""
    key = str(sort_key or "").strip().casefold()
    if key == "salary_desc":
        return sorted(
            rows,
            key=lambda r: (
                0 if _parse_salary_sort_value(r.get("salary_display")) is not None else 1,
                -(_parse_salary_sort_value(r.get("salary_display")) or 0.0),
                str(r.get("title") or "").casefold(),
            ),
        )
    if key == "score_desc":
        def _score_val(r: dict) -> float | None:
            sc = r.get("score")
            return float(sc) if isinstance(sc, (int, float)) else None
        return sorted(
            rows,
            key=lambda r: (
                0 if _score_val(r) is not None else 1,
                -(_score_val(r) or 0.0),
                str(r.get("title") or "").casefold(),
            ),
        )
    # Default: newest posted ↓ (entries with no known posted date sink below dated ones)
    return sorted(
        rows,
        key=lambda r: (
            0 if r.get("posted_known") and str(r.get("posted_display") or "").strip() not in {"", "-", "Date not listed"} else 1,
            "" if not r.get("posted_known") else str(r.get("posted_display") or ""),
        ),
        reverse=False,
    ) if False else sorted(
        rows,
        key=lambda r: (
            1 if (r.get("posted_known") and str(r.get("posted_display") or "").strip() not in {"", "-", "Date not listed"}) else 0,
            str(r.get("posted_display") or "") if r.get("posted_known") else "",
        ),
        reverse=True,
    )


def format_activity_row(act: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of *act* with display, audit, and action metadata."""
    row = dict(act)
    raw_status = str(act.get("status") or "").strip().casefold()
    raw_message = str(act.get("last_message") or "").strip()
    raw_log = act.get("log") if isinstance(act.get("log"), list) else []
    log_lines = [str(item) for item in raw_log]
    result = act.get("result") if isinstance(act.get("result"), dict) else None

    is_interrupted = bool(
        (result and result.get("interrupted"))
        or "terputus" in raw_message.casefold()
        or any("TERPUTUS" in ln for ln in log_lines)
    )
    is_failed = raw_status in {"failed", "error"} or is_interrupted
    status_tone = "danger" if is_failed else _activity_status_tone(raw_status)
    if is_interrupted:
        outcome_label = "Interrupted"
    elif raw_status in {"succeeded", "done", "ok"}:
        outcome_label = "Succeeded"
    elif raw_status in {"failed", "error"}:
        outcome_label = "Failed"
    elif raw_status == "running":
        outcome_label = "Running"
    elif raw_status == "queued":
        outcome_label = "Queued"
    else:
        outcome_label = raw_status.capitalize() if raw_status else "-"

    fallback_name = (
        str(act.get("name") or "-")
        .replace("-", " ")
        .replace("_", " ")
        .strip()
        .capitalize()
    )
    match = _MULTI_PORTAL_SCRAPE_RE.match(raw_message)
    if match:
        portals, new_count, dedup_count = match.groups()
        row["display_title"] = "Multi-portal scrape"
        row["display_summary"] = f"{new_count} baru · {dedup_count} duplikat"
        row["display_portals"] = portals.strip()
        row["process_label"] = "Multi-portal scrape"
    else:
        row["display_title"] = raw_message or fallback_name
        row["display_summary"] = ""
        row["display_portals"] = ""
        row["process_label"] = fallback_name

    row["status_tone"] = status_tone
    row["is_interrupted"] = is_interrupted
    row["outcome_label"] = outcome_label
    row["started_display"] = _format_activity_timestamp(act.get("started_at") or act.get("created_at"))
    if act.get("finished_at"):
        row["finished_display"] = _format_activity_timestamp(act.get("finished_at"))
    elif raw_status in {"queued", "running"}:
        row["finished_display"] = "In progress"
    else:
        row["finished_display"] = "-"
    row["last_stage"] = _extract_activity_stage(act, result, log_lines)
    row["failure_reason"] = _extract_activity_failure_reason(
        act, result, log_lines, is_failed=is_failed
    )
    row["next_action"] = _build_activity_next_action(act, is_failed=is_failed)
    return row
