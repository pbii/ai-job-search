"""In-memory background job runner for the single-user MVP."""

from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

MAX_LOG_LINES = 200


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _summary(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)[:1000]


class JobRunner:
    def __init__(self, max_log_lines: int = MAX_LOG_LINES) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._max_log_lines = max(1, int(max_log_lines))

    def submit(
        self,
        name: str,
        target: Callable[[Callable[[str], None]], Any],
        *,
        user_id: str = "user-1",
    ) -> str:
        job_id = uuid.uuid4().hex
        record = {
            "id": job_id,
            "user_id": str(user_id or "user-1"),
            "name": str(name),
            "status": "queued",
            "started_at": None,
            "finished_at": None,
            "log": [],
            "result": None,
        }
        with self._lock:
            self._jobs[job_id] = record
        thread = threading.Thread(
            target=self._run,
            args=(job_id, target),
            daemon=True,
            name=f"job-{job_id[:8]}",
        )
        thread.start()
        return job_id

    def get(self, job_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            if user_id is not None and record.get("user_id") != user_id:
                return None
            return copy.deepcopy(record)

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

    def _run(self, job_id: str, target: Callable[[Callable[[str], None]], Any]) -> None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return
            record["status"] = "running"
            record["started_at"] = _now()
        self._log(job_id, "started")
        try:
            result = target(lambda message: self._log(job_id, message))
            summary = _summary(result)
            self._log(job_id, "done")
            with self._lock:
                record = self._jobs.get(job_id)
                if record is not None:
                    record["status"] = "done"
                    record["result"] = summary
                    record["finished_at"] = _now()
        except Exception as exc:  # noqa: BLE001 - the job records the failure
            self._log(job_id, f"ERROR: {type(exc).__name__}: {exc}")
            with self._lock:
                record = self._jobs.get(job_id)
                if record is not None:
                    record["status"] = "error"
                    record["result"] = {
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    record["finished_at"] = _now()
