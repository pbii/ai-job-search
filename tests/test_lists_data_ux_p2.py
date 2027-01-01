"""Unit and render tests for UX P2 advanced lists and data (overflow, estimates, sort, bulk, compare)."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from portal import saas_db, state_views
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"


class SortingUnitTests(unittest.TestCase):
    def test_sort_job_rows_keeps_missing_salary_and_date_at_bottom(self):
        rows = [
            {
                "title": "No Salary Role",
                "salary_display": "Salary not listed",
                "posted_display": "Date not listed",
                "posted_known": False,
                "score": None,
            },
            {
                "title": "Mid Role",
                "salary_display": "USD 3000/month",
                "posted_display": "2027-01-01",
                "posted_known": True,
                "score": 70,
            },
            {
                "title": "Top Role",
                "salary_display": "USD 5000/month",
                "posted_display": "2027-01-05",
                "posted_known": True,
                "score": 92,
            },
        ]

        by_salary = state_views.sort_job_rows(rows, "salary_desc")
        self.assertEqual([r["title"] for r in by_salary], ["Top Role", "Mid Role", "No Salary Role"])

        by_score = state_views.sort_job_rows(rows, "score_desc")
        self.assertEqual([r["title"] for r in by_score], ["Top Role", "Mid Role", "No Salary Role"])

        by_newest = state_views.sort_job_rows(rows, "newest")
        self.assertEqual([r["title"] for r in by_newest], ["Top Role", "Mid Role", "No Salary Role"])


class ListsDataRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lists-data-p2-")
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        (self.root / "job_scraper").mkdir(parents=True, exist_ok=True)
        (self.root / "job_scraper" / "seen_jobs.json").write_text(
            json.dumps(
                {
                    "seen": {
                        "alpha_eng": {
                            "title": "Backend Engineer",
                            "company": "Alpha Example",
                            "url": "https://example.com/jobs/1",
                            "portal": "example",
                            "status": "ranked",
                            "rank_score": 88,
                            "shortlisted": True,
                            "salary": "USD 4000/month",
                            "work_mode": "Remote",
                            "location": "Remote",
                            "posted_date": "2027-01-01",
                        },
                        "beta_eng": {
                            "title": "Platform Engineer",
                            "company": "Beta Example",
                            "url": "https://example.com/jobs/2",
                            "portal": "example",
                            "status": "ranked",
                            "rank_score": 74,
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        tracker_path = self.root / "job_search_tracker.csv"
        with tracker_path.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(
                fh,
                fieldnames=["company", "role", "status", "date", "notes", "portal", "fit_rating"],
            )
            w.writeheader()
            w.writerow(
                {
                    "company": "Alpha Example",
                    "role": "Backend Engineer",
                    "status": "applied",
                    "date": "2027-01-01",
                    "notes": "Submitted",
                    "portal": "example",
                    "fit_rating": "4",
                }
            )
        cfg = self.root / "config.toml"
        cfg.write_text('[llm]\nmodel = "fake-model"\n', encoding="utf-8")
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "JOBSEARCH_PORTAL_PASSWORD": OWNER_PASSWORD,
                "JOBSEARCH_PORTAL_SECRET": SECRET,
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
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

    def test_rank_renders_overflow_sort_and_compare_with_missing_labels(self):
        html = self.client.get("/rank?sort=salary_desc").text
        self.assertIn('data-overflow-menu', html)
        self.assertIn('aria-haspopup="menu"', html)
        self.assertIn("Skill gaps", html)
        self.assertIn("Sorted by: <strong>Highest salary ↓</strong>", html)
        self.assertIn("data-compare-toggle", html)
        self.assertIn('data-compare-salary="Salary not listed"', html)
        self.assertIn('data-compare-modal', html)
        self.assertIn("Compare jobs", html)

    def test_activity_and_outcome_render_pre_apply_estimate_and_safe_bulk_toolbar(self):
        saas_db.record_activity(
            self.root,
            saas_db.OWNER_USER_ID,
            {
                "id": "act-bulk-1",
                "name": "ingest_html",
                "status": "succeeded",
                "started_at": "2027-01-01T08:00:00+00:00",
                "finished_at": "2027-01-01T08:00:10+00:00",
                "last_message": "Imported job",
                "log": ["ok"],
                "created_at": "2027-01-01T08:00:00+00:00",
            },
        )
        act_html = self.client.get("/activity").text
        self.assertIn('id="activity-filter-estimate"', act_html)
        self.assertIn("data-kind-status-counts=", act_html)
        self.assertIn('id="activity-bulk-toolbar"', act_html)
        self.assertIn("Archive selected", act_html)
        self.assertNotIn("Send selected", act_html)

        out_html = self.client.get("/outcome").text
        self.assertIn('id="outcome-bulk-toolbar"', out_html)
        self.assertIn("Archive selected", out_html)
        self.assertNotIn("Send selected", out_html)


if __name__ == "__main__":
    unittest.main()
