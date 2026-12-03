"""Structured candidate profile parser for the browser autofill extension."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

PRIMARY_PROFILE_REL = ".claude/skills/job-application-assistant/01-candidate-profile.md"
FALLBACK_PROFILE_REL = "CLAUDE.md"

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_BRACKET_TOKEN_RE = re.compile(r"\[[^\]\n]+\](?!\()")
_KV_LINE_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*]+?):\*\*\s*(.*)$")

_EXACT_PLACEHOLDERS = {
    "",
    "-",
    "--",
    "—",
    "?",
    "n/a",
    "na",
    "none",
    "null",
    "tbd",
    "todo",
    "optional",
    "[optional]",
}

_IDENTITY_KEY_MAP = {
    "name": "name",
    "full name": "name",
    "location": "location",
    "city": "city",
    "country": "country",
    "phone": "phone",
    "telephone": "phone",
    "mobile": "phone",
    "email": "email",
    "e-mail": "email",
    "linkedin": "linkedin",
    "github": "github",
    "portfolio": "portfolio",
    "website": "website",
    "status": "status",
    "current status": "status",
    "constraints": "constraints",
    "work authorization": "work_authorization",
    "work_authorization": "work_authorization",
    "visa": "work_authorization",
    "sponsorship": "work_authorization",
    "salary expectation": "salary_expectation",
    "salary_expectation": "salary_expectation",
    "expected salary": "salary_expectation",
    "salary": "salary_expectation",
    "availability": "availability",
    "notice period": "availability",
    "target role": "target_role",
    "target roles": "target_role",
}


def is_placeholder(value: str) -> bool:
    """Return True if *value* is empty, a template token, or a sentinel placeholder."""
    cleaned = re.sub(r"[*_`]+", "", value or "").strip()
    lowered = cleaned.lower()
    if lowered in _EXACT_PLACEHOLDERS:
        return True
    if cleaned.startswith("<") and cleaned.endswith(">"):
        return True
    # Treat markdown links [Label](url) as real unless label or url itself has placeholders.
    unlinked = _MD_LINK_RE.sub(r"\1 \2", cleaned)
    if _BRACKET_TOKEN_RE.search(unlinked):
        return True
    if re.search(r"\[[A-Z0-9_ /\-]{2,}\]", cleaned):
        return True
    if "example.com" in lowered or "your-profile" in lowered or "your-username" in lowered:
        return True
    return False


def _clean_value(raw: str) -> str:
    """Normalize Markdown emphasis and return '' for placeholder values."""
    text = raw.strip()
    link_match = _MD_LINK_RE.fullmatch(text)
    if link_match:
        label, url = link_match.group(1).strip(), link_match.group(2).strip()
        if is_placeholder(url) and is_placeholder(label):
            return ""
        text = url if url.startswith(("http://", "https://")) else label
    text = re.sub(r"^\*\*(.+?)\*\*$", r"\1", text).strip()
    return "" if is_placeholder(text) else text


def _strip_comments(markdown_text: str) -> str:
    return _HTML_COMMENT_RE.sub("", markdown_text)


def _split_sections(text: str) -> dict[str, str]:
    """Split Markdown by level-2/3 sections we care about while preserving lines."""
    sections: dict[str, list[str]] = {}
    current = "_root"
    sections[current] = []
    for line in text.splitlines():
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            current = h2.group(1).strip().lower()
            sections.setdefault(current, [])
            continue
        sections[current].append(line)
    return {key: "\n".join(lines) for key, lines in sections.items()}


def _split_name(full_name: str) -> tuple[str, str]:
    parts = [part for part in full_name.strip().split() if part]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _split_location(location: str) -> tuple[str, str]:
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return "", ""


def _parse_identity(section_text: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    identity: dict[str, str] = {}
    languages: list[dict[str, str]] = []
    in_languages = False
    for line in section_text.splitlines():
        h3 = re.match(r"^###\s+(.+?)\s*$", line)
        if h3:
            in_languages = "language" in h3.group(1).strip().lower()
            continue
        if in_languages and line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2 and not all(set(c) <= {"-", ":"} for c in cells):
                if cells[0].lower() == "language":
                    continue
                lang = _clean_value(cells[0])
                level = _clean_value(cells[1])
                notes = _clean_value(cells[2]) if len(cells) > 2 else ""
                if lang and level:
                    entry: dict[str, str] = {"language": lang, "level": level}
                    if notes:
                        entry["notes"] = notes
                    languages.append(entry)
            continue
        kv = _KV_LINE_RE.match(line)
        if not kv:
            continue
        raw_key = kv.group(1).strip().lower()
        key = _IDENTITY_KEY_MAP.get(raw_key)
        if not key:
            continue
        val = _clean_value(kv.group(2))
        if val:
            identity[key] = val
    return identity, languages


def _parse_education(section_text: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 3 or all(set(c) <= {"-", ":"} for c in cells if c):
            continue
        if cells[0].lower().strip("*") == "degree":
            continue
        degree = _clean_value(cells[0])
        period = _clean_value(cells[1])
        institution = _clean_value(cells[2])
        topics = _clean_value(cells[3]) if len(cells) > 3 else ""
        if not (degree or institution):
            continue
        item: dict[str, str] = {}
        if degree:
            item["degree"] = degree
        if period:
            item["period"] = period
        if institution:
            item["institution"] = institution
        if topics:
            item["topics"] = topics
        rows.append(item)
    return rows


def _parse_entries(section_text: str, *, mode: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in section_text.splitlines():
        h3 = re.match(r"^###\s+(.+?)\s*$", line)
        if h3:
            if current:
                entries.append(current)
            heading = h3.group(1).strip()
            current = None
            if is_placeholder(heading):
                continue
            if mode == "experience":
                match = re.match(r"^(.*?)\s+-\s+(.*?)\s*\(([^)]+)\)\s*$", heading)
                if match:
                    title = _clean_value(match.group(1))
                    company = _clean_value(match.group(2))
                    period = _clean_value(match.group(3))
                    if title or company:
                        current = {"bullets": []}
                        if title:
                            current["title"] = title
                        if company:
                            current["company"] = company
                        if period:
                            current["period"] = period
                else:
                    clean_h = _clean_value(heading)
                    if clean_h:
                        current = {"title": clean_h, "bullets": []}
            else:
                match = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", heading)
                if match:
                    name = _clean_value(match.group(1))
                    period = _clean_value(match.group(2))
                    if name:
                        current = {"name": name, "bullets": []}
                        if period:
                            current["period"] = period
                else:
                    clean_h = _clean_value(heading)
                    if clean_h:
                        current = {"name": clean_h, "bullets": []}
            continue
        if current is None:
            continue
        bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
        if bullet:
            text = _clean_value(bullet.group(1))
            if text:
                current["bullets"].append(text)
    if current:
        entries.append(current)
    # Remove empty bullet lists unless no description exists; keep valid items only.
    cleaned: list[dict[str, Any]] = []
    for item in entries:
        if not item.get("bullets"):
            item.pop("bullets", None)
        cleaned.append(item)
    return cleaned


def _parse_skills(section_text: str) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    all_skills: list[str] = []
    seen: set[str] = set()
    current_group = "general"

    def _add_skill(group: str, token: str) -> None:
        cleaned = _clean_value(token)
        if not cleaned:
            return
        groups.setdefault(group, [])
        if cleaned not in groups[group]:
            groups[group].append(cleaned)
        lowered = cleaned.lower()
        if lowered not in seen:
            seen.add(lowered)
            all_skills.append(cleaned)

    for line in section_text.splitlines():
        h3 = re.match(r"^###\s+(.+?)\s*$", line)
        if h3:
            slug = re.sub(r"[^a-z0-9]+", "_", h3.group(1).strip().lower()).strip("_")
            current_group = slug or "general"
            continue
        kv = _KV_LINE_RE.match(line)
        if kv:
            raw_vals = kv.group(2).strip()
            for item in re.split(r"[,;]", raw_vals):
                _add_skill(current_group, item)
            continue
        bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
        if bullet:
            raw_vals = bullet.group(1).strip()
            for item in re.split(r"[,;]", raw_vals):
                _add_skill(current_group, item)

    if not all_skills:
        return {}
    result: dict[str, Any] = dict(groups)
    result["all"] = all_skills
    return result


def _parse_markdown_profile(text: str) -> dict[str, Any]:
    sections = _split_sections(_strip_comments(text))
    identity: dict[str, str] = {}
    languages: list[dict[str, str]] = []
    education: list[dict[str, str]] = []
    experience: list[dict[str, Any]] = []
    projects: list[dict[str, Any]] = []
    skills: dict[str, Any] = {}

    for name, body in sections.items():
        if name in {"identity", "candidate profile", "profile", "target preferences"}:
            parsed_id, parsed_lang = _parse_identity(body)
            for k, v in parsed_id.items():
                identity.setdefault(k, v)
            if parsed_lang:
                languages.extend(parsed_lang)
        elif "language" in name:
            _, parsed_lang = _parse_identity("### Languages\n" + body)
            if parsed_lang:
                languages.extend(parsed_lang)
        elif "education" in name:
            education.extend(_parse_education(body))
        elif "experience" in name:
            experience.extend(_parse_entries(body, mode="experience"))
        elif "project" in name:
            projects.extend(_parse_entries(body, mode="projects"))
        elif "skill" in name:
            parsed_skills = _parse_skills(body)
            for k, vals in parsed_skills.items():
                if k == "all":
                    continue
                skills.setdefault(k, [])
                for v in vals:
                    if v not in skills[k]:
                        skills[k].append(v)
        else:
            # Allow extra preferences (availability/salary/work_authorization) in custom sections
            parsed_id, _ = _parse_identity(body)
            for k in ("work_authorization", "salary_expectation", "availability"):
                if k in parsed_id and k not in identity:
                    identity[k] = parsed_id[k]

    if "name" in identity:
        first, last = _split_name(identity["name"])
        if first:
            identity.setdefault("first_name", first)
        if last:
            identity.setdefault("last_name", last)
    if "location" in identity:
        city, country = _split_location(identity["location"])
        if city:
            identity.setdefault("city", city)
        if country:
            identity.setdefault("country", country)

    if skills:
        all_list: list[str] = []
        seen: set[str] = set()
        for vals in skills.values():
            for v in vals:
                if v.lower() not in seen:
                    seen.add(v.lower())
                    all_list.append(v)
        skills["all"] = all_list

    result: dict[str, Any] = {}
    if identity:
        result["identity"] = identity
    if languages:
        result["languages"] = languages
    if education:
        result["education"] = education
    if experience:
        result["experience"] = experience
    if projects:
        result["projects"] = projects
    if skills:
        result["skills"] = skills
    return result


def parse_candidate_profile(root: Path) -> dict[str, Any]:
    """Parse candidate Markdown profile into non-empty structured fields."""
    sources_used: list[str] = []
    merged: dict[str, Any] = {}

    for rel in (PRIMARY_PROFILE_REL, FALLBACK_PROFILE_REL):
        path = root / rel
        if not path.is_file():
            continue
        parsed = _parse_markdown_profile(path.read_text(encoding="utf-8"))
        sources_used.append(rel)
        if "identity" in parsed:
            id_bucket = merged.setdefault("identity", {})
            for k, v in parsed["identity"].items():
                id_bucket.setdefault(k, v)
        for list_key in ("languages", "education", "experience", "projects"):
            if parsed.get(list_key) and list_key not in merged:
                merged[list_key] = parsed[list_key]
        if parsed.get("skills") and "skills" not in merged:
            merged["skills"] = parsed["skills"]

    if sources_used:
        merged["source"] = sources_used[0]
    return merged
