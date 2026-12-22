"""Tool registry for the agent loop."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from . import bash, files, integrations, interaction, state, web
from .schemas import SCHEMAS

if TYPE_CHECKING:
    from ..agent import Agent

Handler = Callable[["Agent", dict[str, Any]], str]


@dataclass(frozen=True)
class ToolSpec:
    schema: dict[str, Any]
    handler: Handler


TOOLS: dict[str, ToolSpec] = {
    "Read": ToolSpec(SCHEMAS["Read"], files.read),
    "Write": ToolSpec(SCHEMAS["Write"], files.write),
    "Edit": ToolSpec(SCHEMAS["Edit"], files.edit),
    "Glob": ToolSpec(SCHEMAS["Glob"], files.glob),
    "Grep": ToolSpec(SCHEMAS["Grep"], files.grep),
    "Bash": ToolSpec(SCHEMAS["Bash"], bash.run),
    "WebFetch": ToolSpec(SCHEMAS["WebFetch"], web.fetch),
    "WebSearch": ToolSpec(SCHEMAS["WebSearch"], web.search),
    "AskUserQuestion": ToolSpec(SCHEMAS["AskUserQuestion"], interaction.ask_user),
    "Agent": ToolSpec(SCHEMAS["Agent"], interaction.spawn_agent),
    "Task": ToolSpec(SCHEMAS["Task"], interaction.spawn_agent),
    "Skill": ToolSpec(SCHEMAS["Skill"], interaction.skill),
    "GmailLabels": ToolSpec(SCHEMAS["GmailLabels"], integrations.gmail_labels),
    "GmailSearch": ToolSpec(SCHEMAS["GmailSearch"], integrations.gmail_search),
    "GmailGet": ToolSpec(SCHEMAS["GmailGet"], integrations.gmail_get),
    "NotionAPI": ToolSpec(SCHEMAS["NotionAPI"], integrations.notion_api),
    "ScrapeCandidates": ToolSpec(SCHEMAS["ScrapeCandidates"], state.scrape_candidates),
    "ScrapeStore": ToolSpec(SCHEMAS["ScrapeStore"], state.scrape_store),
    "ScrapeHistory": ToolSpec(SCHEMAS["ScrapeHistory"], state.scrape_history),
    "MakeJobKey": ToolSpec(SCHEMAS["MakeJobKey"], state.make_job_key),
    "RankCandidates": ToolSpec(SCHEMAS["RankCandidates"], state.rank_candidates),
    "RankSweep": ToolSpec(SCHEMAS["RankSweep"], state.rank_sweep),
    "ScorePosting": ToolSpec(SCHEMAS["ScorePosting"], state.score_posting),
    "RankApply": ToolSpec(SCHEMAS["RankApply"], state.rank_apply),
    "RecordApplication": ToolSpec(SCHEMAS["RecordApplication"], state.record_application),
    "RecordOutcome": ToolSpec(SCHEMAS["RecordOutcome"], state.record_outcome),
    "WriteArtifact": ToolSpec(SCHEMAS["WriteArtifact"], files.write_artifact),
}


def schemas(allowed: set[str] | None = None) -> list[dict[str, Any]]:
    names = TOOLS.keys() if allowed is None else (name for name in TOOLS if name in allowed)
    return [TOOLS[name].schema for name in names]


def execute(agent: "Agent", name: str, arguments: dict[str, Any]) -> str:
    spec = TOOLS.get(name)
    if spec is None:
        return f"ERROR: tool tidak dikenal: {name}"
    return spec.handler(agent, arguments)
