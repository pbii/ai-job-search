"""Single-user password checking and login rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Mapping

from .errors import PortalError, PortalPasswordError

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64


def password_from_env(env: Mapping[str, str] | None = None) -> str:
    values = env if env is not None else os.environ
    value = values.get("JOBSEARCH_PORTAL_PASSWORD", "")
    if not value.strip():
        raise PortalPasswordError(
            "JOBSEARCH_PORTAL_PASSWORD belum diset. Set password portal yang "
            "tidak kosong sebelum menjalankan server."
        )
    return value


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return salt, digest


def verify_password(password: str, salt: bytes, expected: bytes) -> bool:
    try:
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=SCRYPT_DKLEN,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def session_days_from_env(value: int | str | None = None) -> int:
    raw = value if value is not None else os.environ.get("JOBSEARCH_PORTAL_SESSION_DAYS", "7")
    try:
        days = int(raw)
    except (TypeError, ValueError) as exc:
        raise PortalError(f"JOBSEARCH_PORTAL_SESSION_DAYS tidak valid: {raw!r}") from exc
    if days <= 0:
        raise PortalError("JOBSEARCH_PORTAL_SESSION_DAYS harus lebih dari 0")
    return days


class LoginRateLimiter:
    """Sliding-window failed-login limiter, keyed by client IP."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: float = 15 * 60,
        now=time.monotonic,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = float(window_seconds)
        self._now = now
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        failures = self._failures[key]
        cutoff = now - self.window_seconds
        while failures and failures[0] <= cutoff:
            failures.popleft()
        if not failures:
            self._failures.pop(key, None)
            return deque()
        return failures

    def is_blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, self._now())) >= self.max_attempts

    def retry_after(self, key: str) -> int:
        with self._lock:
            failures = self._prune(key, self._now())
            if len(failures) < self.max_attempts:
                return 0
            return max(1, math.ceil(failures[0] + self.window_seconds - self._now()))

    def record_failure(self, key: str) -> None:
        with self._lock:
            now = self._now()
            failures = self._prune(key, now)
            failures.append(now)
            self._failures[key] = failures

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def _bool_from_env(value: bool | str | None, env_name: str, default: str = "false") -> bool:
    if value is None:
        value = os.environ.get(env_name, default)
    if isinstance(value, bool):
        return value
    lowered = str(value).strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off", ""}:
        return False
    raise PortalError(f"{env_name} harus boolean")


def secure_cookies_from_env(value: bool | str | None = None) -> bool:
    return _bool_from_env(value, "JOBSEARCH_PORTAL_SECURE_COOKIES")


def dev_mode_from_env(value: bool | str | None = None) -> bool:
    """Enable local-development-only auth helpers when JOBSEARCH_PORTAL_DEV_MODE is true."""
    return _bool_from_env(value, "JOBSEARCH_PORTAL_DEV_MODE")
