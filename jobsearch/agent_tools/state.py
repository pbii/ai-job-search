"""Tool handlers for deterministic scrape/rank state writes."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from .. import scoring, workflow_state

if TYPE_CHECKING:
    from ..agent import Agent


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def scrape_candidates(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.scrape_candidates(
            agent.root, agent.scratchpad, args.get("results")
        )
    )


def scrape_store(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.scrape_store(agent.root, agent.scratchpad, args.get("results"))
    )


def scrape_history(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.scrape_history(
            agent.root,
            str(args.get("portal", "")),
            str(args.get("domain", "")),
        )
    )


def make_job_key(agent: "Agent", args: dict[str, Any]) -> str:
    return workflow_state.make_key(
        agent.root,
        str(args.get("company", "")),
        str(args.get("title", "")),
        str(args.get("url", "")),
    )


def rank_candidates(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.rank_candidates(
            agent.root,
            all_jobs=bool(args.get("all")),
            focus=args.get("focus"),
            limit=int(args.get("limit", 10) or 10),
        )
    )


def rank_sweep(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.rank_sweep(
            agent.root,
            write=bool(args.get("write")),
            exclude=args.get("exclude"),
        )
    )


def _profile(agent: "Agent") -> dict[str, Any]:
    profile = scoring.profile_from_repo(agent.root)
    profile["weights"] = agent.config.scoring.as_dict()
    return profile


def score_posting(agent: "Agent", args: dict[str, Any]) -> str:
    try:
        result = scoring.score_posting(_profile(agent), args)
    except ValueError as exc:
        return f"ERROR: {exc}"
    return _json(result.to_dict())


def record_application(agent: "Agent", args: dict[str, Any]) -> str:
    decision = str(args.get("decision", "applied"))
    if decision not in {"applied", "skipped_not_fit"}:
        return "ERROR: decision harus 'applied' atau 'skipped_not_fit'"
    company = str(args.get("company", "")).strip()
    role = str(args.get("role", "")).strip()
    if not company or not role:
        return "ERROR: RecordApplication butuh company dan role"
    if decision == "applied":
        if not str(args.get("cv_file", "")).strip() or not str(
            args.get("cover_letter_file", "")
        ).strip():
            return "ERROR: RecordApplication applied butuh cv_file dan cover_letter_file"
    return _json(
        {
            "staged": True,
            "decision": decision,
            "company": company,
            "role": role,
            "message": "finalizer akan menulis state setelah command selesai",
        }
    )


def record_outcome(agent: "Agent", args: dict[str, Any]) -> str:
    company = str(args.get("company", "")).strip()
    role = str(args.get("role", "")).strip()
    status = str(args.get("status", "")).strip()
    if not company or not role or not status:
        return "ERROR: RecordOutcome butuh company, role dan status"
    return _json(
        {
            "staged": True,
            "company": company,
            "role": role,
            "status": status,
            "message": "finalizer akan menulis tracker setelah command selesai",
        }
    )


def rank_apply(agent: "Agent", args: dict[str, Any]) -> str:
    return _json(
        workflow_state.rank_apply_scored(
            agent.root,
            agent.scratchpad,
            args.get("results"),
            _profile(agent),
            dry_run=bool(args.get("dry_run")),
        )
    )
