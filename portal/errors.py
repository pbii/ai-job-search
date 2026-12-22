"""Errors shared by the portal's stdlib-only and FastAPI layers."""

from __future__ import annotations


class PortalError(RuntimeError):
    pass


class PortalDependencyError(PortalError):
    pass


class PortalPasswordError(PortalError):
    pass


class PortalSecretError(PortalError):
    pass


class UnsafePathError(ValueError):
    pass


class UsageLimitError(PortalError):
    def __init__(self, message: str, *, status_code: int = 402) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
