"""Deterministic writer for job_search_tracker.csv.

Uses the existing tracker schema. Matching is case-insensitive on company+role;
updates touch the same row, appends only when there is no open row. Notes are
deduplicated so re-running a command is idempotent.
"""

from __future__ import annotations

import csv
import os
import re
import tempfile
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from .errors import CriticalToolError

HEADER = [
    "date",
    "company",
    "sector",
    "role",
    "role_type",
    "channel",
    "status",
    "contact_person",
    "fit_rating",
    "notes",
    "cv_file",
    "cover_letter_file",
    "source",
    "deadline",
]

TRACKER_STATUSES = {
    "drafted",
    "applied",
    "interview",
    "offer",
    "hired",
    "rejected",
    "no_response",
    "offer_declined",
    "withdrawn",
}
FINAL_STATUSES = {"hired", "rejected", "no_response", "offer_declined", "withdrawn"}
LEGACY = {"no response": "no_response", "offer declined": "offer_declined"}
OUTCOME_STATUSES = {"in_progress", "hired", "offer_declined", "rejected", "no_response", "interview_only"}


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def _norm(value: Any) -> str:
    return unicodedata.normalize("NFC", _clean(value)).casefold()


def _status(value: Any) -> str:
    text = _clean(value).casefold()
    return LEGACY.get(text, text)


def tracker_path(root: Path) -> Path:
    return root / "job_search_tracker.csv"


def load_tracker(root: Path) -> tuple[list[str], list[dict[str, str]]]:
    path = tracker_path(root)
    if not path.exists():
        return list(HEADER), []
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            header = [str(item).strip() for item in (reader.fieldnames or [])]
            rows = list(reader)
    except (OSError, UnicodeDecodeError) as exc:
        raise CriticalToolError(f"tidak bisa membaca {path}: {exc}") from exc
    if not header:
        header = list(HEADER)
    if not {"company", "role", "status"} <= set(header):
        raise CriticalToolError(
            f"{path} tidak punya kolom company, role dan status - simpan ulang sebagai CSV UTF-8"
        )
    if "deadline" not in header:
        header.append("deadline")
    for field in HEADER:
        if field not in header:
            header.append(field)
    normalised = [
        {field: _clean(row.get(field, "")) for field in header}
        for row in rows
    ]
    return header, normalised


def _write_tracker(root: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    path = tracker_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tracker.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in header})
        os.replace(temporary, path)
    except OSError as exc:
        Path(temporary).unlink(missing_ok=True)
        raise CriticalToolError(f"gagal menulis {path}: {exc}") from exc


def _append_note(existing: str, note: Any, note_date: str) -> str:
    text = _clean(note)
    if not text:
        return existing
    if text in existing:
        return existing
    prefix = f"{note_date} {text}" if note_date else text
    return f"{existing} | {prefix}" if existing else prefix


def _matches(rows: list[dict[str, str]], company: Any, role: Any) -> list[int]:
    target = (_norm(company), _norm(role))
    return [
        index
        for index, row in enumerate(rows)
        if (_norm(row.get("company")), _norm(row.get("role"))) == target
    ]


def _row_has_content(row: dict[str, str]) -> bool:
    return any(row.get(field) for field in HEADER)


def _fit(value: Any) -> str:
    text = _clean(value)
    return text


def upsert_application(
    root: Path,
    record: dict[str, Any],
    *,
    today: str | None = None,
) -> dict[str, Any]:
    company = _clean(record.get("company"))
    role = _clean(record.get("role"))
    cv_file = _clean(record.get("cv_file"))
    cover_letter = _clean(record.get("cover_letter_file"))
    if not company or not role or not cv_file or not cover_letter:
        raise CriticalToolError(
            "RecordApplication applied butuh company, role, cv_file dan cover_letter_file"
        )
    day = _clean(record.get("date")) or today or date.today().isoformat()
    header, rows = load_tracker(root)
    matches = _matches(rows, company, role)
    open_rows = [index for index in matches if _status(rows[index].get("status")) not in FINAL_STATUSES]

    if open_rows:
        row = rows[open_rows[0]]
        before = dict(row)
        row["cv_file"] = cv_file
        row["cover_letter_file"] = cover_letter
        if record.get("fit_rating") not in (None, ""):
            row["fit_rating"] = _fit(record.get("fit_rating"))
        if record.get("source") not in (None, ""):
            row["source"] = _clean(record.get("source"))
        if record.get("deadline") not in (None, ""):
            row["deadline"] = _clean(record.get("deadline"))
        for field in ("sector", "role_type", "channel", "contact_person"):
            if record.get(field) not in (None, ""):
                row[field] = _clean(record.get(field))
        if _status(row.get("status")) == "drafted":
            row["date"] = day
        row["notes"] = _append_note(row.get("notes", ""), record.get("notes"), day)
        changed = row != before
        if changed:
            _write_tracker(root, header, rows)
        return {"action": "updated" if changed else "unchanged", "row": row, "path": str(tracker_path(root))}

    row = {field: _clean(record.get(field, "")) for field in HEADER}
    row.update(
        {
            "date": day,
            "company": company,
            "role": role,
            "status": "drafted",
            "cv_file": cv_file,
            "cover_letter_file": cover_letter,
            "notes": _append_note("", record.get("notes"), day),
        }
    )
    rows.append(row)
    _write_tracker(root, header, rows)
    return {"action": "appended", "row": row, "path": str(tracker_path(root))}


def map_outcome_status(
    status: Any,
    *,
    stages_ticked: bool = False,
    existing_status: Any = None,
) -> str:
    value = _status(status)
    if value in LEGACY:
        value = LEGACY[value]
    if value in TRACKER_STATUSES:
        return value
    if value == "interview_only":
        return "no_response"
    if value == "in_progress":
        existing = _status(existing_status)
        if stages_ticked:
            return "interview"
        if existing and existing != "drafted":
            return existing
        return "applied"
    if value not in OUTCOME_STATUSES:
        raise ValueError(f"status outcome tidak dikenal: {status!r}")
    return value


def upsert_outcome(
    root: Path,
    record: dict[str, Any],
    *,
    today: str | None = None,
) -> dict[str, Any]:
    company = _clean(record.get("company"))
    role = _clean(record.get("role"))
    raw_status = record.get("status")
    if not company or not role or raw_status in (None, ""):
        raise CriticalToolError("RecordOutcome butuh company, role dan status")
    day = _clean(record.get("date")) or today or date.today().isoformat()
    stages = record.get("stages")
    stages_ticked = bool(stages) if isinstance(stages, list) else False
    header, rows = load_tracker(root)
    matches = _matches(rows, company, role)

    if matches:
        index = next(
            (i for i in matches if _status(rows[i].get("status")) not in FINAL_STATUSES),
            matches[0],
        )
        row = rows[index]
        before = dict(row)
        previous = _status(row.get("status"))
        new_status = map_outcome_status(
            raw_status, stages_ticked=stages_ticked, existing_status=previous
        )
        row["status"] = new_status
        if previous == "drafted" and new_status != "drafted":
            row["date"] = day
        row["notes"] = _append_note(row.get("notes", ""), record.get("notes"), day)
        changed = row != before
        if changed:
            _write_tracker(root, header, rows)
        return {"action": "updated" if changed else "unchanged", "row": row, "path": str(tracker_path(root))}

    new_status = map_outcome_status(raw_status, stages_ticked=stages_ticked)
    row = {field: _clean(record.get(field, "")) for field in HEADER}
    row.update(
        {
            "date": day,
            "company": company,
            "role": role,
            "status": new_status,
            "notes": _append_note("", record.get("notes"), day),
        }
    )
    rows.append(row)
    _write_tracker(root, header, rows)
    return {"action": "appended", "row": row, "path": str(tracker_path(root))}


def record_from_outcome_md(path: Path, *, today: str | None = None) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CriticalToolError(f"tidak bisa membaca {path}: {exc}") from exc

    title = re.search(r"^#\s+Outcome:\s*(.+?)\s+[—-]\s+(.+?)\s*$", text, re.M)
    if not title:
        raise CriticalToolError(
            f"{path}: judul '# Outcome: <Company> — <Role>' tidak ditemukan"
        )
    company, role = title.group(1).strip(), title.group(2).strip()
    if not company or not role:
        raise CriticalToolError(f"{path}: company/role outcome kosong")

    status_match = re.search(r"^\*\*Status:\*\*\s*(\S+)", text, re.M)
    if not status_match:
        raise CriticalToolError(f"{path}: '**Status:**' tidak ditemukan")
    status = _status(status_match.group(1))
    if status not in OUTCOME_STATUSES | TRACKER_STATUSES:
        raise CriticalToolError(f"{path}: status {status!r} tidak dikenal")

    date_match = re.search(r"^\*\*Date resolved:\*\*\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    resolved = date_match.group(1) if date_match else ""

    stage_section = re.search(
        r"^##\s+Interview stages reached[^\n]*\n(.*?)(?=^##\s|\Z)",
        text,
        re.M | re.S,
    )
    stage_text = stage_section.group(1) if stage_section else ""
    stage_names = [
        name.strip()
        for ticked, name in re.findall(r"-\s*\[([ xX])\]\s*(.+)", stage_text)
        if ticked.lower() == "x"
    ]

    notes_match = re.search(r"^##\s+Notes\s*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    notes = _clean(notes_match.group(1)) if notes_match else ""
    if stage_names:
        notes = _clean("; ".join(stage_names) + (" | " + notes if notes else ""))

    mapped = map_outcome_status(
        status,
        stages_ticked=bool(stage_names),
    )
    return {
        "company": company,
        "role": role,
        "status": mapped,
        "date": resolved or (_clean(today) if today else ""),
        "notes": notes,
        "stages": stage_names,
        "source_status": status,
        "path": str(path),
    }
