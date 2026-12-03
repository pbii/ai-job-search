"""Structured approve-first Gmail-sync proposals and deterministic Step 7a writer.

Non-interactive ``gmail-sync`` runs from the portal classify emails into
``gmail_sync/proposals.json`` without touching ``job_search_tracker.csv`` or
``documents/applications/*/outcome.md``. Only explicit user approval in the
portal triggers deterministic tracker + ``outcome.md`` updates per Step 7a.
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

from jobsearch import tracker
from jobsearch.errors import JobSearchError

from . import saas_db

PROPOSALS_RELATIVE_PATH = Path("gmail_sync") / "proposals.json"
STATE_RELATIVE_PATH = Path("gmail_sync") / "state.json"

ALLOWED_PROPOSED_STATUSES = {"applied", "interview", "offer", "rejected"}
FORBIDDEN_PROPOSED_STATUSES = {"hired", "offer_declined", "offer declined"}
FINAL_TRACKER_STATUSES = set(tracker.FINAL_STATUSES) | {"no response", "offer declined"}

STAGES = (
    "Phone screen",
    "Technical interview",
    "Case interview",
    "Final round",
    "Offer received",
)

_LOCK = threading.Lock()
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[redacted-key]"),
    (
        re.compile(r"(api[_-]?key|token|password|secret)\s*[:=]\s*\S+", re.IGNORECASE),
        r"\1=[redacted]",
    ),
)

_SIGNAL_DEFAULT_STATUS = {
    "ack": "applied",
    "application_ack": "applied",
    "application ack": "applied",
    "assessment": "interview",
    "oa": "interview",
    "oa / assessment": "interview",
    "interview": "interview",
    "interview_invite": "interview",
    "interview invite": "interview",
    "interview_scheduled": "interview",
    "offer": "offer",
    "offer_extended": "offer",
    "offer extended": "offer",
    "rejection": "rejected",
    "rejected": "rejected",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_iso() -> str:
    return date.today().isoformat()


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


def sanitize_csv_subject(subject: Any) -> str:
    """Strip commas, double quotes, and line breaks per Step 7a item 1."""
    raw = str(subject or "")
    cleaned = raw.replace(",", "").replace('"', "").replace("\r", "").replace("\n", "")
    return " ".join(cleaned.split())


def _parse_date(value: Any, *, fallback: str | None = None) -> str:
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    match = _ISO_DATE_RE.search(text)
    if match:
        return match.group(1)
    return fallback if fallback is not None else _today_iso()


def derive_archive_folder(company: str, role: str) -> str | None:
    """Apply the Subfolder naming rule in ``documents/README.md``."""
    name = f"{company}_{role}".lower().replace(" ", "_")
    name = re.sub(r"[^\w]", "", name)
    name = re.sub(r"_+", "_", name).strip("_")
    return name or None


def make_proposal_id(
    message_id: str,
    company: str,
    role: str,
    proposed_status: str,
    email_date: str,
) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", f"{company}-{role}".lower()).strip("-")
    base = base[:40].strip("-") or "gmail-sync"
    seed = (
        f"msg:{message_id.strip()}"
        if message_id.strip()
        else f"fallback:{_norm_text(company)}\0{_norm_text(role)}\0{proposed_status}\0{email_date}"
    )
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    return f"{base}-{digest}"


def proposals_path(root: Path) -> Path:
    return Path(root) / PROPOSALS_RELATIVE_PATH


def state_path(root: Path) -> Path:
    return Path(root) / STATE_RELATIVE_PATH


def _write_json_atomic(path: Path, payload: dict[str, Any], prefix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load_sync_state(root: Path) -> dict[str, Any]:
    path = state_path(Path(root))
    if not path.is_file():
        return {"last_sync": None, "processed_message_ids": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"last_sync": None, "processed_message_ids": []}
    if not isinstance(raw, dict):
        return {"last_sync": None, "processed_message_ids": []}
    ids = [
        str(item).strip()
        for item in (raw.get("processed_message_ids") or [])
        if isinstance(item, str) and item.strip()
    ]
    deduped = list(dict.fromkeys(ids))
    last_sync = str(raw.get("last_sync") or "").strip() or None
    return {"last_sync": last_sync, "processed_message_ids": deduped}


def _save_sync_state(root: Path, state: dict[str, Any]) -> None:
    _write_json_atomic(state_path(Path(root)), state, ".gmail_state.")


def mark_messages_processed(
    root: Path,
    message_ids: list[str],
    *,
    sync_date: str | None = None,
) -> dict[str, Any]:
    """Record processed message IDs and last_sync in ``gmail_sync/state.json``."""
    root_path = Path(root)
    with _LOCK:
        state = load_sync_state(root_path)
        existing = list(state["processed_message_ids"])
        seen = set(existing)
        for raw_id in message_ids:
            cleaned = str(raw_id or "").strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                existing.append(cleaned)
        state["processed_message_ids"] = existing
        state["last_sync"] = sync_date or _today_iso()
        _save_sync_state(root_path, state)
        return state


def load_store(root: Path) -> dict[str, Any]:
    path = proposals_path(Path(root))
    empty = {
        "version": 1,
        "generated_at": None,
        "proposals": [],
        "conflicts": [],
        "unmatched": [],
    }
    if not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(raw, dict):
        return empty
    return {
        "version": 1,
        "generated_at": raw.get("generated_at"),
        "proposals": [
            item for item in (raw.get("proposals") or []) if isinstance(item, dict)
        ],
        "conflicts": [
            item for item in (raw.get("conflicts") or []) if isinstance(item, dict)
        ],
        "unmatched": [
            item for item in (raw.get("unmatched") or []) if isinstance(item, dict)
        ],
    }


def _save_store(root: Path, store: dict[str, Any]) -> None:
    _write_json_atomic(proposals_path(Path(root)), store, ".gmail_proposals.")


def _tracker_rows(root: Path) -> list[dict[str, str]]:
    try:
        _, rows = tracker.load_tracker(Path(root))
    except JobSearchError:
        return []
    return rows


def _matching_tracker_rows(
    rows: list[dict[str, str]], company: str, role: str
) -> list[dict[str, str]]:
    target = (_norm_text(company), _norm_text(role))
    return [
        row
        for row in rows
        if (_norm_text(row.get("company")), _norm_text(row.get("role"))) == target
    ]


def _normalize_status(value: Any) -> str:
    cleaned = _norm_text(value)
    return tracker.LEGACY.get(cleaned, cleaned)


def _normalize_proposal(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return ``(proposal, conflict)`` after enforcing Step 5 hard rules."""
    company = _sanitize_text(raw.get("company"), max_len=160)
    role = _sanitize_text(raw.get("role"), max_len=160)
    if not company or not role:
        return None, None

    signal = _sanitize_text(raw.get("signal") or raw.get("signal_label"), max_len=80)
    signal_key = signal.casefold()
    raw_proposed = _normalize_status(raw.get("proposed_status"))
    if not raw_proposed and signal_key in _SIGNAL_DEFAULT_STATUS:
        raw_proposed = _SIGNAL_DEFAULT_STATUS[signal_key]

    message_id = _sanitize_text(raw.get("message_id"), max_len=240)
    email_subject = _sanitize_text(raw.get("email_subject") or raw.get("subject"), max_len=240)
    email_sender = _sanitize_text(raw.get("email_sender") or raw.get("sender"), max_len=200)
    email_date = _parse_date(raw.get("email_date") or raw.get("date"))
    summary = _sanitize_text(raw.get("summary") or signal or "Pembaruan status dari Gmail", max_len=300)
    stage = _sanitize_text(raw.get("stage"), max_len=80)
    current_status = _normalize_status(raw.get("current_status"))

    if raw_proposed in FORBIDDEN_PROPOSED_STATUSES:
        return None, {
            "id": make_proposal_id(message_id, company, role, "manual", email_date),
            "company": company,
            "role": role,
            "signal": signal or "offer_decision",
            "current_status": current_status or "offer",
            "reason": (
                "Keputusan menerima atau menolak tawaran (hired/offer_declined) tidak "
                "pernah diusulkan otomatis dari email; catat manual lewat Outcome."
            ),
            "email_subject": email_subject,
            "email_sender": email_sender,
            "email_date": email_date,
            "message_id": message_id,
        }

    if raw_proposed not in ALLOWED_PROPOSED_STATUSES:
        return None, None

    status = str(raw.get("status") or "pending").strip().lower()
    if status not in {"pending", "approved", "skipped"}:
        status = "pending"

    prop_id = str(raw.get("id") or "").strip() or make_proposal_id(
        message_id, company, role, raw_proposed, email_date
    )
    date_change = raw.get("date_change")
    if not date_change and current_status == "drafted" and raw_proposed != "drafted":
        date_change = email_date

    return {
        "id": prop_id,
        "company": company,
        "role": role,
        "signal": signal or raw_proposed,
        "stage": stage,
        "current_status": current_status or "applied",
        "proposed_status": raw_proposed,
        "email_subject": email_subject,
        "email_sender": email_sender,
        "email_date": email_date,
        "message_id": message_id,
        "summary": summary,
        "date_change": _parse_date(date_change, fallback="") if date_change else None,
        "status": status,
        "created_at": str(raw.get("created_at") or _utc_now()),
        "resolved_at": raw.get("resolved_at"),
    }, None


def _normalize_conflict(raw: dict[str, Any]) -> dict[str, Any] | None:
    company = _sanitize_text(raw.get("company"), max_len=160)
    role = _sanitize_text(raw.get("role"), max_len=160)
    if not company or not role:
        return None
    message_id = _sanitize_text(raw.get("message_id"), max_len=240)
    email_date = _parse_date(raw.get("email_date") or raw.get("date"))
    return {
        "id": str(raw.get("id") or "").strip()
        or make_proposal_id(message_id, company, role, "conflict", email_date),
        "company": company,
        "role": role,
        "signal": _sanitize_text(raw.get("signal"), max_len=80),
        "current_status": _normalize_status(raw.get("current_status")),
        "reason": _sanitize_text(
            raw.get("reason") or "Sinyal bertentangan dengan status tracker saat ini.",
            max_len=300,
        ),
        "email_subject": _sanitize_text(raw.get("email_subject") or raw.get("subject"), max_len=240),
        "email_sender": _sanitize_text(raw.get("email_sender") or raw.get("sender"), max_len=200),
        "email_date": email_date,
        "message_id": message_id,
    }


def _normalize_unmatched(raw: dict[str, Any]) -> dict[str, Any] | None:
    subject = _sanitize_text(raw.get("email_subject") or raw.get("subject"), max_len=240)
    sender = _sanitize_text(raw.get("email_sender") or raw.get("sender"), max_len=200)
    if not subject and not sender:
        return None
    return {
        "email_subject": subject,
        "email_sender": sender,
        "email_date": _parse_date(raw.get("email_date") or raw.get("date")),
        "message_id": _sanitize_text(raw.get("message_id"), max_len=240),
        "reason": _sanitize_text(
            raw.get("reason") or "Tidak cocok dengan lamaran terbuka di tracker.",
            max_len=200,
        ),
    }


def _sync_proposals_to_db(
    db_root: Path,
    user_id: str,
    proposals: list[dict[str, Any]],
) -> None:
    uid = saas_db.validate_user_id(user_id)
    if saas_db.get_user(db_root, uid) is None:
        if uid != saas_db.OWNER_USER_ID:
            return
        saas_db.ensure_owner(db_root, password="direct-unit-test-placeholder")
    now = _utc_now()
    with saas_db._connect(db_root) as conn:
        for item in proposals:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            conn.execute(
                """
                INSERT INTO gmail_proposals (
                    id, user_id, message_id, company, role, signal, stage,
                    current_status, proposed_status, status, payload_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, id) DO UPDATE SET
                    status=excluded.status,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (
                    str(item["id"]),
                    uid,
                    str(item.get("message_id") or ""),
                    str(item.get("company") or ""),
                    str(item.get("role") or ""),
                    str(item.get("signal") or ""),
                    str(item.get("stage") or ""),
                    str(item.get("current_status") or ""),
                    str(item.get("proposed_status") or ""),
                    str(item.get("status") or "pending"),
                    json.dumps(item, ensure_ascii=False),
                    str(item.get("created_at") or now),
                    now,
                ),
            )


def ingest_proposals(
    root: Path,
    *,
    previous: dict[str, Any] | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Validate, deduplicate, and enforce conflict/Step-5 rules on ``proposals.json``."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        raw_path = proposals_path(root_path)
        raw_payload: dict[str, Any] = {}
        if raw_path.is_file():
            try:
                loaded = json.loads(raw_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw_payload = loaded
            except (OSError, json.JSONDecodeError):
                raw_payload = {}

        sync_state = load_sync_state(root_path)
        processed_ids = set(sync_state["processed_message_ids"])
        rows = _tracker_rows(root_path)

        base_proposals: list[dict[str, Any]] = []
        base_conflicts: list[dict[str, Any]] = []
        base_unmatched: list[dict[str, Any]] = []
        seen_prop_ids: set[str] = set()
        seen_msg_ids: set[str] = set(processed_ids)
        seen_conflict_ids: set[str] = set()

        if previous is not None:
            for item in previous.get("proposals") or []:
                norm_p, _ = _normalize_proposal(item)
                if norm_p is None:
                    continue
                base_proposals.append(norm_p)
                seen_prop_ids.add(norm_p["id"])
                if norm_p["message_id"]:
                    seen_msg_ids.add(norm_p["message_id"])
            for item in previous.get("conflicts") or []:
                norm_c = _normalize_conflict(item)
                if norm_c is None:
                    continue
                base_conflicts.append(norm_c)
                seen_conflict_ids.add(norm_c["id"])
                if norm_c["message_id"]:
                    seen_msg_ids.add(norm_c["message_id"])
            for item in previous.get("unmatched") or []:
                norm_u = _normalize_unmatched(item)
                if norm_u is not None:
                    base_unmatched.append(norm_u)

        # Track whether an offer is already pending/present per (company, role) in this batch
        pending_offers: set[tuple[str, str]] = {
            (_norm_text(p["company"]), _norm_text(p["role"]))
            for p in base_proposals
            if p["status"] == "pending" and p["proposed_status"] == "offer"
        }

        new_proposals: list[dict[str, Any]] = []
        noise_to_mark: list[str] = []

        for raw_item in raw_payload.get("proposals") or []:
            if not isinstance(raw_item, dict):
                continue
            prop, forced_conflict = _normalize_proposal(raw_item)
            if forced_conflict is not None:
                if forced_conflict["id"] not in seen_conflict_ids:
                    seen_conflict_ids.add(forced_conflict["id"])
                    base_conflicts.append(forced_conflict)
                continue
            if prop is None:
                continue
            msg_id = prop["message_id"]
            if prop["id"] in seen_prop_ids or (msg_id and msg_id in seen_msg_ids):
                continue

            matched = _matching_tracker_rows(rows, prop["company"], prop["role"])
            open_rows = [
                r for r in matched if _normalize_status(r.get("status")) not in FINAL_TRACKER_STATUSES
            ]
            if matched and not open_rows:
                # Signal arrived for an application whose tracker status is already Final.
                final_status = _normalize_status(matched[0].get("status"))
                conflict = {
                    "id": make_proposal_id(msg_id, prop["company"], prop["role"], "conflict", prop["email_date"]),
                    "company": prop["company"],
                    "role": prop["role"],
                    "signal": prop["signal"],
                    "current_status": final_status,
                    "reason": (
                        f"Sinyal '{prop['signal']}' bertentangan dengan status final "
                        f"'{final_status}' di tracker; selesaikan manual lewat Outcome."
                    ),
                    "email_subject": prop["email_subject"],
                    "email_sender": prop["email_sender"],
                    "email_date": prop["email_date"],
                    "message_id": msg_id,
                }
                if conflict["id"] not in seen_conflict_ids:
                    seen_conflict_ids.add(conflict["id"])
                    base_conflicts.append(conflict)
                if msg_id:
                    seen_msg_ids.add(msg_id)
                    noise_to_mark.append(msg_id)
                continue

            pair = (_norm_text(prop["company"]), _norm_text(prop["role"]))
            if prop["proposed_status"] == "rejected" and pair in pending_offers:
                conflict = {
                    "id": make_proposal_id(msg_id, prop["company"], prop["role"], "conflict", prop["email_date"]),
                    "company": prop["company"],
                    "role": prop["role"],
                    "signal": prop["signal"],
                    "current_status": prop["current_status"],
                    "reason": (
                        "Sinyal penolakan muncul setelah tawaran (offer) sudah diusulkan "
                        "untuk lamaran yang sama; periksa manual lewat Outcome."
                    ),
                    "email_subject": prop["email_subject"],
                    "email_sender": prop["email_sender"],
                    "email_date": prop["email_date"],
                    "message_id": msg_id,
                }
                if conflict["id"] not in seen_conflict_ids:
                    seen_conflict_ids.add(conflict["id"])
                    base_conflicts.append(conflict)
                if msg_id:
                    seen_msg_ids.add(msg_id)
                    noise_to_mark.append(msg_id)
                continue

            if open_rows:
                actual_current = _normalize_status(open_rows[0].get("status"))
                if actual_current:
                    prop["current_status"] = actual_current
                    if actual_current == "drafted" and prop["proposed_status"] != "drafted":
                        prop["date_change"] = prop["date_change"] or prop["email_date"]
                    else:
                        prop["date_change"] = None
                # Application ack on non-drafted row is noise per Step 5 table.
                if (
                    _norm_text(prop["signal"]) in {"ack", "application_ack", "application ack"}
                    and actual_current != "drafted"
                ):
                    if msg_id:
                        noise_to_mark.append(msg_id)
                    continue

            if prop["proposed_status"] == "offer":
                pending_offers.add(pair)

            seen_prop_ids.add(prop["id"])
            if msg_id:
                seen_msg_ids.add(msg_id)
            base_proposals.append(prop)
            if prop["status"] == "pending":
                new_proposals.append(prop)

        for raw_conflict in raw_payload.get("conflicts") or []:
            if not isinstance(raw_conflict, dict):
                continue
            conflict = _normalize_conflict(raw_conflict)
            if conflict is None:
                continue
            if conflict["id"] not in seen_conflict_ids:
                seen_conflict_ids.add(conflict["id"])
                base_conflicts.append(conflict)
            if conflict["message_id"]:
                noise_to_mark.append(conflict["message_id"])

        for raw_unmatched in raw_payload.get("unmatched") or []:
            if not isinstance(raw_unmatched, dict):
                continue
            item = _normalize_unmatched(raw_unmatched)
            if item is None:
                continue
            if item["message_id"] and item["message_id"] in seen_msg_ids:
                continue
            base_unmatched.append(item)
            if item["message_id"]:
                seen_msg_ids.add(item["message_id"])
                noise_to_mark.append(item["message_id"])

        for raw_noise_id in raw_payload.get("noise_message_ids") or []:
            cleaned_id = str(raw_noise_id or "").strip()
            if cleaned_id:
                noise_to_mark.append(cleaned_id)

        store = {
            "version": 1,
            "generated_at": _utc_now(),
            "proposals": base_proposals,
            "conflicts": base_conflicts[-50:],
            "unmatched": base_unmatched[-50:],
        }
        _save_store(root_path, store)
        _sync_proposals_to_db(store_root, user_id, base_proposals)

    if noise_to_mark or raw_payload:
        mark_messages_processed(root_path, noise_to_mark)

    pending = [item for item in store["proposals"] if item.get("status") == "pending"]
    return {
        "new_proposals": new_proposals,
        "pending_count": len(pending),
        "conflicts_count": len(store["conflicts"]),
    }


def list_proposals(
    root: Path,
    *,
    status_filter: str | None = "pending",
) -> list[dict[str, Any]]:
    with _LOCK:
        store = load_store(Path(root))
    items = list(store["proposals"])
    if status_filter:
        items = [item for item in items if item.get("status") == status_filter]
    items.sort(
        key=lambda item: (
            str(item.get("email_date") or ""),
            str(item.get("created_at") or ""),
        ),
        reverse=True,
    )
    return items


def list_conflicts(root: Path) -> list[dict[str, Any]]:
    with _LOCK:
        return list(load_store(Path(root))["conflicts"])


def pending_count(root: Path) -> int:
    return len(list_proposals(root, status_filter="pending"))


def _match_stage_label(stage_hint: str, proposed_status: str) -> str | None:
    if proposed_status == "offer":
        return "Offer received"
    if proposed_status != "interview":
        return None
    hint = _norm_text(stage_hint)
    if not hint:
        return None
    if "offer" in hint:
        return "Offer received"
    if "final" in hint:
        return "Final round"
    if "case" in hint:
        return "Case interview"
    if "technical" in hint or "tech" in hint:
        return "Technical interview"
    if "phone" in hint or "screen" in hint or "hr" in hint or "recruiter" in hint:
        return "Phone screen"
    return None


def _default_outcome_markdown(company: str, role: str) -> str:
    lines = [
        f"# Outcome: {company} — {role}",
        "",
        "**Status:** in_progress",
        "",
        "## Interview stages reached",
        *(f"- [ ] {stage}" for stage in STAGES),
        "",
        "## Notes",
        "",
    ]
    return "\n".join(lines)


def _update_outcome_markdown(
    root: Path,
    *,
    company: str,
    role: str,
    proposed_status: str,
    stage: str,
    email_date: str,
    summary: str,
    email_subject: str,
    email_sender: str,
) -> Path | None:
    folder = derive_archive_folder(company, role)
    if not folder:
        return None
    outcome_file = Path(root) / "documents" / "applications" / folder / "outcome.md"
    outcome_file.parent.mkdir(parents=True, exist_ok=True)
    if outcome_file.is_file():
        text = outcome_file.read_text(encoding="utf-8")
    else:
        text = _default_outcome_markdown(company, role)

    if proposed_status == "rejected":
        if re.search(r"^\*\*Status:\*\*.*$", text, flags=re.MULTILINE):
            text = re.sub(
                r"^\*\*Status:\*\*.*$",
                "**Status:** rejected",
                text,
                count=1,
                flags=re.MULTILINE,
            )
        if re.search(r"^\*\*Date resolved:\*\*.*$", text, flags=re.MULTILINE):
            text = re.sub(
                r"^\*\*Date resolved:\*\*.*$",
                f"**Date resolved:** {email_date}",
                text,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            text = re.sub(
                r"(^\*\*Status:\*\*.*$)",
                rf"\1\n\n**Date resolved:** {email_date}",
                text,
                count=1,
                flags=re.MULTILINE,
            )

    matched_stage = _match_stage_label(stage, proposed_status)
    if matched_stage:
        escaped = re.escape(matched_stage)
        pattern = re.compile(rf"^- \[ \] {escaped}(?:\s*\([^)]*\))?\s*$", re.MULTILINE)
        if pattern.search(text):
            text = pattern.sub(f"- [x] {matched_stage} ({email_date})", text, count=1)

    sender_label = email_sender or "unknown sender"
    note_line = (
        f'{email_date} (via /gmail-sync): {summary}. '
        f'Source: "{email_subject}" from {sender_label}, {email_date}.'
    )
    if note_line not in text:
        if re.search(r"^## Notes\b", text, flags=re.MULTILINE):
            text = text.rstrip() + "\n" + note_line + "\n"
        else:
            text = text.rstrip() + "\n\n## Notes\n" + note_line + "\n"

    fd, temporary = tempfile.mkstemp(
        dir=str(outcome_file.parent), prefix=".outcome.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, outcome_file)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return outcome_file


def approve_proposal(
    root: Path,
    proposal_id: str,
    *,
    submitted_date: str = "",
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Approve one pending proposal and write tracker + ``outcome.md`` per Step 7a."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        store = load_store(root_path)
        target = next(
            (item for item in store["proposals"] if item.get("id") == proposal_id),
            None,
        )
        if target is None:
            raise LookupError("proposal gmail-sync tidak ditemukan")
        if target.get("status") != "pending":
            raise ValueError(
                f"Proposal sudah diproses (status: {target.get('status')})."
            )

        proposed_status = _normalize_status(target.get("proposed_status"))
        if proposed_status not in ALLOWED_PROPOSED_STATUSES:
            raise ValueError(
                f"Status usulan tidak diizinkan untuk auto-write: {proposed_status!r}."
            )

        rows = _tracker_rows(root_path)
        matched = _matching_tracker_rows(
            rows, str(target.get("company") or ""), str(target.get("role") or "")
        )
        if not matched:
            raise ValueError(
                "Lamaran terkait tidak ditemukan di job_search_tracker.csv; tidak ada baris baru dibuat."
            )
        open_rows = [
            r for r in matched if _normalize_status(r.get("status")) not in FINAL_TRACKER_STATUSES
        ]
        if not open_rows:
            final_status = _normalize_status(matched[0].get("status"))
            target["status"] = "skipped"
            target["resolved_at"] = _utc_now()
            conflict = {
                "id": make_proposal_id(
                    str(target.get("message_id") or ""),
                    str(target.get("company") or ""),
                    str(target.get("role") or ""),
                    "conflict",
                    str(target.get("email_date") or ""),
                ),
                "company": target.get("company"),
                "role": target.get("role"),
                "signal": target.get("signal"),
                "current_status": final_status,
                "reason": (
                    f"Tracker sudah berstatus final '{final_status}'; "
                    "selesaikan manual lewat Outcome."
                ),
                "email_subject": target.get("email_subject"),
                "email_sender": target.get("email_sender"),
                "email_date": target.get("email_date"),
                "message_id": target.get("message_id"),
            }
            store["conflicts"].append(conflict)
            _save_store(root_path, store)
            raise ValueError(conflict["reason"])

        matched_row = open_rows[0]
        previous_status = _normalize_status(matched_row.get("status"))
        email_date = _parse_date(target.get("email_date"))
        effective_date = email_date
        if previous_status == "drafted" and submitted_date.strip():
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", submitted_date.strip()):
                raise ValueError("Format tanggal pengiriman harus YYYY-MM-DD.")
            effective_date = submitted_date.strip()

        safe_subject = sanitize_csv_subject(target.get("email_subject"))
        signal_text = sanitize_csv_subject(target.get("signal") or proposed_status)
        tracker_note = f'gmail-sync: {signal_text} ("{safe_subject}")'

        tracker.upsert_outcome(
            root_path,
            {
                "company": matched_row["company"],
                "role": matched_row["role"],
                "status": proposed_status,
                "date": effective_date,
                "notes": tracker_note,
            },
            today=effective_date,
        )

        _update_outcome_markdown(
            root_path,
            company=matched_row["company"],
            role=matched_row["role"],
            proposed_status=proposed_status,
            stage=str(target.get("stage") or ""),
            email_date=email_date,
            summary=str(target.get("summary") or signal_text),
            email_subject=str(target.get("email_subject") or ""),
            email_sender=str(target.get("email_sender") or ""),
        )

        target["status"] = "approved"
        target["resolved_at"] = _utc_now()
        if previous_status == "drafted":
            target["date_change"] = effective_date
        _save_store(root_path, store)
        _sync_proposals_to_db(store_root, user_id, [target])
        msg_id = str(target.get("message_id") or "").strip()

    if msg_id:
        mark_messages_processed(root_path, [msg_id])
    else:
        mark_messages_processed(root_path, [])
    return dict(target)


def skip_proposal(
    root: Path,
    proposal_id: str,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Skip a proposal without modifying tracker or ``outcome.md``; mark message processed."""
    root_path = Path(root)
    store_root = Path(db_root or root)
    with _LOCK:
        store = load_store(root_path)
        target = next(
            (item for item in store["proposals"] if item.get("id") == proposal_id),
            None,
        )
        if target is None:
            raise LookupError("proposal gmail-sync tidak ditemukan")
        if target.get("status") != "pending":
            raise ValueError(
                f"Proposal sudah diproses (status: {target.get('status')})."
            )
        target["status"] = "skipped"
        target["resolved_at"] = _utc_now()
        _save_store(root_path, store)
        _sync_proposals_to_db(store_root, user_id, [target])
        msg_id = str(target.get("message_id") or "").strip()

    mark_messages_processed(root_path, [msg_id] if msg_id else [])
    return dict(target)
