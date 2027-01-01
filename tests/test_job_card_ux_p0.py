"""Unit tests for UX P0 'fast and honest job decision' shared card."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from portal import approvals, saas_db, state_views
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, post_csrf

OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"


class JobCardFactsUnitTests(unittest.TestCase):
    def test_missing_fields_are_labeled_explicitly_without_guessing(self):
        today = date(2027, 1, 10)
        entry = {
            "title": "Software Engineer",
            "company": "Example Corp",
            "first_seen": "2027-01-01",
            "status": "new",
        }
        facts = state_views.build_job_card_facts(entry, today=today)
        self.assertEqual(facts["salary_display"], "Salary not listed")
        self.assertFalse(facts["salary_known"])
        self.assertEqual(facts["work_mode_display"], "Work mode not listed")
        self.assertFalse(facts["work_mode_known"])
        self.assertEqual(facts["location_display"], "Location not listed")
        self.assertFalse(facts["location_known"])
        # Must NEVER fall back to first_seen / scrape date!
        self.assertEqual(facts["posted_display"], "Date not listed")
        self.assertFalse(facts["posted_known"])
        self.assertEqual(facts["age_label"], "")
        self.assertFalse(facts["is_stale"])
        self.assertEqual(facts["fresh_badge"], "")

    def test_freshness_marks_stale_over_14_days_and_not_fresh(self):
        today = date(2027, 1, 20)
        fresh = state_views.build_job_card_facts(
            {"title": "Role A", "company": "Company A", "posted_date": (today - timedelta(days=3)).isoformat()},
            today=today,
        )
        self.assertEqual(fresh["age_label"], "Posted 3 days ago")
        self.assertFalse(fresh["is_stale"])
        self.assertEqual(fresh["fresh_badge"], "")

        stale = state_views.build_job_card_facts(
            {"title": "Role B", "company": "Company B", "posted_date": (today - timedelta(days=15)).isoformat()},
            today=today,
        )
        self.assertEqual(stale["age_label"], "Posted 15 days ago")
        self.assertTrue(stale["is_stale"])
        self.assertEqual(stale["fresh_badge"], "Past 14-day window")
        self.assertEqual(stale["fresh_tone"], "danger")

        missing = state_views.build_job_card_facts(
            {"title": "Role C", "company": "Company C", "first_seen": (today - timedelta(days=30)).isoformat()},
            today=today,
        )
        self.assertEqual(missing["posted_display"], "Date not listed")
        self.assertFalse(missing["is_stale"])

    def test_score_includes_top_three_reasons_and_none_for_legacy_entries(self):
        with_reasons = state_views.build_job_card_facts(
            {
                "title": "Backend Engineer",
                "company": "Example Corp",
                "rank_score": 88,
                "score_reasons": {
                    "Stack": "Python and PostgreSQL match",
                    "Remote": "Fully remote across time zone",
                    "Seniority": "Matches 5+ years experience",
                    "Domain": "B2B SaaS platform",
                },
            }
        )
        self.assertEqual(with_reasons["score"], 88)
        self.assertEqual(len(with_reasons["score_reasons_top"]), 3)
        self.assertIn("Stack: Python and PostgreSQL match", with_reasons["score_reasons_top"])

        legacy = state_views.build_job_card_facts(
            {"title": "Legacy Role", "company": "Example Corp", "rank_score": 72}
        )
        self.assertEqual(legacy["score"], 72)
        self.assertEqual(legacy["score_reasons_top"], [])

    def test_unified_status_tones_across_pipeline_states(self):
        self.assertEqual(state_views._status_tone("drafted"), "warning")
        self.assertEqual(state_views._status_tone("Drafted"), "warning")
        self.assertEqual(state_views._status_tone("shortlisted"), "success")
        self.assertEqual(state_views._status_tone("shortlist"), "success")
        self.assertEqual(state_views._status_tone("new"), "info")
        self.assertEqual(state_views._status_tone("ranked"), "info")
        self.assertEqual(state_views._status_tone("unreachable"), "danger")
        self.assertEqual(state_views._status_tone("failed (fetch)"), "danger")


class SharedJobCardRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "job_scraper").mkdir(parents=True)
        today = date.today()
        fresh_date = (today - timedelta(days=3)).isoformat()
        stale_date = (today - timedelta(days=18)).isoformat()
        (self.root / "job_scraper" / "seen_jobs.json").write_text(
            json.dumps(
                {
                    "seen": {
                        "alpha_fresh": {
                            "title": "Platform Engineer",
                            "company": "Alpha Systems",
                            "portal": "example-board",
                            "source": "example-board",
                            "url": "https://jobs.example.test/alpha-1",
                            "salary": "USD 90k-110k",
                            "work_mode": "Remote",
                            "location": "Remote (APAC)",
                            "posted_date": fresh_date,
                            "status": "ranked",
                            "rank_score": 86,
                            "rank_verdict": "Strong fit",
                            "score_shortlisted": True,
                            "score_reasons": {
                                "Stack": "Matches Go and Kubernetes",
                                "Mode": "Remote policy matches preference",
                                "Level": "Senior scope fits background",
                            },
                        },
                        "beta_stale": {
                            "title": "Data Analyst",
                            "company": "Beta Analytics",
                            "portal": "example-board",
                            "source": "example-board",
                            "url": "https://jobs.example.test/beta-2",
                            "posted_date": stale_date,
                            "status": "ranked",
                            "rank_score": 64,
                            "rank_verdict": "Moderate fit",
                            "score_shortlisted": False,
                        },
                        "gamma_incomplete": {
                            "title": "QA Engineer",
                            "company": "Gamma Soft",
                            "portal": "manual_html",
                            "source": "manual_html",
                            "url": "https://jobs.example.test/gamma-3",
                            "first_seen": stale_date,
                            "status": "new",
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        self.config = self.root / "portal.json"
        self.config.write_text(json.dumps({"password": OWNER_PASSWORD}), encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        approvals.record_draft(
            self.root,
            company="Alpha Systems",
            role="Platform Engineer",
            url="https://jobs.example.test/alpha-1",
            fit_rating=86,
            user_id=saas_db.OWNER_USER_ID,
            db_root=self.root,
        )

        token = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            token,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

    def test_shared_card_appears_on_rank_dashboard_and_scrape_with_consistent_status_tone(self):
        rank_html = self.client.get("/rank").text
        dash_html = self.client.get("/dashboard").text
        scrape_html = self.client.get("/scrape").text

        for name, html in (("rank", rank_html), ("dashboard", dash_html), ("scrape", scrape_html)):
            with self.subTest(page=name):
                self.assertIn("data-job-card", html)
                self.assertIn("USD 90k-110k", html)
                self.assertIn("Remote", html)
                self.assertIn("Posted 3 days ago", html)
                self.assertIn("Stack: Matches Go and Kubernetes", html)
                # Drafted status uses unified warning token across all three pages
                self.assertIn("status-pill--warning", html)

        # Stale badge appears on stale card, not on fresh/missing-date cards
        self.assertIn("Past 14-day window", rank_html)
        self.assertIn("Past 14-day window", scrape_html)

        # Incomplete card on /scrape explicitly labels missing fields without using first_seen
        self.assertIn("Salary not listed", scrape_html)
        self.assertIn("Work mode not listed", scrape_html)
        self.assertIn("Location not listed", scrape_html)
        self.assertIn("Date not listed", scrape_html)

    def test_one_primary_button_and_min_40px_actions_per_card(self):
        for path in ("/rank", "/scrape"):
            html = self.client.get(path).text
            cards = re.findall(r'<article class="job-card[^>]*>(.*?)</article>', html, re.S)
            self.assertGreater(len(cards), 0, path)
            for idx, card_html in enumerate(cards):
                with self.subTest(path=path, card=idx):
                    actions_match = re.search(r'<div class="job-card-actions[^>]*>(.*?)</div>', card_html, re.S)
                    if not actions_match:
                        continue
                    act_html = actions_match.group(1)
                    controls = re.findall(r'<(?:button|a)\b[^>]*class="([^"]*)"', act_html)
                    self.assertLessEqual(len(controls), 4)
                    primary_count = 0
                    for cls in controls:
                        classes = set(cls.split())
                        self.assertNotIn("button--sm", classes)
                        if "button" in classes and not (
                            classes & {"button--secondary", "button--ghost", "button--danger", "button--fab"}
                        ):
                            primary_count += 1
                    self.assertLessEqual(primary_count, 1)


if __name__ == "__main__":
    unittest.main()
