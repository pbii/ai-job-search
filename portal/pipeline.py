"""Background-job adapters that reuse the jobsearch CLI workflow."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from jobsearch import deterministic, finalize
from jobsearch.cli import execute_agent_command

from .errors import PortalError

REPORT_PATH = "reports/application-dashboard.html"
SALARY_NO_DATA = (
    "Data gaji belum ada. Tambahkan salary_data.json terlebih dahulu, misalnya "
    "dengan `python3 tools/convert_salary_excel.py <file-excel-anda>`. "
    "Lihat juga tools/README_SALARY_TOOL.md."
)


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


def _prep_snapshot(root) -> dict[str, tuple[int, int]]:
    base = root / "documents" / "applications"
    result = {}
    if not base.is_dir():
        return result
    for path in base.rglob("interview_prep_*.md"):
        try:
            stat = path.stat()
        except OSError:
            continue
        result[str(path)] = (stat.st_mtime_ns, stat.st_size)
    return result


def _latest_prep(root, before: dict[str, tuple[int, int]]) -> tuple[str, str] | None:
    after = _prep_snapshot(root)
    changed = [path for path, signature in after.items() if before.get(path) != signature]
    if not changed:
        return None
    path = max(changed, key=lambda item: after[item][0])
    try:
        text = (root / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    relative = str((root / path).relative_to(root))
    return relative, text[:60000]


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


def run_interview(
    state: Any,
    company: str,
    role: str,
    *,
    stage: str = "",
    date: str = "",
    format: str = "",
    interviewers: str = "",
    log=None,
) -> dict:
    before = _prep_snapshot(state.root)
    extra = [company, role]
    context = []
    if stage:
        context.append(f"stage: {stage}")
    if date:
        context.append(f"date: {date}")
    if format:
        context.append(f"format: {format}")
    if interviewers:
        context.append(f"interviewers: {interviewers}")
    if context:
        extra.append("; ".join(context))
    execution = _execute("interview", extra, state, log)
    prep = _latest_prep(state.root, before)
    return {
        "summary": _summary(execution),
        "prep_file": prep[0] if prep else None,
        "prep_text": prep[1] if prep else None,
    }


def run_outcome(state: Any, record: dict) -> dict:
    return finalize.apply_outcome_record(state.root, record)


def run_report(state: Any):
    return deterministic.report_capture(
        state.root,
        ["--root", str(state.root), "--out", REPORT_PATH],
    )


def run_salary(state: Any, company: str, city: str = "") -> dict:
    if not (state.root / "salary_data.json").is_file():
        return {
            "no_data": True,
            "returncode": 1,
            "stdout": "",
            "stderr": "",
            "message": SALARY_NO_DATA,
        }
    args = [company]
    if city:
        args.extend(["--city", city])
    result = deterministic.salary_capture(state.root, args)
    return {
        "no_data": False,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "message": "",
    }


def run_verify(state: Any, pdf_path):
    return deterministic.verify_capture(state.root, pdf_path)
