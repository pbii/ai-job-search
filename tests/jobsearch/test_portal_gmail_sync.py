import csv
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlparse

try:
    from fastapi.testclient import TestClient
    from portal import gmail_proposals
    from portal.app import create_app
    from portal.gmail_scheduler import GmailSyncScheduler
    from portal.jobs import JobRunner

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    gmail_proposals = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    GmailSyncScheduler = None  # type: ignore[assignment]
    JobRunner = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import config as config_module
from jobsearch import tracker
from jobsearch.agent_tools import integrations
from jobsearch.commands import AGENT_COMMANDS

from .helpers import (
    ScriptedProvider,
    assistant_call,
    csrf_token,
    make_repo,
    post_csrf,
)

PASSWORD = "gmail-sync-password"
SECRET = "gmail-sync-secret"


class FakeSMTP:
    sent_messages: list[dict] = []

    def __init__(self, host: str, port: int, timeout: float = 15.0) -> None:
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def ehlo(self) -> None:
        return None

    def starttls(self, context=None) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        self.user = user

    def send_message(self, msg) -> None:
        FakeSMTP.sent_messages.append(
            {
                "to": msg["To"],
                "subject": msg["Subject"],
                "body": msg.get_content(),
            }
        )


class FakeIMAP:
    def login(self, user, password):
        return None

    def select(self, mailbox, readonly=True):
        return "OK", [b"1"]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    def uid(self, command, *args):
        if command == "search":
            return "OK", [b"1"]
        if command == "fetch":
            uid = args[0]
            mode = args[1]
            if mode == "(RFC822)":
                raw = (
                    'Subject: Technical Interview, "Acme" Invite\n'
                    "From: Recruiter <jobs@acme.com>\n"
                    "Date: Thu, 3 Dec 2026 09:00:00 +0000\n\n"
                    "We would like to invite you to a technical interview.\n"
                ).encode()
                return "OK", [(b"1 (RFC822 {120}", raw), b")"]
            header = (
                'Subject: Technical Interview, "Acme" Invite\n'
                "From: Recruiter <jobs@acme.com>\n"
                "Date: Thu, 3 Dec 2026 09:00:00 +0000\n"
                "Message-ID: <msg-acme-1@acme.com>\n\n"
            ).encode()
            return "OK", [(b"1 (X-GM-THRID 1 RFC822.HEADER {120}", header), b")"]
        return "OK", [b""]

    def logout(self):
        return None


def make_gmail_repo(tmp: str) -> tuple[Path, Path]:
    root = make_repo(tmp)
    prompt = root / AGENT_COMMANDS["gmail-sync"].path
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("Follow the gmail-sync workflow.", encoding="utf-8")
    cfg_path = root / "config.toml"
    cfg_path.write_text(
        '[llm]\nmodel = "fake"\n[gmail]\nusername = "me@gmail.com"\n',
        encoding="utf-8",
    )
    return root, cfg_path


def seed_tracker_row(
    root: Path,
    *,
    company: str = "Acme",
    role: str = "ML Engineer",
    status: str = "applied",
    day: str = "2026-11-28",
    deadline: str = "2026-12-20",
) -> None:
    tracker.upsert_application(
        root,
        {
            "company": company,
            "role": role,
            "date": day,
            "cv_file": "cv/main_acme_ml.tex",
            "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            "source": "https://example.com/jobs/ml",
            "deadline": deadline,
        },
    )
    if status != "drafted":
        tracker.upsert_outcome(
            root,
            {
                "company": company,
                "role": role,
                "status": status,
                "date": day,
                "notes": "submitted",
            },
        )


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalGmailSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = make_gmail_repo(self.tmp.name)
        FakeSMTP.sent_messages = []

    def _new_client(self):
        app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        client = TestClient(app)
        csrf = csrf_token(client)
        res = post_csrf(client, "/login", csrf, {"password": PASSWORD}, follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        return app, client, csrf

    def _wait_job(self, client: "TestClient", job_id: str) -> dict:
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            rec = client.get(f"/api/jobs/{job_id}").json()
            if rec["status"] in {"done", "error"}:
                return rec
            time.sleep(0.02)
        self.fail(f"job {job_id} tidak selesai")

    def test_portal_gmail_sync_writes_proposals_only_and_blocks_direct_writes(self):
        seed_tracker_row(self.root, company="Acme", role="ML Engineer", status="applied")
        tracker_before = (self.root / "job_search_tracker.csv").read_bytes()

        proposals_payload = {
            "version": 1,
            "proposals": [
                {
                    "company": "Acme",
                    "role": "ML Engineer",
                    "signal": "Interview invite",
                    "stage": "Technical interview",
                    "current_status": "applied",
                    "proposed_status": "interview",
                    "email_subject": 'Technical Interview, "Acme"\nInvite',
                    "email_sender": "Recruiter <jobs@acme.com>",
                    "email_date": "2026-12-03",
                    "message_id": "<msg-acme-1@acme.com>",
                    "summary": "Invited to technical interview.",
                }
            ],
            "conflicts": [],
            "unmatched": [],
            "noise_message_ids": ["<noise-1@acme.com>"],
        }

        # Even if the LLM attempts to call RecordOutcome or Write to tracker/outcome.md,
        # non-interactive mode must block those writes and only accept proposals.json.
        provider = ScriptedProvider(
            [
                assistant_call("1", "GmailLabels", {}),
                assistant_call("2", "GmailSearch", {"query": "newer_than:30d -in:sent -in:drafts"}),
                assistant_call("3", "GmailGet", {"id": "1"}),
                assistant_call(
                    "4",
                    "RecordOutcome",
                    {"company": "Acme", "role": "ML Engineer", "status": "interview"},
                ),
                assistant_call(
                    "5",
                    "Write",
                    {"file_path": "job_search_tracker.csv", "content": "hijacked"},
                ),
                assistant_call(
                    "6",
                    "Write",
                    {
                        "file_path": "documents/applications/acme_ml_engineer/outcome.md",
                        "content": "hijacked",
                    },
                ),
                assistant_call(
                    "7",
                    "WriteArtifact",
                    {
                        "file_path": "gmail_sync/proposals.json",
                        "content": json.dumps(proposals_payload),
                    },
                ),
                {"role": "assistant", "content": "Proposals generated."},
            ]
        )

        _, client, csrf = self._new_client()
        self.addCleanup(client.close)

        with mock.patch.dict(
            os.environ,
            {"OPENAI_API_KEY": "test", "GMAIL_APP_PASSWORD": "pw"},
            clear=False,
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ), mock.patch.object(
            integrations.imaplib, "IMAP4_SSL", FakeIMAP
        ):
            resp = post_csrf(
                client,
                "/integrations",
                csrf,
                {"action": "gmail-sync"},
                follow_redirects=False,
            )
            self.assertEqual(resp.status_code, 303)
            job_id = parse_qs(urlparse(resp.headers["location"]).query)["job"][0]
            record = self._wait_job(client, job_id)
        self.assertEqual(record["status"], "done", record)

        # Approve-first: tracker and outcome.md MUST remain untouched before approval.
        self.assertEqual((self.root / "job_search_tracker.csv").read_bytes(), tracker_before)
        outcome_file = (
            self.root / "documents" / "applications" / "acme_ml_engineer" / "outcome.md"
        )
        self.assertFalse(outcome_file.exists())

        # Noise message id was marked processed; proposed message id awaits review.
        sync_state = gmail_proposals.load_sync_state(self.root)
        self.assertIn("<noise-1@acme.com>", sync_state["processed_message_ids"])
        self.assertNotIn("<msg-acme-1@acme.com>", sync_state["processed_message_ids"])

        # Integrations review page and Dashboard both surface the pending proposal.
        integ = client.get("/integrations")
        self.assertEqual(integ.status_code, 200)
        self.assertIn("Gmail Sync proposals", integ.text)
        self.assertIn("ML Engineer — Acme", integ.text)
        self.assertIn("Approve &amp; save", integ.text)
        self.assertIn("Skip", integ.text)

        dash = client.get("/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn("Pending Gmail Sync proposals: <strong>1</strong>", dash.text)
        self.assertNotIn("/integrations#gmail-proposals", dash.text)

    def test_approve_writes_step_7a_csv_sanitized_and_outcome_md_and_skip_marks_processed(self):
        seed_tracker_row(
            self.root,
            company="Acme",
            role="ML Engineer",
            status="applied",
            deadline="2026-12-20",
        )
        seed_tracker_row(
            self.root,
            company="Beta",
            role="Backend Engineer",
            status="drafted",
            day="2026-11-25",
        )
        raw_proposals = {
            "version": 1,
            "proposals": [
                {
                    "company": "Acme",
                    "role": "ML Engineer",
                    "signal": "Interview invite",
                    "stage": "Technical interview",
                    "current_status": "applied",
                    "proposed_status": "interview",
                    "email_subject": 'Re: Invite, "Technical"\nRound',
                    "email_sender": "Talent <talent@acme.com>",
                    "email_date": "2026-12-03",
                    "message_id": "<m-acme@acme.com>",
                    "summary": "Technical interview scheduled",
                },
                {
                    "company": "Beta",
                    "role": "Backend Engineer",
                    "signal": "Application ack",
                    "current_status": "drafted",
                    "proposed_status": "applied",
                    "email_subject": "Thanks for applying, Beta",
                    "email_sender": "Jobs <jobs@beta.com>",
                    "email_date": "2026-12-02",
                    "message_id": "<m-beta@beta.com>",
                    "summary": "Application received",
                },
            ],
        }
        (self.root / "gmail_sync").mkdir(parents=True, exist_ok=True)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(raw_proposals), encoding="utf-8"
        )
        gmail_proposals.ingest_proposals(self.root)

        pending = gmail_proposals.list_proposals(self.root, status_filter="pending")
        self.assertEqual(len(pending), 2)
        acme_prop = next(p for p in pending if p["company"] == "Acme")
        beta_prop = next(p for p in pending if p["company"] == "Beta")

        _, client, csrf = self._new_client()
        self.addCleanup(client.close)

        # Approve Acme (with commas, double quotes, and newlines in subject)
        res_ok = post_csrf(
            client,
            f"/integrations/gmail/{acme_prop['id']}/approve",
            csrf,
            {},
            follow_redirects=False,
        )
        self.assertEqual(res_ok.status_code, 303)

        # Verify tracker CSV parses cleanly with exact columns and preserved deadline
        with (self.root / "job_search_tracker.csv").open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        acme_row = next(r for r in rows if r["company"] == "Acme")
        self.assertIsNone(acme_row.get(None))
        self.assertEqual(acme_row["status"], "interview")
        self.assertEqual(acme_row["deadline"], "2026-12-20")
        self.assertEqual(acme_row["cv_file"], "cv/main_acme_ml.tex")
        self.assertIn("gmail-sync: Interview invite", acme_row["notes"])
        self.assertIn("Re: Invite Technical Round", acme_row["notes"])
        self.assertNotIn(",", acme_row["notes"])

        # Verify outcome.md ticked Technical interview and kept verbatim subject in Notes
        outcome_text = (
            self.root / "documents" / "applications" / "acme_ml_engineer" / "outcome.md"
        ).read_text(encoding="utf-8")
        self.assertIn("- [x] Technical interview (2026-12-03)", outcome_text)
        self.assertIn("2026-12-03 (via /gmail-sync): Technical interview scheduled.", outcome_text)
        self.assertIn('Source: "Re: Invite, "Technical" Round" from Talent <talent@acme.com>, 2026-12-03.', outcome_text)

        # Skip Beta: tracker stays drafted, no outcome.md created, message_id marked processed
        res_skip = post_csrf(
            client,
            f"/integrations/gmail/{beta_prop['id']}/skip",
            csrf,
            {},
            follow_redirects=False,
        )
        self.assertEqual(res_skip.status_code, 303)
        with (self.root / "job_search_tracker.csv").open(encoding="utf-8", newline="") as fh:
            rows_after = list(csv.DictReader(fh))
        beta_row = next(r for r in rows_after if r["company"] == "Beta")
        self.assertEqual(beta_row["status"], "drafted")
        self.assertFalse(
            (self.root / "documents" / "applications" / "beta_backend_engineer" / "outcome.md").exists()
        )
        state = gmail_proposals.load_sync_state(self.root)
        self.assertIn("<m-acme@acme.com>", state["processed_message_ids"])
        self.assertIn("<m-beta@beta.com>", state["processed_message_ids"])

        # Re-ingesting the same message IDs must never re-propose them.
        prev = gmail_proposals.load_store(self.root)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(raw_proposals), encoding="utf-8"
        )
        reingest = gmail_proposals.ingest_proposals(self.root, previous=prev)
        self.assertEqual(reingest["new_proposals"], [])
        self.assertEqual(gmail_proposals.pending_count(self.root), 0)

        # Even without previous snapshot, processed_message_ids in state.json blocks re-proposing.
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(raw_proposals), encoding="utf-8"
        )
        reingest_no_prev = gmail_proposals.ingest_proposals(self.root)
        self.assertEqual(reingest_no_prev["new_proposals"], [])
        self.assertEqual(gmail_proposals.pending_count(self.root), 0)

    def test_approve_drafted_row_updates_submission_date(self):
        seed_tracker_row(
            self.root,
            company="Gamma",
            role="Data Engineer",
            status="drafted",
            day="2026-11-20",
        )
        (self.root / "gmail_sync").mkdir(parents=True, exist_ok=True)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "proposals": [
                        {
                            "company": "Gamma",
                            "role": "Data Engineer",
                            "signal": "Application ack",
                            "current_status": "drafted",
                            "proposed_status": "applied",
                            "email_subject": "Application received",
                            "email_sender": "jobs@gamma.com",
                            "email_date": "2026-12-02",
                            "message_id": "<m-gamma@gamma.com>",
                            "summary": "Confirmed receipt",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        gmail_proposals.ingest_proposals(self.root)
        prop = gmail_proposals.list_proposals(self.root, status_filter="pending")[0]

        _, client, csrf = self._new_client()
        self.addCleanup(client.close)
        resp = post_csrf(
            client,
            f"/integrations/gmail/{prop['id']}/approve",
            csrf,
            {"submitted_date": "2026-12-01"},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 303)
        _, rows = tracker.load_tracker(self.root)
        gamma = next(r for r in rows if r["company"] == "Gamma")
        self.assertEqual(gamma["status"], "applied")
        self.assertEqual(gamma["date"], "2026-12-01")

    def test_never_proposes_hired_or_offer_declined_or_final_status_conflicts(self):
        seed_tracker_row(self.root, company="Closed Co", role="SWE", status="rejected")
        seed_tracker_row(self.root, company="Offer Co", role="MLE", status="offer")

        (self.root / "gmail_sync").mkdir(parents=True, exist_ok=True)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "proposals": [
                        {
                            "company": "Offer Co",
                            "role": "MLE",
                            "signal": "Offer accepted",
                            "current_status": "offer",
                            "proposed_status": "hired",
                            "email_subject": "Welcome aboard",
                            "email_sender": "hr@offer.com",
                            "email_date": "2026-12-03",
                            "message_id": "<m-hired@offer.com>",
                        },
                        {
                            "company": "Offer Co",
                            "role": "MLE",
                            "signal": "Offer declined",
                            "current_status": "offer",
                            "proposed_status": "offer_declined",
                            "email_subject": "Sorry to see you go",
                            "email_sender": "hr@offer.com",
                            "email_date": "2026-12-03",
                            "message_id": "<m-declined@offer.com>",
                        },
                        {
                            "company": "Closed Co",
                            "role": "SWE",
                            "signal": "Interview invite",
                            "current_status": "rejected",
                            "proposed_status": "interview",
                            "email_subject": "Next steps",
                            "email_sender": "hr@closed.com",
                            "email_date": "2026-12-03",
                            "message_id": "<m-conflict@closed.com>",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        res = gmail_proposals.ingest_proposals(self.root)
        self.assertEqual(res["pending_count"], 0)
        self.assertEqual(gmail_proposals.list_proposals(self.root, status_filter="pending"), [])
        conflicts = gmail_proposals.list_conflicts(self.root)
        self.assertEqual(len(conflicts), 3)

    def test_existing_outcome_md_history_preserved_and_rejected_sets_date_resolved(self):
        seed_tracker_row(self.root, company="Delta", role="Researcher", status="interview")
        archive = self.root / "documents" / "applications" / "delta_researcher"
        archive.mkdir(parents=True, exist_ok=True)
        outcome_file = archive / "outcome.md"
        outcome_file.write_text(
            "# Outcome: Delta — Researcher\n\n"
            "**Status:** in_progress\n\n"
            "## Interview stages reached\n"
            "- [x] Phone screen (2026-11-29)\n"
            "- [ ] Technical interview\n"
            "- [ ] Case interview\n"
            "- [ ] Final round\n"
            "- [ ] Offer received\n\n"
            "## Notes\n"
            "2026-11-29: Good initial phone screen.\n",
            encoding="utf-8",
        )
        (self.root / "gmail_sync").mkdir(parents=True, exist_ok=True)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "proposals": [
                        {
                            "company": "Delta",
                            "role": "Researcher",
                            "signal": "Rejection",
                            "current_status": "interview",
                            "proposed_status": "rejected",
                            "email_subject": "Update on your application",
                            "email_sender": "jobs@delta.com",
                            "email_date": "2026-12-03",
                            "message_id": "<m-delta-rej@delta.com>",
                            "summary": "Not moving forward after interview",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        gmail_proposals.ingest_proposals(self.root)
        prop = gmail_proposals.list_proposals(self.root, status_filter="pending")[0]

        approved = gmail_proposals.approve_proposal(self.root, prop["id"])
        self.assertEqual(approved["status"], "approved")
        updated = outcome_file.read_text(encoding="utf-8")
        self.assertIn("**Status:** rejected", updated)
        self.assertIn("**Date resolved:** 2026-12-03", updated)
        self.assertIn("- [x] Phone screen (2026-11-29)", updated)
        self.assertIn("2026-11-29: Good initial phone screen.", updated)
        self.assertIn("2026-12-03 (via /gmail-sync): Not moving forward after interview.", updated)

    def test_approve_refuses_if_tracker_row_became_final_after_ingestion(self):
        seed_tracker_row(self.root, company="Epsilon", role="Analyst", status="applied")
        (self.root / "gmail_sync").mkdir(parents=True, exist_ok=True)
        (self.root / "gmail_sync" / "proposals.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "proposals": [
                        {
                            "company": "Epsilon",
                            "role": "Analyst",
                            "signal": "Interview invite",
                            "stage": "Phone screen",
                            "current_status": "applied",
                            "proposed_status": "interview",
                            "email_subject": "Phone screen",
                            "email_sender": "hr@epsilon.com",
                            "email_date": "2026-12-03",
                            "message_id": "<m-eps@epsilon.com>",
                            "summary": "Phone screen invite",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        gmail_proposals.ingest_proposals(self.root)
        prop = gmail_proposals.list_proposals(self.root, status_filter="pending")[0]

        # Simulate manual resolution to Final in tracker before user approves proposal.
        tracker.upsert_outcome(
            self.root,
            {"company": "Epsilon", "role": "Analyst", "status": "withdrawn", "date": "2026-12-03"},
        )
        _, client, csrf = self._new_client()
        self.addCleanup(client.close)
        resp = post_csrf(
            client,
            f"/integrations/gmail/{prop['id']}/approve",
            csrf,
            {},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 303)
        self.assertIn("error=", resp.headers["location"])
        _, rows = tracker.load_tracker(self.root)
        eps = next(r for r in rows if r["company"] == "Epsilon")
        self.assertEqual(eps["status"], "withdrawn")

    def test_gmail_scheduler_and_notification_settings_default_off_and_persist(self):
        # Default scheduler is OFF and skips ticks.
        clock_now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        sched = GmailSyncScheduler(
            SimpleNamespace(root=self.root, config_path=self.config),
            JobRunner(),
            enabled=False,
            interval_hours=6,
            now_fn=lambda: datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(sched.tick(now=clock_now)["reason"], "disabled")

        app1, client1, csrf1 = self._new_client()
        try:
            settings_html = client1.get("/settings").text
            self.assertIn('name="gmail_sync_enabled"', settings_html)
            self.assertIn('name="gmail_sync_interval_hours"', settings_html)
            self.assertIn('name="notify_gmail_proposals"', settings_html)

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
                    "scrape_interval_hours": "3",
                    "gmail_sync_enabled": "true",
                    "gmail_sync_interval_hours": "8",
                    "notify_recipient_email": "owner@example.com",
                    "notify_new_jobs": "false",
                    "notify_draft_ready": "false",
                    "notify_scrape_error": "false",
                    "notify_gmail_proposals": "true",
                },
            )
            self.assertEqual(saved.status_code, 200)
        finally:
            client1.close()

        # Restart fresh app -> settings persisted.
        app2, client2, _ = self._new_client()
        try:
            self.assertTrue(app2.state.gmail_scheduler.status()["enabled"])
            self.assertEqual(app2.state.gmail_scheduler.status()["interval_hours"], 8)
            reloaded = client2.get("/settings").text
            self.assertIn('value="8"', reloaded)
        finally:
            client2.close()

        cfg = config_module.load(self.config)
        self.assertTrue(cfg.schedule.gmail_sync_enabled)
        self.assertEqual(cfg.schedule.gmail_sync_interval_hours, 8)
        self.assertTrue(cfg.notifications.notify_gmail_proposals)

        # When notify_gmail_proposals=True and run_sync ingests a proposal, 1 email is sent.
        seed_tracker_row(self.root, company="Acme", role="ML Engineer", status="applied")
        provider = ScriptedProvider(
            [
                assistant_call(
                    "1",
                    "WriteArtifact",
                    {
                        "file_path": "gmail_sync/proposals.json",
                        "content": json.dumps(
                            {
                                "version": 1,
                                "proposals": [
                                    {
                                        "company": "Acme",
                                        "role": "ML Engineer",
                                        "signal": "Offer extended",
                                        "current_status": "applied",
                                        "proposed_status": "offer",
                                        "email_subject": "Offer Letter",
                                        "email_sender": "hr@acme.com",
                                        "email_date": "2026-12-03",
                                        "message_id": "<offer-1@acme.com>",
                                        "summary": "Offer extended for ML Engineer",
                                    }
                                ],
                            }
                        ),
                    },
                ),
                {"role": "assistant", "content": "done"},
            ]
        )
        from portal import pipeline

        with mock.patch.dict(
            os.environ,
            {"OPENAI_API_KEY": "test", "GMAIL_APP_PASSWORD": "pw"},
            clear=False,
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda c: provider
        ), mock.patch(
            "portal.notifier.smtplib.SMTP", FakeSMTP
        ):
            pipeline.run_sync(
                SimpleNamespace(root=self.root, config_path=self.config),
                "gmail-sync",
                lambda msg: None,
            )
        self.assertEqual(len(FakeSMTP.sent_messages), 1)
        self.assertEqual(FakeSMTP.sent_messages[0]["to"], "owner@example.com")
        self.assertIn("/integrations#gmail-proposals", FakeSMTP.sent_messages[0]["body"])
        self.assertIn("Offer extended", FakeSMTP.sent_messages[0]["body"])


if __name__ == "__main__":
    unittest.main()
