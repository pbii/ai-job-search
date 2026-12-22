"""AskUserQuestion, Skill and Agent (subagent) handlers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import ui
from ..errors import CriticalToolError

if TYPE_CHECKING:
    from ..agent import Agent

SKILL_ALIASES = {"scrape": "job-scraper"}


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    data: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" not in line or line.startswith((" ", "\t")):
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip()
    return data, parts[2].lstrip("\n")


def _safe_name(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    name = Path(value.strip()).name
    if name in {"", ".", ".."}:
        return None
    return name


def ask_user(agent: "Agent", args: dict[str, Any]) -> str:
    questions = args.get("questions")
    if not isinstance(questions, list) or not questions:
        return "ERROR: questions wajib berisi minimal satu pertanyaan."
    if not agent.interactive:
        return (
            "ERROR: terminal tidak interaktif. Tulis pertanyaan ini di jawaban akhir "
            "agar pengguna bisa menjawabnya secara manual."
        )

    answers: dict[str, str] = {}
    for question in questions:
        if not isinstance(question, dict):
            continue
        text = str(question.get("question", "")).strip()
        header = str(question.get("header", "Question")).strip()
        options = question.get("options") or []
        if text:
            print(f"\n[{header}] {text}")
        if options:
            for index, option in enumerate(options, start=1):
                label = option.get("label", "") if isinstance(option, dict) else str(option)
                description = option.get("description", "") if isinstance(option, dict) else ""
                print(f"  {index}. {label}" + (f" - {description}" if description else ""))
            prompt = "Pilih nomor"
            if question.get("multiSelect"):
                prompt += " (boleh beberapa, pisahkan koma)"
            raw = ui.ask(prompt, "")
            if question.get("multiSelect"):
                chosen = []
                for token in raw.replace(",", " ").split():
                    if token.isdigit() and 1 <= int(token) <= len(options):
                        chosen.append(str(options[int(token) - 1].get("label", token)))
                answers[text or header] = ", ".join(chosen) if chosen else raw
            else:
                if raw.isdigit() and 1 <= int(raw) <= len(options):
                    answers[text or header] = str(options[int(raw) - 1].get("label", raw))
                else:
                    answers[text or header] = raw
        else:
            answers[text or header] = ui.ask(text or header, "")
    return json.dumps({"answers": answers}, ensure_ascii=False, indent=2)


def skill(agent: "Agent", args: dict[str, Any]) -> str:
    name = _safe_name(args.get("name"))
    if name is None:
        return "ERROR: name skill wajib diisi."
    name = SKILL_ALIASES.get(name, name)
    for base in (agent.root / ".claude" / "skills", agent.root / ".agents" / "skills"):
        path = base / name / "SKILL.md"
        if path.exists():
            extra = args.get("args")
            body = path.read_text(encoding="utf-8")
            heading = f"Skill loaded: {name} ({path})\n\n"
            if extra:
                heading += f"Invocation arguments: {extra}\n\n"
            return heading + body
    available = sorted(
        path.parent.name
        for base in (agent.root / ".claude" / "skills", agent.root / ".agents" / "skills")
        if base.is_dir()
        for path in base.glob("*/SKILL.md")
    )
    return f"ERROR: skill {name!r} tidak ditemukan. Tersedia: {', '.join(available) or '(tidak ada)'}"


def spawn_agent(agent: "Agent", args: dict[str, Any]) -> str:
    subagent_type = _safe_name(args.get("subagent_type"))
    prompt = args.get("prompt")
    description = str(args.get("description", "")).strip()
    if subagent_type is None or not isinstance(prompt, str) or not prompt.strip():
        return "ERROR: subagent_type dan prompt wajib diisi."
    if agent.depth >= agent.max_depth:
        return "ERROR: batas kedalaman subagent tercapai."

    path = agent.root / ".claude" / "agents" / f"{subagent_type}.md"
    if not path.exists():
        available = sorted(item.stem for item in (agent.root / ".claude" / "agents").glob("*.md"))
        return (
            f"ERROR: subagent {subagent_type!r} tidak ditemukan. "
            f"Tersedia: {', '.join(available) or '(tidak ada)'}"
        )
    meta, body = _frontmatter(path.read_text(encoding="utf-8"))
    allowed = [item.strip() for item in meta.get("tools", "").split(",") if item.strip()]

    from ..agent import Agent
    from ..prompts import core_system_prompt

    sub = Agent(
        root=agent.root,
        config=agent.config,
        provider=agent.provider,
        security=agent.security,
        scratchpad=agent.scratchpad,
        depth=agent.depth + 1,
        max_depth=agent.max_depth,
        max_steps=agent.max_steps,
        allowed_tools=allowed or None,
        interactive=agent.interactive,
        auto_approve=agent.auto_approve,
        portal_mode=getattr(agent, "portal_mode", False),
        verbose=agent.verbose,
    )
    system = (
        core_system_prompt(agent.root, agent.scratchpad)
        + "\n\n## Subagent definition\n\n"
        + body
    )
    user = f"{description}\n\n{prompt}" if description else prompt
    result = sub.run(system, user)
    if sub.fatal_error:
        raise CriticalToolError(f"subagent {subagent_type} gagal: {sub.fatal_error}")
    return result.text
