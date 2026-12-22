"""Shared scrape-history deletion helpers with tracker/draft protection."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from . import workflow_state
from .agent_tools.web import _load_tool
from .errors import CriticalToolError, JobSearchError


class HistoryError(JobSearchError):
    exit_code = 2


def _norm_text(value: Any) -> str:
    text = unicodedata.normalize("NFC", str(value or "").casefold())
    return "".join(
        ch for ch in text if ch.isalnum() or ch in "+#" or unicodedata.category(ch).startswith("M")
    )


def _safe_rel_path(root: Path, rel_path: str, allowed_prefixes: tuple[str, ...]) -> Path | None:
    cleaned = str(rel_path or "").strip().replace("\\", "/")
    if not cleaned:
        return None
    if not any(cleaned == p or cleaned.startswith(f"{p}/") for p in allowed_prefixes):
        return None
    base = Path(root).resolve()
    target = (base / cleaned).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def _safe_key_slug(key: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(key))[:140]


def _remove_entry_archives(root: Path, key: str, entry: dict[str, Any]) -> list[str]:
    """Delete raw capture / archived posting files belonging strictly to this scrape entry."""
    removed: list[str] = []
    allowed_dirs = ("job_scraper/raw_postings", "documents/postings")
    candidates: list[str] = []
    for field in ("raw_capture_path", "posting_path"):
        val = str(entry.get(field) or "").strip()
        if val:
            candidates.append(val)
    default_capture = f"job_scraper/raw_postings/{_safe_key_slug(key)}.json"
    candidates.append(default_capture)

    seen_paths: set[Path] = set()
    for rel in candidates:
        target = _safe_rel_path(root, rel, allowed_dirs)
        if target is None or target in seen_paths:
            continue
        seen_paths.add(target)
        if target.is_file():
            try:
                target.unlink()
                removed.append(target.relative_to(Path(root).resolve()).as_posix())
            except OSError:
                pass
    return removed


def tracked_identities(root: Path) -> tuple[set[tuple[str, str]], set[str]]:
    """Return tracked ``(company, title)`` pairs and URLs from CSV tracker + approvals store."""
    pairs: set[tuple[str, str]] = set()
    urls: set[str] = set()

    rank_state = _load_tool(Path(root), "rank_state")
    tracker_csv = Path(root) / "job_search_tracker.csv"
    if rank_state is not None:
        try:
            for c, r in rank_state.tracker_pairs(tracker_csv):
                pairs.add((_norm_text(c), _norm_text(r)))
        except Exception:  # noqa: BLE001
            pass

    approvals_path = Path(root) / "job_scraper" / "approvals.json"
    if approvals_path.is_file():
        try:
            payload = json.loads(approvals_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        apps = payload.get("applications") if isinstance(payload, dict) else None
        app_items = (
            list(apps.values())
            if isinstance(apps, dict)
            else (apps if isinstance(apps, list) else [])
        )
        for item in app_items:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").strip().lower()
            if status in ("drafted", "approved", "applied", "skipped"):
                c = _norm_text(item.get("company"))
                r = _norm_text(item.get("role") or item.get("title"))
                if c or r:
                    pairs.add((c, r))
                u = str(item.get("url") or "").strip().rstrip("/").casefold()
                if u:
                    urls.add(u)
    return pairs, urls


def is_entry_tracked(
    entry: dict[str, Any],
    tracked_pairs: set[tuple[str, str]],
    tracked_urls: set[str],
) -> bool:
    pair = (_norm_text(entry.get("company")), _norm_text(entry.get("title")))
    if pair != ("", "") and pair in tracked_pairs:
        return True
    for field in ("url", "original_url"):
        u = str(entry.get(field) or "").strip().rstrip("/").casefold()
        if u and u in tracked_urls:
            return True
    return False


def _sync_db_delete(
    db_root: Path,
    user_id: str,
    *,
    job_key: str | None = None,
    delete_all: bool = False,
    activity_name: str,
    activity_message: str,
    activity_result: dict[str, Any],
    log_lines: list[str],
    job_url: str = "",
) -> bool:
    """Clean SQLite scraped_jobs mirror and record activity if DB & table exist; skip safely otherwise."""
    db_file = Path(db_root) / "job_scraper" / "saas.db"
    if not db_file.is_file():
        return False

    try:
        from portal import saas_db
    except ImportError:
        return False

    recorded = False
    try:
        with contextlib.closing(sqlite3.connect(str(db_file))) as conn:
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "scraped_jobs" in tables:
                if delete_all:
                    conn.execute("DELETE FROM scraped_jobs WHERE user_id = ?", (user_id,))
                elif job_key:
                    conn.execute(
                        "DELETE FROM scraped_jobs WHERE user_id = ? AND job_key = ?",
                        (user_id, job_key),
                    )
                conn.commit()
            has_jobs_log = "jobs_log" in tables
            has_user = False
            if "users" in tables:
                row = conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone()
                has_user = row is not None
    except sqlite3.Error:
        return False

    if has_jobs_log and has_user:
        try:
            saas_db.record_instant_activity(
                Path(db_root),
                user_id,
                name=activity_name,
                status="succeeded",
                job_key=job_key or "",
                job_url=job_url,
                log_lines=log_lines,
                result=activity_result,
                last_message=activity_message,
            )
            recorded = True
        except Exception:  # noqa: BLE001 - optional activity table may lack columns in legacy fixtures
            recorded = False
    return recorded


def _resolve_seen_key(seen: dict[str, Any], identifier: str) -> str | None:
    ident = str(identifier or "").strip()
    if not ident:
        return None
    if ident in seen and isinstance(seen[ident], dict):
        return ident
    norm_u = ident.rstrip("/").casefold()
    for key, entry in seen.items():
        if not isinstance(entry, dict):
            continue
        for field in ("url", "original_url"):
            u = str(entry.get(field) or "").strip().rstrip("/").casefold()
            if u and u == norm_u:
                return str(key)
    return None


def forget_job_history(
    root: Path,
    identifier: str,
    *,
    owner_root: Path | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Delete one entry from seen_jobs.json, its local capture archives, and DB mirror (protecting tracker/drafts)."""
    root = Path(root).resolve()
    state_path = root / "job_scraper" / "seen_jobs.json"
    if state_path.is_file():
        doc, seen = workflow_state.load_state(root)
    else:
        doc = {"seen": {}}
        seen = doc["seen"]

    matched_key = _resolve_seen_key(seen, identifier)
    if matched_key is None:
        raise HistoryError(f"Riwayat lowongan '{identifier}' tidak ditemukan di seen_jobs.json.")

    entry = dict(seen[matched_key])
    url = str(entry.get("url") or "").strip()
    title = str(entry.get("title") or matched_key).strip()
    company = str(entry.get("company") or "-").strip()

    tracked_pairs, tracked_urls = tracked_identities(root)
    tracker_protected = is_entry_tracked(entry, tracked_pairs, tracked_urls)

    removed_files = _remove_entry_archives(root, matched_key, entry)
    del seen[matched_key]
    workflow_state._write_state_atomic(state_path, doc)

    msg = f"Riwayat '{title}' ({company}) dihapus dari daftar scrape."
    if tracker_protected:
        msg += " Catatan tracker dan draf lamaran tetap dipertahankan."

    effective_db_root = Path(owner_root or root)
    effective_uid = str(user_id or "user-1")
    activity_recorded = _sync_db_delete(
        effective_db_root,
        effective_uid,
        job_key=matched_key,
        delete_all=False,
        activity_name="forget_job",
        activity_message=msg,
        activity_result={
            "key": matched_key,
            "url": url,
            "title": title,
            "company": company,
            "tracker_protected": tracker_protected,
            "removed_archives": removed_files,
        },
        log_lines=[
            f"Menghapus riwayat: {matched_key} ({title} - {company})",
            f"Arsip lokal dihapus: {len(removed_files)} file",
            *(
                ["Perlindungan tracker aktif: catatan tracker/draf lamaran tidak dihapus."]
                if tracker_protected
                else []
            ),
        ],
        job_url=url,
    )

    return {
        "deleted": True,
        "key": matched_key,
        "url": url,
        "title": title,
        "company": company,
        "tracker_protected": tracker_protected,
        "removed_archives": removed_files,
        "activity_recorded": activity_recorded,
        "message": msg,
    }


def clear_job_history(
    root: Path,
    *,
    owner_root: Path | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Delete all scrape history entries for *root*, preserving tracker & application drafts."""
    root = Path(root).resolve()
    state_path = root / "job_scraper" / "seen_jobs.json"
    if state_path.is_file():
        doc, seen = workflow_state.load_state(root)
    else:
        doc = {"seen": {}}
        seen = doc["seen"]

    tracked_pairs, tracked_urls = tracked_identities(root)
    deleted_count = 0
    protected_count = 0
    removed_archives_count = 0

    for key, entry in list(seen.items()):
        if not isinstance(entry, dict):
            continue
        deleted_count += 1
        if is_entry_tracked(entry, tracked_pairs, tracked_urls):
            protected_count += 1
        removed_archives_count += len(_remove_entry_archives(root, str(key), entry))

    doc["seen"] = {}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    workflow_state._write_state_atomic(state_path, doc)

    msg = f"{deleted_count} riwayat lowongan dihapus."
    if protected_count:
        msg += f" {protected_count} catatan tracker/draf lamaran tetap dipertahankan."

    effective_db_root = Path(owner_root or root)
    effective_uid = str(user_id or "user-1")
    activity_recorded = _sync_db_delete(
        effective_db_root,
        effective_uid,
        delete_all=True,
        activity_name="forget_all_jobs",
        activity_message=msg,
        activity_result={
            "deleted_count": deleted_count,
            "protected_tracker_count": protected_count,
            "removed_archives_count": removed_archives_count,
        },
        log_lines=[
            f"Menghapus seluruh riwayat scrape: {deleted_count} entri.",
            f"Arsip lokal dihapus: {removed_archives_count} file.",
            f"Catatan tracker/draf dilindungi: {protected_count} entri.",
        ],
    )

    return {
        "deleted_count": deleted_count,
        "protected_tracker_count": protected_count,
        "removed_archives_count": removed_archives_count,
        "activity_recorded": activity_recorded,
        "message": msg,
    }
