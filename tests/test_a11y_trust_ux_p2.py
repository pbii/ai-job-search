"""Unit and render tests for UX P2 accessibility and trust (WCAG contrast, tabindex, data boundaries, confirm dialog)."""

from __future__ import annotations

import os
import re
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


class A11yTrustStaticTests(unittest.TestCase):
    def test_no_positive_tabindex_in_any_template(self):
        pat = re.compile(r'tabindex="[1-9]')
        for path in sorted((REPO_ROOT / "portal" / "templates").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(pat.search(text), f"Positive tabindex found in {path.name}")

    def test_contrast_fix_and_reduced_motion_rules_exist(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        audit_label_block = css.split(".activity-audit-label {", 1)[1].split("}", 1)[0]
        self.assertIn("color: var(--muted);", audit_label_block)
        self.assertNotIn("var(--neutral-500)", audit_label_block)

    def test_forms_js_focuses_cancel_first_and_uses_alertdialog(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        self.assertIn('dialogModal.querySelector("button[data-confirm-cancel]")', js)
        self.assertIn("primaryCancel.focus()", js)
        self.assertIn("confirmApproved", js)
        self.assertIn("confirmLabel", js)


class A11yTrustRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a11y-trust-p2-")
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

    def test_confirm_dialog_and_data_boundaries_render(self):
        profile_html = self.client.get("/profile").text
        self.assertIn('id="confirm-dialog"', profile_html)
        self.assertIn('role="alertdialog"', profile_html)
        self.assertIn("Local only:", profile_html)
        self.assertIn("Local storage:", profile_html)
        self.assertIn("Irreversible:", profile_html)
        self.assertIn('data-confirm-label="Delete account"', profile_html)

        settings_html = self.client.get("/settings").text
        self.assertIn("Third-party egress:", settings_html)
        self.assertIn('data-confirm-label="Delete selected data"', settings_html)

        apply_html = self.client.get("/apply").text
        self.assertIn("Third-party egress:", apply_html)
        self.assertIn("Drafts are never sent to employers automatically.", apply_html)

        integrations_html = self.client.get("/integrations").text
        self.assertIn("Third-party access:", integrations_html)


if __name__ == "__main__":
    unittest.main()
