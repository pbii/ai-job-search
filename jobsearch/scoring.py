"""Deterministic job-fit scoring.

The LLM assesses the four weighted dimensions (technical, experience,
behavioral, career) and supplies veto evidence. This module owns the arithmetic,
the verdict bands and the hard veto rules. Nothing here calls a model.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

DIMENSIONS = ("technical", "experience", "behavioral", "career")

# Defaults from 04-job-evaluation.md's Weighting section (percentages).
DEFAULT_WEIGHTS: dict[str, float] = {
    "technical": 30.0,
    "experience": 25.0,
    "behavioral": 15.0,
    "career": 30.0,
}

GATE_VALUES = ("PASS", "FAIL", "FLAG")

# Thresholds from 04-job-evaluation.md, inclusive lower bound.
BANDS: tuple[tuple[int, str], ...] = (
    (75, "Strong Fit"),
    (60, "Good Fit"),
    (45, "Moderate Fit"),
    (30, "Weak Fit"),
    (0, "Poor Fit"),
)

PROFILE_FILE = ".claude/skills/job-application-assistant/01-candidate-profile.md"


@dataclass(frozen=True)
class ScoreResult:
    scores: dict[str, float]
    reasons: dict[str, str]
    weights: dict[str, float]
    total: int
    verdict: str
    vetoed: bool
    shortlisted: bool
    veto_status: str
    veto_reasons: list[str]
    flags: list[str]
    location_verdict: str
    language_gate: str
    language_note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "scores": dict(self.scores),
            "reasons": dict(self.reasons),
            "weights": dict(self.weights),
            "total": self.total,
            "verdict": self.verdict,
            "vetoed": self.vetoed,
            "shortlisted": self.shortlisted,
            "veto_status": self.veto_status,
            "veto_reasons": list(self.veto_reasons),
            "flags": list(self.flags),
            "location_verdict": self.location_verdict,
            "language_gate": self.language_gate,
            "language_note": self.language_note,
        }


def _number(value: Any, dimension: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"skor '{dimension}' harus berupa angka 0-100")
    if not 0 <= value <= 100:
        raise ValueError(f"skor '{dimension}' harus di antara 0 dan 100")
    return float(value)


def normalize_weights(weights: dict[str, Any] | None) -> dict[str, float]:
    merged = dict(DEFAULT_WEIGHTS)
    if weights is not None:
        if not isinstance(weights, dict):
            raise ValueError("weights harus berupa objek")
        for name, value in weights.items():
            if name not in DIMENSIONS:
                raise ValueError(f"dimensi bobot tidak dikenal: {name}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"bobot '{name}' harus berupa angka")
            if value < 0:
                raise ValueError(f"bobot '{name}' tidak boleh negatif")
            merged[name] = float(value)
    if sum(merged.values()) <= 0:
        raise ValueError("total bobot harus lebih dari 0")
    return merged


def band(total: int) -> str:
    for floor, name in BANDS:
        if total >= floor:
            return name
    return "Poor Fit"


def _gate(posting: dict[str, Any], key: str) -> str:
    value = posting.get(key)
    if not isinstance(value, str) or value.strip().upper() not in GATE_VALUES:
        raise ValueError(f"{key} harus PASS, FAIL atau FLAG")
    return value.strip().upper()


def _language_name(item: Any) -> str:
    if isinstance(item, dict):
        value = item.get("language") or item.get("name") or item.get("lang")
    else:
        value = item
    return str(value or "").strip()


def _normalise_language(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold().strip()


def _profile_languages(profile: dict[str, Any]) -> set[str]:
    raw = profile.get("languages")
    names: list[str] = []
    if isinstance(raw, dict):
        names = [str(name) for name in raw]
    elif isinstance(raw, list):
        names = [_language_name(item) for item in raw]
    return {_normalise_language(name) for name in names if name.strip()}


def _required_languages(posting: dict[str, Any]) -> list[str]:
    raw = posting.get("required_languages")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("required_languages harus berupa array")
    names = [_language_name(item) for item in raw]
    return [name for name in names if name]


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def score_posting(
    profile: dict[str, Any],
    posting: dict[str, Any],
    *,
    weights: dict[str, Any] | None = None,
) -> ScoreResult:
    """Score one assessed posting against the candidate profile.

    ``posting`` is the LLM's structured assessment: per-dimension scores,
    per-dimension reasons, the location/language gate verdicts, and optional
    structured evidence (required languages, relocation requirement).
    """
    if not isinstance(profile, dict):
        raise ValueError("profile harus berupa objek")
    if not isinstance(posting, dict):
        raise ValueError("posting harus berupa objek")

    raw_scores = posting.get("scores")
    if not isinstance(raw_scores, dict):
        raise ValueError("posting.scores harus berupa objek")
    scores = {
        dimension: _number(raw_scores.get(dimension), dimension)
        for dimension in DIMENSIONS
    }

    raw_reasons = posting.get("reasons")
    reasons = raw_reasons if isinstance(raw_reasons, dict) else {}
    reason_text = {}
    for dimension in DIMENSIONS:
        text = reasons.get(dimension)
        reason_text[dimension] = (
            str(text).strip()[:500] if text else f"{scores[dimension]:g}/100"
        )

    used_weights = normalize_weights(weights if weights is not None else profile.get("weights"))
    numerator = sum(
        Fraction(str(scores[dimension])) * Fraction(str(used_weights[dimension]))
        for dimension in DIMENSIONS
    )
    denominator = sum(Fraction(str(used_weights[dimension])) for dimension in DIMENSIONS)
    total = int(numerator / denominator + Fraction(1, 2))

    location = _gate(posting, "location_verdict")
    language = _gate(posting, "language_gate")
    veto_reasons: list[str] = []
    flags: list[str] = []
    language_note_parts: list[str] = []

    note = posting.get("language_note")
    if isinstance(note, str) and note.strip():
        language_note_parts.append(note.strip())

    if bool(posting.get("requires_relocation")):
        if location != "FAIL":
            location = "FAIL"
            veto_reasons.append("location: posting requires relocation")

    if location == "FAIL":
        veto_reasons.append("location: di luar cakupan")
    elif location == "FLAG":
        flags.append("location: perlu ditinjau (travel/relokasi)")

    required = _required_languages(posting)
    declared = _profile_languages(profile)
    if required:
        if not declared:
            language = "FAIL"
            veto_reasons.append("language: profil bahasa tidak tersedia")
            language_note_parts.append(
                "bahasa yang diminta: " + ", ".join(required)
            )
        else:
            missing = [
                name for name in required if _normalise_language(name) not in declared
            ]
            if missing:
                language = "FAIL"
                veto_reasons.append(
                    "language: tidak ada di profil: " + ", ".join(missing)
                )
                language_note_parts.append(
                    "bahasa yang diminta: " + ", ".join(required)
                )

    if language == "FAIL":
        veto_reasons.append("language: requirement tidak dipenuhi")
    elif language == "FLAG":
        flags.append("language: level mungkin di atas level profil")

    veto_reasons = _dedupe(veto_reasons)
    flags = _dedupe(flags)
    vetoed = bool(veto_reasons)
    veto_status = "FAIL" if vetoed else ("FLAG" if flags else "PASS")

    return ScoreResult(
        scores=scores,
        reasons=reason_text,
        weights=used_weights,
        total=total,
        verdict=band(total),
        vetoed=vetoed,
        shortlisted=not vetoed,
        veto_status=veto_status,
        veto_reasons=veto_reasons,
        flags=flags,
        location_verdict=location,
        language_gate=language,
        language_note="; ".join(language_note_parts),
    )


def _parse_table(lines: list[str], start: int) -> dict[str, str]:
    languages: dict[str, str] = {}
    started = False
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            if started:
                break
            continue
        if stripped.startswith("#"):
            break
        if not stripped.startswith("|"):
            if started:
                break
            continue
        started = True
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        name, level = cells[0], cells[1]
        if not name or name.lower() == "language":
            continue
        if set(name) <= {"-", ":"} or set(level) <= {"-", ":"}:
            continue
        if "[" in name or "[" in level:
            continue
        languages[name] = level
    return languages


def _languages_from_markdown(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for index, line in enumerate(lines):
        marker = line.strip()
        if marker.startswith("### Languages") or marker.startswith("**Languages:**"):
            parsed = _parse_table(lines, index + 1)
            if parsed:
                return parsed
    return {}


def profile_from_repo(root: Path) -> dict[str, Any]:
    """Read the candidate's declared languages from the canonical profile."""
    for relative in (PROFILE_FILE, "CLAUDE.md"):
        languages = _languages_from_markdown(root / relative)
        if languages:
            return {"languages": languages}
    return {"languages": {}}
