"""Locate the ai-job-search repository root."""

from __future__ import annotations

from pathlib import Path

from .errors import RepoNotFoundError

MARKERS = ("CLAUDE.md", ".claude")


def is_repo_root(path: Path) -> bool:
    """Return True when *path* looks like an ai-job-search checkout."""
    return all((path / marker).exists() for marker in MARKERS)


def find_root(start: str | Path | None = None, *, required: bool = True) -> Path | None:
    """Walk up from *start* until a repository root is found.

    When *required* is True (the default) a missing root raises
    :class:`RepoNotFoundError`; otherwise ``None`` is returned.
    """
    current = Path(start or Path.cwd()).expanduser().resolve()
    for candidate in (current, *current.parents):
        if is_repo_root(candidate):
            return candidate
    if required:
        raise RepoNotFoundError(
            f"tidak menemukan root ai-job-search dari {current}",
            hint="Jalankan dari dalam folder repo atau pakai --root <path>.",
        )
    return None
