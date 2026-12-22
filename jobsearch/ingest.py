"""Deterministic manual HTML ingest (no LLM): extract -> guard -> dedup -> store."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import guard, history, workflow_state
from .agent_tools.web import _load_tool
from .errors import JobSearchError

MAX_INGEST_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_INGEST_LABEL = "5 MB"


class IngestError(JobSearchError):
    exit_code = 2


@dataclass(frozen=True)
class IngestResult:
    added: bool
    key: str
    url: str
    title: str
    company: str | None
    status: str
    source: str
    guard_verdict: str
    updated: bool = False
    already_seen: int = 0
    already_applied: int = 0
    raw_capture_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": self.added,
            "updated": self.updated,
            "key": self.key,
            "url": self.url,
            "title": self.title,
            "company": self.company,
            "status": self.status,
            "source": self.source,
            "guard": self.guard_verdict,
            "already_seen": self.already_seen,
            "already_applied": self.already_applied,
            "raw_capture_path": self.raw_capture_path,
        }


def _validate_url(url: str) -> str:
    cleaned = str(url or "").strip()
    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise IngestError(f"URL posting tidak valid: {cleaned!r}") from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise IngestError(
            f"URL posting tidak valid ({cleaned!r}). Gunakan URL lengkap http:// atau https://."
        )
    return cleaned


def _clean_scalar(posting_guard_mod: Any, value: Any, *, max_len: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if posting_guard_mod is not None:
        text, _ = posting_guard_mod.clean_text(text)
    text = " ".join(text.split()).strip()
    return text[:max_len] if text else None


def _short_guard_verdict(verdict_line: str) -> str:
    text = str(verdict_line or "").strip()
    if text.lower().startswith("posting_guard:"):
        text = text[len("posting_guard:") :].strip()
    return "clean" if text.lower().startswith("clean") else text[:200]


def _write_raw_capture(root: Path, key: str, payload: dict[str, Any]) -> str:
    target_dir = Path(root) / "job_scraper" / "raw_postings"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_key = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(key))[:140]
    target = target_dir / f"{safe_key or 'posting'}.json"
    fd, tmp_name = tempfile.mkstemp(prefix=".raw_", suffix=".json", dir=str(target_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return target.relative_to(Path(root)).as_posix()


def ingest_html_bytes(
    root: Path,
    raw_bytes: bytes,
    *,
    url: str | None = None,
) -> IngestResult:
    """Decode, extract (JSON-LD first), guard, deduplicate, and store manual HTML."""
    root = Path(root).resolve()
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise IngestError("Konten HTML harus berupa byte.")
    data = bytes(raw_bytes)
    if len(data) == 0:
        raise IngestError("Konten HTML kosong. Unggah file .html atau tempel HTML halaman lowongan.")
    if len(data) > MAX_INGEST_BYTES:
        raise IngestError(
            f"Ukuran HTML melebihi batas {MAX_INGEST_LABEL} ({len(data):,} byte). "
            "Simpan hanya halaman lowongan tanpa aset tambahan."
        )

    page_decode = _load_tool(root, "page_decode")
    fetch_mod = _load_tool(root, "fetch_page")
    posting_guard_mod = _load_tool(root, "posting_guard")
    if fetch_mod is None or posting_guard_mod is None:
        raise IngestError("Tool ekstraksi/guard (fetch_page.py / posting_guard.py) tidak ditemukan.")

    html_text = (
        page_decode.decode_page(data)
        if page_decode is not None
        else data.decode("utf-8", errors="replace")
    )
    if not html_text.strip():
        raise IngestError("Konten HTML kosong setelah didekode.")

    # Resolve URL: explicit --url wins; else <link rel="canonical"> or og:url.
    if url is not None and str(url).strip():
        resolved_url = _validate_url(str(url))
    else:
        detected = fetch_mod.extract_canonical_url(html_text)
        if not detected:
            raise IngestError(
                "URL lowongan tidak ditemukan (--url tidak diberikan dan HTML tidak memuat "
                "<link rel=\"canonical\"> maupun og:url). URL wajib ada untuk deduplikasi dan apply."
            )
        resolved_url = _validate_url(detected)

    # Reject challenge pages before any extraction.
    challenge = posting_guard_mod.detect_challenge(html_text, html_text[:1500])
    if challenge:
        raise IngestError(
            f"HTML ditolak oleh posting_guard: terdeteksi halaman challenge/anti-bot ({challenge}). "
            "Buka halaman lowongan sepenuhnya di browser lalu simpan ulang."
        )

    scratchpad = Path(tempfile.mkdtemp(prefix="jobsearch-ingest-"))
    try:
        jsonld = fetch_mod.extract_job_jsonld(html_text)
        guarded: guard.GuardResult | None = None

        if jsonld and jsonld.get("description"):
            desc_path = scratchpad / f"jsonld-{uuid.uuid4().hex}.html"
            desc_path.write_text(jsonld["description"], encoding="utf-8")
            try:
                candidate_guard = guard.guard_auto_file(
                    root, desc_path, scratchpad, require_posting=True
                )
            finally:
                desc_path.unlink(missing_ok=True)
            if not candidate_guard.no_text:
                guarded = candidate_guard

        if guarded is None:
            html_path = scratchpad / f"manual-{uuid.uuid4().hex}.html"
            html_path.write_text(html_text, encoding="utf-8")
            try:
                candidate_guard = guard.guard_html_file(
                    root, html_path, scratchpad, require_posting=True
                )
            finally:
                html_path.unlink(missing_ok=True)

            if (
                candidate_guard.no_text
                and "challenge" not in candidate_guard.verdict.lower()
            ):
                next_text = fetch_mod.extract_next_data_text(html_text)
                if next_text:
                    next_guard = guard.guard_text(
                        root, next_text, scratchpad, require_posting=True
                    )
                    if not next_guard.no_text:
                        candidate_guard = next_guard
            guarded = candidate_guard

        if guarded.no_text:
            reason = guarded.refusal_reason or guarded.verdict
            raise IngestError(
                f"HTML ditolak oleh posting_guard ({reason}). "
                "Pastikan halaman memuat teks lowongan lengkap, bukan hanya judul atau halaman challenge."
            )

        structured = jsonld or {}
        raw_title = structured.get("title") or fetch_mod.extract_html_title_hint(html_text)
        title = _clean_scalar(posting_guard_mod, raw_title)
        if not title:
            first_line = next((ln.strip() for ln in guarded.cleaned.splitlines() if ln.strip()), "")
            title = _clean_scalar(posting_guard_mod, first_line, max_len=120) or "Untitled Posting"
        company = _clean_scalar(posting_guard_mod, structured.get("company"))
        location = _clean_scalar(posting_guard_mod, structured.get("location"))
        posted_date = structured.get("posted_date")
        deadline = structured.get("valid_through")
        employment_type = structured.get("employment_type")

        entry: dict[str, Any] = {
            "title": title,
            "company": company,
            "location": location,
            "url": resolved_url,
            "first_seen": date.today().isoformat(),
            "posted_date": posted_date,
            "deadline": deadline,
            "employment_type": employment_type,
            "fit": None,
            "status": "new",
            "portal": "manual_html",
            "source": "manual_html",
            "guard": _short_guard_verdict(guarded.verdict),
        }

        tracked_pairs, tracked_urls = history.tracked_identities(root)
        cand_entry = {"title": title, "company": company, "url": resolved_url}
        if history.is_entry_tracked(cand_entry, tracked_pairs, tracked_urls):
            cand_key = workflow_state.make_key(root, company or "", title, resolved_url)
            return IngestResult(
                added=False,
                updated=False,
                key=cand_key,
                url=resolved_url,
                title=title,
                company=company,
                status="new",
                source="manual_html",
                guard_verdict=guarded.verdict,
                already_seen=0,
                already_applied=1,
                raw_capture_path=None,
            )

        store_out = workflow_state.scrape_store(root, scratchpad, [entry])
        added_keys = list(store_out.get("added") or [])
        updated_keys = list(store_out.get("updated") or [])
        already_seen = int(store_out.get("already_seen") or 0)
        already_applied = int(store_out.get("already_applied") or 0)

        target_keys = added_keys or updated_keys
        key = (
            target_keys[0]
            if target_keys
            else workflow_state.make_key(root, company or "", title, resolved_url)
        )
        raw_rel: str | None = None
        if target_keys:
            # Persist only extracted, guarded text (never raw HTML).
            raw_payload = {
                "url": resolved_url,
                "canonical_url": resolved_url,
                "raw_html": "",
                "raw_text": guarded.cleaned,
                "found_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "portal": "manual_html",
                "source": "manual_html",
                "query": "",
            }
            raw_rel = _write_raw_capture(root, key, raw_payload)
            doc, seen = workflow_state.load_state(root)
            if key in seen and isinstance(seen[key], dict):
                seen[key]["raw_capture_path"] = raw_rel
                workflow_state._write_state_atomic(
                    root / "job_scraper" / "seen_jobs.json", doc
                )

        return IngestResult(
            added=bool(added_keys),
            updated=bool(updated_keys),
            key=key,
            url=resolved_url,
            title=title,
            company=company,
            status="new",
            source="manual_html",
            guard_verdict=guarded.verdict,
            already_seen=already_seen,
            already_applied=already_applied,
            raw_capture_path=raw_rel,
        )
    finally:
        shutil.rmtree(scratchpad, ignore_errors=True)


def ingest_html_file(
    root: Path,
    html_file: str | Path,
    *,
    url: str | None = None,
) -> IngestResult:
    path = Path(html_file).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.is_file():
        raise IngestError(f"File HTML tidak ditemukan: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise IngestError(f"Tidak bisa membaca ukuran file {path}: {exc}") from exc
    if size > MAX_INGEST_BYTES:
        raise IngestError(
            f"Ukuran file HTML melebihi batas {MAX_INGEST_LABEL} ({size:,} byte): {path}"
        )
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise IngestError(f"Tidak bisa membaca file {path}: {exc}") from exc
    return ingest_html_bytes(root, raw_bytes, url=url)
