"""Portal session-secret resolution."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Mapping

from .errors import PortalSecretError


def default_secret_path() -> Path:
    return Path.home() / ".config" / "jobsearch" / "portal_secret"


def _create_secret(path: Path) -> str:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_secret(path)
    except OSError as exc:
        raise PortalSecretError(f"tidak bisa membuat {path}: {exc}") from exc
    value = secrets.token_urlsafe(48)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value + "\n")
        os.chmod(path, 0o600)
    except OSError as exc:
        raise PortalSecretError(f"tidak bisa menulis {path}: {exc}") from exc
    return value


def _read_secret(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PortalSecretError(f"tidak bisa membaca {path}: {exc}") from exc
    if not value:
        raise PortalSecretError(
            f"{path} kosong. Isi secret yang tidak kosong atau hapus file itu "
            "agar dibuat ulang."
        )
    return value


def resolve_secret(
    path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    values = env if env is not None else os.environ
    value = values.get("JOBSEARCH_PORTAL_SECRET", "").strip()
    if value:
        return value
    target = Path(path).expanduser() if path is not None else default_secret_path()
    if target.is_file():
        return _read_secret(target)
    return _create_secret(target)
