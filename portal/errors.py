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
