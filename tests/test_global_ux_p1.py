"""Unit and render tests for global UX P1 principles (skeleton, empty states, undo, motion/focus)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"
REPO_ROOT = Path(__file__).resolve().parents[1]


class GlobalUxStaticTests(unittest.TestCase):
    def test_shared_empty_state_macro_and_template_count(self):
        icons = (REPO_ROOT / "portal" / "templates" / "_icons.html").read_text(encoding="utf-8")
        self.assertIn("{% macro empty_state(", icons)
        self.assertIn("{% macro skeleton_rows(", icons)
        templates = list((REPO_ROOT / "portal" / "templates").glob("*.html"))
        self.assertEqual(len(templates), 35)

    def test_css_defines_skeleton_undo_and_reduced_motion(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        for needle in (
            "@keyframes skeleton-pulse",
            ".skeleton-list",
            ".skeleton-row",
            ".skeleton-pdf",
            ".toast--undo",
            ".toast-undo-btn",
            "@media (prefers-reduced-motion: reduce)",
        ):
            self.assertIn(needle, css)

    def test_forms_js_exposes_undo_rollback_and_single_modal_helper(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        self.assertIn("window.__portalToast = { show: showToast, undo: showUndoToast }", js)
        self.assertIn("undoDelete", js)
        self.assertIn("undoLabel", js)
        self.assertIn("confirmScopeSelect", js)
        self.assertIn("window.__portalModal = { trapFocus, setOrigin }", js)
        self.assertIn("window.__portalSkeleton = { show: showSkeleton, hide: hideSkeleton }", js)

    def test_destructive_confirms_name_the_object(self):
        profile_tpl = (REPO_ROOT / "portal" / "templates" / "profile.html").read_text(encoding="utf-8")
        self.assertIn("user.email", profile_tpl)
        self.assertIn("Permanently delete account", profile_tpl)

        settings_tpl = (REPO_ROOT / "portal" / "templates" / "settings.html").read_text(encoding="utf-8")
        self.assertIn('data-confirm-scope-select="#scope"', settings_tpl)
        self.assertIn("tok.label", settings_tpl)

        admin_tpl = (REPO_ROOT / "portal" / "templates" / "admin.html").read_text(encoding="utf-8")
        self.assertIn("item.label", admin_tpl)

        card_tpl = (REPO_ROOT / "portal" / "templates" / "_job_card.html").read_text(encoding="utf-8")
        self.assertIn("data-undo-delete", card_tpl)
        self.assertIn("data-undo-label", card_tpl)

    def test_pdf_preview_modal_contains_skeleton_and_error_recovery(self):
        pdf_tpl = (REPO_ROOT / "portal" / "templates" / "_pdf_preview_modal.html").read_text(encoding="utf-8")
        self.assertIn("data-pdf-skeleton", pdf_tpl)
        self.assertIn("skeleton-pdf", pdf_tpl)
        self.assertIn("Unable to load PDF preview", pdf_tpl)
        self.assertIn("Download", pdf_tpl)

        pdf_js = (REPO_ROOT / "portal" / "static" / "pdf-preview.js").read_text(encoding="utf-8")
        self.assertIn("skeletonEl", pdf_js)
        self.assertIn("trapFocus", pdf_js)


class GlobalUxRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="global-ux-p1-")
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

    def test_empty_states_across_main_pages_include_next_action(self):
        checks = {
            "/dashboard": ("data-empty-state=", "/scrape"),
            "/report": ("data-empty-state=", "/scrape"),
            "/outcome": ("data-empty-state=", "/scrape"),
            "/activity": ("data-empty-state=", "/scrape"),
            "/salary": ("data-empty-state=", "/profile"),
            "/rank": ("data-empty-state=", "/scrape"),
            "/scrape": ("data-empty-state=", "/profile"),
            "/apply": ("data-empty-state=", "/rank"),
        }
        for path, (marker, expected_href) in checks.items():
            html = self.client.get(path).text
            self.assertIn(marker, html, path)
            self.assertIn(f'href="{expected_href}"', html, path)

    def test_skeleton_containers_render_on_key_list_pages(self):
        self.assertIn('id="activity-skeleton"', self.client.get("/activity").text)
        self.assertIn('id="outcome-skeleton"', self.client.get("/outcome").text)
        self.assertIn('id="rank-skeleton"', self.client.get("/rank").text)
        self.assertIn('id="scrape-skeleton"', self.client.get("/scrape").text)
        self.assertIn("data-pdf-skeleton", self.client.get("/dashboard").text)


if __name__ == "__main__":
    unittest.main()
