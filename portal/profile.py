"""Read and edit the two candidate profile files exposed by the portal."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jobsearch import scoring
from jobsearch.agent_tools import files

from .errors import UnsafePathError
from .paths import resolve_repo_path

PROFILE_PATHS = (
    "CLAUDE.md",
    ".claude/skills/job-application-assistant/01-candidate-profile.md",
)
LABELS = {
    "CLAUDE.md": "CLAUDE.md — profil utama",
    ".claude/skills/job-application-assistant/01-candidate-profile.md": "01-candidate-profile.md",
}


def read_profiles(root: Path) -> list[dict]:
    profiles = []
    for relative in PROFILE_PATHS:
        path = root / relative
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        profiles.append(
            {
                "path": relative,
                "label": LABELS.get(relative, relative),
                "text": text,
            }
        )
    return profiles


def _write(root: Path, relative: str, content: str) -> None:
    files.write(
        SimpleNamespace(root=root),
        {"file_path": relative, "content": content},
    )


def save_profile(root: Path, relative: str, content: str) -> str:
    if relative not in PROFILE_PATHS:
        raise UnsafePathError("Hanya file profil yang diizinkan yang bisa diedit.")
    path = resolve_repo_path(
        root,
        relative,
        allowed_files=PROFILE_PATHS,
        must_exist=False,
    )
    if path is None:
        raise UnsafePathError("Path profil tidak diizinkan.")
    content = content.replace("\r\n", "\n")
    if not content.strip():
        raise ValueError("Isi profil tidak boleh kosong.")
    try:
        old_text = path.read_text(encoding="utf-8")
    except OSError:
        old_text = ""
    old_languages = scoring.profile_from_repo(root).get("languages") or {}
    try:
        _write(root, relative, content)
        saved = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"tidak bisa menyimpan profil: {exc}") from exc
    if saved != content:
        raise ValueError("File profil tidak tersimpan dengan utuh.")
    new_languages = scoring.profile_from_repo(root).get("languages") or {}
    if old_languages and not new_languages:
        try:
            _write(root, relative, old_text)
        except OSError:
            pass
        raise ValueError(
            "Profil harus tetap memuat tabel bahasa; perubahan dibatalkan."
        )
    return f"Profil disimpan: {relative}"
