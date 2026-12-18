"""Background-job adapters that reuse the jobsearch CLI workflow."""

from __future__ import annotations

import contextlib
import importlib
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jobsearch import deterministic, finalize, ingest, workflow_state
from jobsearch.cli import execute_agent_command
from jobsearch.errors import JobSearchError

from . import adapters as portal_adapters
from . import approvals, billing, gmail_proposals, notifier, saas_db
from .errors import PortalError

REPORT_PATH = "reports/application-dashboard.html"
SALARY_NO_DATA = (
    "Data gaji belum ada. Tambahkan salary_data.json terlebih dahulu, misalnya "
    "dengan `python3 tools/convert_salary_excel.py <file-excel-anda>`. "
    "Lihat juga tools/README_SALARY_TOOL.md."
)
INTERACTIVE_HINT = (
    "Command ini membutuhkan jawaban interaktif. Jalankan command terkait dari "
    "terminal, misalnya `jobsearch setup`; portal tidak bisa menjawab prompt interaktif."
)
DOCTOR_MISSING_MESSAGE = (
    "Paket jobsearch belum terpasang di environment portal ini. Jalankan: "
    "pip install -e . dari root repo, lalu muat ulang halaman."
)


class PipelineError(PortalError):
    pass


def _args(state: Any) -> SimpleNamespace:
    return SimpleNamespace(
        config=getattr(state, "config_path", None),
        model=None,
        max_steps=40,
        yes=True,
        verbose=True,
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
        text = execution.text or f"{name} gagal"
        if "tidak interaktif" in text.lower() or "askuserquestion" in text.lower():
            text = INTERACTIVE_HINT
        raise PipelineError(text)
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


def _seen_count(root: Path) -> int:
    try:
        _, seen = workflow_state.load_state(Path(root))
    except JobSearchError:
        return 0
    return len(seen) if isinstance(seen, dict) else 0


def _tenant_meta(state: Any) -> tuple[str, Path]:
    user_id = str(getattr(state, "user_id", "") or saas_db.OWNER_USER_ID)
    owner_root = Path(getattr(state, "owner_root", None) or state.root)
    return user_id, owner_root


def _sync_seen_to_db(root: Path, owner_root: Path, user_id: str) -> None:
    if saas_db.get_user(owner_root, user_id) is None:
        return
    try:
        _, seen = workflow_state.load_state(Path(root))
    except JobSearchError:
        return
    if not isinstance(seen, dict):
        return
    for key, entry in seen.items():
        if isinstance(key, str) and isinstance(entry, dict):
            saas_db.upsert_scraped_job(owner_root, user_id, key, entry)


def _criteria_extra(owner_root: Path, user_id: str) -> list[str]:
    if saas_db.get_user(owner_root, user_id) is None:
        return []
    criteria = saas_db.get_criteria(owner_root, user_id)
    roles = ", ".join(criteria.get("roles") or [])
    skills = ", ".join(criteria.get("skills") or [])
    locations = ", ".join(criteria.get("locations") or [])
    parts = [
        f"Kriteria user ({criteria.get('preset_name', 'Custom')}):",
        f"role={roles}",
        f"skills={skills}",
        f"locations={locations}",
        f"remote_only={criteria.get('remote_only', True)}",
        f"level={criteria.get('experience_level', 'junior/mid')}",
        f"type={criteria.get('employment_type', 'full-time')}",
        f"fresh_days={criteria.get('fresh_days', 14)}",
    ]
    if criteria.get("min_salary"):
        parts.append(f"min_salary={criteria['min_salary']}")
    allowed = portal_adapters.adapters_for_plan(owner_root, user_id)
    if allowed:
        parts.append(f"allowed_sources={','.join(a.name for a in allowed)}")
    return ["; ".join(parts)]


def _meter_execution(owner_root: Path, user_id: str, execution: Any, *, command: str = "") -> None:
    if saas_db.get_user(owner_root, user_id) is None:
        return
    history = list(getattr(execution, "tool_history", []) or [])
    serp_count = sum(
        1 for record in history if getattr(record, "name", "") == "WebSearch" and getattr(record, "ok", False)
    )
    if command == "scrape" and serp_count == 0:
        serp_count = 1
    # Approximate/extract LLM token usage when provider doesn't expose raw counters.
    text_len = len(str(getattr(execution, "text", "") or ""))
    llm_tokens = max(1, (text_len // 4) + (len(history) * 120))
    billing.record_usage(
        owner_root,
        user_id,
        llm_tokens=llm_tokens,
        serp_queries=serp_count,
    )


def run_scrape(state: Any, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    before = _seen_count(state.root)
    execution = _execute("scrape", _criteria_extra(owner_root, user_id), state, log)
    after = _seen_count(state.root)
    _sync_seen_to_db(state.root, owner_root, user_id)
    _meter_execution(owner_root, user_id, execution, command="scrape")
    return {
        "summary": _summary(execution),
        "new_jobs": max(0, after - before),
    }


def run_scrape_adapters(
    state: Any,
    log,
    *,
    query: str | None = None,
    location: str | None = None,
    fetch_details: bool = True,
    adapters=None,
) -> dict[str, Any]:
    """Run multi-portal adapter scrape respecting the logged-in user's plan."""
    user_id, owner_root = _tenant_meta(state)
    log(f"Menjalankan adapter multi-portal untuk {user_id}...")
    report = portal_adapters.run_multi_portal_scrape(
        state.root,
        user_id,
        owner_root=owner_root,
        query=query,
        location=location,
        fetch_details=fetch_details,
        adapters=adapters,
    )
    for item in report.get("portal_reports", []):
        warning_suffix = f" ({item['warning']})" if item.get("warning") else ""
        log(f"[{item.get('portal')}] status={item.get('status')} hits={item.get('count')}{warning_suffix}")
    report["summary"] = (
        f"Scrape multi-portal ({', '.join(report.get('allowed_adapters', []))}): "
        f"{report.get('new_jobs', 0)} baru, "
        f"{report.get('dedup_stats', {}).get('deduped_count', 0)} duplikat/ter-dedup"
    )
    return report


def run_ingest_html(
    state: Any,
    raw_bytes: bytes,
    *,
    url: str | None = None,
) -> dict[str, Any]:
    """Ingest user-supplied posting HTML for *state*'s tenant without LLM or network."""
    user_id, owner_root = _tenant_meta(state)
    allowed, quota_msg = billing.check_scrape_quota(owner_root, user_id)
    if not allowed:
        raise PipelineError(quota_msg or "Kuota scrape paket Anda sudah habis.")
    try:
        result = ingest.ingest_html_bytes(state.root, raw_bytes, url=url)
    except ingest.IngestError as exc:
        raise PipelineError(str(exc)) from exc
    _sync_seen_to_db(state.root, owner_root, user_id)
    return result.to_dict()


def run_rank(state: Any, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    execution = _execute("rank", [], state, log)
    _sync_seen_to_db(state.root, owner_root, user_id)
    _meter_execution(owner_root, user_id, execution, command="rank")
    return {"summary": _summary(execution)}


def run_apply(state: Any, url: str, log, *, revision_note: str = "") -> dict:
    user_id, owner_root = _tenant_meta(state)
    extra = [url]
    if revision_note:
        extra.append(f"Catatan revisi pengguna: {revision_note}")
    execution = _execute("apply", extra, state, log)
    _meter_execution(owner_root, user_id, execution, command="apply")
    result: dict[str, Any] = {
        "summary": _summary(execution),
        "decision": None,
        "company": None,
        "role": None,
        "url": url,
        "app_id": None,
        "approval_status": None,
        "tailoring_decisions": [],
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
        decision = str(args.get("decision", "applied"))
        company = str(args.get("company") or "").strip()
        role = str(args.get("role") or "").strip()
        source_url = str(args.get("source") or url or "").strip()
        decisions = approvals.extract_tailoring_decisions(
            execution.text,
            explicit=args.get("tailoring_decisions"),
            notes=str(args.get("notes") or ""),
        )
        result.update(
            {
                "decision": decision,
                "company": company or args.get("company"),
                "role": role or args.get("role"),
                "url": source_url or url,
                "tailoring_decisions": decisions,
                "cv_file": args.get("cv_file"),
                "cover_letter_file": args.get("cover_letter_file"),
            }
        )
        if decision == "applied" and company and role:
            draft = approvals.record_draft(
                state.root,
                company=company,
                role=role,
                url=source_url,
                cv_file=str(args.get("cv_file") or ""),
                cover_letter_file=str(args.get("cover_letter_file") or ""),
                fit_rating=args.get("fit_rating"),
                tailoring_decisions=decisions,
                user_id=user_id,
                db_root=owner_root,
            )
            try:
                notifier.notify_draft_ready(
                    state.root,
                    getattr(state, "config_path", None),
                    draft,
                    portal_url=getattr(state, "portal_url", None),
                    user_id=user_id,
                    db_root=owner_root,
                )
            except Exception:  # noqa: BLE001 - notification failure must never break apply
                pass
            result["app_id"] = draft["id"]
            result["approval_status"] = draft["status"]
            result["tailoring_decisions"] = draft["tailoring_decisions"]
            if saas_db.get_user(owner_root, user_id) is not None:
                allowed, _ = billing.can_send_application(owner_root, user_id)
                if not allowed:
                    reason = billing.queue_application_for_quota(
                        owner_root, user_id, draft["id"]
                    )
                    result["quota_queued"] = True
                    result["quota_reason"] = reason
        elif decision == "skipped_not_fit":
            skipped = approvals.record_skipped_from_apply(
                state.root,
                company=company,
                role=role,
                url=source_url,
                user_id=user_id,
                db_root=owner_root,
            )
            result["approval_status"] = "skipped"
            if skipped is not None:
                result["app_id"] = skipped["id"]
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


def run_setup(state: Any, log) -> dict:
    execution = _execute("setup", [], state, log)
    return {"summary": _summary(execution), "text": execution.text}


def run_expand(state: Any, log) -> dict:
    execution = _execute("expand", [], state, log)
    return {"summary": _summary(execution), "text": execution.text}


def _upskill_snapshot(root) -> dict[str, tuple[int, int]]:
    base = root / "upskill"
    result = {}
    if not base.is_dir():
        return result
    for path in base.glob("report-*.md"):
        try:
            stat = path.stat()
        except OSError:
            continue
        result[str(path)] = (stat.st_mtime_ns, stat.st_size)
    return result


def _latest_upskill_report(root, before: dict[str, tuple[int, int]]) -> str | None:
    after = _upskill_snapshot(root)
    changed = [path for path, signature in after.items() if before.get(path) != signature]
    if not changed:
        return None
    path = max(changed, key=lambda item: after[item][0])
    return (Path(path)).relative_to(Path(root)).as_posix()


def run_upskill(state: Any, log) -> dict:
    before = _upskill_snapshot(state.root)
    execution = _execute("upskill", [], state, log)
    return {
        "summary": _summary(execution),
        "text": execution.text,
        "report_path": _latest_upskill_report(state.root, before),
    }


def run_add_portal(state: Any, url: str, log) -> dict:
    execution = _execute("add-portal", [url], state, log)
    return {"summary": _summary(execution), "text": execution.text}


def run_add_template(
    state: Any,
    name: str,
    template_type: str,
    source: str,
    log,
) -> dict:
    execution = _execute(
        "add-template",
        [name, template_type, source],
        state,
        log,
    )
    return {"summary": _summary(execution), "text": execution.text}


def run_sync(state: Any, command: str, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    if command == "gmail-sync":
        before = gmail_proposals.load_store(state.root)
        execution = _execute(command, [], state, log)
        ingest = gmail_proposals.ingest_proposals(
            state.root,
            previous=before,
            user_id=user_id,
            db_root=owner_root,
        )
        if ingest["new_proposals"]:
            try:
                notifier.notify_gmail_proposals(
                    state.root,
                    getattr(state, "config_path", None),
                    proposals=ingest["new_proposals"],
                    portal_url=getattr(state, "portal_url", None),
                    user_id=user_id,
                    db_root=owner_root,
                )
            except Exception:  # noqa: BLE001 - notification error must not fail gmail-sync
                pass
        return {
            "summary": _summary(execution),
            "text": execution.text,
            **ingest,
        }
    execution = _execute(command, [], state, log)
    return {"summary": _summary(execution), "text": execution.text}


def run_reset(state: Any, scope: str, log) -> dict:
    execution = _execute(
        "reset",
        [scope, "--confirm", "RESET"],
        state,
        log,
    )
    return {"summary": _summary(execution), "text": execution.text}


def run_doctor(state: Any) -> dict:
    try:
        doctor_module = importlib.import_module("jobsearch.doctor")
    except (ImportError, ModuleNotFoundError):
        return {
            "returncode": 1,
            "stdout": DOCTOR_MISSING_MESSAGE,
            "stderr": "",
        }

    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = doctor_module.run(
                root=state.root,
                config_path=getattr(state, "config_path", None),
            )
    except Exception as exc:  # noqa: BLE001 - show a safe message, not a traceback
        return {
            "returncode": 1,
            "stdout": f"Doctor gagal dijalankan: {type(exc).__name__}",
            "stderr": "",
        }
    return {
        "returncode": code,
        "stdout": out.getvalue(),
        "stderr": err.getvalue(),
    }
