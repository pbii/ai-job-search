"""Persistent background scheduler for periodic job scraping."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX fallback
    msvcrt = None  # type: ignore[assignment]

from jobsearch import workflow_state
from jobsearch.config import (
    DEFAULT_SCRAPE_INTERVAL_HOURS,
    MAX_SCRAPE_INTERVAL_HOURS,
    MIN_SCRAPE_INTERVAL_HOURS,
    parse_interval_hours,
)
from jobsearch.errors import JobSearchError

from . import notifier, pipeline
from .jobs import JobRunner

STATE_RELATIVE_PATH = Path("job_scraper") / "scrape_scheduler.json"
LOCK_RELATIVE_PATH = Path("job_scraper") / "scrape_scheduler.lock"
DEFAULT_POLL_SECONDS = 30.0
MAX_BACKOFF_HOURS = 24
_MAX_ERROR_CHARS = 300

_RATE_LIMIT_PATTERNS = (
    re.compile(r"\b429\b"),
    re.compile(r"rate[-_\s]?limit", re.IGNORECASE),
    re.compile(r"too many requests", re.IGNORECASE),
    re.compile(r"quota exceeded", re.IGNORECASE),
)
_NEW_COUNT_RE = re.compile(r"(\d+)\s+entri baru", re.IGNORECASE)
_DUP_COUNT_RE = re.compile(r"(\d+)\s+duplikat", re.IGNORECASE)
_SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[redacted-key]"),
    (
        re.compile(r"(api[_-]?key|token|password|secret)\s*[:=]\s*\S+", re.IGNORECASE),
        r"\1=[redacted]",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[redacted-email]"),
)


def is_rate_limit_error(message: str) -> bool:
    text = str(message or "")
    return any(pattern.search(text) for pattern in _RATE_LIMIT_PATTERNS)


def _sanitize_error(message: str) -> str:
    cleaned = " ".join(str(message or "").split())
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > _MAX_ERROR_CHARS:
        cleaned = cleaned[: _MAX_ERROR_CHARS - 1].rstrip() + "…"
    return cleaned or "Scrape failed."


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_display_time(value: str | None) -> str:
    parsed = _parse_iso(value)
    if parsed is None:
        return "-"
    local = parsed.astimezone()
    tz = local.tzname() or "UTC"
    return f"{local.strftime('%Y-%m-%d %H:%M')} {tz}"


def format_relative_time(value: str | None, *, now: datetime | None = None) -> str:
    """Return a concise relative schedule label (e.g. 'in ~3h')."""
    parsed = _parse_iso(value)
    if parsed is None:
        return "-"
    ref = now or datetime.now(timezone.utc)
    diff_sec = (parsed - ref).total_seconds()
    if diff_sec <= 60:
        return "soon"
    diff_min = round(diff_sec / 60)
    if diff_min < 60:
        return f"in ~{diff_min}m"
    diff_hours = max(1, round(diff_sec / 3600))
    return f"in ~{diff_hours}h"


def _seen_snapshot(root: Path) -> dict[str, dict[str, Any]]:
    try:
        _, seen = workflow_state.load_state(Path(root))
    except JobSearchError:
        return {}
    if not isinstance(seen, dict):
        return {}
    return {
        str(k): dict(v)
        for k, v in seen.items()
        if isinstance(k, str) and isinstance(v, dict)
    }


def _seen_count(root: Path) -> int:
    return len(_seen_snapshot(root))


def _extract_scrape_counts(
    result: Any,
    before_count: int,
    after_count: int,
) -> tuple[int, int | None, str]:
    summary = ""
    if isinstance(result, dict):
        raw_summary = result.get("summary")
        if isinstance(raw_summary, str):
            summary = " ".join(raw_summary.split())[:300]

    delta = max(0, after_count - before_count)
    new_count: int
    if after_count > before_count:
        new_count = delta
    elif (
        isinstance(result, dict)
        and isinstance(result.get("new_jobs"), int)
        and not isinstance(result.get("new_jobs"), bool)
    ):
        new_count = max(0, result["new_jobs"])
    else:
        match = _NEW_COUNT_RE.search(summary)
        new_count = int(match.group(1)) if match else 0

    dup_match = _DUP_COUNT_RE.search(summary)
    already_seen = int(dup_match.group(1)) if dup_match else None
    if not summary:
        summary = f"scrape: {new_count} entri baru"
    return new_count, already_seen, summary


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".scrape_scheduler.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _default_state(interval_hours: int, now: datetime) -> dict[str, Any]:
    return {
        "version": 1,
        "enabled": True,
        "interval_hours": interval_hours,
        "last_run_at": None,
        "next_run_at": (now + timedelta(hours=interval_hours)).isoformat(),
        "last_status": "idle",
        "last_new_count": None,
        "last_already_seen": None,
        "last_summary": "",
        "last_error": None,
        "rate_limit_strikes": 0,
        "backoff_until": None,
        "last_trigger": None,
    }


class ScrapeScheduler:
    """Persistent periodic trigger for the existing ``scrape`` workflow."""

    def __init__(
        self,
        state: Any,
        jobs: JobRunner,
        *,
        runner: Callable[[Any, Callable[[str], None]], dict[str, Any]] | None = None,
        state_path: str | Path | None = None,
        lock_path: str | Path | None = None,
        now_fn: Callable[[], datetime] | None = None,
        interval_hours: int | None = None,
    ) -> None:
        self._state = state
        self._jobs = jobs
        self._runner = runner or pipeline.run_scrape
        root = Path(state.root)
        self._state_path = (
            Path(state_path) if state_path is not None else root / STATE_RELATIVE_PATH
        )
        self._lock_path = (
            Path(lock_path)
            if lock_path is not None
            else (
                self._state_path.with_suffix(".lock")
                if state_path is not None
                else root / LOCK_RELATIVE_PATH
            )
        )
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._lock_fh: Any = None
        self._active_job_id: str | None = None
        self._last_job_id: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        default_hours = DEFAULT_SCRAPE_INTERVAL_HOURS
        if interval_hours is not None:
            try:
                default_hours = parse_interval_hours(interval_hours)
            except ValueError:
                default_hours = DEFAULT_SCRAPE_INTERVAL_HOURS
        self._data = self._load_or_init(default_hours)

    def _now(self) -> datetime:
        current = self._now_fn()
        if current.tzinfo is None:
            return current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)

    def _load_or_init(self, default_hours: int) -> dict[str, Any]:
        now = self._now()
        if not self._state_path.is_file():
            return _default_state(default_hours, now)

        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None

        if not isinstance(raw, dict):
            data = _default_state(default_hours, now)
            _write_json_atomic(self._state_path, data)
            return data

        enabled = bool(raw.get("enabled", True))
        try:
            hours = parse_interval_hours(raw.get("interval_hours", default_hours))
        except ValueError:
            hours = default_hours

        last_run = _parse_iso(raw.get("last_run_at"))
        next_run = _parse_iso(raw.get("next_run_at"))
        backoff_until = _parse_iso(raw.get("backoff_until"))

        last_status = raw.get("last_status")
        if last_status not in {"idle", "running", "done", "error", "rate_limited"}:
            last_status = "idle"
        last_error = raw.get("last_error")
        last_error_str = _sanitize_error(last_error) if isinstance(last_error, str) and last_error.strip() else None

        repaired = False
        if last_status == "running":
            last_status = "error" if last_run is not None else "idle"
            if last_run is not None and not last_error_str:
                last_error_str = "Scrape interrupted by restart."
            repaired = True

        if enabled and next_run is None:
            next_run = now + timedelta(hours=hours)
            repaired = True
        if not enabled and next_run is not None:
            next_run = None
            repaired = True

        raw_new = raw.get("last_new_count")
        last_new = raw_new if isinstance(raw_new, int) and not isinstance(raw_new, bool) and raw_new >= 0 else None
        raw_seen = raw.get("last_already_seen")
        last_seen = raw_seen if isinstance(raw_seen, int) and not isinstance(raw_seen, bool) and raw_seen >= 0 else None
        raw_strikes = raw.get("rate_limit_strikes")
        strikes = raw_strikes if isinstance(raw_strikes, int) and not isinstance(raw_strikes, bool) and raw_strikes >= 0 else 0
        raw_summary = raw.get("last_summary")
        last_summary = " ".join(raw_summary.split())[:300] if isinstance(raw_summary, str) else ""
        last_trigger = raw.get("last_trigger") if raw.get("last_trigger") in {"scheduled", "manual"} else None

        data = {
            "version": 1,
            "enabled": enabled,
            "interval_hours": hours,
            "last_run_at": last_run.isoformat() if last_run else None,
            "next_run_at": next_run.isoformat() if next_run else None,
            "last_status": last_status,
            "last_new_count": last_new,
            "last_already_seen": last_seen,
            "last_summary": last_summary,
            "last_error": last_error_str,
            "rate_limit_strikes": strikes,
            "backoff_until": backoff_until.isoformat() if backoff_until else None,
            "last_trigger": last_trigger,
        }
        if repaired:
            _write_json_atomic(self._state_path, data)
        return data

    def _save(self) -> None:
        _write_json_atomic(self._state_path, self._data)

    def _acquire_locks(self) -> bool:
        if not self._run_lock.acquire(blocking=False):
            return False
        try:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = self._lock_path.open("a+", encoding="utf-8")
        except OSError:
            self._run_lock.release()
            return False
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                self._run_lock.release()
                return False
        elif msvcrt is not None:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                fh.close()
                self._run_lock.release()
                return False
        self._lock_fh = fh
        return True

    def _release_locks(self) -> None:
        with self._lock:
            self._active_job_id = None
            fh = self._lock_fh
            self._lock_fh = None
            if fh is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    elif msvcrt is not None:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                try:
                    fh.close()
                except OSError:
                    pass
            if self._run_lock.locked():
                self._run_lock.release()

    def _is_running_locked(self) -> bool:
        return self._run_lock.locked() or self._active_job_id is not None

    def set_interval_hours(self, hours: Any) -> dict[str, Any]:
        parsed = parse_interval_hours(hours)
        with self._lock:
            now = self._now()
            self._data["interval_hours"] = parsed
            if self._data["enabled"]:
                last_run = _parse_iso(self._data.get("last_run_at"))
                candidate = (
                    last_run + timedelta(hours=parsed)
                    if last_run is not None
                    else now + timedelta(hours=parsed)
                )
                backoff_until = _parse_iso(self._data.get("backoff_until"))
                if backoff_until is not None and backoff_until > candidate:
                    candidate = backoff_until
                self._data["next_run_at"] = candidate.isoformat()
            self._save()
            return self.status()

    def update_interval_hours(self, hours: Any) -> dict[str, Any]:
        """Persist a new interval without moving next_run_at or triggering a run."""
        parsed = parse_interval_hours(hours)
        with self._lock:
            self._data["interval_hours"] = parsed
            self._save()
            return self.status()

    def disable(self) -> dict[str, Any]:
        with self._lock:
            self._data["enabled"] = False
            self._data["next_run_at"] = None
            self._save()
            return self.status()

    def enable(self) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            self._data["enabled"] = True
            hours = int(self._data["interval_hours"])
            candidate = now + timedelta(hours=hours)
            backoff_until = _parse_iso(self._data.get("backoff_until"))
            if backoff_until is not None and backoff_until > candidate:
                candidate = backoff_until
            self._data["next_run_at"] = candidate.isoformat()
            self._save()
            return self.status()

    def _record_success(
        self,
        *,
        new_count: int,
        already_seen: int | None,
        summary: str,
        finished_at: datetime,
    ) -> None:
        with self._lock:
            hours = int(self._data["interval_hours"])
            self._data["last_run_at"] = finished_at.isoformat()
            self._data["last_status"] = "done"
            self._data["last_new_count"] = new_count
            self._data["last_already_seen"] = already_seen
            self._data["last_summary"] = summary
            self._data["last_error"] = None
            self._data["rate_limit_strikes"] = 0
            self._data["backoff_until"] = None
            self._data["next_run_at"] = (
                (finished_at + timedelta(hours=hours)).isoformat()
                if self._data["enabled"]
                else None
            )
            self._save()

    def _record_failure(
        self, error_message: str, *, finished_at: datetime
    ) -> tuple[str, str]:
        sanitized = _sanitize_error(error_message)
        rate_limited = is_rate_limit_error(error_message)
        with self._lock:
            hours = int(self._data["interval_hours"])
            self._data["last_run_at"] = finished_at.isoformat()
            self._data["last_new_count"] = None
            self._data["last_already_seen"] = None
            self._data["last_error"] = sanitized
            if rate_limited:
                strikes = int(self._data.get("rate_limit_strikes") or 0) + 1
                backoff_hours = min(
                    MAX_BACKOFF_HOURS,
                    max(hours, MIN_SCRAPE_INTERVAL_HOURS) * (2**strikes),
                )
                backoff_until = finished_at + timedelta(hours=backoff_hours)
                self._data["rate_limit_strikes"] = strikes
                self._data["backoff_until"] = backoff_until.isoformat()
                self._data["last_status"] = "rate_limited"
                self._data["last_summary"] = (
                    f"rate limited; rescheduled +{backoff_hours}h"
                )
                self._data["next_run_at"] = (
                    backoff_until.isoformat() if self._data["enabled"] else None
                )
            else:
                self._data["last_status"] = "error"
                self._data["last_summary"] = sanitized
                if self._data["enabled"]:
                    candidate = finished_at + timedelta(hours=hours)
                    existing_backoff = _parse_iso(self._data.get("backoff_until"))
                    if existing_backoff is not None and existing_backoff > candidate:
                        candidate = existing_backoff
                    self._data["next_run_at"] = candidate.isoformat()
                else:
                    self._data["next_run_at"] = None
            self._save()
            return str(self._data["last_status"]), str(self._data["last_summary"])

    def _submit(self, trigger: str, *, run_at: datetime | None = None) -> dict[str, Any]:
        with self._lock:
            if self._is_running_locked():
                return {
                    "action": "skipped",
                    "reason": "already_running",
                    "job_id": self._active_job_id,
                }
            if not self._acquire_locks():
                return {
                    "action": "skipped",
                    "reason": "already_running",
                    "job_id": self._active_job_id,
                }
            self._data["last_status"] = "running"
            self._data["last_trigger"] = trigger
            self._save()

            def target(log: Callable[[str], None]) -> dict[str, Any]:
                before_seen = _seen_snapshot(self._state.root)
                before_count = len(before_seen)
                try:
                    log(f"scrape scheduler ({trigger}) mulai")
                    result = self._runner(self._state, log)
                    after_seen = _seen_snapshot(self._state.root)
                    after_count = len(after_seen)
                    new_count, already_seen, summary = _extract_scrape_counts(
                        result, before_count, after_count
                    )
                    finished = run_at or self._now()
                    self._record_success(
                        new_count=new_count,
                        already_seen=already_seen,
                        summary=summary,
                        finished_at=finished,
                    )
                    if trigger == "scheduled" and new_count > 0:
                        new_jobs_list = [
                            entry
                            for key, entry in after_seen.items()
                            if key not in before_seen
                        ]
                        try:
                            notifier.notify_new_jobs(
                                self._state.root,
                                getattr(self._state, "config_path", None),
                                new_count=new_count,
                                new_jobs=new_jobs_list,
                                finished_at=finished.isoformat(),
                                portal_url=getattr(self._state, "portal_url", None),
                            )
                        except Exception:  # noqa: BLE001 - notification error must not fail scrape
                            pass
                    payload = dict(result) if isinstance(result, dict) else {"summary": summary}
                    payload["new_jobs"] = new_count
                    return payload
                except Exception as exc:
                    finished = run_at or self._now()
                    failure_status, failure_summary = self._record_failure(
                        str(exc), finished_at=finished
                    )
                    try:
                        notifier.notify_scrape_error(
                            self._state.root,
                            getattr(self._state, "config_path", None),
                            status=failure_status,
                            summary=failure_summary,
                            finished_at=finished.isoformat(),
                            portal_url=getattr(self._state, "portal_url", None),
                        )
                    except Exception:  # noqa: BLE001 - notification error must not mask scrape failure
                        pass
                    raise
                finally:
                    self._release_locks()

            try:
                sched_uid = str(getattr(self._state, "user_id", "") or "user-1")
                job_id = self._jobs.submit("scrape", target, user_id=sched_uid)
            except BaseException:
                self._release_locks()
                raise
            self._active_job_id = job_id
            self._last_job_id = job_id
            return {"action": "started", "job_id": job_id}

    def trigger_now(self) -> dict[str, Any]:
        return self._submit("manual")

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        current = now if now is not None else self._now()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        else:
            current = current.astimezone(timezone.utc)

        with self._lock:
            if not self._data.get("enabled", True):
                return {"action": "skipped", "reason": "disabled"}
            if self._is_running_locked():
                return {
                    "action": "skipped",
                    "reason": "already_running",
                    "job_id": self._active_job_id,
                }
            next_run = _parse_iso(self._data.get("next_run_at"))
            backoff_until = _parse_iso(self._data.get("backoff_until"))
            if next_run is None:
                hours = int(self._data["interval_hours"])
                self._data["next_run_at"] = (current + timedelta(hours=hours)).isoformat()
                self._save()
                return {"action": "skipped", "reason": "initialized"}
            if not self._state_path.is_file():
                self._save()
            due_at = max(next_run, backoff_until) if backoff_until is not None else next_run
            if current < due_at:
                return {"action": "skipped", "reason": "not_due"}

        return self._submit("scheduled", run_at=current if now is not None else None)

    def start_worker(self, *, poll_seconds: float = DEFAULT_POLL_SECONDS) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            interval = max(0.05, float(poll_seconds))
            self._thread = threading.Thread(
                target=self._loop,
                args=(interval,),
                daemon=True,
                name="scrape-scheduler",
            )
            self._thread.start()

    def stop_worker(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None

    def _loop(self, poll_seconds: float) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - daemon loop must stay alive
                pass
            if self._stop_event.wait(poll_seconds):
                break

    def status(self) -> dict[str, Any]:
        with self._lock:
            snapshot = copy.deepcopy(self._data)
            running = self._is_running_locked()
            active_job_id = self._active_job_id
            last_job_id = self._last_job_id
            now = self._now()

        enabled = bool(snapshot["enabled"])
        backoff_until = _parse_iso(snapshot.get("backoff_until"))
        in_backoff = backoff_until is not None and backoff_until > now

        if running:
            badge_status = "running"
            badge_label = "running"
        elif not enabled:
            badge_status = "stopped"
            badge_label = "stopped"
        elif in_backoff or snapshot.get("last_status") == "rate_limited":
            badge_status = "rate_limited"
            badge_label = "rate-limit"
        else:
            badge_status = "active"
            badge_label = "active"

        last_run_at = snapshot.get("last_run_at")
        next_run_at = snapshot.get("next_run_at")
        last_status = snapshot.get("last_status")
        last_new_count = snapshot.get("last_new_count")

        if last_run_at is None:
            last_result_display = "No results yet"
        elif last_status == "done" and last_new_count is not None:
            seen_extra = snapshot.get("last_already_seen")
            if isinstance(seen_extra, int):
                last_result_display = f"{last_new_count} new jobs ({seen_extra} duplicates)"
            else:
                last_result_display = f"{last_new_count} new jobs"
        elif last_status == "rate_limited":
            last_result_display = snapshot.get("last_summary") or "Failed: rate limit"
        elif last_status == "error":
            last_result_display = f"Failed: {snapshot.get('last_error') or 'unknown error'}"
        elif last_status == "running":
            last_result_display = "Running…"
        else:
            last_result_display = snapshot.get("last_summary") or "-"

        status_labels = {
            "done": "done",
            "error": "failed",
            "rate_limited": "rate-limit",
            "running": "running",
            "idle": "never" if last_run_at is None else "ready",
        }
        last_status_label = status_labels.get(str(last_status or "idle"), str(last_status or "idle"))
        next_run_abs = (
            "Stopped"
            if not enabled
            else (_format_display_time(next_run_at) if next_run_at else "-")
        )
        next_run_rel = (
            "Stopped"
            if not enabled
            else format_relative_time(next_run_at, now=now)
        )

        snapshot.update(
            {
                "running": running,
                "active_job_id": active_job_id,
                "last_job_id": last_job_id,
                "badge_status": badge_status,
                "badge_label": badge_label,
                "last_status_label": last_status_label,
                "last_run_display": (
                    _format_display_time(last_run_at) if last_run_at else "Never"
                ),
                "next_run_display": next_run_abs,
                "next_run_relative": next_run_rel,
                "last_result_display": last_result_display,
                "min_interval_hours": MIN_SCRAPE_INTERVAL_HOURS,
                "max_interval_hours": MAX_SCRAPE_INTERVAL_HOURS,
            }
        )
        return snapshot
