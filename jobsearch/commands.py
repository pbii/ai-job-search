"""Mapping from CLI command names to the canonical workflow markdown."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentCommand:
    name: str
    path: str
    help: str
    kind: str = "command"


AGENT_COMMANDS: dict[str, AgentCommand] = {
    "setup": AgentCommand(
        "setup",
        ".claude/commands/setup.md",
        "bangun profil dari dokumen, CV, atau wawancara",
    ),
    "scrape": AgentCommand(
        "scrape",
        ".claude/skills/job-scraper/SKILL.md",
        "cari lowongan baru (portal CLI atau WebSearch)",
        kind="skill",
    ),
    "rank": AgentCommand(
        "rank",
        ".claude/commands/rank.md",
        "nilai dan urutkan lowongan hasil scrape",
    ),
    "apply": AgentCommand(
        "apply",
        ".claude/commands/apply.md",
        "evaluasi fit lalu tulis CV + cover letter",
    ),
    "reset": AgentCommand(
        "reset",
        ".claude/commands/reset.md",
        "hapus data profil atau dokumen (dengan konfirmasi)",
    ),
    "interview": AgentCommand(
        "interview",
        ".claude/commands/interview.md",
        "siapkan paket persiapan wawancara",
    ),
    "outcome": AgentCommand(
        "outcome",
        ".claude/commands/outcome.md",
        "catat hasil lamaran, follow-up, dan arsip",
    ),
    "expand": AgentCommand(
        "expand",
        ".claude/commands/expand.md",
        "tambah kompetensi dari dokumen dan profil publik",
    ),
    "upskill": AgentCommand(
        "upskill",
        ".claude/skills/upskill/SKILL.md",
        "petakan skill gap dan rencana belajar",
        kind="skill",
    ),
    "add-portal": AgentCommand(
        "add-portal",
        ".claude/commands/add-portal.md",
        "buat skill pencarian untuk job portal lokal",
    ),
    "add-template": AgentCommand(
        "add-template",
        ".claude/commands/add-template.md",
        "daftarkan template CV/cover letter sendiri",
    ),
    "gmail-sync": AgentCommand(
        "gmail-sync",
        ".claude/commands/gmail-sync.md",
        "usulkan update status lamaran dari Gmail",
    ),
    "notion-sync": AgentCommand(
        "notion-sync",
        ".claude/commands/notion-sync.md",
        "publikasikan pipeline ke Notion (read-only)",
    ),
}
