"""Per-tenant workspace directory resolution and initialization."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from . import saas_db

EMPTY_CV_TEX = r"""\documentclass[11pt,a4paper,sans]{moderncv}
\moderncvstyle{banking}
\moderncvcolor{blue}
\usepackage[scale=0.80]{geometry}
\name{Candidate}{Profile}
\begin{document}
\makecvtitle
\end{document}
"""


def tenant_root(owner_root: Path, user_id: str | None) -> Path:
    """Return the isolated workspace root for *user_id* (owner keeps *owner_root*)."""
    base = Path(owner_root).resolve()
    if not user_id or user_id == saas_db.OWNER_USER_ID:
        return base
    uid = saas_db.validate_user_id(user_id)
    return base / "job_scraper" / "tenants" / uid


def _copy_if_missing(src: Path, dst: Path) -> None:
    if not src.exists() or dst.exists():
        return
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def ensure_tenant_workspace(owner_root: Path, user_id: str) -> Path:
    """Create and populate an isolated non-owner workspace without leaking owner data."""
    root = tenant_root(owner_root, user_id)
    if user_id == saas_db.OWNER_USER_ID:
        return root

    base = Path(owner_root).resolve()
    for rel_dir in (
        "cv",
        "cover_letters",
        "documents/applications",
        "documents/postings",
        "job_scraper",
        "gmail_sync",
        "reports",
        ".claude/skills/job-application-assistant",
    ):
        (root / rel_dir).mkdir(parents=True, exist_ok=True)

    # Copy non-personal framework files so jobsearch CLI commands work per tenant.
    for rel_file in ("AGENTS.md", "cover_letters/cover.cls", "cover_letters/cover_example.tex"):
        _copy_if_missing(base / rel_file, root / rel_file)
    _copy_if_missing(base / "cover_letters" / "OpenFonts", root / "cover_letters" / "OpenFonts")
    _copy_if_missing(base / "tools", root / "tools")
    _copy_if_missing(base / ".claude" / "settings.json", root / ".claude" / "settings.json")
    _copy_if_missing(base / ".claude" / "commands", root / ".claude" / "commands")
    _copy_if_missing(base / ".claude" / "agents", root / ".claude" / "agents")
    _copy_if_missing(base / ".claude" / "skills" / "job-scraper", root / ".claude" / "skills" / "job-scraper")
    _copy_if_missing(base / ".claude" / "skills" / "upskill", root / ".claude" / "skills" / "upskill")

    skill_src = base / ".claude" / "skills" / "job-application-assistant"
    skill_dst = root / ".claude" / "skills" / "job-application-assistant"
    if skill_src.is_dir():
        for entry in skill_src.iterdir():
            if entry.name in {"01-candidate-profile.md", "02-behavioral-profile.md"}:
                continue
            _copy_if_missing(entry, skill_dst / entry.name)

    main_tex = root / "cv" / "main_example.tex"
    if not main_tex.exists():
        main_tex.write_text(EMPTY_CV_TEX, encoding="utf-8")

    sync_profile_files_from_db(base, user_id)
    return root


def sync_profile_files_from_db(owner_root: Path, user_id: str) -> None:
    """Write the user's current DB profile into their isolated workspace Markdown files."""
    root = tenant_root(owner_root, user_id)
    root.mkdir(parents=True, exist_ok=True)
    prof = saas_db.get_profile(owner_root, user_id)
    profile_md, claude_md = saas_db.render_profile_markdown(prof)
    profile_path = root / ".claude" / "skills" / "job-application-assistant" / "01-candidate-profile.md"
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(profile_md, encoding="utf-8")
    (root / "CLAUDE.md").write_text(claude_md, encoding="utf-8")

    behavioral_items = list((prof.get("expanded_sections") or {}).get("soft_behavioral") or [])
    if behavioral_items:
        behav_path = root / ".claude" / "skills" / "job-application-assistant" / "02-behavioral-profile.md"
        existing = behav_path.read_text(encoding="utf-8") if behav_path.exists() else "# Behavioral Profile\n"
        new_lines: list[str] = []
        existing_fold = existing.casefold()
        for item in behavioral_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name or name.casefold() in existing_fold:
                continue
            src = str(item.get("source_item") or item.get("source") or "profile sources").strip()
            detail = str(item.get("detail") or "").strip()
            text = f"{name} — {detail}" if detail else name
            new_lines.append(
                f"- {text} *[Inferred from {src} / review before relying on this]*"
            )
            existing_fold += f" {name.casefold()}"
        if new_lines:
            section = "\n\n## Expanded Behavioral Signals (Pending Review)\n" + "\n".join(new_lines) + "\n"
            behav_path.write_text(existing.rstrip() + section, encoding="utf-8")


def context_for_user(app_state: Any, user_id: str) -> Any:
    """Build a tenant-scoped state object compatible with pipeline/scheduler helpers."""
    owner_root = Path(app_state.root).resolve()
    t_root = ensure_tenant_workspace(owner_root, user_id)
    from types import SimpleNamespace

    return SimpleNamespace(
        root=t_root,
        owner_root=owner_root,
        user_id=user_id,
        config_path=getattr(app_state, "config_path", None),
        portal_url=getattr(app_state, "portal_url", None),
    )
