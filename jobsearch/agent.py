"""Tool-calling agent loop over an OpenAI-compatible model."""

from __future__ import annotations

import fnmatch
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import agent_tools, ui
from .config import Config
from .errors import CriticalToolError, JobSearchError
from .provider import OpenAICompatibleProvider
from .security import Decision, SecurityPolicy

MAX_TOOL_OUTPUT = 40_000

PORTAL_ALLOWED_TOOLS = frozenset({
    "Read",
    "Glob",
    "Grep",
    "WebFetch",
    "WebSearch",
    "WriteArtifact",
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
})
PORTAL_DENIED_TOOLS = frozenset({
    "Bash",
    "Write",
    "Edit",
    "Agent",
    "Task",
    "Skill",
    "AskUserQuestion",
})


@dataclass
class AgentRun:
    text: str
    ok: bool = True
    steps: int = 0


@dataclass
class ToolRecord:
    name: str
    arguments: dict[str, Any]
    output: str
    ok: bool


class Agent:
    def __init__(
        self,
        root: Path,
        config: Config,
        provider: OpenAICompatibleProvider,
        security: SecurityPolicy,
        *,
        scratchpad: str | Path | None = None,
        depth: int = 0,
        max_depth: int = 2,
        max_steps: int = 40,
        allowed_tools: list[str] | None = None,
        deny_write_globs: tuple[str, ...] = (),
        interactive: bool = True,
        auto_approve: bool = False,
        portal_mode: bool = False,
        verbose: bool = False,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.root = root.resolve()
        self.config = config
        self.provider = provider
        self.security = security
        self.scratchpad = Path(
            scratchpad or tempfile.mkdtemp(prefix="jobsearch-")
        ).resolve()
        self.scratchpad.mkdir(parents=True, exist_ok=True)
        self.depth = depth
        self.max_depth = max_depth
        self.max_steps = max_steps
        self.portal_mode = bool(portal_mode)
        if self.portal_mode:
            allowed = set(allowed_tools) if allowed_tools else set(PORTAL_ALLOWED_TOOLS)
            self.allowed_tools = (allowed & PORTAL_ALLOWED_TOOLS) - PORTAL_DENIED_TOOLS
        else:
            self.allowed_tools = set(allowed_tools) if allowed_tools else None
        self.deny_write_globs = tuple(deny_write_globs)
        self.interactive = interactive
        self.auto_approve = False if self.portal_mode else auto_approve
        self.verbose = verbose
        self.log = log
        self.fatal_error: str | None = None
        self.tool_history: list[ToolRecord] = []

    def _trace(self, message: str) -> None:
        if not self.verbose:
            return
        if self.log is not None:
            self.log(message)
        else:
            ui.warn(message)

    def execute(self, name: str, arguments: dict[str, Any]) -> str:
        if self.portal_mode and name in PORTAL_DENIED_TOOLS:
            return f"ERROR: tool {name} tidak tersedia untuk agent portal."
        if self.allowed_tools is not None and name not in self.allowed_tools:
            return f"ERROR: tool {name} tidak diizinkan untuk agent ini."
        if name in {"Write", "Edit"} and self.deny_write_globs and isinstance(arguments, dict):
            resolved = self.security._resolve(str(arguments.get("file_path", "")))
            if resolved is not None:
                rel = self.security._relative(resolved)
                if any(fnmatch.fnmatch(rel, pat) for pat in self.deny_write_globs):
                    return (
                        f"ERROR: menulis {rel} dilarang pada mode non-interaktif "
                        "sebelum persetujuan pengguna di portal."
                    )
        decision, reason = self.security.check(name, arguments)
        if decision == Decision.DENY:
            return f"ERROR: ditolak oleh kebijakan: {reason}"
        if decision == Decision.ASK:
            if self.auto_approve:
                pass
            elif self.interactive:
                if not ui.confirm(f"Izinkan {name}? ({reason})", default=False):
                    return f"ERROR: pengguna menolak {name} ({reason})"
            else:
                return (
                    f"ERROR: {name} membutuhkan persetujuan pengguna ({reason}). "
                    "Jalankan secara interaktif atau pakai --yes."
                )
        self._trace(f"[tool] {name}")
        try:
            output = agent_tools.execute(self, name, arguments)
        except CriticalToolError as exc:
            self.fatal_error = str(exc)
            output = f"ERROR: {exc}"
        except Exception as exc:  # noqa: BLE001 - the model gets a readable error
            output = f"ERROR: {type(exc).__name__}: {exc}"
        if len(output) > MAX_TOOL_OUTPUT:
            output = output[:MAX_TOOL_OUTPUT] + "\n... [output dipotong]"
        self.tool_history.append(
            ToolRecord(
                name=name,
                arguments=dict(arguments) if isinstance(arguments, dict) else {},
                output=output,
                ok=not output.startswith("ERROR:"),
            )
        )
        return output

    def run(self, system_prompt: str, user_prompt: str) -> AgentRun:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        last_text = ""
        tools = agent_tools.schemas(self.allowed_tools)
        for step in range(1, self.max_steps + 1):
            self._trace(f"[agent] langkah {step}/{self.max_steps}: memanggil LLM")
            try:
                message = self.provider.chat(messages, tools=tools)
            except JobSearchError as exc:
                return AgentRun(text=f"ERROR: {exc}", ok=False, steps=step)
            message.setdefault("role", "assistant")
            messages.append(message)
            calls = self.provider.tool_calls(message)
            last_text = str(message.get("content") or "").strip()
            if not calls:
                return AgentRun(text=last_text, ok=bool(last_text), steps=step)
            for call in calls:
                result = self.execute(call.name, call.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": result,
                    }
                )
                if self.fatal_error:
                    return AgentRun(
                        text=f"ERROR: {self.fatal_error}",
                        ok=False,
                        steps=step,
                    )
        return AgentRun(
            text=last_text
            or f"ERROR: batas {self.max_steps} langkah agent tercapai tanpa jawaban akhir.",
            ok=False,
            steps=self.max_steps,
        )
