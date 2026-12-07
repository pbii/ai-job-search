"""Read-only views over the state owned by the CLI."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jobsearch import tracker, workflow_state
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
    if not _ISO_DATE_RE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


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
        "badge_label": "aktif",
        "last_status": "idle",
        "last_status_label": "belum pernah",
        "last_run_display": "Belum pernah",
        "next_run_display": "-",
        "next_run_relative": "dalam ~3 jam",
        "last_result_display": "Belum ada hasil",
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
            badge_label = f"sisa {remaining} hari"
            detail = f"Mendekati batas fresh 14 hari (diposting {posted_raw})"
        elif remaining == 0:
            badge_status = "medium"
            badge_label = "hari terakhir"
            detail = f"Tepat 14 hari sejak diposting ({posted_raw})"
        else:
            badge_status = "expired"
            badge_label = f"lewat {-remaining} hari"
            detail = f"Melewati batas fresh 14 hari (diposting {posted_raw})"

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
                    "action_label": "Lihat di Rank" if status == "ranked" else "Lihat di Scrape",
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
                    "detail": f"Draf menunggu review selama {wait_days} hari",
                    "badge_status": "drafted",
                    "badge_label": f"tunggu {wait_days}h",
                    "href": f"/apply#review-{draft['id']}",
                    "action_label": "Review draf",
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
            "done": "Scrape selesai",
            "error": "Scrape gagal",
            "rate_limited": "Scrape rate-limit",
            "running": "Scrape berjalan",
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
            "drafted": "Draf dibuat",
            "approved": "Draf disetujui",
            "applied": "Lamaran dikirim manual",
            "skipped": "Lamaran dilewati",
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
    counts = {key: 0 for key in PIPELINE_KEYS + APPROVAL_KEYS + APPLICATION_KEYS}

    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status in ("new", "ranked"):
            counts[status] += 1
        if status == "ranked" and entry.get("score_shortlisted") is True:
            counts["shortlisted"] += 1

    approval_items = approvals.list_applications(
        root, user_id=user_id, db_root=store_root
    )
    for item in approval_items:
        status = item.get("status")
        if status in APPROVAL_KEYS:
            counts[status] += 1

    tracker_pairs: set[tuple[str, str]] = set()
    for row in rows:
        pair = _norm_pair(row.get("company"), row.get("role"))
        if pair != ("", ""):
            tracker_pairs.add(pair)
        status = _tracker_status(row)
        if status in APPLICATION_KEYS:
            counts[status] += 1

    by_url, by_pair = _approval_index(root)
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

    scrape_status = scheduler_status or _default_scrape_status()
    approval_queue = [
        {
            "id": item["id"],
            "company": item["company"],
            "role": item["role"],
            "fit_rating": item.get("fit_rating"),
            "date_display": str(
                item.get("updated_at") or item.get("created_at") or ""
            )[:10]
            or "-",
            "href": f"/apply#review-{item['id']}",
        }
        for item in approval_items
        if item.get("status") == "drafted"
    ]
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
                "title": "Proposal Gmail Sync menunggu review",
                "detail": f"{gmail_pending} pembaruan status dari Gmail belum disetujui",
                "badge_status": "drafted",
                "badge_label": "perlu tinjau",
                "href": "/integrations#gmail-proposals",
                "action_label": "Tinjau proposal",
            },
        )
    recent_activity = _recent_activity(scrape_status, approval_items, rows)

    billing_summary = None
    profile_done = False
    criteria_done = False
    if saas_db.db_path(store_root).is_file() and saas_db.get_user(store_root, user_id) is not None:
        billing_summary = billing.get_billing_summary(store_root, user_id)
        prof = saas_db.get_profile(store_root, user_id)
        crit = saas_db.get_criteria(store_root, user_id)
        profile_done = bool(str(prof.get("name") or "").strip() and (prof.get("skills") or []))
        criteria_done = bool(crit.get("roles") or crit.get("skills") or crit.get("locations"))
        if billing_summary["quota"]["quota_exhausted"]:
            attention_items.insert(
                0,
                {
                    "kind": "quota_exhausted",
                    "title": "Kuota lamaran bulanan habis",
                    "detail": billing_summary["quota"]["quota_banner"],
                    "badge_status": "rejected",
                    "badge_label": "kuota penuh",
                    "href": "/billing",
                    "action_label": "Kelola kuota",
                },
            )

    scrape_done = bool(scrape_status.get("last_run_at")) or len(seen) > 0
    if len(approval_queue) > 0:
        next_action = {
            "label": "Tinjau antrean persetujuan",
            "href": "/apply?status=drafted",
            "description": "Ada draf lamaran yang siap Anda periksa dan setujui sebelum dikirim manual.",
            "badge": f"{len(approval_queue)} menunggu",
        }
    elif not scrape_status.get("last_run_at") and len(seen) == 0:
        next_action = {
            "label": "Cari lowongan",
            "href": "/scrape",
            "description": "Jalankan pencarian lowongan pertama untuk mengumpulkan kandidat yang cocok.",
            "badge": "Belum scrape",
        }
    elif counts["new"] > 0 and counts["ranked"] == 0:
        next_action = {
            "label": "Nilai lowongan",
            "href": "/rank",
            "description": "Hitung skor kecocokan lowongan hasil pemindaian dengan profil Anda.",
            "badge": f"{counts['new']} baru",
        }
    else:
        next_action = {
            "label": "Siapkan lamaran",
            "href": "/apply",
            "description": "Pilih lowongan yang sudah dinilai untuk menyusun draf CV dan cover letter.",
            "badge": "Siap dilamar",
        }

    is_new_account = (
        not scrape_done
        and len(recent_activity) == 0
        and len(approval_items) == 0
        and len(rows) == 0
    )
    setup_checklist = {
        "visible": is_new_account,
        "steps": [
            {"label": "Lengkapi profil", "href": "/profile", "done": profile_done},
            {"label": "Atur kriteria", "href": "/profile#kriteria", "done": criteria_done},
            {"label": "Cari lowongan", "href": "/scrape", "done": scrape_done},
            {
                "label": "Tinjau & setujui",
                "href": "/apply",
                "done": counts["approved"] > 0 or counts["applied"] > 0,
            },
        ],
    }

    return {
        "counts": counts,
        "latest": latest,
        "scrape_status": scrape_status,
        "approval_queue": approval_queue,
        "attention_items": attention_items,
        "recent_activity": recent_activity,
        "gmail_pending_count": gmail_pending,
        "gmail_conflicts_count": gmail_conflicts,
        "billing": billing_summary,
        "next_action": next_action,
        "setup_checklist": setup_checklist,
    }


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
                "source": entry.get("source") or "-",
                "sources": entry.get("sources") or ([entry["portal"]] if entry.get("portal") else []),
                "also_found_on": entry.get("also_found_on") or [],
                "title": entry.get("title") or "-",
                "company": entry.get("company") or "-",
                "posted_date": entry.get("posted_date") or "-",
                "fit": entry.get("fit") or "-",
                "status": entry.get("status") or "-",
                "manual_reason": entry.get("manual_reason") or "",
                "raw_capture_path": entry.get("raw_capture_path") or "",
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
