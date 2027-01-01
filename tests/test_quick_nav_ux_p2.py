"""Unit and render tests for UX P2 quick navigation (command palette, deep links, breadcrumbs, sidebar)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from portal import saas_db
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"
REPO_ROOT = Path(__file__).resolve().parents[1]


class QuickNavStaticTests(unittest.TestCase):
    def test_forms_js_keeps_safe_search_shortcut_without_command_palette(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        self.assertNotIn("data-command-palette", js)
        self.assertNotIn("ctrlKey || event.metaKey", js)
        self.assertIn("isEditable", js)
        self.assertIn("trapFocus", js)

    def test_sidebar_active_indicator_uses_accent_bar_and_breadcrumb_macro_exists(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn("box-shadow: inset 3px 0 0 var(--sidebar-active-text);", css)
        icons = (REPO_ROOT / "portal" / "templates" / "_icons.html").read_text(encoding="utf-8")
        self.assertIn("{% macro breadcrumb(", icons)


class QuickNavRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="quick-nav-p2-")
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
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

    def test_command_palette_is_absent(self):
        html = self.client.get("/dashboard").text
        self.assertNotIn('id="command-palette"', html)
        self.assertNotIn("data-palette-open", html)

    def test_deep_links_with_invalid_filters_fall_back_safely_with_notice(self):
        act_res = self.client.get("/activity?status=bogus")
        self.assertEqual(act_res.status_code, 200)
        self.assertIn("Unknown status filter", act_res.text)

        out_res = self.client.get("/outcome?filter=bogus")
        self.assertEqual(out_res.status_code, 200)
        self.assertIn("Unknown filter", out_res.text)
        self.assertIn('data-initial-filter="all"', out_res.text)

        out_valid = self.client.get("/outcome?filter=interview")
        self.assertEqual(out_valid.status_code, 200)
        self.assertIn('data-initial-filter="interview"', out_valid.text)

        rank_res = self.client.get("/rank?filter=bogus")
        self.assertEqual(rank_res.status_code, 200)
        self.assertIn("Unknown filter", rank_res.text)

    def test_activity_detail_breadcrumb_preserves_active_filters(self):
        saas_db.record_activity(
            self.root,
            saas_db.OWNER_USER_ID,
            {
                "id": "act-bc-1",
                "name": "ingest_html",
                "status": "succeeded",
                "started_at": "2027-01-01T08:00:00+00:00",
                "finished_at": "2027-01-01T08:00:10+00:00",
                "duration_ms": 10000,
                "last_message": "Imported posting",
                "log": ["done"],
                "created_at": "2027-01-01T08:00:00+00:00",
            },
        )
        html = self.client.get("/activity?kind=ingest_html&status=succeeded&id=act-bc-1").text
        self.assertIn('aria-label="Breadcrumb"', html)
        self.assertIn('href="/activity?kind=ingest_html&amp;status=succeeded"', html)

    def test_sidebar_marks_parent_active_on_child_and_detail_routes(self):
        profile_html = self.client.get("/profile").text
        self.assertIn('class="nav-link is-active" href="/settings" aria-current="page"', profile_html)

        skill_html = self.client.get("/skill-gaps").text
        self.assertIn('class="nav-link is-active" href="/rank" aria-current="page"', skill_html)

        billing_html = self.client.get("/billing").text
        self.assertIn('class="nav-link is-active" href="/settings" aria-current="page"', billing_html)


if __name__ == "__main__":
    unittest.main()
