"""Portal secret resolution for the authenticated pages added in Prompt 9."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping


class PortalSecretError(RuntimeError):
    pass


def resolve_secret(
    root: str | Path,
    env: Mapping[str, str] | None = None,
) -> str:
    values = env if env is not None else os.environ
    value = values.get("JOBSEARCH_PORTAL_SECRET", "").strip()
    if value:
        return value
    path = Path(root) / "portal_secret"
    if path.is_file():
        try:
            file_value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise PortalSecretError(f"tidak bisa membaca {path}: {exc}") from exc
        if file_value:
            return file_value
    raise PortalSecretError(
        "Portal secret belum diset. Set JOBSEARCH_PORTAL_SECRET atau buat file "
        "portal_secret yang tidak kosong; session tidak akan ditandatangani "
        "dengan secret kosong."
    )
