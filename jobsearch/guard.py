"""Deterministic posting guard: every fetched or archived posting passes here.

The canonical implementation stays in ``tools/posting_guard.py``. This module
only runs it as a subprocess, parses its verdict/counts, and returns the cleaned
text. Raw findings (and therefore the hidden payloads) are never forwarded.
"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from .errors import CriticalToolError

NO_TEXT_PREFIX = "posting_guard: refused ("


@dataclass(frozen=True)
class GuardResult:
    cleaned: str
    verdict: str
    counts: dict[str, int]
    no_text: bool = False
    refusal_reason: str = ""


def _count(findings: dict, key: str) -> int:
    value = findings.get(key)
    if isinstance(value, list):
        return len(value)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _counts(findings: dict) -> dict[str, int]:
    invisible = findings.get("invisible_chars")
    if not isinstance(invisible, dict):
        invisible = {}
    return {
        "hidden_blocks": _count(findings, "hidden_blocks"),
        "instruction_like": _count(findings, "instruction_like"),
        "hidden_urls": _count(findings, "hidden_urls"),
        "invisible_text": _count(findings, "invisible_text"),
        "homoglyph_runs": _count(findings, "homoglyph_runs"),
        "invisible_flagged": _count(findings, "invisible_flagged"),
        "tag_characters": _count(invisible, "tag"),
    }


def _parse_findings(stdout: str) -> dict:
    marker = "--- findings ---"
    if marker not in stdout:
        raise CriticalToolError(
            "posting_guard tidak mengeluarkan blok findings; guard tidak bisa diverifikasi."
        )
    body = stdout.split(marker, 1)[1]
    json_text = body.split("\nsaved=", 1)[0].strip()
    try:
        findings = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise CriticalToolError(
            f"output posting_guard bukan JSON yang valid: {exc}"
        ) from exc
    if not isinstance(findings, dict):
        raise CriticalToolError("output posting_guard bukan objek JSON.")
    return findings


def _run_guard(
    root: Path,
    scratchpad: Path,
    input_path: Path,
    mode: str | None,
    *,
    require_posting: bool = False,
    min_chars: int = 0,
) -> GuardResult:
    script = root / "tools" / "posting_guard.py"
    if not script.exists():
        raise CriticalToolError(
            f"tools/posting_guard.py tidak ditemukan di {root}; posting tidak boleh diproses."
        )
    scratchpad.mkdir(parents=True, exist_ok=True)
    output_path = scratchpad / f"guard-{uuid.uuid4().hex}.clean.txt"
    command = [
        sys.executable,
        str(script),
        "--in",
        str(input_path),
        "--out",
        str(output_path),
        "--json",
    ]
    if mode == "html":
        command.append("--html")
    elif mode == "text":
        command.append("--text")
    if require_posting:
        command.append("--require-posting")
    if min_chars > 0:
        command.extend(["--min-chars", str(int(min_chars))])

    try:
        result = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        output_path.unlink(missing_ok=True)
        raise CriticalToolError(f"posting_guard gagal dijalankan: {exc}") from exc

    try:
        findings = _parse_findings(result.stdout or "")
    except CriticalToolError:
        output_path.unlink(missing_ok=True)
        raise

    verdict = str(findings.get("verdict") or (result.stdout or "").splitlines()[0:1] or "")
    no_text = result.returncode == 1 or verdict.startswith(NO_TEXT_PREFIX)
    if no_text:
        output_path.unlink(missing_ok=True)
        resolved_verdict = verdict or NO_TEXT_PREFIX + "no text to evaluate)"
        reason = resolved_verdict
        if resolved_verdict.startswith(NO_TEXT_PREFIX) and resolved_verdict.endswith(")"):
            reason = resolved_verdict[len(NO_TEXT_PREFIX) : -1]
        return GuardResult("", resolved_verdict, _counts(findings), True, reason)

    if result.returncode != 0:
        output_path.unlink(missing_ok=True)
        detail = (result.stderr or result.stdout or "").strip()[:800]
        raise CriticalToolError(
            f"posting_guard gagal (exit {result.returncode}): {detail}"
        )
    if not output_path.exists():
        raise CriticalToolError(
            "posting_guard selesai tanpa menulis teks yang sudah dibersihkan."
        )
    try:
        cleaned = output_path.read_text(encoding="utf-8", errors="replace")
    finally:
        output_path.unlink(missing_ok=True)
    return GuardResult(cleaned, verdict, _counts(findings))


def _guard_file(
    root: Path,
    path: Path,
    scratchpad: Path,
    mode: str | None,
    *,
    require_posting: bool = False,
    min_chars: int = 0,
) -> GuardResult:
    return _run_guard(
        root,
        scratchpad,
        path,
        mode,
        require_posting=require_posting,
        min_chars=min_chars,
    )


def guard_text(
    root: Path,
    text: str,
    scratchpad: Path,
    *,
    require_posting: bool = False,
    min_chars: int = 0,
) -> GuardResult:
    scratchpad.mkdir(parents=True, exist_ok=True)
    input_path = scratchpad / f"guard-{uuid.uuid4().hex}.txt"
    input_path.write_text(text, encoding="utf-8")
    try:
        return _run_guard(
            root,
            scratchpad,
            input_path,
            "text",
            require_posting=require_posting,
            min_chars=min_chars,
        )
    finally:
        input_path.unlink(missing_ok=True)


def guard_html_file(
    root: Path,
    path: Path,
    scratchpad: Path,
    *,
    require_posting: bool = False,
    min_chars: int = 0,
) -> GuardResult:
    return _guard_file(
        root,
        path,
        scratchpad,
        "html",
        require_posting=require_posting,
        min_chars=min_chars,
    )


def guard_auto_file(
    root: Path,
    path: Path,
    scratchpad: Path,
    *,
    require_posting: bool = False,
    min_chars: int = 0,
) -> GuardResult:
    return _guard_file(
        root,
        path,
        scratchpad,
        None,
        require_posting=require_posting,
        min_chars=min_chars,
    )


def is_posting_path(root: Path, path: Path) -> bool:
    try:
        relative = path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    parts = relative.parts
    if len(parts) >= 2 and parts[0] == "documents" and parts[1] == "postings":
        return True
    if (
        len(parts) >= 3
        and parts[0] == "documents"
        and parts[1] == "applications"
        and relative.name == "job_posting.md"
    ):
        return True
    return False


def format_for_llm(
    source: str,
    result: GuardResult,
    *,
    max_chars: int | None = None,
) -> str:
    counts = json.dumps(result.counts, ensure_ascii=False, sort_keys=True)
    if result.no_text:
        return (
            f"{source}\n"
            f"Posting guard: {result.verdict}\n"
            f"Findings (counts): {counts}\n"
            "---\n(no readable text after the guard)"
        )
    body = result.cleaned
    if max_chars is not None and len(body) > max_chars:
        body = body[:max_chars] + "\n... [dipotong]"
    return (
        f"{source}\n"
        f"Posting guard: {result.verdict}\n"
        f"Findings (counts): {counts}\n"
        f"--- cleaned text ---\n{body}"
    )
