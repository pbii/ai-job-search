"""Unit and render tests for UX P2 advanced forms (autosave, normalize, counters, defaults, stepper)."""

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


class AdvancedFormsStaticTests(unittest.TestCase):
    def test_forms_js_implements_autosave_normalize_counters_and_stepper(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        for needle in (
            "lamarin.draft.",
            "baseVersion",
            "Draft saved",
            "Older local draft discarded",
            "Local draft discarded",
            "Normalized to:",
            "Formatted as:",
            "data-char-limit",
            "over limit",
            "is-near-limit",
            "data-stepper-form",
            "buildSummary",
        ):
            self.assertIn(needle, js)


class AdvancedFormsRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="adv-forms-p2-")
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

    def test_profile_renders_autosave_normalize_counter_and_three_step_stepper(self):
        html = self.client.get("/profile").text
        self.assertIn('data-autosave-form="profile"', html)
        self.assertIn("data-base-version=", html)
        self.assertIn("Discard draft", html)
        self.assertIn('data-normalize="phone"', html)
        self.assertIn('data-normalize="url"', html)
        self.assertIn('data-normalize="salary"', html)
        self.assertIn('data-char-limit="600"', html)
        self.assertIn("data-stepper-form", html)
        self.assertIn("1. Basic info", html)
        self.assertIn("2. Experience &amp; skills", html)
        self.assertIn("3. Review &amp; save", html)
        self.assertIn("data-step-summary", html)

    def test_settings_and_outcome_render_autosave_and_char_limits(self):
        settings_html = self.client.get("/settings").text
        self.assertIn('data-autosave-form="settings"', settings_html)
        self.assertIn('data-char-limit="5000"', settings_html)

        outcome_html = self.client.get("/outcome").text
        self.assertIn('data-autosave-form="outcome"', outcome_html)
        self.assertIn('data-char-limit="300"', outcome_html)

    def test_salary_prefills_city_from_profile_with_editable_indicator(self):
        saas_db.update_profile(
            self.root,
            saas_db.OWNER_USER_ID,
            {"location": "Jakarta, Indonesia"},
        )
        html = self.client.get("/salary").text
        self.assertIn('value="Jakarta, Indonesia"', html)
        self.assertIn("From profile", html)


if __name__ == "__main__":
    unittest.main()
