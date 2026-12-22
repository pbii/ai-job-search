"""Read, Write, Edit, Glob and Grep tool handlers."""

from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import guard

if TYPE_CHECKING:
    from ..agent import Agent

MAX_READ_CHARS = 120_000
MAX_GREP_RESULTS = 200
SKIP_DIRS = {".git", "node_modules", "vendor", "__pycache__", ".venv", "venv"}


def _path(agent: "Agent", value: Any) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("file_path wajib diisi")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = agent.root / path
    return path.resolve()


def _pdf_text(agent: "Agent", path: Path) -> str:
    try:
        import pypdf  # type: ignore
    except ModuleNotFoundError:
        pypdf = None

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(path))
            pages = [(page.extract_text() or "") for page in reader.pages]
            text = "\n".join(pages).strip()
            if text:
                return text
        except Exception as exc:  # fall through to the repo extractor
            _ = exc

    dump = agent.scratchpad / f"read-{path.stem}.txt"
    script = agent.root / "tools" / "verify_pdf.py"
    result = subprocess.run(
        [sys.executable, str(script), str(path), "--dump-text", str(dump)],
        cwd=str(agent.root),
        capture_output=True,
        text=True,
    )
    if dump.exists():
        text = dump.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return text
    detail = (result.stdout + result.stderr).strip()
    raise RuntimeError(
        "tidak bisa mengekstrak teks PDF. Install pypdf atau pdftotext."
        + (f" Detail: {detail[:500]}" if detail else "")
    )


def _guarded_read(
    agent: "Agent",
    path: Path,
    text: str,
    args: dict[str, Any],
) -> str:
    result = guard.guard_text(agent.root, text, agent.scratchpad)
    if result.no_text:
        return f"ERROR: posting_guard menolak {path}: tidak ada teks ({result.verdict})"
    lines = result.cleaned.splitlines()
    offset = max(int(args.get("offset", 1) or 1), 1)
    limit = args.get("limit")
    start = offset - 1
    selected = lines[start : start + int(limit)] if limit is not None else lines[start:]
    if offset > 1 or limit is not None:
        result = replace(result, cleaned="\n".join(selected))
    return guard.format_for_llm(f"File: {path}", result, max_chars=MAX_READ_CHARS)


def read(agent: "Agent", args: dict[str, Any]) -> str:
    path = _path(agent, args.get("file_path"))
    if path.is_dir():
        entries = sorted(entry.name + ("/" if entry.is_dir() else "") for entry in path.iterdir())
        return f"Directory: {path}\n" + "\n".join(entries[:400])
    if not path.exists():
        return f"ERROR: file tidak ditemukan: {path}"
    posting = guard.is_posting_path(agent.root, path)
    if path.suffix.lower() in {".html", ".htm"} and posting:
        result = guard.guard_html_file(agent.root, path, agent.scratchpad)
        if result.no_text:
            return f"ERROR: posting_guard menolak {path}: tidak ada teks ({result.verdict})"
        return guard.format_for_llm(f"File: {path}", result, max_chars=MAX_READ_CHARS)
    if path.suffix.lower() == ".pdf":
        text = _pdf_text(agent, path)
        if posting:
            return _guarded_read(agent, path, text, args)
        heading = f"PDF text layer: {path}\n\n"
        return (heading + text)[:MAX_READ_CHARS]

    data = path.read_bytes()
    if b"\x00" in data[:4096]:
        return f"ERROR: {path} terlihat seperti file biner."
    text = data.decode("utf-8", errors="replace")
    if posting:
        return _guarded_read(agent, path, text, args)
    lines = text.splitlines()
    offset = max(int(args.get("offset", 1) or 1), 1)
    limit = args.get("limit")
    start = offset - 1
    if limit is not None:
        selected = lines[start : start + int(limit)]
    else:
        selected = lines[start:]
    body = "\n".join(selected)
    if len(body) > MAX_READ_CHARS:
        body = body[:MAX_READ_CHARS] + "\n... [dipotong]"
    return f"File: {path} (lines {offset}-{offset + len(selected) - 1} of {len(lines)})\n\n{body}"


def write(agent: "Agent", args: dict[str, Any]) -> str:
    path = _path(agent, args.get("file_path"))
    content = args.get("content")
    if not isinstance(content, str):
        raise ValueError("content wajib berupa string")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"Wrote {len(content.encode('utf-8'))} bytes to {path}"


def edit(agent: "Agent", args: dict[str, Any]) -> str:
    path = _path(agent, args.get("file_path"))
    if not path.exists():
        return f"ERROR: file tidak ditemukan: {path}"
    old = args.get("old_string")
    new = args.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or old == "":
        raise ValueError("old_string dan new_string wajib diisi; old_string tidak boleh kosong")
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count == 0:
        return f"ERROR: old_string tidak ditemukan di {path}"
    replace_all = bool(args.get("replace_all"))
    if count > 1 and not replace_all:
        return (
            f"ERROR: old_string muncul {count} kali di {path}. "
            "Tambahkan konteks agar unik atau set replace_all=true."
        )
    updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    path.write_text(updated, encoding="utf-8")
    return f"Edited {path} ({count if replace_all else 1} replacement)"


def glob(agent: "Agent", args: dict[str, Any]) -> str:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError("pattern wajib diisi")
    base = agent.root
    raw_path = args.get("path")
    if raw_path:
        base = _path(agent, raw_path)
    if not base.exists():
        return f"ERROR: path tidak ditemukan: {base}"
    matches = sorted(str(path.relative_to(agent.root)) for path in base.glob(pattern))
    if not matches:
        return f"Tidak ada file yang cocok dengan {pattern!r} di {base}"
    limit = 500
    body = "\n".join(matches[:limit])
    if len(matches) > limit:
        body += f"\n... [{len(matches) - limit} hasil lagi]"
    return body


def _iter_files(base: Path, include: str | None):
    if base.is_file():
        yield base
        return
    pattern = include or "*"
    for path in base.rglob(pattern):
        try:
            parts = path.relative_to(base).parts
        except ValueError:
            parts = path.parts
        if any(part in SKIP_DIRS for part in parts):
            continue
        if path.is_file():
            yield path


def grep(agent: "Agent", args: dict[str, Any]) -> str:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("pattern wajib diisi")
    flags = re.IGNORECASE if args.get("case_insensitive") else 0
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        return f"ERROR: regex tidak valid: {exc}"
    base = agent.root
    raw_path = args.get("path")
    if raw_path:
        base = _path(agent, raw_path)
    if not base.exists():
        return f"ERROR: path tidak ditemukan: {base}"
    limit = int(args.get("max_results", MAX_GREP_RESULTS) or MAX_GREP_RESULTS)
    include = args.get("include")
    hits: list[str] = []
    for path in _iter_files(base, include):
        if include and "/" not in include and not fnmatch.fnmatch(path.name, include):
            continue
        try:
            if path.stat().st_size > 2_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\x00" in text[:4096]:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                rel = path.relative_to(agent.root) if path.is_relative_to(agent.root) else path
                hits.append(f"{rel}:{number}: {line[:300]}")
                if len(hits) >= limit:
                    return "\n".join(hits) + f"\n... [dipotong di {limit} hasil]"
    return "\n".join(hits) if hits else "Tidak ada hasil."

PORTAL_ARTIFACT_PREFIXES = (
    "cv/",
    "cover_letters/",
    "documents/",
    "reports/",
    "company_research/",
    "upskill/",
    ".agents/skills/",
    "templates/",
)
PORTAL_ARTIFACT_FILES = ("gmail_sync/proposals.json",)
PORTAL_ARTIFACT_DENY_NAMES = {
    "outcome.md",
    "job_search_tracker.csv",
    "seen_jobs.json",
    "state.json",
    "settings.json",
    "admin_secrets.json",
    "portal_secret",
    "extension_tokens.json",
    "saas.db",
}


def write_artifact(agent: "Agent", args: dict[str, Any]) -> str:
    """Portal-safe file writer: tenant-confined artifact paths only."""
    raw_path = args.get("file_path")
    content = args.get("content")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("file_path wajib diisi")
    if not isinstance(content, str):
        raise ValueError("content wajib berupa string")
    root = agent.root.resolve()
    candidate = (root / raw_path).resolve()
    try:
        relative = candidate.relative_to(root).as_posix()
    except ValueError:
        return "ERROR: path artefak di luar workspace tenant ditolak."
    if candidate.exists() and not candidate.is_file():
        return "ERROR: target artefak bukan file."
    if candidate.name in PORTAL_ARTIFACT_DENY_NAMES or any(
        part in {".git", ".env"} or part.startswith(".env.") for part in candidate.parts
    ):
        return "ERROR: path artefak dilindungi dan tidak boleh ditulis."
    if relative not in PORTAL_ARTIFACT_FILES and not any(
        relative.startswith(prefix) for prefix in PORTAL_ARTIFACT_PREFIXES
    ):
        return "ERROR: path artefak tidak diizinkan."
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(content, encoding="utf-8")
    return f"Wrote {len(content.encode('utf-8'))} bytes to {relative}"
