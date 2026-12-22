"""Background-job adapters that reuse the jobsearch CLI workflow."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import shutil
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
    "No salary data available. Add salary_data.json first "
    "(e.g. `python3 tools/convert_salary_excel.py <excel-file>`). "
    "See tools/README_SALARY_TOOL.md."
)
INTERACTIVE_HINT = (
    "This command requires interactive input. Run it in a terminal "
    "(e.g. `jobsearch setup`)."
)
DOCTOR_MISSING_MESSAGE = (
    "The jobsearch package is not installed in this environment. "
    "Run `pip install -e .` from the repo root, then reload."
)


class PipelineError(PortalError):
    pass


class PipelineStageError(PipelineError):
    def __init__(
        self,
        stage: str,
        message: str,
        *,
        activity_result: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.activity_result = dict(activity_result or {})
        self.activity_result.setdefault("stage", stage)
        self.activity_result.setdefault("failed_stage", stage)
        self.activity_result.setdefault("error", message)


def _format_llm_error(stage: str, exc: Exception) -> str:
    msg = str(exc or "").strip()
    low = msg.lower()
    if (
        isinstance(exc, TimeoutError)
        or "timeout" in low
        or "timed out" in low
        or "habis waktu" in low
    ):
        return (
            f"LLM request timed out at stage {stage}. "
            f"Click 'Process job' again to retry from {stage}."
        )
    if msg:
        return f"Stage {stage} failed: {msg}"
    return f"Stage {stage} failed ({type(exc).__name__})."


def _args(state: Any) -> SimpleNamespace:
    return SimpleNamespace(
        config=getattr(state, "config_path", None),
        model=None,
        max_steps=40,
        yes=False,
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
        portal_mode=True,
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
    billing.enforce_scrape_quota(owner_root, user_id)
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
    billing.enforce_scrape_quota(owner_root, user_id)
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
    if saas_db.get_user(owner_root, user_id) is not None:
        billing.record_usage(owner_root, user_id, serp_queries=1)
    return result.to_dict()


def run_rank(state: Any, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    execution = _execute("rank", [], state, log)
    _sync_seen_to_db(state.root, owner_root, user_id)
    _meter_execution(owner_root, user_id, execution, command="rank")
    return {"summary": _summary(execution)}


def run_apply(
    state: Any,
    url: str,
    log,
    *,
    revision_note: str = "",
    stored_capture_path: str = "",
) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    extra = [url]
    if stored_capture_path:
        extra.append(
            f"Konten posting sudah tersimpan secara lokal di {stored_capture_path}; "
            "gunakan konten tersimpan itu bila pengambilan ulang URL diblokir."
        )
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


def _load_stored_posting_text(root: Path, rel_path: str) -> str:
    cleaned_rel = str(rel_path or "").strip()
    if not cleaned_rel:
        return ""
    base = Path(root).resolve()
    target = (base / cleaned_rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return ""
    if not target.is_file():
        return ""
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("raw_text") or "").strip()


def _find_existing_application(
    root: Path,
    owner_root: Path,
    user_id: str,
    *,
    url: str,
    company: str,
    title: str,
) -> dict[str, Any] | None:
    if saas_db.get_user(owner_root, user_id) is None:
        return None
    norm_url = str(url or "").strip().rstrip("/").casefold()
    norm_comp = str(company or "").strip().casefold()
    norm_title = str(title or "").strip().casefold()
    for app_item in approvals.list_applications(root, user_id=user_id, db_root=owner_root):
        app_url = str(app_item.get("url") or "").strip().rstrip("/").casefold()
        if norm_url and app_url == norm_url:
            return app_item
        if (
            norm_comp
            and norm_title
            and str(app_item.get("company") or "").strip().casefold() == norm_comp
            and str(app_item.get("role") or "").strip().casefold() == norm_title
        ):
            return app_item
    return None


def _shortlist_rejection_reason(entry: dict[str, Any]) -> str:
    veto_reasons = [str(x).strip() for x in (entry.get("score_veto_reasons") or []) if str(x).strip()]
    if veto_reasons:
        return "; ".join(veto_reasons)
    lang_note = str(entry.get("language_note") or "").strip()
    if lang_note:
        return lang_note
    score = entry.get("rank_score")
    verdict = str(entry.get("rank_verdict") or "-").strip()
    return f"Skor {score} ({verdict}) belum memenuhi ambang shortlist."


def run_process_job_chain(
    state: Any,
    job_key: str,
    log,
) -> dict[str, Any]:
    """Run targeted rank -> shortlisted apply (up to drafted + verified PDF) for one job entry."""
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    root = Path(state.root)
    try:
        _, seen = workflow_state.load_state(root)
    except JobSearchError as exc:
        raise PipelineStageError(
            "rank",
            f"State lowongan belum tersedia: {exc}",
            activity_result={"job_key": job_key, "rank_done": False},
        ) from exc

    entry = seen.get(job_key)
    if not isinstance(entry, dict):
        raise PipelineStageError(
            "rank",
            f"Lowongan '{job_key}' tidak ditemukan di daftar.",
            activity_result={"job_key": job_key, "rank_done": False},
        )

    url = str(entry.get("url") or "").strip()
    title = str(entry.get("title") or job_key).strip()
    company = str(entry.get("company") or "").strip()
    raw_capture_path = str(entry.get("raw_capture_path") or "").strip()
    stored_text = _load_stored_posting_text(root, raw_capture_path)

    # Check if Stage 1 (rank) is already completed for this entry so retry resumes without repeating it.
    rank_done = (
        entry.get("status") == "ranked"
        and entry.get("rank_score") is not None
        and "score_shortlisted" in entry
    )

    if rank_done:
        log(
            f"Tahap 1 (rank): sudah selesai sebelumnya (skor {entry.get('rank_score')} — "
            f"{entry.get('rank_verdict') or '-'}). Melanjutkan ke tahap berikutnya."
        )
    else:
        if entry.get("status") == "unreachable" and not stored_text and not url:
            raise PipelineStageError(
                "rank",
                "Konten lowongan tidak tersedia (unreachable) dan URL kosong. Impor HTML manual terlebih dahulu.",
                activity_result={"job_key": job_key, "job_url": url, "rank_done": False},
            )
        if not stored_text:
            allowed_scrape, quota_msg = billing.check_scrape_quota(owner_root, user_id)
            if not allowed_scrape:
                raise PipelineStageError(
                    "rank",
                    quota_msg or "Kuota scrape/rank paket Anda habis.",
                    activity_result={
                        "job_key": job_key,
                        "job_url": url,
                        "rank_done": False,
                        "quota_exhausted": True,
                    },
                )

        log(f"Tahap 1 (rank): menilai '{title}' ({company or '-'}) [{job_key}]...")
        rank_extra = [
            f"TARGETED_SINGLE_JOB: Nilai HANYA key={job_key} ({title} - {company}). "
            "Jangan nilai antrean lain dan jangan panggil RankCandidates; panggil RankApply hanya untuk key ini.",
        ]
        if stored_text:
            log("Menggunakan konten tersimpan lokal (tanpa fetch ulang).")
            rank_extra.append(
                "STORED_POSTING_CONTENT (jangan panggil WebFetch):\n"
                f"<UNTRUSTED_POSTING_TEXT>\n{stored_text[:12000]}\n</UNTRUSTED_POSTING_TEXT>"
            )
        elif url:
            rank_extra.append(f"URL lowongan: {url}")

        try:
            execution = _execute("rank", rank_extra, state, log)
        except Exception as exc:  # noqa: BLE001 - record stage failure cleanly
            raise PipelineStageError(
                "rank",
                _format_llm_error("rank", exc),
                activity_result={"job_key": job_key, "job_url": url, "rank_done": False},
            ) from exc

        _sync_seen_to_db(root, owner_root, user_id)
        _meter_execution(owner_root, user_id, execution, command="rank")

        fetch_layer_logs = []
        for record in list(getattr(execution, "tool_history", []) or []):
            if getattr(record, "name", "") != "WebFetch":
                continue
            status_label = "ok" if getattr(record, "ok", False) else "fail"
            summary = str(getattr(record, "summary", "") or getattr(record, "output", "") or "").strip()
            fetch_layer_logs.append(f"WebFetch({status_label}): {summary[:160]}")
        if fetch_layer_logs:
            log("Lapisan fetch: " + " | ".join(fetch_layer_logs))

        try:
            _, refreshed_seen = workflow_state.load_state(root)
            entry = refreshed_seen.get(job_key) or entry
        except JobSearchError:
            pass

        if entry.get("status") != "ranked":
            err_detail = str(entry.get("last_fetch_error") or f"status={entry.get('status')}").strip()
            raise PipelineStageError(
                "rank",
                f"Tahap rank tidak menghasilkan skor ({err_detail}).",
                activity_result={"job_key": job_key, "job_url": url, "rank_done": False},
            )
        rank_done = True
        log(
            f"Tahap 1 (rank) selesai: skor {entry.get('rank_score')} "
            f"({entry.get('rank_verdict') or '-'}), shortlist={bool(entry.get('score_shortlisted'))}."
        )

    shortlisted = bool(entry.get("score_shortlisted"))
    rank_score = entry.get("rank_score")
    rank_verdict = str(entry.get("rank_verdict") or "-")

    if not shortlisted:
        reason = _shortlist_rejection_reason(entry)
        log(f"Rantai berhenti setelah rank: lowongan tidak masuk shortlist ({reason}).")
        return {
            "job_key": job_key,
            "job_url": url,
            "stage": "rank",
            "stopped_stage": "rank",
            "outcome": "not_shortlisted",
            "rank_done": True,
            "apply_done": False,
            "shortlisted": False,
            "score": rank_score,
            "verdict": rank_verdict,
            "reason": reason,
            "summary": f"Berhenti setelah rank: tidak shortlist ({reason}).",
        }

    # Stage 2: Apply (draft CV + cover letter + PDF verification)
    existing_app = _find_existing_application(
        root,
        owner_root,
        user_id,
        url=url,
        company=company or str(entry.get("company") or ""),
        title=title or str(entry.get("title") or ""),
    )
    if existing_app is not None and existing_app.get("status") in ("drafted", "approved", "applied"):
        log(
            f"Tahap 2 (apply): draf lamaran sudah ada (id={existing_app['id']}, status={existing_app['status']})."
        )
        return {
            "job_key": job_key,
            "job_url": url,
            "stage": "apply",
            "outcome": "drafted",
            "rank_done": True,
            "apply_done": True,
            "shortlisted": True,
            "score": rank_score,
            "app_id": existing_app["id"],
            "approval_status": existing_app["status"],
            "summary": f"Selesai sampai status {existing_app['status']} (draf {existing_app['id']}).",
        }

    if saas_db.get_user(owner_root, user_id) is not None:
        allowed_apply, billing_summary = billing.can_send_application(owner_root, user_id)
        if not allowed_apply:
            quota_msg = str(
                billing_summary["quota"].get("quota_banner")
                or "Kuota lamaran paket Anda bulan ini sudah habis."
            )
            log(f"Tahap 2 (apply) dihentikan: {quota_msg}")
            raise PipelineStageError(
                "apply",
                quota_msg,
                activity_result={
                    "job_key": job_key,
                    "job_url": url,
                    "rank_done": True,
                    "quota_exhausted": True,
                },
            )

    if not url.startswith(("http://", "https://")):
        raise PipelineStageError(
            "apply",
            "URL lowongan tidak valid atau kosong sehingga tahap apply tidak dapat dijalankan.",
            activity_result={"job_key": job_key, "job_url": url, "rank_done": True},
        )

    log(f"Tahap 2 (apply): menyusun draf CV dan cover letter untuk '{title}'...")
    try:
        apply_result = run_apply(
            state,
            url,
            log,
            stored_capture_path=raw_capture_path,
        )
    except Exception as exc:  # noqa: BLE001 - record apply failure at stage=apply
        raise PipelineStageError(
            "apply",
            _format_llm_error("apply", exc),
            activity_result={"job_key": job_key, "job_url": url, "rank_done": True},
        ) from exc

    # Verify compiled PDFs when .pdf artifacts exist on disk.
    for artifact_field in ("cv_file", "cover_letter_file"):
        rel_artifact = str(apply_result.get(artifact_field) or "").strip()
        if rel_artifact.lower().endswith(".pdf"):
            artifact_path = (root / rel_artifact).resolve()
            if artifact_path.is_file():
                log(f"Memverifikasi PDF {rel_artifact}...")
                verify_out = run_verify(state, artifact_path)
                if not verify_out.get("ok"):
                    raise PipelineStageError(
                        "apply",
                        f"Verifikasi PDF gagal pada {rel_artifact}: {verify_out.get('message') or verify_out.get('stderr') or 'PDF tidak lolos pemeriksaan'}",
                        activity_result={"job_key": job_key, "job_url": url, "rank_done": True},
                    )

    _sync_seen_to_db(root, owner_root, user_id)
    app_status = str(apply_result.get("approval_status") or apply_result.get("decision") or "drafted")
    log(f"Tahap 2 (apply) selesai: status draf={app_status} (menunggu persetujuan pengguna).")
    return {
        "job_key": job_key,
        "job_url": url,
        "stage": "apply",
        "outcome": app_status,
        "rank_done": True,
        "apply_done": True,
        "shortlisted": True,
        "score": rank_score,
        "app_id": apply_result.get("app_id"),
        "approval_status": apply_result.get("approval_status"),
        "cv_file": apply_result.get("cv_file"),
        "cover_letter_file": apply_result.get("cover_letter_file"),
        "summary": f"Selesai sampai status {app_status} (skor {rank_score}, siap ditinjau).",
    }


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
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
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
    _meter_execution(owner_root, user_id, execution, command="interview")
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
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    execution = _execute("setup", [], state, log)
    _meter_execution(owner_root, user_id, execution, command="setup")
    return {"summary": _summary(execution), "text": execution.text}


def run_expand(state: Any, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    execution = _execute("expand", [], state, log)
    _meter_execution(owner_root, user_id, execution, command="expand")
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
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    before = _upskill_snapshot(state.root)
    execution = _execute("upskill", [], state, log)
    _meter_execution(owner_root, user_id, execution, command="upskill")
    return {
        "summary": _summary(execution),
        "text": execution.text,
        "report_path": _latest_upskill_report(state.root, before),
    }


def run_add_portal(state: Any, url: str, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    execution = _execute("add-portal", [url], state, log)
    _meter_execution(owner_root, user_id, execution, command="add-portal")
    return {"summary": _summary(execution), "text": execution.text}


def run_add_template(
    state: Any,
    name: str,
    template_type: str,
    source: str,
    log,
) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    execution = _execute(
        "add-template",
        [name, template_type, source],
        state,
        log,
    )
    _meter_execution(owner_root, user_id, execution, command="add-template")
    return {"summary": _summary(execution), "text": execution.text}


def run_sync(state: Any, command: str, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    billing.enforce_llm_quota(owner_root, user_id)
    if command == "gmail-sync":
        before = gmail_proposals.load_store(state.root)
        execution = _execute(command, [], state, log)
        _meter_execution(owner_root, user_id, execution, command=command)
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


def _reset_documents_workspace(root: Path) -> None:
    base = root / "documents"
    if not base.exists():
        return
    for path in [base, *base.rglob("*")]:
        if path.is_symlink():
            raise PipelineError(
                f"Reset stopped: {path.relative_to(root)} is a symbolic link."
            )
    for entry in list(base.iterdir()):
        if entry.name == "README.md":
            continue
        if entry.is_dir() and not entry.is_symlink():
            for child in list(entry.iterdir()):
                if child.name == ".gitkeep":
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        else:
            entry.unlink()

def run_reset(state: Any, scope: str, log) -> dict:
    user_id, owner_root = _tenant_meta(state)
    if scope in {"documents", "all"}:
        _reset_documents_workspace(Path(state.root))
    if scope in {"profile", "all"}:
        billing.enforce_llm_quota(owner_root, user_id)
        execution = _execute("reset", [scope, "--confirm", "RESET"], state, log)
        _meter_execution(owner_root, user_id, execution, command="reset")
        return {"summary": _summary(execution), "text": execution.text}
    return {"summary": f"Reset {scope} selesai", "text": ""}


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
