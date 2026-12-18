import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlparse

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app
    from portal.jobs import JobRunner
    from portal.scheduler import ScrapeScheduler, is_rate_limit_error

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    JobRunner = None  # type: ignore[assignment]
    ScrapeScheduler = None  # type: ignore[assignment]
    is_rate_limit_error = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import config as config_module

from .helpers import (
    COMMAND_PROMPTS,
    ScriptedProvider,
    assistant_call,
    copy_tools,
    csrf_token,
    make_repo,
    post_csrf,
)

PASSWORD = "scheduler-password"
SECRET = "scheduler-secret"
FINAL = {"role": "assistant", "content": "selesai"}


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


def make_scheduler_repo(tmp: str) -> tuple[Path, Path]:
    root = make_repo(tmp)
    prompt = root / COMMAND_PROMPTS["scrape"]
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("Follow the scrape workflow.", encoding="utf-8")
    copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
    config_path = root / "config.toml"
    config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config_path


def wait_job(jobs: "JobRunner", job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    record = None
    while time.monotonic() < deadline:
        record = jobs.get(job_id)
        if record is not None and record["status"] in {"done", "error"}:
            return record
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} tidak selesai: {record}")


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalSchedulerUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = make_scheduler_repo(self.tmp.name)
        self.state = SimpleNamespace(root=self.root, config_path=self.config)
        self.clock = FakeClock(datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc))

    def test_interval_parsing_accepts_1_to_12_and_rejects_invalid(self):
        for raw, expected in ((1, 1), ("3", 3), (" 12 ", 12), ("6", 6)):
            with self.subTest(raw=raw):
                self.assertEqual(config_module.parse_interval_hours(raw), expected)

        for bad in (0, -2, 13, "0", "13", "", "  ", "abc", "2.5", True, False, None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    config_module.parse_interval_hours(bad)

        scheduler = ScrapeScheduler(self.state, JobRunner(), now_fn=self.clock)
        self.assertEqual(scheduler.status()["interval_hours"], 3)
        with self.assertRaises(ValueError):
            scheduler.set_interval_hours(0)
        with self.assertRaises(ValueError):
            scheduler.set_interval_hours(13)
        self.assertEqual(scheduler.status()["interval_hours"], 3)

    def test_update_interval_hours_keeps_next_run_and_does_not_trigger(self):
        scheduler = ScrapeScheduler(self.state, JobRunner(), now_fn=self.clock)
        before = scheduler.status()
        updated = scheduler.update_interval_hours(1)
        self.assertEqual(updated["interval_hours"], 1)
        self.assertEqual(updated["next_run_at"], before["next_run_at"])
        self.assertEqual(scheduler.tick()["reason"], "not_due")
        with self.assertRaises(ValueError):
            scheduler.update_interval_hours(13)
        self.assertEqual(scheduler.status()["interval_hours"], 1)

    def test_scrape_called_once_per_due_tick(self):
        calls = 0

        def fake_runner(state, log):
            nonlocal calls
            calls += 1
            return {"summary": "scrape: 2 entri baru, 0 duplikat", "new_jobs": 2}

        jobs = JobRunner()
        scheduler = ScrapeScheduler(
            self.state,
            jobs,
            runner=fake_runner,
            now_fn=self.clock,
        )

        # Before 3 hours: not due.
        self.assertEqual(scheduler.tick()["reason"], "not_due")
        self.clock.advance(hours=2, minutes=59)
        self.assertEqual(scheduler.tick()["reason"], "not_due")
        self.assertEqual(calls, 0)

        # At 3 hours: runs exactly once, and repeating tick immediately skips.
        self.clock.advance(minutes=1)
        first = scheduler.tick()
        self.assertEqual(first["action"], "started")
        record = wait_job(jobs, first["job_id"])
        self.assertEqual(record["status"], "done")
        self.assertEqual(scheduler.tick()["reason"], "not_due")
        self.assertEqual(calls, 1)
        self.assertEqual(scheduler.status()["last_new_count"], 2)

        # After another 3 hours: runs a second time.
        self.clock.advance(hours=3)
        second = scheduler.tick()
        self.assertEqual(second["action"], "started")
        wait_job(jobs, second["job_id"])
        self.assertEqual(calls, 2)

    def test_no_concurrent_runs_allowed_across_tick_manual_and_second_instance(self):
        entered = threading.Event()
        release = threading.Event()
        calls = 0
        call_lock = threading.Lock()

        def blocking_runner(state, log):
            nonlocal calls
            with call_lock:
                calls += 1
            entered.set()
            if not release.wait(5):
                raise RuntimeError("timed out")
            return {"summary": "scrape: 1 entri baru, 0 duplikat", "new_jobs": 1}

        jobs = JobRunner()
        scheduler = ScrapeScheduler(
            self.state,
            jobs,
            runner=blocking_runner,
            now_fn=self.clock,
        )
        other = ScrapeScheduler(
            self.state,
            JobRunner(),
            runner=blocking_runner,
            now_fn=self.clock,
        )

        self.clock.advance(hours=3)
        started = scheduler.tick()
        self.assertEqual(started["action"], "started")
        self.assertTrue(entered.wait(2))
        self.assertTrue(scheduler.status()["running"])

        # Concurrent tick, manual trigger, and another process-like instance all skip.
        self.assertEqual(scheduler.tick()["action"], "skipped")
        self.assertEqual(scheduler.trigger_now()["action"], "skipped")
        self.assertEqual(other.trigger_now()["action"], "skipped")
        self.assertEqual(calls, 1)

        release.set()
        record = wait_job(jobs, started["job_id"])
        self.assertEqual(record["status"], "done")
        self.assertFalse(scheduler.status()["running"])

        # Lock is released so a subsequent manual run succeeds.
        next_run = scheduler.trigger_now()
        self.assertEqual(next_run["action"], "started")
        wait_job(jobs, next_run["job_id"])
        self.assertEqual(calls, 2)

    def test_state_persists_across_restart_and_recovers_stale_running(self):
        def fake_runner(state, log):
            return {"summary": "scrape: 5 entri baru, 1 duplikat", "new_jobs": 5}

        jobs1 = JobRunner()
        scheduler1 = ScrapeScheduler(
            self.state,
            jobs1,
            runner=fake_runner,
            now_fn=self.clock,
        )
        scheduler1.set_interval_hours(6)
        run = scheduler1.trigger_now()
        wait_job(jobs1, run["job_id"])
        scheduler1.disable()

        # Simulate restart with a fresh ScrapeScheduler instance.
        scheduler2 = ScrapeScheduler(
            self.state,
            JobRunner(),
            runner=fake_runner,
            now_fn=self.clock,
        )
        status2 = scheduler2.status()
        self.assertFalse(status2["enabled"])
        self.assertEqual(status2["interval_hours"], 6)
        self.assertEqual(status2["last_new_count"], 5)
        self.assertEqual(status2["last_already_seen"], 1)
        self.assertIsNotNone(status2["last_run_at"])
        self.assertEqual(scheduler2.tick()["reason"], "disabled")

        # Re-enable and verify next_run_at survives restart too.
        scheduler2.enable()
        expected_next = scheduler2.status()["next_run_at"]
        scheduler3 = ScrapeScheduler(
            self.state,
            JobRunner(),
            runner=fake_runner,
            now_fn=self.clock,
        )
        self.assertTrue(scheduler3.status()["enabled"])
        self.assertEqual(scheduler3.status()["next_run_at"], expected_next)

        # Stale 'running' state after a crash is repaired on startup.
        state_file = self.root / "job_scraper" / "scrape_scheduler.json"
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        raw["last_status"] = "running"
        state_file.write_text(json.dumps(raw), encoding="utf-8")
        restarted = ScrapeScheduler(
            self.state,
            JobRunner(),
            runner=fake_runner,
            now_fn=self.clock,
        )
        self.assertNotEqual(restarted.status()["last_status"], "running")
        self.assertFalse(restarted.status()["running"])

    def test_rate_limit_triggers_exponential_backoff_and_sanitizes_secrets(self):
        self.assertTrue(is_rate_limit_error("HTTP 429 dari LLM: rate limit"))
        self.assertTrue(is_rate_limit_error("Too Many Requests"))
        self.assertFalse(is_rate_limit_error("koneksi timeout"))

        should_fail = True

        def flaky_runner(state, log):
            if should_fail:
                raise RuntimeError(
                    "HTTP 429 rate limit Bearer secret-jwt-token sk-1234567890abcdef "
                    "for jane@example.com"
                )
            return {"summary": "scrape: 1 entri baru, 0 duplikat", "new_jobs": 1}

        jobs = JobRunner()
        scheduler = ScrapeScheduler(
            self.state,
            jobs,
            runner=flaky_runner,
            now_fn=self.clock,
        )
        scheduler.set_interval_hours(2)

        # First rate limit: backoff = 2 * 2^1 = 4 hours (not 2h).
        self.clock.advance(hours=2)
        run1 = scheduler.tick()
        wait_job(jobs, run1["job_id"])
        status1 = scheduler.status()
        self.assertEqual(status1["last_status"], "rate_limited")
        self.assertEqual(status1["rate_limit_strikes"], 1)
        self.assertEqual(
            status1["next_run_at"],
            (self.clock.current + timedelta(hours=4)).isoformat(),
        )

        # State file must not leak bearer token, sk- key, or email.
        persisted = (self.root / "job_scraper" / "scrape_scheduler.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("secret-jwt-token", persisted)
        self.assertNotIn("sk-1234567890abcdef", persisted)
        self.assertNotIn("jane@example.com", persisted)

        # Normal interval (2h) is skipped while in 4h backoff.
        self.clock.advance(hours=2)
        self.assertEqual(scheduler.tick()["reason"], "not_due")

        # After full 4h backoff, recovery run resets strikes.
        should_fail = False
        self.clock.advance(hours=2)
        run2 = scheduler.tick()
        self.assertEqual(run2["action"], "started")
        wait_job(jobs, run2["job_id"])
        status2 = scheduler.status()
        self.assertEqual(status2["last_status"], "done")
        self.assertEqual(status2["rate_limit_strikes"], 0)
        self.assertIsNone(status2["backoff_until"])


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalSchedulerIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = make_scheduler_repo(self.tmp.name)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.csrf = csrf_token(self.client)
        response = post_csrf(
            self.client,
            "/login",
            self.csrf,
            {"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)

    def poll_job(self, job_id: str, timeout: float = 8.0) -> dict:
        deadline = time.monotonic() + timeout
        record = None
        while time.monotonic() < deadline:
            record = self.client.get(f"/api/jobs/{job_id}").json()
            if record["status"] in {"done", "error"}:
                return record
            time.sleep(0.02)
        self.fail(f"job {job_id} tidak selesai: {record}")

    def test_manual_trigger_runs_real_scrape_flow_and_deduplicates(self):
        hit = {
            "title": "Platform Engineer",
            "company": "Acme",
            "url": "https://example.com/jobs/platform-1",
            "fit": "high",
            "portal": "test",
            "source": "websearch",
        }
        provider1 = ScriptedProvider(
            [assistant_call("1", "ScrapeCandidates", {"results": [hit]}), FINAL]
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider1
        ):
            response = post_csrf(
                self.client,
                "/scrape/scheduler/run",
                self.csrf,
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            job_id = parse_qs(urlparse(response.headers["location"]).query)["job"][0]
            record = self.poll_job(job_id)

        self.assertEqual(record["status"], "done", record)
        log_text = "\n".join(record["log"])
        self.assertIn("[agent] langkah", log_text)
        self.assertIn("[tool] ScrapeCandidates", log_text)
        job_page = self.client.get(f"/scrape?job={job_id}").text
        self.assertIn('id="job-log"', job_page)
        self.assertIn("[tool] ScrapeCandidates", job_page)
        seen = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )["seen"]
        self.assertEqual(len(seen), 1)

        # Scrape page renders status, timestamps, and new-job count.
        page = self.client.get("/scrape")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Penjadwal otomatis", page.text)
        self.assertIn("1 lowongan baru", page.text)
        self.assertIn("Jalankan sekarang", page.text)
        self.assertIn("Hentikan", page.text)

        # Second run with the same hit must deduplicate cleanly (0 new jobs).
        provider2 = ScriptedProvider(
            [assistant_call("1", "ScrapeCandidates", {"results": [hit]}), FINAL]
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider2
        ):
            response2 = post_csrf(
                self.client,
                "/scrape/scheduler/run",
                self.csrf,
                follow_redirects=False,
            )
            job_id2 = parse_qs(urlparse(response2.headers["location"]).query)["job"][0]
            record2 = self.poll_job(job_id2)

        self.assertEqual(record2["status"], "done", record2)
        seen2 = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )["seen"]
        self.assertEqual(len(seen2), 1)
        self.assertEqual(self.app.state.scheduler.status()["last_new_count"], 0)

    def test_stop_start_buttons_and_settings_interval_persist_across_restart(self):
        # Stop scheduler via UI button.
        stopped = post_csrf(
            self.client,
            "/scrape/scheduler/stop",
            self.csrf,
            follow_redirects=True,
        )
        self.assertEqual(stopped.status_code, 200)
        self.assertIn("dihentikan", stopped.text.lower())
        self.assertIn("Aktifkan", stopped.text)

        # Change interval via Settings form.
        saved = post_csrf(
            self.client,
            "/settings",
            self.csrf,
            data={
                "base_url": "https://api.openai.com/v1",
                "model": "fake",
                "send_temperature": "true",
                "send_max_tokens": "true",
                "max_completion_tokens": "",
                "provider": "duckduckgo",
                "fallback_providers": "brave,tavily",
                "scrape_interval_hours": "5",
            },
            follow_redirects=True,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertIn("Konfigurasi disimpan", saved.text)
        self.assertIn('value="5"', saved.text)

        # Invalid interval in Settings is rejected (400) without changing saved value.
        invalid = post_csrf(
            self.client,
            "/settings",
            self.csrf,
            data={
                "base_url": "https://api.openai.com/v1",
                "model": "fake",
                "send_temperature": "true",
                "send_max_tokens": "true",
                "max_completion_tokens": "",
                "provider": "duckduckgo",
                "fallback_providers": "brave,tavily",
                "scrape_interval_hours": "20",
            },
        )
        self.assertEqual(invalid.status_code, 400)

        # Recreate app (restart) and verify stopped state + 5h interval persisted.
        restarted_app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        status = restarted_app.state.scheduler.status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["interval_hours"], 5)

        # Re-enable via start endpoint.
        client2 = TestClient(restarted_app)
        try:
            csrf2 = csrf_token(client2)
            post_csrf(client2, "/login", csrf2, {"password": PASSWORD})
            resumed = post_csrf(
                client2, "/scrape/scheduler/start", csrf2, follow_redirects=True
            )
            self.assertEqual(resumed.status_code, 200)
            self.assertIn("Setiap 5 jam", resumed.text)
            self.assertIn("Hentikan", resumed.text)
        finally:
            client2.close()

    def test_settings_save_only_persists_config_without_rescheduling_scrape(self):
        before = self.app.state.scheduler.status()
        saved = post_csrf(
            self.client,
            "/settings",
            self.csrf,
            data={
                "base_url": "https://api.openai.com/v1",
                "model": "fake",
                "send_temperature": "true",
                "send_max_tokens": "true",
                "max_completion_tokens": "",
                "provider": "duckduckgo",
                "fallback_providers": "brave,tavily",
                "scrape_interval_hours": "4",
            },
            follow_redirects=True,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertIn("Konfigurasi disimpan", saved.text)
        after = self.app.state.scheduler.status()
        self.assertEqual(after["interval_hours"], 4)
        self.assertEqual(after["next_run_at"], before["next_run_at"])
        self.assertIsNone(self.app.state.jobs.latest("scrape"))

    def test_lifespan_background_worker_triggers_due_scheduled_scrape(self):
        # Seed a due next_run_at in the persisted state before starting app lifespan.
        state_file = self.root / "job_scraper" / "scrape_scheduler.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        state_file.write_text(
            json.dumps(
                {
                    "version": 1,
                    "enabled": True,
                    "interval_hours": 3,
                    "last_run_at": None,
                    "next_run_at": past,
                    "last_status": "idle",
                }
            ),
            encoding="utf-8",
        )

        hit = {
            "title": "Auto Scraped Role",
            "company": "BetaCorp",
            "url": "https://example.com/jobs/auto-1",
            "fit": "medium",
            "portal": "test",
            "source": "websearch",
        }
        provider = ScriptedProvider(
            [assistant_call("1", "ScrapeCandidates", {"results": [hit]}), FINAL]
        )
        app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=True,
            scheduler_poll_seconds=0.05,
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ):
            with TestClient(app) as client:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if (self.root / "job_scraper" / "seen_jobs.json").is_file():
                        status = app.state.scheduler.status()
                        if status["last_status"] == "done" and not status["running"]:
                            break
                    time.sleep(0.05)
                csrf = csrf_token(client)
                post_csrf(client, "/login", csrf, {"password": PASSWORD})
                api_status = client.get("/api/scrape/scheduler").json()
                self.assertEqual(api_status["last_status"], "done")
                self.assertEqual(api_status["last_new_count"], 1)

        seen = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )["seen"]
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
