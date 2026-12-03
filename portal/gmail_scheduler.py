"""Optional periodic scheduler for approve-first ``gmail-sync`` (default OFF)."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from jobsearch import config as config_module
from jobsearch.config import (
    DEFAULT_GMAIL_SYNC_INTERVAL_HOURS,
    MAX_GMAIL_SYNC_INTERVAL_HOURS,
    MIN_GMAIL_SYNC_INTERVAL_HOURS,
    parse_gmail_sync_interval_hours,
)
from jobsearch.errors import ConfigError

from . import pipeline
from .jobs import JobRunner

STATE_RELATIVE_PATH = Path("gmail_sync") / "scheduler.json"
LOCK_RELATIVE_PATH = Path("gmail_sync") / "scheduler.lock"
DEFAULT_POLL_SECONDS = 60.0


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


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".gmail_scheduler.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _default_state(enabled: bool, interval_hours: int, now: datetime) -> dict[str, Any]:
    return {
        "version": 1,
        "enabled": enabled,
        "interval_hours": interval_hours,
        "last_run_at": None,
        "next_run_at": (now + timedelta(hours=interval_hours)).isoformat() if enabled else None,
        "last_status": "idle",
        "last_error": None,
    }


class GmailSyncScheduler:
    """Opt-in periodic trigger for approve-first ``gmail-sync`` (default OFF)."""

    def __init__(
        self,
        state: Any,
        jobs: JobRunner,
        *,
        runner: Callable[[Any, Callable[[str], None]], dict[str, Any]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        enabled: bool = False,
        interval_hours: int = DEFAULT_GMAIL_SYNC_INTERVAL_HOURS,
    ) -> None:
        self._state = state
        self._jobs = jobs
        self._runner = runner or (lambda st, log: pipeline.run_sync(st, "gmail-sync", log))
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        root = Path(state.root)
        self._state_path = root / STATE_RELATIVE_PATH
        self._lock_path = root / LOCK_RELATIVE_PATH
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._lock_fh: Any = None
        self._active_job_id: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        try:
            parsed_hours = parse_gmail_sync_interval_hours(interval_hours)
        except ValueError:
            parsed_hours = DEFAULT_GMAIL_SYNC_INTERVAL_HOURS
        self._data = self._load_or_init(bool(enabled), parsed_hours)

    def _now(self) -> datetime:
        current = self._now_fn()
        if current.tzinfo is None:
            return current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)

    def _load_or_init(self, default_enabled: bool, default_hours: int) -> dict[str, Any]:
        now = self._now()
        if not self._state_path.is_file():
            return _default_state(default_enabled, default_hours, now)
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None
        if not isinstance(raw, dict):
            return _default_state(default_enabled, default_hours, now)

        enabled = bool(raw.get("enabled", default_enabled))
        try:
            hours = parse_gmail_sync_interval_hours(raw.get("interval_hours", default_hours))
        except ValueError:
            hours = default_hours
        last_run = _parse_iso(raw.get("last_run_at"))
        next_run = _parse_iso(raw.get("next_run_at"))
        last_status = raw.get("last_status")
        if last_status not in {"idle", "running", "done", "error"}:
            last_status = "idle"
        if last_status == "running":
            last_status = "error" if last_run else "idle"
        if enabled and next_run is None:
            next_run = now + timedelta(hours=hours)
        if not enabled:
            next_run = None
        return {
            "version": 1,
            "enabled": enabled,
            "interval_hours": hours,
            "last_run_at": last_run.isoformat() if last_run else None,
            "next_run_at": next_run.isoformat() if next_run else None,
            "last_status": last_status,
            "last_error": raw.get("last_error") if isinstance(raw.get("last_error"), str) else None,
        }

    def _save(self) -> None:
        _write_json_atomic(self._state_path, self._data)

    def configure(self, *, enabled: bool, interval_hours: Any) -> dict[str, Any]:
        parsed = parse_gmail_sync_interval_hours(interval_hours)
        with self._lock:
            now = self._now()
            self._data["enabled"] = bool(enabled)
            self._data["interval_hours"] = parsed
            if self._data["enabled"]:
                last_run = _parse_iso(self._data.get("last_run_at"))
                self._data["next_run_at"] = (
                    (last_run + timedelta(hours=parsed))
                    if last_run is not None
                    else (now + timedelta(hours=parsed))
                ).isoformat()
            else:
                self._data["next_run_at"] = None
            self._save()
            return self.status()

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
                except OSError:
                    pass
                try:
                    fh.close()
                except OSError:
                    pass
            if self._run_lock.locked():
                self._run_lock.release()

    def _gmail_configured(self) -> bool:
        try:
            cfg = config_module.load(getattr(self._state, "config_path", None))
        except ConfigError:
            return False
        return bool(cfg.gmail.username.strip() and cfg.gmail_password().strip())

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        current = now if now is not None else self._now()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        else:
            current = current.astimezone(timezone.utc)

        with self._lock:
            if not self._data.get("enabled", False):
                return {"action": "skipped", "reason": "disabled"}
            if self._run_lock.locked() or self._active_job_id is not None:
                return {"action": "skipped", "reason": "already_running"}
            next_run = _parse_iso(self._data.get("next_run_at"))
            if next_run is None:
                hours = int(self._data["interval_hours"])
                self._data["next_run_at"] = (current + timedelta(hours=hours)).isoformat()
                self._save()
                return {"action": "skipped", "reason": "initialized"}
            if current < next_run:
                return {"action": "skipped", "reason": "not_due"}
            if not self._gmail_configured():
                return {"action": "skipped", "reason": "missing_gmail_credentials"}
            if not self._acquire_locks():
                return {"action": "skipped", "reason": "already_running"}
            self._data["last_status"] = "running"
            self._save()

            def target(log: Callable[[str], None]) -> dict[str, Any]:
                try:
                    result = self._runner(self._state, log)
                    finished = now if now is not None else self._now()
                    with self._lock:
                        hours = int(self._data["interval_hours"])
                        self._data["last_run_at"] = finished.isoformat()
                        self._data["last_status"] = "done"
                        self._data["last_error"] = None
                        self._data["next_run_at"] = (
                            (finished + timedelta(hours=hours)).isoformat()
                            if self._data["enabled"]
                            else None
                        )
                        self._save()
                    return result
                except Exception as exc:
                    finished = now if now is not None else self._now()
                    with self._lock:
                        hours = int(self._data["interval_hours"])
                        self._data["last_run_at"] = finished.isoformat()
                        self._data["last_status"] = "error"
                        self._data["last_error"] = str(exc)[:240]
                        self._data["next_run_at"] = (
                            (finished + timedelta(hours=hours)).isoformat()
                            if self._data["enabled"]
                            else None
                        )
                        self._save()
                    raise
                finally:
                    self._release_locks()

            try:
                job_id = self._jobs.submit("gmail-sync", target)
            except BaseException:
                self._release_locks()
                raise
            self._active_job_id = job_id
            return {"action": "started", "job_id": job_id}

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
                name="gmail-sync-scheduler",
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
        snapshot.update(
            {
                "last_run_display": (
                    _format_display_time(snapshot.get("last_run_at"))
                    if snapshot.get("last_run_at")
                    else "Belum pernah"
                ),
                "next_run_display": (
                    "Nonaktif"
                    if not snapshot.get("enabled")
                    else (
                        _format_display_time(snapshot.get("next_run_at"))
                        if snapshot.get("next_run_at")
                        else "-"
                    )
                ),
                "min_interval_hours": MIN_GMAIL_SYNC_INTERVAL_HOURS,
                "max_interval_hours": MAX_GMAIL_SYNC_INTERVAL_HOURS,
            }
        )
        return snapshot
