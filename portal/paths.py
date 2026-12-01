"""One path resolver for every file parameter accepted by the portal."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Sequence

DOWNLOAD_DIRS = ("cv", "cover_letters", "documents", "reports", "upskill")
VERIFY_DIRS = ("cv", "cover_letters")


def resolve_repo_path(
    root: Path,
    raw_path: str,
    *,
    allowed_dirs: Sequence[str] = (),
    allowed_files: Sequence[str] = (),
    must_exist: bool = True,
) -> Path | None:
    """Return a safe file path inside *root* and the allowlist, or None.

    Absolute paths, traversal, NUL bytes and symlinks that resolve outside the
    repository/allowlist are rejected. Resolution follows symlinks before the
    allowlist check, so a symlink can never escape the repo silently.
    """
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        return None
    if raw_path.startswith(("/", "\\")) or "\\" in raw_path:
        return None
    windows_path = PureWindowsPath(raw_path)
    if windows_path.is_absolute() or windows_path.drive:
        return None
    if ".." in PurePosixPath(raw_path).parts:
        return None
    try:
        root = Path(root).resolve()
        candidate = (root / raw_path).resolve()
        relative = candidate.relative_to(root).as_posix()
    except (OSError, ValueError):
        return None
    if candidate.exists() and not candidate.is_file():
        return None
    if must_exist and not candidate.is_file():
        return None
    if relative in set(allowed_files):
        return candidate
    for directory in allowed_dirs:
        try:
            if candidate.is_relative_to((root / directory).resolve()):
                return candidate
        except (OSError, ValueError):
            continue
    return None
