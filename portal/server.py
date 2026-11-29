"""Server startup helpers and dependency preflight for the portal."""

from __future__ import annotations

import importlib.util
import os
import sys

from .errors import PortalDependencyError, PortalError

INSTALL_HINT = "python -m pip install -r portal/requirements.txt"
REQUIRED_PACKAGES = ("fastapi", "uvicorn", "jinja2", "itsdangerous")


def missing_dependencies() -> list[str]:
    return [
        name
        for name in REQUIRED_PACKAGES
        if importlib.util.find_spec(name) is None
    ]


def require_dependencies() -> None:
    missing = missing_dependencies()
    if missing:
        raise PortalDependencyError(
            "Dependency portal belum terpasang: "
            + ", ".join(missing)
            + f". Jalankan: {INSTALL_HINT}"
        )


def resolve_settings(host: str | None = None, port: int | str | None = None) -> tuple[str, int]:
    resolved_host = (
        host or os.environ.get("JOBSEARCH_PORTAL_HOST", "127.0.0.1")
    ).strip() or "127.0.0.1"
    raw_port = port if port is not None else os.environ.get("JOBSEARCH_PORTAL_PORT", "8000")
    try:
        resolved_port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise PortalError(f"Port portal tidak valid: {raw_port!r}") from exc
    if not 1 <= resolved_port <= 65535:
        raise PortalError(f"Port portal harus di antara 1 dan 65535: {resolved_port}")
    return resolved_host, resolved_port


def public_bind_warning(host: str) -> str | None:
    normalized = host.strip().lower()
    if normalized in {"0.0.0.0", "::", "0:0:0:0:0:0:0:0", "*", "[::]"}:
        return (
            "PERINGATAN: portal di-bind ke "
            + host
            + " dan terbuka ke jaringan. Jalankan hanya di belakang reverse proxy + TLS."
        )
    return None


def serve(host: str | None = None, port: int | str | None = None) -> None:
    resolved_host, resolved_port = resolve_settings(host, port)
    warning = public_bind_warning(resolved_host)
    if warning:
        print(warning, file=sys.stderr)
    require_dependencies()
    from .auth import password_from_env, session_days_from_env
    from .secret import resolve_secret

    password_from_env()
    session_days_from_env()
    resolve_secret()
    import uvicorn

    uvicorn.run(
        "portal.app:create_app",
        factory=True,
        host=resolved_host,
        port=resolved_port,
        log_level="info",
    )
