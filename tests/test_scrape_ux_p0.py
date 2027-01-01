"""Unit tests for UX P0 'transparent long-running process' on /scrape."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from portal import saas_db, state_views
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, post_csrf

REPO_ROOT = Path(__file__).resolve().parent.parent
OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"


class ScrapeStageBuilderTests(unittest.TestCase):
    def test_queued_job_marks_all_stages_waiting(self):
        out = state_views.build_scrape_stages({"name": "scrape", "status": "queued", "log": []})
        self.assertIsNotNone(out)
        self.assertEqual([s["status"] for s in out["stages"]], ["waiting", "waiting", "waiting"])
        self.assertEqual([s["key"] for s in out["stages"]], ["fetch", "guard", "store"])

    def test_running_job_advances_and_detects_fetch_layers(self):
        running_fetch = state_views.build_scrape_stages(
            {
                "name": "scrape",
                "status": "running",
                "log": ["started", "Trying ats_api (greenhouse) then jsonld and scrapling"],
            }
        )
        self.assertEqual([s["status"] for s in running_fetch["stages"]], ["running", "waiting", "waiting"])
        self.assertEqual(running_fetch["stages"][0]["layers"], ["ATS API", "JSON-LD", "Scrapling"])

        running_guard = state_views.build_scrape_stages(
            {
                "name": "process_job",
                "status": "running",
                "log": ["started", "Lapisan fetch: WebFetch(ok)", "posting_guard checking content"],
            }
        )
        self.assertEqual([s["status"] for s in running_guard["stages"]], ["done", "running", "waiting"])
        self.assertIn("WebFetch", running_guard["stages"][0]["layers"])

        running_store = state_views.build_scrape_stages(
            {
                "name": "process_job",
                "status": "running",
                "log": ["started", "posting_guard clean", "Tahap 2 (apply): saving results"],
            }
        )
        self.assertEqual([s["status"] for s in running_store["stages"]], ["done", "done", "running"])

    def test_done_job_marks_all_stages_done(self):
        out = state_views.build_scrape_stages(
            {"name": "scrape", "status": "done", "log": ["started", "done"], "result": {"new_jobs": 3}}
        )
        self.assertEqual([s["status"] for s in out["stages"]], ["done", "done", "done"])
        self.assertIn("3 new job(s) saved", out["stages"][2]["detail"])

    def test_failed_job_stops_at_failing_stage_with_reason_and_action(self):
        out = state_views.build_scrape_stages(
            {
                "name": "scrape",
                "status": "error",
                "job_url": "https://example.com/jobs/123",
                "log": ["started", "ERROR: blocked_robots: disallowed by robots.txt"],
                "result": {"error": "blocked_robots: disallowed by robots.txt"},
            }
        )
        self.assertEqual([s["status"] for s in out["stages"]], ["failed", "waiting", "waiting"])
        err = out["stages"][0]["error"]
        self.assertIsNotNone(err)
        self.assertIn("robots.txt", err["what"])
        self.assertTrue(any(a["label"] == "Import HTML manually" for a in err["actions"]))
        self.assertEqual(err["actions"][0]["prefill_url"], "https://example.com/jobs/123")
        self.assertIsNone(out["stages"][1]["error"])


class ScrapeErrorClassificationTests(unittest.TestCase):
    def test_all_error_patterns_include_what_why_and_clickable_action(self):
        cases = [
            ("challenge detected: Cloudflare anti-bot", "ingest", "guard", "Import HTML manually"),
            ("Disallowed by robots.txt", "scrape", "fetch", "Import HTML manually"),
            ("Connection timed out after 15s", "scrape", "fetch", "Try again"),
            ("URL lowongan tidak ditemukan (canonical missing)", "ingest", "fetch", "Add job URL"),
            ("Ukuran file HTML melebihi batas 5 MB.", "ingest", "guard", "Choose HTML file"),
            ("Kuota scrape habis.", "ingest", "store", "View billing"),
            ("Unexpected parser issue", "scrape", "fetch", "Try again"),
        ]
        for msg, ctx, expected_stage, expected_label in cases:
            with self.subTest(msg=msg):
                err = state_views.classify_scrape_error(msg, context=ctx)
                self.assertEqual(err["stage"], expected_stage)
                self.assertTrue(err["what"].strip())
                self.assertTrue(err["why"].strip())
                self.assertGreaterEqual(len(err["actions"]), 1)
                self.assertIn(expected_label, [a["label"] for a in err["actions"]])
                self.assertNotIn("terjadi kesalahan", err["what"].lower())


class ScrapePageUxP0Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "job_scraper").mkdir(parents=True)
        (self.root / "job_scraper" / "seen_jobs.json").write_text(
            json.dumps(
                {
                    "seen": {
                        "acme_backend": {
                            "title": "Backend Engineer",
                            "company": "Acme",
                            "portal": "manual_html",
                            "source": "manual_html",
                            "url": "https://example.com/jobs/backend",
                            "status": "new",
                        }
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

        csrf = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            csrf,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

    def test_scrape_renders_running_and_failed_stages_inline(self):
        # Running job with fetch layers
        running_id = "jobrun01"
        self.app.state.jobs._jobs[running_id] = {
            "id": running_id,
            "user_id": saas_db.OWNER_USER_ID,
            "name": "scrape",
            "status": "running",
            "job_key": "",
            "job_url": "",
            "log": ["started", "Layer ats_api + jsonld"],
            "result": None,
        }
        res_run = self.client.get(f"/scrape?job={running_id}")
        self.assertEqual(res_run.status_code, 200)
        html_run = res_run.text
        self.assertIn('data-stage="fetch" data-stage-state="running"', html_run)
        self.assertIn('data-stage="guard" data-stage-state="waiting"', html_run)
        self.assertIn('data-stage="store" data-stage-state="waiting"', html_run)
        self.assertIn("ATS API", html_run)
        self.assertIn("JSON-LD", html_run)

        # Failed job stops at fetch stage with inline error & manual HTML recovery
        fail_id = "jobfail01"
        self.app.state.jobs._jobs[fail_id] = {
            "id": fail_id,
            "user_id": saas_db.OWNER_USER_ID,
            "name": "scrape",
            "status": "error",
            "job_key": "",
            "job_url": "https://example.com/jobs/blocked",
            "log": ["started", "ERROR: blocked_robots: disallowed by robots.txt"],
            "result": {"error": "blocked_robots: disallowed by robots.txt"},
        }
        res_fail = self.client.get(f"/scrape?job={fail_id}")
        self.assertEqual(res_fail.status_code, 200)
        html_fail = res_fail.text
        fetch_li = re.search(
            r'<li class="scrape-stage scrape-stage--failed" data-stage="fetch"[^>]*>(.*?)</li>',
            html_fail,
            re.S,
        )
        self.assertIsNotNone(fetch_li)
        self.assertIn("robots.txt", fetch_li.group(1))
        self.assertIn("Import HTML manually", fetch_li.group(1))
        self.assertIn('href="#manual-html"', fetch_li.group(1))
        self.assertIn('data-stage="guard" data-stage-state="waiting"', html_fail)

    def test_manual_html_challenge_error_renders_inside_guard_stage(self):
        csrf = csrf_token(self.client, "/scrape")
        res = post_csrf(
            self.client,
            "/scrape/ingest-html",
            csrf,
            {
                "url": "https://example.com/jobs/cf",
                "html_text": "<html><title>Just a moment...</title><body>Checking your browser before accessing Cloudflare challenge</body></html>",
            },
        )
        self.assertEqual(res.status_code, 400)
        html = res.text
        guard_li = re.search(
            r'<li class="scrape-stage scrape-stage--failed" data-stage="guard"[^>]*>(.*?)</li>',
            html,
            re.S,
        )
        self.assertIsNotNone(guard_li)
        self.assertIn("Import HTML manually", guard_li.group(1))
        self.assertIn('data-stage="fetch" data-stage-state="done"', html)
        self.assertIn('data-stage="store" data-stage-state="waiting"', html)

    def test_one_primary_button_per_card_and_40px_row_targets(self):
        html = self.client.get("/scrape").text

        # Check each card/section has <= 1 primary button (.button without role modifier)
        def _count_primary_buttons(fragment: str) -> int:
            count = 0
            for m in re.finditer(r'<button\b[^>]*class="([^"]*)"', fragment):
                classes = set(m.group(1).split())
                if "button" not in classes:
                    continue
                if classes & {"button--secondary", "button--ghost", "button--danger", "button--fab"}:
                    continue
                count += 1
            return count

        for card_id in ("scheduler", "adapters", "manual-html", "jobs-found", "delete-history"):
            match = re.search(
                rf'<(?:article|section|div)[^>]*id="{card_id}"[^>]*>(.*?)</(?:article|section)>'
                if card_id not in ("manual-html", "delete-history")
                else rf'<div class="modal" id="{card_id}"[^>]*>(.*?)</div>\s*(?=<div class="modal"|{{%|$|<script)',
                html,
                re.S,
            )
            self.assertIsNotNone(match, f"Card/modal #{card_id} not found")
            with self.subTest(card=card_id):
                self.assertLessEqual(_count_primary_buttons(match.group(1)), 1)

        # FAB opens Upload HTML and Delete history modals (and both modals are hidden by default)
        self.assertIn('data-scrape-modal-open="manual-html"', html)
        self.assertIn('data-scrape-modal-open="delete-history"', html)
        self.assertIn('id="manual-html" data-scrape-modal="manual-html" hidden', html)
        self.assertIn('id="delete-history" data-scrape-modal="delete-history" hidden', html)

        # Row action buttons: <= 4 visible, no button--sm (so md = 40x40px)
        group_match = re.search(r'<div class="[^"]*scrape-action-group[^"]*">(.*?)</div>', html, re.S)
        self.assertIsNotNone(group_match)
        group_html = group_match.group(1)
        actions = re.findall(r'<(?:button|a)\b[^>]*class="([^"]*)"', group_html)
        self.assertGreaterEqual(len(actions), 1)
        self.assertLessEqual(len(actions), 4)
        for cls in actions:
            self.assertNotIn("button--sm", cls)
            self.assertIn("button--icon", cls)

    def test_css_and_js_motion_and_doherty_contracts(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".scrape-stage,", css)
        reduced_block = css.split("@media (prefers-reduced-motion: reduce)", 1)[1].split("\n@media ", 1)[0]
        self.assertIn(".scrape-stage", reduced_block)
        self.assertIn(".scrape-stage-dot", reduced_block)
        self.assertIn(".scrape-stage-skeleton-bar", reduced_block)

        js = (REPO_ROOT / "portal" / "static" / "scrape.js").read_text(encoding="utf-8")
        self.assertIn("data-client-skeleton", js)
        self.assertIn('setAttribute("aria-busy", "true")', js)
        self.assertIn("MutationObserver", js)
        self.assertIn("prefers-reduced-motion: reduce", js)


if __name__ == "__main__":
    unittest.main()
