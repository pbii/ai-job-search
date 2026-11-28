"""Deterministic wrappers around the repository's state tools.

These are the only code paths allowed to write ``seen_jobs.json`` from the
jobsearch CLI. Every failure raises :class:`CriticalToolError`, which aborts the
command instead of letting the model claim success.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import CriticalToolError
from .scoring import ScoreResult, score_posting


def _script(root: Path, name: str) -> Path:
    path = root / "tools" / name
    if not path.exists():
        raise CriticalToolError(f"tools/{name} tidak ditemukan di {root}")
    return path


def _run(root: Path, name: str, args: list[str], *, timeout: int = 120) -> str:
    script = _script(root, name)
    try:
        result = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CriticalToolError(f"{name} gagal dijalankan: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:1200]
        raise CriticalToolError(
            f"{name} gagal (exit {result.returncode}): {detail or 'tanpa pesan'}"
        )
    return result.stdout or ""


def _json_stdout(name: str, stdout: str) -> dict:
    try:
        value = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise CriticalToolError(f"{name} mengembalikan JSON yang tidak valid: {exc}") from exc
    if not isinstance(value, dict):
        raise CriticalToolError(f"{name} mengembalikan JSON bukan objek.")
    return value


def _results_path(scratchpad: Path, results: Any) -> Path:
    if isinstance(results, str):
        try:
            results = json.loads(results)
        except json.JSONDecodeError as exc:
            raise CriticalToolError(f"results bukan JSON yang valid: {exc}") from exc
    if not isinstance(results, list):
        raise CriticalToolError("results harus berupa array JSON.")
    scratchpad.mkdir(parents=True, exist_ok=True)
    path = scratchpad / f"state-{uuid.uuid4().hex}.json"
    path.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    return path


def make_key(root: Path, company: str, title: str, url: str = "") -> str:
    if not isinstance(company, str) or not isinstance(title, str):
        raise CriticalToolError("company dan title wajib berupa string.")
    stdout = _run(
        root,
        "job_key.py",
        ["--company", company, "--title", title, "--url", url or ""],
    ).strip()
    if not stdout:
        raise CriticalToolError("job_key.py tidak mengembalikan key.")
    return stdout


def scrape_candidates(root: Path, scratchpad: Path, results: Any) -> dict:
    path = _results_path(scratchpad, results)
    try:
        stdout = _run(
            root, "scrape_state.py", ["candidates", "--results", str(path)]
        )
    finally:
        path.unlink(missing_ok=True)
    return _json_stdout("scrape_state.py candidates", stdout)


def scrape_store(root: Path, scratchpad: Path, results: Any) -> dict:
    path = _results_path(scratchpad, results)
    try:
        stdout = _run(root, "scrape_state.py", ["store", "--results", str(path)])
    finally:
        path.unlink(missing_ok=True)
    return _json_stdout("scrape_state.py store", stdout)


def scrape_history(root: Path, portal: str, domain: str) -> dict:
    if not portal or not domain:
        raise CriticalToolError("portal dan domain wajib diisi.")
    stdout = _run(
        root,
        "scrape_state.py",
        ["history", "--portal", portal, "--domain", domain],
    )
    return _json_stdout("scrape_state.py history", stdout)


def rank_candidates(
    root: Path,
    *,
    all_jobs: bool = False,
    focus: str | None = None,
    limit: int = 10,
) -> dict:
    args = ["candidates", "--limit", str(max(0, int(limit)))]
    if all_jobs:
        args.append("--all")
    if focus:
        args.extend(["--focus", str(focus)])
    return _json_stdout(
        "rank_state.py candidates", _run(root, "rank_state.py", args)
    )


def rank_sweep(root: Path, *, write: bool = False, exclude: str | None = None) -> dict:
    args = ["sweep"]
    if write:
        args.append("--write")
    if exclude:
        args.extend(["--exclude", str(exclude)])
    return _json_stdout("rank_state.py sweep", _run(root, "rank_state.py", args))


def rank_apply(
    root: Path,
    scratchpad: Path,
    results: Any,
    *,
    dry_run: bool = False,
) -> dict:
    path = _results_path(scratchpad, results)
    args = ["apply", "--results", str(path)]
    if dry_run:
        args.append("--dry-run")
    try:
        stdout = _run(root, "rank_state.py", args)
    finally:
        path.unlink(missing_ok=True)
    return _json_stdout("rank_state.py apply", stdout)


def _load_state_file(path: Path) -> tuple[dict, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CriticalToolError(f"tidak bisa membaca {path}: {exc}") from exc
    seen = data.get("seen") if isinstance(data, dict) and "seen" in data else data
    if not isinstance(data, dict) or not isinstance(seen, dict):
        raise CriticalToolError(f"{path} bukan state JSON yang valid")
    return data, seen


def _write_state_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".seen_jobs.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _persist_score_audit(root: Path, audits: dict[str, ScoreResult]) -> None:
    if not audits:
        return
    path = root / "job_scraper" / "seen_jobs.json"
    if not path.exists():
        raise CriticalToolError(
            f"{path} tidak ditemukan setelah rank_state.py; skor tidak bisa disimpan."
        )
    data, seen = _load_state_file(path)
    changed = False
    for key, audit in audits.items():
        entry = seen.get(key)
        if not isinstance(entry, dict) or entry.get("status") != "ranked":
            continue
        entry["rank_score"] = audit.total
        entry["rank_verdict"] = audit.verdict
        entry["location_verdict"] = audit.location_verdict
        entry["language_gate"] = audit.language_gate
        if audit.language_note:
            entry["language_note"] = audit.language_note
        else:
            entry.pop("language_note", None)
        entry["score_reasons"] = audit.reasons
        entry["score_weights"] = audit.weights
        entry["score_vetoed"] = audit.vetoed
        entry["score_shortlisted"] = audit.shortlisted
        entry["score_veto_status"] = audit.veto_status
        entry["score_veto_reasons"] = audit.veto_reasons
        entry["score_flags"] = audit.flags
        changed = True
    if changed:
        try:
            _write_state_atomic(path, data)
        except OSError as exc:
            raise CriticalToolError(f"gagal menulis {path}: {exc}") from exc


def load_state(root: Path) -> tuple[dict, dict]:
    return _load_state_file(root / "job_scraper" / "seen_jobs.json")


def _norm_text(value: Any) -> str:
    return str(value or "").strip().casefold()


def _find_entry(seen: dict, record: dict[str, Any]) -> tuple[str | None, dict | None]:
    key = record.get("key")
    if isinstance(key, str) and key in seen:
        return key, seen[key]
    url = str(record.get("url") or "").strip().rstrip("/")
    if url:
        for existing_key, entry in seen.items():
            if isinstance(entry, dict) and str(entry.get("url") or "").strip().rstrip("/") == url:
                return existing_key, entry
    company = _norm_text(record.get("company"))
    title = _norm_text(record.get("title") or record.get("role"))
    if company or title:
        for existing_key, entry in seen.items():
            if not isinstance(entry, dict):
                continue
            if _norm_text(entry.get("company")) == company and _norm_text(entry.get("title")) == title:
                return existing_key, entry
    return None, None


def mark_job_skipped(root: Path, record: dict[str, Any]) -> dict[str, Any]:
    """Mark an assessed-but-not-applied job as skipped in seen_jobs.json."""
    company = str(record.get("company") or "").strip()
    title = str(record.get("title") or record.get("role") or "").strip()
    url = str(record.get("url") or "").strip()
    key = record.get("key")
    if not isinstance(key, str) or not key:
        if not company or not title:
            raise CriticalToolError(
                "skipped_not_fit butuh key, atau company+role/title dan URL"
            )
        key = make_key(root, company, title, url)

    path = root / "job_scraper" / "seen_jobs.json"
    if path.exists():
        data, seen = _load_state_file(path)
    else:
        data, seen = {"seen": {}}, {}

    existing_key, entry = _find_entry(seen, {**record, "key": key})
    today = date.today().isoformat()
    fit = str(record.get("fit_rating") or record.get("fit") or "low")
    if fit not in {"high", "medium", "low"}:
        fit = "low"

    if entry is not None:
        entry["status"] = "skipped"
        entry["fit"] = fit
        _write_state_atomic(path, data)
        return {"key": existing_key or key, "action": "updated"}

    if not url or urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).netloc:
        raise CriticalToolError(
            "job tidak ditemukan di seen_jobs.json dan URL posting tidak valid; tidak bisa mencatat skipped"
        )
    seen[key] = {
        "title": title,
        "company": company or None,
        "url": url,
        "first_seen": today,
        "posted_date": None,
        "deadline": None,
        "employment_type": None,
        "fit": fit,
        "status": "skipped",
        "portal": "apply",
        "source": "websearch",
    }
    _write_state_atomic(path, data)
    return {"key": key, "action": "added"}


def verify_rank_state(root: Path, output: dict) -> None:
    """Fail loudly if rank_state's reported rows are not in the persisted state."""
    path = root / "job_scraper" / "seen_jobs.json"
    if not path.exists():
        raise CriticalToolError(f"{path} tidak ada setelah rank; skor tidak tersimpan.")
    _, seen = _load_state_file(path)

    def entry_for(row: dict) -> dict:
        key = row.get("key")
        entry = seen.get(key)
        if not isinstance(entry, dict):
            raise CriticalToolError(f"rank: entry {key!r} tidak ditemukan di state")
        return entry

    for row in list(output.get("ranked", [])) + list(output.get("vetoed", [])):
        entry = entry_for(row)
        if entry.get("status") != "ranked":
            raise CriticalToolError(
                f"rank: entry {row.get('key')!r} tidak berstatus ranked setelah penulisan"
            )
        if "rank_score" not in entry or "score_shortlisted" not in entry:
            raise CriticalToolError(
                f"rank: skor untuk {row.get('key')!r} tidak tersimpan di state"
            )
    for row in output.get("expired", []):
        if entry_for(row).get("status") != "expired":
            raise CriticalToolError(f"rank: entry {row.get('key')!r} tidak expired")
    for row in output.get("gave_up", []):
        if entry_for(row).get("status") != "expired":
            raise CriticalToolError(f"rank: entry {row.get('key')!r} tidak expired")
    for row in output.get("unreachable", []):
        entry = entry_for(row)
        if entry.get("status") == "unreachable":
            continue
        if entry.get("status") == "expired" and entry.get("expired_reason") == "unreachable":
            continue
        raise CriticalToolError(
            f"rank: entry {row.get('key')!r} tidak unreachable setelah penulisan"
        )


def rank_apply_scored(
    root: Path,
    scratchpad: Path,
    results: Any,
    profile: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict:
    """Persist rank_state.py results, then replace the score with scoring.py's."""
    if isinstance(results, str):
        try:
            results = json.loads(results)
        except json.JSONDecodeError as exc:
            raise CriticalToolError(f"results bukan JSON yang valid: {exc}") from exc
    if not isinstance(results, list):
        raise CriticalToolError("results harus berupa array JSON.")

    audits: dict[str, ScoreResult] = {}
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("status", "scored") != "scored":
            continue
        key = result.get("key")
        if not isinstance(key, str) or not key:
            continue
        try:
            audits[key] = score_posting(profile, result)
        except ValueError as exc:
            raise CriticalToolError(f"scoring gagal untuk {key}: {exc}") from exc

    output = rank_apply(root, scratchpad, results, dry_run=dry_run)

    def decorate(row: dict) -> dict:
        audit = audits.get(row.get("key"))
        if audit is None:
            return row
        data = audit.to_dict()
        updated = dict(row)
        updated.update(
            {
                "score": data["total"],
                "verdict": data["verdict"],
                "reasons": data["reasons"],
                "weights": data["weights"],
                "vetoed": data["vetoed"],
                "shortlisted": data["shortlisted"],
                "veto_status": data["veto_status"],
                "veto_reasons": data["veto_reasons"],
                "flags": data["flags"],
                "location_verdict": data["location_verdict"],
                "language_gate": data["language_gate"],
                "language_note": data["language_note"],
            }
        )
        return updated

    ranked = [decorate(row) for row in output.get("ranked", [])]
    vetoed = [decorate(row) for row in output.get("vetoed", [])]
    all_rows = ranked + vetoed
    ranked = [row for row in all_rows if not row.get("vetoed", False)]
    vetoed = [row for row in all_rows if row.get("vetoed", False)]
    ranked.sort(key=lambda row: (row.get("score", 0), row.get("urgent", False)), reverse=True)
    output["ranked"] = ranked
    output["vetoed"] = vetoed
    output["score_audit"] = {key: audit.to_dict() for key, audit in audits.items()}
    if not dry_run:
        _persist_score_audit(root, audits)
    return output
