"""Tests for Fase 4.5: Standalone offline HTML dashboard report, zero external URLs & user isolation."""

from __future__ import annotations

import re
import tempfile
import unittest
from html.parser import HTMLParser
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, offline_report, saas_db, tenants
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    offline_report = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "report-owner-password"
SECRET = "report-test-secret"


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        self.tags.append(tag.lower())


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalOfflineReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )

    def _register_and_login(
        self, email: str, password: str, name: str
    ) -> tuple[TestClient, str]:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        reg_csrf = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            reg_csrf,
            {"name": name, "email": email, "password": password},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        return client, uid

    def _seed_user_a_portal_data(self, uid: str, *, include_phase4: bool) -> None:
        t_root = tenants.ensure_tenant_workspace(self.root, uid)
        saas_db.upsert_scraped_job(
            self.root,
            uid,
            "job-alpha-1",
            {
                "title": "Backend Engineer",
                "company": "ExampleTech Alpha",
                "portal": "remotive",
                "url": "https://jobs.example.test/alpha-1",
                "status": "shortlisted",
                "score_shortlisted": True,
            },
        )
        saas_db.upsert_scraped_job(
            self.root,
            uid,
            "job-beta-2",
            {
                "title": "Platform Engineer",
                "company": "SampleSoft Beta",
                "portal": "linkedin_public",
                "url": "https://jobs.example.test/beta-2",
                "status": "new",
                "score_shortlisted": False,
            },
        )

        approvals.record_draft(
            t_root,
            company="ExampleTech Alpha",
            role="Backend Engineer",
            url="https://jobs.example.test/alpha-1",
            user_id=uid,
            db_root=self.root,
        )
        approvals.approve_application(
            t_root,
            approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
            user_id=uid,
            db_root=self.root,
        )
        approvals.mark_applied(
            t_root,
            approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
            applied_date="2026-12-01",
            user_id=uid,
            db_root=self.root,
        )
        approvals.record_draft(
            t_root,
            company="SampleSoft Beta",
            role="Platform Engineer",
            url="",
            user_id=uid,
            db_root=self.root,
        )

        if include_phase4:
            saas_db.upsert_interview_prep(
                self.root,
                uid,
                {
                    "prep_key": "exampletech-alpha--backend-engineer",
                    "app_id": approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
                    "company": "ExampleTech Alpha",
                    "role": "Backend Engineer",
                    "stage": "Technical",
                    "questions": {
                        "technical": [{"question": "Q1"}, {"question": "Q2"}],
                        "behavioral": [{"question": "B1"}],
                        "company": [{"question": "C1"}],
                    },
                    "star_stories": [{"title": "Story 1"}],
                    "reverse_questions": ["R1", "R2"],
                },
            )
            saas_db.upsert_skill_gap_analysis(
                self.root,
                uid,
                {
                    "gap_key": "exampletech-alpha--backend-engineer",
                    "app_id": approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
                    "company": "ExampleTech Alpha",
                    "role": "Backend Engineer",
                    "profile_version": 1,
                    "analysis_source": "offline",
                    "summary": {"critical": 1, "medium": 2, "light": 0, "matched_count": 4},
                    "gaps": [{"skill": "Kubernetes", "severity": "kritis"}],
                    "matched_skills": ["Python"],
                },
            )

    def test_offline_html_is_self_contained_has_no_external_urls_and_omits_empty_phase4(self):
        client_a, uid_a = self._register_and_login(
            "alpha@example.test", "password-alpha-1", "Candidate Alpha"
        )
        self._seed_user_a_portal_data(uid_a, include_phase4=False)

        with (
            mock.patch(
                "socket.create_connection",
                side_effect=AssertionError("No network calls allowed"),
            ),
            mock.patch(
                "urllib.request.urlopen",
                side_effect=AssertionError("No urlopen calls allowed"),
            ),
        ):
            # Portal /report puts "View report" first in the FAB menu and drops "Download HTML"
            report_page = client_a.get("/report")
            self.assertEqual(report_page.status_code, 200)
            self.assertNotIn("Download HTML", report_page.text)
            self.assertNotIn('href="/report/offline/download"', report_page.text)

            fab_match = re.search(
                r'<nav[^>]+id="fab-actions"[^>]*>(.*?)</nav>',
                report_page.text,
                re.DOTALL,
            )
            self.assertIsNotNone(fab_match)
            fab_html = fab_match.group(1)
            fab_actions = re.findall(r'aria-label="([^"]+)"', fab_html)
            self.assertGreaterEqual(len(fab_actions), 2)
            self.assertEqual(fab_actions[0], "View report")
            self.assertEqual(fab_actions[1], "Regenerate report")
            self.assertIn('href="/report/offline"', fab_html)

            card_match = re.search(
                r'<section[^>]+id="offline-html-report"[^>]*>(.*?)</section>',
                report_page.text,
                re.DOTALL,
            )
            self.assertIsNotNone(card_match)
            card_html = card_match.group(1)
            self.assertNotIn("report-actions", card_html)
            self.assertNotIn("Download HTML", card_html)
            self.assertNotIn("View report", card_html)

            view_res = client_a.get("/report/offline")
            self.assertEqual(view_res.status_code, 200)
            self.assertIn("text/html", view_res.headers["content-type"])
            self.assertEqual(
                view_res.headers["content-security-policy"],
                offline_report.OFFLINE_REPORT_CSP,
            )
            html_doc = view_res.text

            dl_res = client_a.get("/report/offline/download")
            self.assertEqual(dl_res.status_code, 404)

        # Valid self-contained HTML structure: inline <style>, zero external resources or URLs!
        self.assertTrue(html_doc.startswith("<!DOCTYPE html>"))
        parser = _TagCollector()
        parser.feed(html_doc)
        self.assertIn("style", parser.tags)
        self.assertNotIn("script", parser.tags)
        self.assertNotIn("link", parser.tags)
        self.assertNotIn("img", parser.tags)
        self.assertNotIn("iframe", parser.tags)
        self.assertIsNone(re.search(r"https?://|//cdn\.|@import\s+url", html_doc, re.I))

        # Contains stats & application table rows from stored portal data
        self.assertIn("Candidate Alpha", html_doc)
        self.assertIn("ExampleTech Alpha", html_doc)
        self.assertIn("Backend Engineer", html_doc)
        self.assertIn("SampleSoft Beta", html_doc)
        self.assertIn("Platform Engineer", html_doc)
        self.assertIn("applied", html_doc)
        self.assertIn("drafted", html_doc)
        self.assertIn("jobs.example.test", html_doc)

        # No Phase 4 data saved -> MUST NOT fabricate or render empty Phase 4 sections
        self.assertNotIn('id="interview-prep-summary"', html_doc)
        self.assertNotIn('id="skill-gap-summary"', html_doc)

    def test_includes_phase4_summaries_when_present_and_enforces_user_isolation(self):
        # Unauthenticated request redirects to /login
        anon = TestClient(self.app)
        self.addCleanup(anon.close)
        self.assertEqual(
            anon.get("/report/offline", follow_redirects=False).status_code, 303
        )

        client_a, uid_a = self._register_and_login(
            "usera@example.test", "password-alpha-1", "Candidate Alpha"
        )
        client_b, uid_b = self._register_and_login(
            "userb@example.test", "password-beta-2", "Candidate Beta"
        )

        self._seed_user_a_portal_data(uid_a, include_phase4=True)

        t_root_b = tenants.ensure_tenant_workspace(self.root, uid_b)
        approvals.record_draft(
            t_root_b,
            company="AnotherOrg Gamma",
            role="Data Engineer",
            url="",
            user_id=uid_b,
            db_root=self.root,
        )

        html_a = client_a.get("/report/offline").text
        html_b = client_b.get("/report/offline").text

        # User A sees Phase 4 summaries & own apps, NEVER User B's app
        self.assertIn('id="interview-prep-summary"', html_a)
        self.assertIn('id="skill-gap-summary"', html_a)
        self.assertIn("ExampleTech Alpha", html_a)
        self.assertNotIn("AnotherOrg Gamma", html_a)
        self.assertNotIn("Candidate Beta", html_a)

        # User B sees ONLY User B's app & omits Phase 4 sections cleanly
        self.assertIn("AnotherOrg Gamma", html_b)
        self.assertIn("Candidate Beta", html_b)
        self.assertNotIn("ExampleTech Alpha", html_b)
        self.assertNotIn("Candidate Alpha", html_b)
        self.assertNotIn('id="interview-prep-summary"', html_b)
        self.assertNotIn('id="skill-gap-summary"', html_b)

    def test_markdown_report_card_renders_clean_preview_empty_state_and_matching_copy_source(self):
        # Empty state (new user, no report file, all counts 0)
        empty_client, _ = self._register_and_login(
            "empty@example.test", "password-empty-1", "Candidate Empty"
        )
        empty_html = empty_client.get("/report").text
        empty_preview = re.search(
            r'<div[^>]+id="report-md-preview"[^>]*>(.*?)</div>\s*</section>',
            empty_html,
            re.DOTALL,
        )
        self.assertIsNotNone(empty_preview)
        self.assertIn("report-md-empty", empty_html)
        self.assertIn("Your pipeline summary appears here", empty_preview.group(1))
        self.assertNotIn("**", empty_preview.group(1))
        self.assertNotIn("# ", empty_preview.group(1))
        self.assertNotIn('data-md-count="new"', empty_preview.group(1))

        # Populated state (User A has seeded jobs + applications)
        client_a, uid_a = self._register_and_login(
            "mduser@example.test", "password-md-1", "Candidate MD"
        )
        self._seed_user_a_portal_data(uid_a, include_phase4=False)
        report_html = client_a.get("/report").text

        self.assertIn('data-copy-target="report-md-source"', report_html)
        preview_match = re.search(
            r'<div class="report-md-preview" id="report-md-preview">(.*?)</div>\s*</section>',
            report_html,
            re.DOTALL,
        )
        source_match = re.search(
            r'<pre id="report-md-source" hidden>(.*?)</pre>',
            report_html,
            re.DOTALL,
        )
        self.assertIsNotNone(preview_match)
        self.assertIsNotNone(source_match)

        preview_html = preview_match.group(1)
        md_source = source_match.group(1)

        # Rendered preview has a real heading and ZERO raw Markdown syntax
        self.assertIn('<h3 class="report-md-title">Pipeline Summary — lamarin.ai</h3>', preview_html)
        self.assertNotIn("**", preview_html)
        self.assertNotIn("# ", preview_html)

        # Copy source has proper spacing after every period and matches preview numbers 1:1
        self.assertIn("# Pipeline Summary — lamarin.ai", md_source)
        self.assertIn("## Pipeline", md_source)
        self.assertIn("## Applications", md_source)
        for line in md_source.splitlines():
            if line.startswith("- "):
                self.assertIsNone(re.search(r"\.[A-Za-z0-9]", line), line)

        preview_counts = dict(
            re.findall(r'data-md-count="([^"]+)">(\d+)</strong>', preview_html)
        )
        expected_keys = ("new", "ranked", "shortlisted", "applied", "interview", "offer", "hired")
        self.assertEqual(set(preview_counts.keys()), set(expected_keys))
        for key in expected_keys:
            self.assertIn(f"{preview_counts[key]} {key}.", md_source)

