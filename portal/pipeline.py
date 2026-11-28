"""Background-job adapters that reuse the jobsearch CLI workflow."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from jobsearch.cli import execute_agent_command

from .errors import PortalError


class PipelineError(PortalError):
    pass


def _args(state: Any) -> SimpleNamespace:
    return SimpleNamespace(
        config=getattr(state, "config_path", None),
        model=None,
        max_steps=40,
        yes=True,
        verbose=False,
    )


def _execute(name: str, extra: list[str], state: Any, log):
    execution = execute_agent_command(
        name,
        extra,
        _args(state),
        state.root,
        log=log,
        interactive=False,
    )
    if execution.exit_code != 0:
        raise PipelineError(execution.text or f"{name} gagal")
    return execution


def _summary(execution) -> str:
    return execution.finalizer.summary if execution.finalizer is not None else ""


def run_scrape(state: Any, log) -> dict:
    execution = _execute("scrape", [], state, log)
    return {"summary": _summary(execution)}


def run_rank(state: Any, log) -> dict:
    execution = _execute("rank", [], state, log)
    return {"summary": _summary(execution)}


def run_apply(state: Any, url: str, log) -> dict:
    execution = _execute("apply", [url], state, log)
    result = {
        "summary": _summary(execution),
        "decision": None,
        "company": None,
        "role": None,
        "cv_file": None,
        "cover_letter_file": None,
    }
    records = [
        record
        for record in execution.tool_history
        if record.name == "RecordApplication" and record.ok
    ]
    if records:
        args = records[-1].arguments
        result.update(
            {
                "decision": args.get("decision", "applied"),
                "company": args.get("company"),
                "role": args.get("role"),
                "cv_file": args.get("cv_file"),
                "cover_letter_file": args.get("cover_letter_file"),
            }
        )
    return result
