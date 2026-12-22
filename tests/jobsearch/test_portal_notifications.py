import json
import os
import smtplib
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, notifier, pipeline, state_views
    from portal.app import create_app
    from portal.jobs import JobRunner
    from portal.scheduler import ScrapeScheduler

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    notifier = None  # type: ignore[assignment]
    pipeline = None  # type: ignore[assignment]
    state_views = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    JobRunner = None  # type: ignore[assignment]
    ScrapeScheduler = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import config as config_module
from jobsearch import tracker, workflow_state
from jobsearch.agent_tools import web

from .helpers import (
    COMMAND_PROMPTS,
    ScriptedProvider,
    assistant_call,
    copy_tools,
    csrf_token,
    make_repo,
    post_csrf,
)

PASSWORD = "notify-password"
SECRET = "notify-secret"


class FakeSMTP:
    sent_messages: list[dict] = []
    should_fail: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float = 15.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.started_tls = False
        self.logged_in: tuple[str, str] | None = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def ehlo(self) -> None:
        return None

    def starttls(self, context=None) -> None:
        self.started_tls = True

    def login(self, user: str, password: str) -> None:
        if self.should_fail is not None:
            raise self.should_fail
        self.logged_in = (user, password)

    def send_message(self, msg) -> None:
        if self.should_fail is not None:
            raise self.should_fail
        FakeSMTP.sent_messages.append(
            {
                "host": self.host,
                "port": self.port,
                "started_tls": self.started_tls,
                "login": self.logged_in,
                "from": msg["From"],
                "to": msg["To"],
                "subject": msg["Subject"],
                "body": msg.get_content(),
            }
        )


def make_notify_repo(tmp: str) -> tuple[Path, Path]:
    root = make_repo(tmp)
    for command in ("scrape", "rank", "apply"):
        prompt = root / COMMAND_PROMPTS[command]
        prompt.parent.mkdir(parents=True, exist_ok=True)
        prompt.write_text(f"Follow the {command} workflow.", encoding="utf-8")
    copy_tools(
        root,
        "scrape_state.py",
        "rank_state.py",
        "job_key.py",
        "posting_guard.py",
        "page_decode.py",
    )
    cfg_path = root / "config.toml"
    cfg_path.write_text(
        '[llm]\nmodel = "fake"\n[gmail]\nusername = "sender@gmail.com"\n',
        encoding="utf-8",
    )
    return root, cfg_path


def wait_job(jobs: "JobRunner", job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = jobs.get(job_id)
        if record is not None and record["status"] in {"done", "error"}:
            return record
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} tidak selesai")


def seed_posting(
    root: Path,
    *,
    title: str,
    company: str,
    url: str,
    posted_date: str | None,
    status: str = "new",
    ranked_score: int | None = None,
) -> str:
    scratch = root / "scratch"
    scratch.mkdir(exist_ok=True)
    key = workflow_state.scrape_store(
        root,
        scratch,
        [
            {
                "title": title,
                "company": company,
                "url": url,
                "first_seen": posted_date or "2026-12-01",
                "posted_date": posted_date,
                "deadline": None,
                "employment_type": None,
                "fit": "high",
                "status": "new",
                "portal": "demo",
                "source": "websearch",
            }
        ],
    )["added"][0]
    if status == "ranked" and ranked_score is not None:
        workflow_state.rank_apply_scored(
            root,
            scratch,
            [
                {
                    "key": key,
                    "status": "scored",
                    "scores": {
                        "technical": ranked_score,
                        "experience": ranked_score,
                        "behavioral": ranked_score,
                        "career": ranked_score,
                    },
                    "location_verdict": "PASS",
                    "language_gate": "PASS",
                }
            ],
            {"languages": {"English": "C1"}},
        )
    return key


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalNotificationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = make_notify_repo(self.tmp.name)
        FakeSMTP.sent_messages = []
        FakeSMTP.should_fail = None

    def _set_notifications(
        self,
        *,
        recipient: str = "owner@example.com",
        new_jobs: bool = False,
        draft_ready: bool = False,
        scrape_error: bool = False,
    ) -> None:
        cfg = config_module.load(self.config)
        cfg.notifications.recipient_email = recipient
        cfg.notifications.notify_new_jobs = new_jobs
        cfg.notifications.notify_draft_ready = draft_ready
        cfg.notifications.notify_scrape_error = scrape_error
        config_module.save(cfg)

    def test_scrape_new_jobs_sends_only_when_toggle_on_and_deduplicates(self):
        clock_now = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)

        def fake_scrape_runner(state, log):
            seed_posting(
                state.root,
                title="ML Engineer",
                company="Acme AI",
                url="https://example.com/jobs/ml-1",
                posted_date="2026-12-02",
            )
            return {"summary": "scrape: 1 entri baru, 0 duplikat", "new_jobs": 1}

        # Toggle OFF by default: no email sent.
        jobs_off = JobRunner()
        scheduler_off = ScrapeScheduler(
            SimpleNamespace(root=self.root, config_path=self.config),
            jobs_off,
            runner=fake_scrape_runner,
            now_fn=lambda: datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
        )
        with mock.patch.dict(os.environ, {"GMAIL_APP_PASSWORD": "app-pw"}, clear=False), mock.patch(
            "portal.notifier.smtplib.SMTP", FakeSMTP
        ):
            started = scheduler_off.tick(now=clock_now)
            self.assertEqual(started["action"], "started")
            wait_job(jobs_off, started["job_id"])
        self.assertEqual(FakeSMTP.sent_messages, [])

        # Toggle (a) ON: sends 1 summary email via Gmail SMTP STARTTLS to recipient only.
        self._set_notifications(new_jobs=True)
        jobs_on = JobRunner()
        next_now = clock_now + timedelta(hours=3)

        def fake_scrape_runner_2(state, log):
            seed_posting(
                state.root,
                title="Staff Data Scientist",
                company="Nordic Labs",
                url="https://example.com/jobs/ds-2",
                posted_date="2026-12-03",
            )
            return {"summary": "scrape: 1 entri baru, 1 duplikat", "new_jobs": 1}

        scheduler_on = ScrapeScheduler(
            SimpleNamespace(root=self.root, config_path=self.config),
            jobs_on,
            runner=fake_scrape_runner_2,
            now_fn=lambda: next_now,
        )
        with mock.patch.dict(os.environ, {"GMAIL_APP_PASSWORD": "app-pw"}, clear=False), mock.patch(
            "portal.notifier.smtplib.SMTP", FakeSMTP
        ):
            started2 = scheduler_on.tick(now=next_now)
            self.assertEqual(started2["action"], "started")
            wait_job(jobs_on, started2["job_id"])

            # Repeating notification for the same finished_at timestamp is deduplicated.
            dup = notifier.notify_new_jobs(
                self.root,
                self.config,
                new_count=1,
                new_jobs=[{"title": "Staff Data Scientist", "company": "Nordic Labs", "fit": "high"}],
                finished_at=next_now.isoformat(),
            )
            self.assertEqual(dup, {"sent": False, "reason": "duplicate"})

        self.assertEqual(len(FakeSMTP.sent_messages), 1)
        sent = FakeSMTP.sent_messages[0]
        self.assertEqual(sent["host"], "smtp.gmail.com")
        self.assertEqual(sent["port"], 587)
        self.assertTrue(sent["started_tls"])
        self.assertEqual(sent["to"], "owner@example.com")
        self.assertIn("Staff Data Scientist", sent["body"])
        self.assertIn("Nordic Labs", sent["body"])
        self.assertIn("high", sent["body"])
        self.assertIn("http://127.0.0.1:8000/", sent["body"])

        # Dedup file contains no personal email or password.
        dedup_raw = (self.root / "job_scraper" / "notifications_sent.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("owner@example.com", dedup_raw)
        self.assertNotIn("sender@gmail.com", dedup_raw)
        self.assertNotIn("app-pw", dedup_raw)

    def test_draft_ready_sends_email_when_toggle_b_on_and_deduplicates(self):
        self._set_notifications(draft_ready=True)
        provider = ScriptedProvider(
            [
                assistant_call("1", "WebFetch", {"url": "https://example.com/jobs/ml"}),
                assistant_call(
                    "2",
                    "WriteArtifact",
                    {"file_path": "cv/main_acme_ml.tex", "content": "CV"},
                ),
                assistant_call(
                    "3",
                    "WriteArtifact",
                    {"file_path": "cover_letters/cover_acme_ml.tex", "content": "Cover"},
                ),
                assistant_call(
                    "4",
                    "RecordApplication",
                    {
                        "company": "Acme Corp",
                        "role": "ML Engineer",
                        "decision": "applied",
                        "fit_rating": 88,
                        "cv_file": "cv/main_acme_ml.tex",
                        "cover_letter_file": "cover_letters/cover_acme_ml.tex",
                        "source": "https://example.com/jobs/ml",
                    },
                ),
                {
                    "role": "assistant",
                    "content": "### Key Tailoring Decisions\n- Python ML focus\n",
                },
            ]
        )
        state = SimpleNamespace(root=self.root, config_path=self.config)

        def fake_fetch(agent, target_url, out_path):
            out_path.write_text("<html><body><p>ML Engineer role</p></body></html>", encoding="utf-8")
            return 0, "HTTP 200"

        with mock.patch.dict(
            os.environ,
            {"OPENAI_API_KEY": "test", "GMAIL_APP_PASSWORD": "app-pw"},
            clear=False,
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ), mock.patch.object(
            web, "_fetch_to_file", fake_fetch
        ), mock.patch(
            "portal.notifier.smtplib.SMTP", FakeSMTP
        ):
            result = pipeline.run_apply(
                state, "https://example.com/jobs/ml", lambda msg: None
            )
            self.assertEqual(result["approval_status"], "drafted")
            draft = approvals.get_application(self.root, result["app_id"])
            dup = notifier.notify_draft_ready(self.root, self.config, draft)
            self.assertEqual(dup, {"sent": False, "reason": "duplicate"})

        self.assertEqual(len(FakeSMTP.sent_messages), 1)
        sent = FakeSMTP.sent_messages[0]
        self.assertEqual(sent["to"], "owner@example.com")
        self.assertIn("Acme Corp", sent["body"])
        self.assertIn("ML Engineer", sent["body"])
        self.assertIn(f"/apply#review-{result['app_id']}", sent["body"])

    def test_scrape_error_toggle_and_smtp_failure_never_fail_scrape_or_apply(self):
        # Toggle (a) ON, toggle (c) OFF -> scrape failure sends no email.
        self._set_notifications(new_jobs=True, scrape_error=False)
        jobs1 = JobRunner()
        sched1 = ScrapeScheduler(
            SimpleNamespace(root=self.root, config_path=self.config),
            jobs1,
            runner=lambda s, l: (_ for _ in ()).throw(RuntimeError("HTTP 429 rate limit")),
            now_fn=lambda: datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
        )
        with mock.patch.dict(os.environ, {"GMAIL_APP_PASSWORD": "app-pw"}, clear=False), mock.patch(
            "portal.notifier.smtplib.SMTP", FakeSMTP
        ):
            run1 = sched1.trigger_now()
            rec1 = wait_job(jobs1, run1["job_id"])
        self.assertEqual(rec1["status"], "error")
        self.assertEqual(FakeSMTP.sent_messages, [])

        # Toggle (c) ON -> sends sanitized error email; SMTP error never masks job flow.
        self._set_notifications(scrape_error=True, draft_ready=True)
        FakeSMTP.should_fail = smtplib.SMTPAuthenticationError(535, b"Bad credentials")
        jobs2 = JobRunner()
        sched2 = ScrapeScheduler(
            SimpleNamespace(root=self.root, config_path=self.config),
            jobs2,
            runner=lambda s, l: (_ for _ in ()).throw(RuntimeError("network down")),
            now_fn=lambda: datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc),
        )
        with mock.patch.dict(
            os.environ, {"GMAIL_APP_PASSWORD": "super-secret-password"}, clear=False
        ), mock.patch("portal.notifier.smtplib.SMTP", FakeSMTP), self.assertLogs(
            "portal.notifier", level="WARNING"
        ) as logs:
            run2 = sched2.trigger_now()
            rec2 = wait_job(jobs2, run2["job_id"])
            res_draft = notifier.notify_draft_ready(
                self.root,
                self.config,
                {
                    "id": "acme-role-1234",
                    "company": "Acme",
                    "role": "Engineer",
                    "status": "drafted",
                    "updated_at": "2026-12-03T01:00:00Z",
                },
            )
        self.assertEqual(rec2["status"], "error")
        self.assertEqual(res_draft["sent"], False)
        self.assertEqual(res_draft["reason"], "smtp_error")
        combined_logs = "\n".join(logs.output)
        self.assertNotIn("super-secret-password", combined_logs)

    def test_no_auto_apply_or_employer_email_code_paths_exist(self):
        portal_dir = Path(__file__).resolve().parent.parent.parent / "portal"
        notifier_text = (portal_dir / "notifier.py").read_text(encoding="utf-8")
        # Notifier recipient comes strictly from cfg.notifications.recipient_email.
        self.assertIn("cfg.notifications.recipient_email", notifier_text)
        # Only notifier.py should import smtplib across portal/.
        smtp_files = [
            path.name
            for path in sorted(portal_dir.glob("*.py"))
            if "smtplib" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(smtp_files, ["notifier.py"])

    def test_settings_notification_toggles_default_off_and_persist_across_restart(self):
        app1 = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        client1 = TestClient(app1)
        try:
            csrf1 = csrf_token(client1)
            post_csrf(client1, "/login", csrf1, {"password": PASSWORD})
            page = client1.get("/settings")
            self.assertEqual(page.status_code, 200)
            self.assertIn('id="notifications"', page.text)
            self.assertIn('name="notify_recipient_email"', page.text)
            self.assertIn('name="notify_new_jobs"', page.text)
            self.assertIn('name="notify_draft_ready"', page.text)
            self.assertIn('name="notify_scrape_error"', page.text)

            # Enabling a toggle without recipient_email is rejected.
            bad = post_csrf(
                client1,
                "/settings",
                csrf1,
                {
                    "base_url": "https://api.openai.com/v1",
                    "model": "fake",
                    "send_temperature": "true",
                    "send_max_tokens": "true",
                    "max_completion_tokens": "",
                    "provider": "duckduckgo",
                    "fallback_providers": "",
                    "scrape_interval_hours": "3",
                    "notify_recipient_email": "",
                    "notify_new_jobs": "true",
                    "notify_draft_ready": "false",
                    "notify_scrape_error": "false",
                },
            )
            self.assertEqual(bad.status_code, 400)

            saved = post_csrf(
                client1,
                "/settings",
                csrf1,
                {
                    "base_url": "https://api.openai.com/v1",
                    "model": "fake",
                    "send_temperature": "true",
                    "send_max_tokens": "true",
                    "max_completion_tokens": "",
                    "provider": "duckduckgo",
                    "fallback_providers": "",
                    "scrape_interval_hours": "4",
                    "notify_recipient_email": "me@example.com",
                    "notify_new_jobs": "true",
                    "notify_draft_ready": "true",
                    "notify_scrape_error": "false",
                },
            )
            self.assertEqual(saved.status_code, 200)
        finally:
            client1.close()

        # Restart with fresh app instance -> settings persisted.
        app2 = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        client2 = TestClient(app2)
        try:
            csrf2 = csrf_token(client2)
            post_csrf(client2, "/login", csrf2, {"password": PASSWORD})
            reloaded = client2.get("/settings").text
            self.assertIn('value="me@example.com"', reloaded)
        finally:
            client2.close()
        cfg = config_module.load(self.config)
        self.assertEqual(cfg.notifications.recipient_email, "me@example.com")
        self.assertTrue(cfg.notifications.notify_new_jobs)
        self.assertTrue(cfg.notifications.notify_draft_ready)
        self.assertFalse(cfg.notifications.notify_scrape_error)

    def test_dashboard_shows_scrape_status_approval_queue_attention_and_activity(self):
        today = date.today()
        near_14 = (today - timedelta(days=12)).isoformat()
        fresh = (today - timedelta(days=2)).isoformat()
        seed_posting(
            self.root,
            title="Senior Python Engineer",
            company="Aging Co",
            url="https://example.com/jobs/aging",
            posted_date=near_14,
            status="ranked",
            ranked_score=82,
        )
        seed_posting(
            self.root,
            title="Fresh ML Role",
            company="Fresh Co",
            url="https://example.com/jobs/fresh",
            posted_date=fresh,
            status="new",
        )
        draft = approvals.record_draft(
            self.root,
            company="Draft Co",
            role="Backend Engineer",
            url="https://example.com/jobs/draft",
            fit_rating=84,
        )
        # Age the draft in apply_approvals.json so it appears in "Perhatian" too.
        app_file = self.root / "job_scraper" / "apply_approvals.json"
        raw = json.loads(app_file.read_text(encoding="utf-8"))
        old_day = (today - timedelta(days=3)).isoformat()
        raw["applications"][draft["id"]]["created_at"] = f"{old_day}T09:00:00Z"
        raw["applications"][draft["id"]]["updated_at"] = f"{old_day}T09:00:00Z"
        app_file.write_text(json.dumps(raw), encoding="utf-8")

        tracker.upsert_application(
            self.root,
            {
                "company": "Tracked Co",
                "role": "Data Engineer",
                "date": today.isoformat(),
                "cv_file": "cv/main_tracked_de.tex",
                "cover_letter_file": "cover_letters/cover_tracked_de.tex",
            },
        )
        tracker.upsert_outcome(
            self.root,
            {
                "company": "Tracked Co",
                "role": "Data Engineer",
                "status": "interview",
                "date": today.isoformat(),
            },
        )

        app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        app.state.scheduler._record_success(
            new_count=2,
            already_seen=1,
            summary="scrape: 2 entri baru, 1 duplikat",
            finished_at=datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc),
        )
        client = TestClient(app)
        try:
            csrf = csrf_token(client)
            post_csrf(client, "/login", csrf, {"password": PASSWORD})
            response = client.get("/dashboard")
            self.assertEqual(response.status_code, 200)
            html = response.text
            self.assertIn("Scrape status", html)
            self.assertIn("Approval queue", html)
            self.assertIn("Backend Engineer — Draft Co", html)
            self.assertNotIn(f'/apply#review-{draft["id"]}', html)
            self.assertIn("Needs attention", html)
            self.assertIn("Senior Python Engineer — Aging Co", html)
            self.assertIn("2d left", html)
            self.assertNotIn("Fresh ML Role — Fresh Co", html)
            self.assertIn("Draft waiting for review (3 days)", html)
            self.assertNotIn("Aktivitas terakhir", html)
            self.assertIn("Tracked Co", html)

            scrape_page = client.get("/scrape")
            self.assertEqual(scrape_page.status_code, 200)
            self.assertIn("2 new jobs (1 duplicates)", scrape_page.text)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
