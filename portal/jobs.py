"""Background job runner with optional SQLite activity persistence."""

from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import saas_db

MAX_LOG_LINES = 200


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _summary(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)[:1000]


def _activity_to_runner(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "user_id": item["user_id"],
        "name": item["name"],
        "status": saas_db.runner_status_from_activity(item.get("status")),
        "activity_status": item.get("status"),
        "job_key": item.get("job_key", ""),
        "job_url": item.get("job_url", ""),
        "started_at": item.get("started_at"),
        "finished_at": item.get("finished_at"),
        "duration_ms": item.get("duration_ms"),
        "duration_display": item.get("duration_display", "-"),
        "last_message": item.get("last_message", ""),
        "log": list(item.get("log") or []),
        "result": item.get("result"),
    }


class JobRunner:
    def __init__(
        self,
        max_log_lines: int = MAX_LOG_LINES,
        *,
        db_root: Path | None = None,
    ) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._threads: list[threading.Thread] = []
        self._lock = threading.RLock()
        self._max_log_lines = max(1, int(max_log_lines))
        self._db_root = Path(db_root) if db_root is not None else None

    def _persist(self, snapshot: dict[str, Any]) -> None:
        if self._db_root is None or not (self._db_root / "job_scraper").exists():
            return
        uid = str(snapshot.get("user_id") or "")
        if not uid:
            return
        try:
            if saas_db.get_user(self._db_root, uid) is None:
                return
            saas_db.record_activity(self._db_root, uid, snapshot)
        except Exception:  # noqa: BLE001 - DB logging must never crash background worker
            pass

    def submit(
        self,
        name: str,
        target: Callable[[Callable[[str], None]], Any],
        *,
        user_id: str = "user-1",
        job_key: str = "",
        job_url: str = "",
    ) -> str:
        job_id = uuid.uuid4().hex
        now = _now()
        record = {
            "id": job_id,
            "user_id": str(user_id or "user-1"),
            "name": str(name),
            "status": "queued",
            "job_key": str(job_key or ""),
            "job_url": str(job_url or ""),
            "started_at": None,
            "finished_at": None,
            "created_at": now,
            "log": [],
            "result": None,
        }
        with self._lock:
            self._jobs[job_id] = record
            snapshot = copy.deepcopy(record)
        self._persist(snapshot)
        thread = threading.Thread(
            target=self._run,
            args=(job_id, target),
            daemon=True,
            name=f"job-{job_id[:8]}",
        )
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()
        return job_id

    def shutdown(self, timeout: float = 2.0) -> None:
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=timeout)

    def get(self, job_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is not None:
                if user_id is not None and record.get("user_id") != user_id:
                    return None
                return copy.deepcopy(record)
        if self._db_root is not None:
            uid = user_id or saas_db.OWNER_USER_ID
            try:
                item = saas_db.get_activity(self._db_root, uid, job_id)
            except Exception:  # noqa: BLE001
                item = None
            if item is not None:
                return _activity_to_runner(item)
        return None

    def latest(
        self, name: str | None = None, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        with self._lock:
            records = list(self._jobs.values())
        if user_id is not None:
            records = [record for record in records if record.get("user_id") == user_id]
        if name is not None:
            records = [record for record in records if record.get("name") == name]
        return copy.deepcopy(records[-1]) if records else None

    def delete_user_jobs(self, user_id: str) -> None:
        with self._lock:
            stale = [
                job_id
                for job_id, record in self._jobs.items()
                if record.get("user_id") == user_id
            ]
            for job_id in stale:
                self._jobs.pop(job_id, None)

    def _log(self, job_id: str, message: str) -> None:
        line = " ".join(str(message).split())
        if not line:
            return
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return
            record["log"].append(line)
            if len(record["log"]) > self._max_log_lines:
                record["log"] = record["log"][-self._max_log_lines :]
            snapshot = copy.deepcopy(record)
        self._persist(snapshot)

    def _run(self, job_id: str, target: Callable[[Callable[[str], None]], Any]) -> None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return
            record["status"] = "running"
            record["started_at"] = _now()
            snapshot = copy.deepcopy(record)
        self._persist(snapshot)
        self._log(job_id, "started")
        try:
            result = target(lambda message: self._log(job_id, message))
            summary = _summary(result)
            with self._lock:
                record = self._jobs.get(job_id)
                if record is not None:
                    record["status"] = "done"
                    record["result"] = summary
                    record["finished_at"] = _now()
                    record["log"].append("done")
                    if len(record["log"]) > self._max_log_lines:
                        record["log"] = record["log"][-self._max_log_lines :]
                    final_snapshot = copy.deepcopy(record)
                else:
                    final_snapshot = None
            if final_snapshot is not None:
                self._persist(final_snapshot)
        except Exception as exc:  # noqa: BLE001 - the job records the failure
            err_line = f"ERROR: {type(exc).__name__}: {exc}"
            err_summary = {"error": f"{type(exc).__name__}: {exc}"}
            extra_stage = getattr(exc, "stage", None)
            if extra_stage:
                err_summary["stage"] = str(extra_stage)
            extra_meta = getattr(exc, "activity_result", None)
            if isinstance(extra_meta, dict):
                err_summary.update(extra_meta)
            with self._lock:
                record = self._jobs.get(job_id)
                if record is not None:
                    record["status"] = "error"
                    record["result"] = err_summary
                    record["finished_at"] = _now()
                    record["log"].append(err_line)
                    if len(record["log"]) > self._max_log_lines:
                        record["log"] = record["log"][-self._max_log_lines :]
                    fail_snapshot = copy.deepcopy(record)
                else:
                    fail_snapshot = None
            if fail_snapshot is not None:
                self._persist(fail_snapshot)
