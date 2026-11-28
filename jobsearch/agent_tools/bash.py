"""Bash tool handler."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..agent import Agent

MAX_OUTPUT = 20_000
SECRET_MARKERS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD")


def _environment(agent: "Agent") -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        upper = key.upper()
        if any(marker in upper for marker in SECRET_MARKERS):
            env.pop(key, None)
    env["SCRATCHPAD"] = str(agent.scratchpad)
    return env


def run(agent: "Agent", args: dict[str, Any]) -> str:
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command wajib diisi")
    timeout = int(args.get("timeout", 120) or 120)
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(agent.root),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_environment(agent),
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: command timeout setelah {timeout} detik: {command}"

    stdout = result.stdout or ""
    stderr = result.stderr or ""
    if len(stdout) > MAX_OUTPUT:
        stdout = stdout[:MAX_OUTPUT] + "\n... [stdout dipotong]"
    if len(stderr) > MAX_OUTPUT:
        stderr = stderr[:MAX_OUTPUT] + "\n... [stderr dipotong]"
    return (
        f"exit_code: {result.returncode}\n"
        f"--- stdout ---\n{stdout}\n"
        f"--- stderr ---\n{stderr}"
    )
