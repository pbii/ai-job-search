"""Environment check: ``jobsearch doctor``."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

from . import ui
from .config import Config, load as load_config
from .errors import JobSearchError
from .repo import find_root

Optional = tuple[bool, str]


def _report(label: str, ok: bool, detail: str = "") -> bool:
    marker = "OK" if ok else "!!"
    line = f"[{marker}] {label}"
    if detail:
        line += f": {detail}"
    if ok:
        ui.info(line)
    else:
        ui.warn(line)
    return ok


def run(root: str | Path | None = None, config_path: str | Path | None = None) -> int:
    """Print a dependency report. Returns 0 when the critical checks pass."""
    critical = True

    critical &= _report(
        "Python >= 3.11",
        sys.version_info >= (3, 11),
        sys.version.split()[0],
    )

    repo: Path | None = None
    try:
        repo = find_root(root)
        _report("repo root", True, str(repo))
    except JobSearchError as exc:
        critical = False
        _report("repo root", False, str(exc))

    cfg: Config | None = None
    try:
        cfg = load_config(config_path)
        state = "" if cfg.path.exists() else " (default; belum dibuat, jalankan `jobsearch init`)"
        _report("config", True, f"{cfg.path}{state}")
    except JobSearchError as exc:
        critical = False
        _report("config", False, str(exc))

    if cfg is not None:
        key = cfg.api_key()
        _report(
            "LLM API key",
            bool(key),
            f"{cfg.llm.api_key_env} {'tersedia' if key else 'belum diset (dibutuhkan untuk command LLM)'}",
        )
        _report("LLM endpoint", True, f"{cfg.llm.base_url} / {cfg.llm.model}")
        _report(
            "scoring weights",
            True,
            json.dumps(cfg.scoring.as_dict(), ensure_ascii=False),
        )
        gmail_ready = bool(cfg.gmail.username and cfg.gmail_password())
        _report(
            "Gmail (opsional)",
            gmail_ready,
            f"user={cfg.gmail.username or 'belum diset'}, password env {cfg.gmail.password_env}",
        )
        notion_ready = bool(cfg.notion_token())
        _report(
            "Notion (opsional)",
            notion_ready,
            f"token env {cfg.notion.token_env} {'tersedia' if notion_ready else 'belum diset'}",
        )

    _report(
        "pypdf (opsional)",
        importlib.util.find_spec("pypdf") is not None,
        "pip install pypdf untuk ekstraksi teks PDF",
    )
    _report("pdftotext (opsional)", shutil.which("pdftotext") is not None)
    _report("lualatex", shutil.which("lualatex") is not None)
    _report("xelatex", shutil.which("xelatex") is not None)
    _report("bun (opsional)", shutil.which("bun") is not None, "untuk portal CLI")

    if repo is not None:
        portal_dir = repo / ".agents" / "skills"
        portals = sorted(portal_dir.glob("*/SKILL.md")) if portal_dir.is_dir() else []
        _report(
            "portal skills",
            True,
            f"{len(portals)} terpasang" if portals else "tidak ada (scrape memakai WebSearch)",
        )
        _report("tracker", (repo / "job_search_tracker.csv").exists())
        _report("seen_jobs", (repo / "job_scraper" / "seen_jobs.json").exists())
        _report("salary_data", (repo / "salary_data.json").exists())

    ui.info("")
    if critical:
        ui.success(
            "Status: environment siap. Command LLM butuh API key; "
            "command deterministik bisa langsung dipakai."
        )
        return 0
    ui.error("Status: ada masalah kritis yang harus diperbaiki dulu.")
    return 1
