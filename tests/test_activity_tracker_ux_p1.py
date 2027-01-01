"""Unit and render tests for UX P1 principles on /activity and tracker (/outcome)."""

from __future__ import annotations

import csv
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from portal import saas_db, state_views
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"
REPO_ROOT = Path(__file__).resolve().parents[1]


class StatusTokenConsistencyTests(unittest.TestCase):
    def test_semantic_status_tones_are_unified(self):
        expected = {
            "new": "info",
            "ranked": "info",
            "drafted": "warning",
            "applied": "warning",
            "approved": "success",
            "shortlisted": "success",
            "offer": "success",
            "hired": "success",
            "interview": "info",
            "failed": "danger",
            "gagal": "danger",
            "error": "danger",
            "rejected": "danger",
            "unreachable": "danger",
        }
        for status, tone in expected.items():
            self.assertEqual(state_views._status_tone(status), tone, status)

    def test_css_defines_info_token_and_templates_have_no_hardcoded_colors(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        for token in ("--info:", "--info-bg:", "--info-ink:", "--success:", "--warning:", "--danger:"):
            self.assertIn(token, css)
        self.assertIn("background: var(--success);", css)
        self.assertIn("background: var(--info);", css)

        hex_or_rgb = re.compile(r"#[0-9a-fA-F]{3,6}\b|rgba?\(|hsla?\(")
        for name in ("activity.html", "outcome.html", "dashboard.html", "_job_card.html"):
            tpl = (REPO_ROOT / "portal" / "templates" / name).read_text(encoding="utf-8")
            self.assertIsNone(
                hex_or_rgb.search(tpl),
                f"Found hardcoded color in {name}",
            )

        dash_tpl = (REPO_ROOT / "portal" / "templates" / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn(
            '<span class="status-pill status-pill--warning">{{ approval_queue|length }} pending</span>',
            dash_tpl,
        )

    def test_format_activity_row_exposes_audit_fields_and_next_action(self):
        ok_row = state_views.format_activity_row(
            {
                "id": "act-ok",
                "name": "process_job",
                "status": "succeeded",
                "started_at": "2027-01-01T10:00:00+00:00",
                "finished_at": "2027-01-01T10:01:30+00:00",
                "duration_ms": 90000,
                "last_message": "Job drafted",
                "log": ["Stage: rank", "Stage: drafted"],
                "result": {"approval_status": "drafted"},
                "job_key": "example-co_backend-eng",
            }
        )
        self.assertEqual(ok_row["status_tone"], "success")
        self.assertEqual(ok_row["outcome_label"], "Succeeded")
        self.assertEqual(ok_row["started_display"], "2027-01-01 10:00")
        self.assertEqual(ok_row["finished_display"], "2027-01-01 10:01")
        self.assertEqual(ok_row["last_stage"], "drafted")
        self.assertEqual(ok_row["failure_reason"], "")
        self.assertIsNone(ok_row["next_action"])

        fail_row = state_views.format_activity_row(
            {
                "id": "act-fail",
                "name": "process_job",
                "status": "failed",
                "started_at": "2027-01-01T11:00:00+00:00",
                "finished_at": "2027-01-01T11:00:45+00:00",
                "last_message": "Request timed out",
                "log": ["started", "FAILED: Request timed out"],
                "result": {"failed_stage": "apply", "error": "LLM request timed out"},
                "job_key": "example-co_backend-eng",
            }
        )
        self.assertEqual(fail_row["status_tone"], "danger")
        self.assertEqual(fail_row["outcome_label"], "Failed")
        self.assertEqual(fail_row["last_stage"], "apply")
        self.assertEqual(fail_row["failure_reason"], "LLM request timed out")
        self.assertEqual(fail_row["next_action"]["method"], "post")
        self.assertEqual(
            fail_row["next_action"]["href"],
            "/scrape/jobs/example-co_backend-eng/process",
        )
        self.assertEqual(fail_row["next_action"]["label"], "Retry job")

        interrupted_row = state_views.format_activity_row(
            {
                "id": "act-int",
                "name": "rank",
                "status": "failed",
                "started_at": "2027-01-01T12:00:00+00:00",
                "finished_at": "2027-01-01T12:02:00+00:00",
                "last_message": "Terputus: server restarted.",
                "log": ["started", "TERPUTUS: server restarted."],
                "result": {"interrupted": True, "error": "Server restarted"},
            }
        )
        self.assertTrue(interrupted_row["is_interrupted"])
        self.assertEqual(interrupted_row["outcome_label"], "Interrupted")
        self.assertEqual(interrupted_row["next_action"]["method"], "get")
        self.assertEqual(interrupted_row["next_action"]["href"], "/rank")


class ActivityAndTrackerRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ux-p1-")
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        cfg = self.root / "config.toml"
        cfg.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=cfg,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.addCleanup(lambda: self.app.state.jobs.shutdown(timeout=2.0))
        token = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            token,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

    def _write_tracker(self, rows: list[dict[str, str]]) -> None:
        tracker_path = self.root / "job_search_tracker.csv"
        fieldnames = ["company", "role", "status", "date", "notes", "portal", "fit_rating"]
        with tracker_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)

    def test_activity_empty_state_directs_to_scrape(self):
        html = self.client.get("/activity").text
        self.assertIn('data-empty-state="empty"', html)
        self.assertIn("No activity yet. Start a scrape to populate your job pipeline.", html)
        self.assertIn('href="/scrape">Start scrape</a>', html)
        self.assertIn("Showing 0 of 0", html)

    def test_activity_populated_auditable_filter_chips_and_filtered_empty(self):
        saas_db.record_activity(
            self.root,
            saas_db.OWNER_USER_ID,
            {
                "id": "a-ok",
                "name": "ingest_html",
                "status": "succeeded",
                "started_at": "2027-01-01T08:00:00+00:00",
                "finished_at": "2027-01-01T08:00:12+00:00",
                "duration_ms": 12000,
                "last_message": "Imported example posting",
                "log": ["Stage: parse", "Imported example posting"],
                "result": {"stage": "parse"},
                "created_at": "2027-01-01T08:00:00+00:00",
            },
        )
        saas_db.record_activity(
            self.root,
            saas_db.OWNER_USER_ID,
            {
                "id": "a-fail",
                "name": "process_job",
                "status": "failed",
                "job_key": "example-co_platform-eng",
                "started_at": "2027-01-01T09:00:00+00:00",
                "finished_at": "2027-01-01T09:00:30+00:00",
                "duration_ms": 30000,
                "last_message": "Apply stage timed out",
                "log": ["Stage: rank", "FAILED: Apply stage timed out"],
                "result": {"failed_stage": "apply", "error": "Apply stage timed out"},
                "created_at": "2027-01-01T09:00:00+00:00",
            },
        )

        page = self.client.get("/activity").text
        self.assertIn("Showing 2 of 2", page)
        self.assertIn("2027-01-01 09:00", page)
        self.assertIn("2027-01-01 09:00", page)
        self.assertIn("apply", page)
        self.assertIn("Failed", page)
        self.assertIn("Succeeded", page)
        self.assertIn("Apply stage timed out", page)
        self.assertIn('action="/scrape/jobs/example-co_platform-eng/process"', page)
        self.assertIn("Retry job", page)
        self.assertNotIn("data-status=", page)

        # Single primary action per row check on failed row
        fail_row_match = re.search(r'<article[^>]*id="act-a-fail".*?</article>', page, re.S)
        self.assertIsNotNone(fail_row_match)
        fail_row_html = fail_row_match.group(0)
        primary_buttons = re.findall(r'class="button"', fail_row_html)
        self.assertEqual(len(primary_buttons), 1)

        # Active filter chips + individual removal + result count
        filtered = self.client.get("/activity?kind=process_job&status=failed").text
        self.assertIn("Showing 1 of 2", filtered)
        self.assertIn("Process: process_job", filtered)
        self.assertIn("Status: failed", filtered)
        self.assertIn('href="/activity?status=failed"', filtered)
        self.assertIn('href="/activity?kind=process_job"', filtered)
        self.assertIn("Clear filters", filtered)

        # Filtered empty state shows Clear filters action
        empty_filtered = self.client.get("/activity?kind=ingest_html&status=failed").text
        self.assertIn("Showing 0 of 2", empty_filtered)
        self.assertIn('data-empty-state="filtered"', empty_filtered)
        self.assertIn("No activity matches the selected filters.", empty_filtered)
        self.assertIn("Clear filters", empty_filtered)

    def test_tracker_empty_and_populated_with_filter_chips_and_consistent_tones(self):
        empty_html = self.client.get("/outcome").text
        self.assertIn('data-empty-state="empty"', empty_html)
        self.assertIn("No tracked applications yet. Start a scrape or log an outcome above.", empty_html)
        self.assertIn('href="/scrape">Start scrape</a>', empty_html)

        self._write_tracker(
            [
                {
                    "company": "Alpha Example",
                    "role": "Backend Engineer",
                    "status": "offer",
                    "date": "2027-01-01",
                    "notes": "Offer received",
                    "portal": "example",
                    "fit_rating": "5",
                },
                {
                    "company": "Beta Example",
                    "role": "Frontend Engineer",
                    "status": "interview",
                    "date": "2027-01-02",
                    "notes": "Technical round",
                    "portal": "example",
                    "fit_rating": "4",
                },
                {
                    "company": "Gamma Example",
                    "role": "Data Engineer",
                    "status": "rejected",
                    "date": "2027-01-03",
                    "notes": "Role closed",
                    "portal": "example",
                    "fit_rating": "3",
                },
            ]
        )

        html = self.client.get("/outcome").text
        self.assertIn('id="outcome-result-count" aria-live="polite">Showing 3 of 3</span>', html)
        self.assertIn('id="outcome-active-chips"', html)
        self.assertIn('id="outcome-chip-remove"', html)
        self.assertIn('id="outcome-filter-empty"', html)
        self.assertIn("Clear filters", html)
        self.assertIn('data-status-tone="success"', html)
        self.assertIn('data-status-tone="info"', html)
        self.assertIn('data-status-tone="danger"', html)
        self.assertIn('status-pill status-pill--success', html)
        self.assertIn('status-pill status-pill--info', html)
        self.assertIn('status-pill status-pill--danger', html)


if __name__ == "__main__":
    unittest.main()
