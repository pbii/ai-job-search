"""Permission policy for agent tools.

Mirrors the relevant parts of ``.claude/settings.json``: Bash allow/ask/deny
patterns, ``Edit(...)`` asks and ``Read(...)`` denies, plus a path sandbox that
keeps writes inside the repository.
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class Decision(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


HARD_DENY_BASH = (
    (
        re.compile(r"\bfetch_page\.py\b"),
        "gunakan tool WebFetch (posting_guard otomatis); fetch_page.py lewat Bash diblokir",
    ),
    (
        re.compile(r"(?:^|[\s;&|])curl(?:\s|$)"),
        "gunakan tool WebFetch; curl lewat Bash diblokir agar posting tetap melewati guard",
    ),
    (
        re.compile(r"(?:^|[\s;&|])wget(?:\s|$)"),
        "gunakan tool WebFetch; wget lewat Bash diblokir agar posting tetap melewati guard",
    ),
    (
        re.compile(r"\bscrape_state\.py\b"),
        "gunakan tool ScrapeCandidates / ScrapeStore / ScrapeHistory",
    ),
    (
        re.compile(r"\brank_state\.py\b"),
        "gunakan tool RankCandidates / RankSweep / RankApply",
    ),
    (
        re.compile(r"\bseen_jobs(?:\.json)?\b"),
        "jangan akses job_scraper/seen_jobs.json langsung; gunakan tool state",
    ),
    (
        re.compile(r"\bjob_key\.py\b.*--migrate"),
        "migrasi seen_jobs harus lewat prosedur audit manual, bukan Bash",
    ),
)


@dataclass
class Permissions:
    allow: list[str] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)


def _pattern_body(entry: str) -> tuple[str, str] | None:
    if "(" not in entry or not entry.endswith(")"):
        return None
    kind, body = entry.split("(", 1)
    return kind.strip(), body[:-1]


def load_permissions(root: Path) -> Permissions:
    path = root / ".claude" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return Permissions()
    if not isinstance(data, dict):
        return Permissions()
    perms = data.get("permissions")
    if not isinstance(perms, dict):
        return Permissions()

    def strings(key: str) -> list[str]:
        value = perms.get(key, [])
        return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []

    return Permissions(
        allow=strings("allow"),
        ask=strings("ask"),
        deny=strings("deny"),
    )


def _bash_match(pattern: str, command: str) -> bool:
    body = _pattern_body(pattern)
    if body is None or body[0] != "Bash":
        return False
    rule = body[1].strip()
    if rule.endswith(":*"):
        prefix = rule[:-2].rstrip()
        rest = command[len(prefix):]
        return command.startswith(prefix) and (rest == "" or rest[0].isspace() or rest[0] in ";&|")
    if rule.endswith(" *"):
        prefix = rule[:-2].rstrip()
        rest = command[len(prefix):]
        return command.startswith(prefix) and bool(rest) and rest[0].isspace()
    return command.strip() == rule


def _glob_match(pattern: str, relative: str) -> bool:
    return fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch("/" + relative, pattern)


def _home_pattern_match(pattern: str, path: Path) -> bool:
    if not pattern.startswith("~/"):
        return False
    if pattern.endswith("/**"):
        base = Path(pattern[:-3]).expanduser()
        try:
            path.relative_to(base)
            return True
        except ValueError:
            return False
    return path == Path(pattern).expanduser()


class SecurityPolicy:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.permissions = load_permissions(root)

    # -- path helpers -------------------------------------------------
    def _resolve(self, value: str) -> Path | None:
        if not isinstance(value, str) or not value.strip():
            return None
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.root / path
        try:
            return path.resolve()
        except OSError:
            return None

    def _relative(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def _inside_root(self, path: Path) -> bool:
        try:
            path.relative_to(self.root)
            return True
        except ValueError:
            return False

    def _hard_denied_read(self, path: Path) -> str | None:
        name = path.name
        if name == ".env" or fnmatch.fnmatch(name, ".env.*"):
            return "membaca file .env dilarang"
        for base in ("~/.ssh", "~/.aws", "~/.gnupg"):
            try:
                path.relative_to(Path(base).expanduser())
                return f"membaca {base} dilarang"
            except ValueError:
                continue
        return None

    def _hard_denied_write(self, path: Path) -> str | None:
        if not self._inside_root(path):
            return f"menulis di luar repo dilarang: {path}"
        relative = self._relative(path)
        if relative == ".git" or relative.startswith(".git/"):
            return "menulis di .git dilarang"
        if relative == "job_scraper/seen_jobs.json" or relative.startswith(
            "job_scraper/seen_jobs.json.bak"
        ):
            return "menulis seen_jobs.json langsung dilarang; gunakan ScrapeStore/RankApply"
        name = path.name
        if name == ".env" or fnmatch.fnmatch(name, ".env.*"):
            return "menulis file .env dilarang"
        return None

    # -- per-tool decisions ------------------------------------------
    def check(self, tool: str, arguments: dict[str, Any]) -> tuple[Decision, str]:
        if tool == "Bash":
            return self._check_bash(str(arguments.get("command", "")))
        if tool in {"Write", "Edit"}:
            return self._check_write(arguments)
        if tool == "Read":
            return self._check_read(arguments)
        if tool in {"Glob", "Grep"}:
            return self._check_glob(arguments)
        if tool in {
            "WebFetch",
            "WebSearch",
            "AskUserQuestion",
            "Skill",
            "Agent",
            "Task",
            "GmailLabels",
            "GmailSearch",
            "GmailGet",
            "NotionAPI",
            "ScrapeCandidates",
            "ScrapeStore",
            "ScrapeHistory",
            "MakeJobKey",
            "RankCandidates",
            "RankSweep",
            "ScorePosting",
            "RankApply",
            "RecordApplication",
            "RecordOutcome",
            "WriteArtifact",
        }:
            return Decision.ALLOW, "read-only / integration / state / agent tool"
        return Decision.ASK, f"tidak ada aturan untuk tool {tool}"

    def _check_bash(self, command: str) -> tuple[Decision, str]:
        command = command.strip()
        if not command:
            return Decision.DENY, "command Bash kosong"
        for pattern, reason in HARD_DENY_BASH:
            if pattern.search(command):
                return Decision.DENY, reason
        for pattern in self.permissions.deny:
            if _bash_match(pattern, command):
                return Decision.DENY, f"deny: {pattern}"
        for pattern in self.permissions.allow:
            if _bash_match(pattern, command):
                return Decision.ALLOW, f"allow: {pattern}"
        for pattern in self.permissions.ask:
            if _bash_match(pattern, command):
                return Decision.ASK, f"ask: {pattern}"
        return Decision.ASK, "Bash tidak ada di allowlist"

    def _check_write(self, arguments: dict[str, Any]) -> tuple[Decision, str]:
        path = self._resolve(str(arguments.get("file_path", "")))
        if path is None:
            return Decision.DENY, "file_path tidak valid"
        denied = self._hard_denied_write(path)
        if denied:
            return Decision.DENY, denied
        relative = self._relative(path)
        for pattern in self.permissions.ask:
            body = _pattern_body(pattern)
            if body and body[0] == "Edit" and _glob_match(body[1], relative):
                return Decision.ASK, f"ask: {pattern}"
        return Decision.ALLOW, "di dalam repo"

    def _check_read(self, arguments: dict[str, Any]) -> tuple[Decision, str]:
        path = self._resolve(str(arguments.get("file_path", "")))
        if path is None:
            return Decision.DENY, "file_path tidak valid"
        denied = self._hard_denied_read(path)
        if denied:
            return Decision.DENY, denied
        if not self._inside_root(path):
            return Decision.DENY, f"membaca di luar repo dilarang: {path}"
        relative = self._relative(path)
        for pattern in self.permissions.deny:
            body = _pattern_body(pattern)
            if not body or body[0] != "Read":
                continue
            rule = body[1]
            if rule.startswith("~/"):
                if _home_pattern_match(rule, path):
                    return Decision.DENY, f"deny: {pattern}"
            elif _glob_match(rule, relative) or fnmatch.fnmatch(path.name, rule):
                return Decision.DENY, f"deny: {pattern}"
        return Decision.ALLOW, "di dalam repo"

    def _check_glob(self, arguments: dict[str, Any]) -> tuple[Decision, str]:
        raw = arguments.get("path")
        if raw is None or raw == "" or raw == ".":
            return Decision.ALLOW, "repo root"
        path = self._resolve(str(raw))
        if path is None or not self._inside_root(path):
            return Decision.DENY, "path pencarian harus di dalam repo"
        return Decision.ALLOW, "di dalam repo"
