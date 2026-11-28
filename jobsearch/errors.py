"""Errors raised by the jobsearch CLI."""

from __future__ import annotations


class JobSearchError(Exception):
    """Base error with a process exit code and an optional hint."""

    exit_code = 1

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


class ConfigError(JobSearchError):
    """Configuration file is missing, unreadable, or invalid."""


class RepoNotFoundError(JobSearchError):
    """No ai-job-search repository root could be located."""


class CriticalToolError(JobSearchError):
    """A mandatory guard or state step failed; the command must abort."""
