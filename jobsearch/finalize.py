"""Deterministic end-of-command state finalization.

The agent may forget a state tool; the CLI always runs the matching finalizer
after a successful agent run. Finalizers read structured tool arguments, write
through the existing repo tools/writers, and raise when the state cannot be
verified.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import scoring, tracker, workflow_state
from .config import Config
from .errors import CriticalToolError


@dataclass
class FinalizeResult:
    summary: str


def snapshot_outcomes(root: Path) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    base = root / "documents" / "applications"
    if not base.is_dir():
        return result
    for path in base.glob("*/outcome.md"):
        try:
            stat = path.stat()
        except OSError:
            continue
        result[str(path)] = (stat.st_mtime_ns, stat.st_size)
    return result


def _changed_outcomes(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
) -> list[Path]:
    changed = [
        Path(path)
        for path, signature in after.items()
        if before.get(path) != signature
    ]
    changed.extend(Path(path) for path in before if path not in after)
    return sorted(set(changed))


def _successful(agent: Any, name: str) -> list[Any]:
    history = getattr(agent, "tool_history", [])
    return [
        record
        for record in history
        if record.name == name and record.ok and isinstance(record.arguments, dict)
    ]


def _json_list(value: Any) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return value if isinstance(value, list) else []


def _merge_results(calls: list[Any]) -> list[dict]:
    merged: dict[str, dict] = {}
    for record in calls:
        for item in _json_list(record.arguments.get("results")):
            if not isinstance(item, dict):
                continue
            key = item.get("key")
            if isinstance(key, str) and key:
                merged[key] = item
    return list(merged.values())


def _enrich(hit: dict, today: str) -> dict:
    entry = dict(hit)
    entry["first_seen"] = entry.get("first_seen") or today
    entry["posted_date"] = entry.get("posted_date", entry.get("date"))
    entry["deadline"] = entry.get("deadline")
    entry["employment_type"] = entry.get("employment_type")
    status = entry.get("status")
    entry["status"] = status if status in {"new", "skipped", "expired", "unreachable"} else "new"
    if entry["status"] == "unreachable":
        entry["fit"] = None
        if not entry.get("last_fetch_error") and entry.get("fetch_error"):
            entry["last_fetch_error"] = entry.pop("fetch_error")
    else:
        fit = entry.get("fit") if entry.get("fit") in {"high", "medium", "low"} else "low"
        entry["fit"] = fit
    entry["portal"] = entry.get("portal") if isinstance(entry.get("portal"), str) else "unknown"
    source = (
        entry.get("source")
        if entry.get("source") in {"cli", "websearch", "ats_api", "manual_html"}
        else "websearch"
    )
    entry["source"] = source
    return entry


def finalize_scrape(agent: Any, root: Path) -> FinalizeResult:
    today = date.today().isoformat()
    store_calls = _successful(agent, "ScrapeStore")
    results: list[dict] = []
    seen = set()
    for record in store_calls:
        for item in _json_list(record.arguments.get("results")):
            if not isinstance(item, dict):
                continue
            identity = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
            if identity not in seen:
                seen.add(identity)
                results.append(item)
    if results:
        output = workflow_state.scrape_store(root, agent.scratchpad, results)
        return FinalizeResult(
            f"scrape: {len(output.get('added', []))} entri baru, "
            f"{output.get('already_seen', 0)} duplikat"
        )

    candidate_calls = _successful(agent, "ScrapeCandidates")
    valid_calls = [
        record
        for record in candidate_calls
        if isinstance(record.arguments.get("results"), list)
    ]
    if valid_calls:
        selected: list[dict] = []
        identities = set()
        for record in valid_calls:
            output = workflow_state.scrape_candidates(
                root, agent.scratchpad, record.arguments["results"]
            )
            for hit in output.get("selected", []):
                if not isinstance(hit, dict):
                    continue
                identity = json.dumps(hit, sort_keys=True, ensure_ascii=False, default=str)
                if identity not in identities:
                    identities.add(identity)
                    selected.append(hit)
        if not selected:
            return FinalizeResult("scrape: 0 kandidat baru (state sudah sinkron)")
        entries = [_enrich(hit, today) for hit in selected]
        output = workflow_state.scrape_store(root, agent.scratchpad, entries)
        return FinalizeResult(
            f"scrape: {len(output.get('added', []))} entri baru, "
            f"{output.get('already_seen', 0)} duplikat"
        )

    raise CriticalToolError(
        "scrape tidak menulis state: ScrapeCandidates/ScrapeStore tidak dipanggil dengan data terstruktur"
    )


def _rank_options(extra: list[str] | None) -> dict[str, Any]:
    options: dict[str, Any] = {"all": False, "focus": None, "limit": 10}
    tokens = list(extra or [])
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--all":
            options["all"] = True
        elif token == "--focus" and index + 1 < len(tokens):
            options["focus"] = tokens[index + 1]
            index += 1
        elif token == "--limit" and index + 1 < len(tokens):
            try:
                options["limit"] = int(tokens[index + 1])
            except ValueError:
                pass
            index += 1
        elif not token.startswith("-") and options["focus"] is None:
            options["focus"] = token
        index += 1
    return options


def finalize_rank(
    agent: Any,
    root: Path,
    config: Config,
    extra: list[str] | None = None,
) -> FinalizeResult:
    apply_calls = _successful(agent, "RankApply")
    results = _merge_results(apply_calls)

    candidate_calls = _successful(agent, "RankCandidates")
    if candidate_calls:
        last = candidate_calls[-1].arguments
        raw_limit = last.get("limit", 10)
        limit = 10 if raw_limit is None else int(raw_limit)
        candidates = workflow_state.rank_candidates(
            root,
            all_jobs=bool(last.get("all")),
            focus=last.get("focus"),
            limit=limit,
        )
    else:
        options = _rank_options(extra)
        candidates = workflow_state.rank_candidates(
            root,
            all_jobs=bool(options["all"]),
            focus=options["focus"],
            limit=int(options["limit"]),
        )
    eligible = int(candidates.get("eligible", 0))

    if results:
        profile = scoring.profile_from_repo(root)
        profile["weights"] = config.scoring.as_dict()
        output = workflow_state.rank_apply_scored(
            root, agent.scratchpad, results, profile
        )
        workflow_state.verify_rank_state(root, output)
        return FinalizeResult(
            f"rank: {len(output.get('ranked', []))} ranked, "
            f"{len(output.get('vetoed', []))} vetoed"
        )

    sweep_calls = _successful(agent, "RankSweep")
    if sweep_calls:
        last = sweep_calls[-1].arguments
        workflow_state.rank_sweep(
            root, write=True, exclude=last.get("exclude")
        )
        return FinalizeResult("rank: expiry sweep diterapkan")

    if eligible == 0:
        return FinalizeResult("rank: 0 kandidat untuk di-rank (no-op)")

    raise CriticalToolError(
        f"rank: {eligible} kandidat eligible tetapi RankApply/RankSweep tidak dipanggil; state tidak ditulis"
    )


def _rooted(root: Path, value: Any) -> Path:
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else root / path


def finalize_apply(agent: Any, root: Path) -> FinalizeResult:
    records = _successful(agent, "RecordApplication")
    if not records:
        raise CriticalToolError(
            "apply tidak memanggil RecordApplication; tracker/state tidak ditulis"
        )
    applied = 0
    skipped = 0
    for record in records:
        args = record.arguments
        decision = str(args.get("decision", "applied"))
        if decision == "skipped_not_fit":
            workflow_state.mark_job_skipped(root, args)
            skipped += 1
            continue
        if decision != "applied":
            raise CriticalToolError(f"apply: decision tidak dikenal: {decision!r}")
        for field in ("cv_file", "cover_letter_file"):
            path = _rooted(root, args.get(field, ""))
            if not path.is_file():
                raise CriticalToolError(
                    f"apply: {field} tidak ditemukan: {args.get(field)!r}"
                )
        tracker.upsert_application(root, args)
        applied += 1
    parts = []
    if applied:
        parts.append(f"{applied} lamaran dicatat")
    if skipped:
        parts.append(f"{skipped} lowongan ditandai skipped")
    return FinalizeResult("apply: " + ", ".join(parts))


def apply_outcome_record(root: Path, record: dict) -> dict:
    """Shared tracker write used by the CLI finalizer and the portal form."""
    return tracker.upsert_outcome(root, record)


def finalize_outcome(
    agent: Any,
    root: Path,
    outcome_before: dict[str, tuple[int, int]] | None,
) -> FinalizeResult:
    records = _successful(agent, "RecordOutcome")
    if records:
        for record in records:
            apply_outcome_record(root, record.arguments)
        return FinalizeResult(f"outcome: tracker diperbarui ({len(records)} catatan)")

    if outcome_before is None:
        raise CriticalToolError(
            "outcome tidak memanggil RecordOutcome; snapshot outcome.md tidak tersedia"
        )
    changed = _changed_outcomes(outcome_before, snapshot_outcomes(root))
    if not changed:
        raise CriticalToolError(
            "outcome tidak memanggil RecordOutcome dan tidak menulis outcome.md; tracker tidak berubah"
        )
    if len(changed) > 1:
        raise CriticalToolError(
            "lebih dari satu outcome.md berubah tanpa RecordOutcome; outcome ambigu"
        )
    record = tracker.record_from_outcome_md(changed[0])
    apply_outcome_record(root, record)
    return FinalizeResult(
        f"outcome: tracker diperbarui dari {changed[0].relative_to(root)}"
    )


FINALIZERS = {"scrape", "rank", "apply", "outcome"}


def finalize_command(
    name: str,
    agent: Any,
    root: Path,
    config: Config,
    *,
    extra: list[str] | None = None,
    outcome_before: dict[str, tuple[int, int]] | None = None,
) -> FinalizeResult:
    if name == "scrape":
        return finalize_scrape(agent, root)
    if name == "rank":
        return finalize_rank(agent, root, config, extra)
    if name == "apply":
        return finalize_apply(agent, root)
    if name == "outcome":
        return finalize_outcome(agent, root, outcome_before)
    raise CriticalToolError(f"tidak ada finalizer untuk command {name}")
