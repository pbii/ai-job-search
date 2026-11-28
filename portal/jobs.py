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

    def submit(self, name: str, target: Callable[[Callable[[str], None]], Any]) -> str:
        job_id = uuid.uuid4().hex
        record = {
            "id": job_id,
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

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._jobs.get(job_id)
            return copy.deepcopy(record) if record is not None else None

    def latest(self, name: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            records = list(self._jobs.values())
        if name is not None:
            records = [record for record in records if record.get("name") == name]
        return copy.deepcopy(records[-1]) if records else None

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
