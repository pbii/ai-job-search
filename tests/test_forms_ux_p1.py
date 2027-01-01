"""Unit and render tests for UX P1 principles on forms and profile pages."""

from __future__ import annotations

import os
import re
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


class FormsStaticUxTests(unittest.TestCase):
    def test_auth_and_profile_templates_have_visible_labels_and_consistent_required_markers(self):
        for name in (
            "login.html",
            "register.html",
            "forgot_password.html",
            "reset_password.html",
            "profile.html",
            "settings.html",
        ):
            tpl = (REPO_ROOT / "portal" / "templates" / name).read_text(encoding="utf-8")
            self.assertNotRegex(
                tpl,
                r'<label[^>]*class="[^"]*sr-only[^"]*"',
                f"Found hidden sr-only label in {name}",
            )
            self.assertNotIn("(optional)", tpl.lower(), f"Found (optional) suffix in {name}")

    def test_forms_js_implements_blur_validation_dropzone_and_busy_state(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        self.assertIn('"blur"', js)
        self.assertIn("aria-invalid", js)
        self.assertIn("name@company.com", js)
        self.assertIn("data-file-dropzone", js)
        self.assertIn("is-dragover", js)
        self.assertIn("Unsupported file format", js)
        self.assertIn("File is too large", js)
        self.assertIn("aria-busy", js)
        self.assertIn("busyLabel", js)

    def test_dropzones_declare_limits_on_profile_and_scrape(self):
        profile_tpl = (REPO_ROOT / "portal" / "templates" / "profile.html").read_text(encoding="utf-8")
        self.assertIn('data-file-dropzone data-accept=".pdf,.docx"', profile_tpl)
        self.assertIn('data-max-label="{{ cv_max_mb or 10 }} MB"', profile_tpl)
        self.assertIn('id="cv-file-size"', profile_tpl)

        scrape_tpl = (REPO_ROOT / "portal" / "templates" / "scrape.html").read_text(encoding="utf-8")
        self.assertIn('data-file-dropzone data-accept=".html,.htm"', scrape_tpl)
        self.assertIn('data-max-label="5 MB"', scrape_tpl)
        self.assertIn('id="html-file-size"', scrape_tpl)


class FormsRenderAndErrorMappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="forms-ux-p1-")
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

    def _login_owner(self) -> None:
        token = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            token,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

    def test_register_maps_server_error_to_field_and_preserves_inputs(self):
        token = csrf_token(self.client, "/register")
        res = post_csrf(
            self.client,
            "/register",
            token,
            {"name": "Example Candidate", "email": "not-an-email", "password": "valid-password-123"},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('value="Example Candidate"', res.text)
        self.assertIn('value="not-an-email"', res.text)
        self.assertIn('data-field-error-for="email"', res.text)
        self.assertIn('aria-invalid="true"', res.text)

        res_pw = post_csrf(
            self.client,
            "/register",
            token,
            {"name": "Example Candidate", "email": "candidate@example.com", "password": "short"},
        )
        self.assertEqual(res_pw.status_code, 400)
        self.assertIn('value="candidate@example.com"', res_pw.text)
        self.assertIn('data-field-error-for="password"', res_pw.text)

    def test_reset_password_maps_mismatch_to_confirm_field(self):
        user = saas_db.register_user(
            self.root,
            email="reset-user@example.com",
            password="initial-password-123",
            name="Reset User",
        )
        self.assertIsNotNone(user)
        token_info = saas_db.create_password_reset_token(
            self.root, email="reset-user@example.com"
        )
        self.assertIsNotNone(token_info)
        reset_token = token_info["token"]

        csrf = csrf_token(self.client, f"/reset-password?token={reset_token}")
        res = post_csrf(
            self.client,
            "/reset-password",
            csrf,
            {
                "token": reset_token,
                "password": "new-password-123",
                "password_confirm": "different-password-123",
            },
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('data-field-error-for="password_confirm"', res.text)
        self.assertIn("Passwords do not match", res.text)

    def test_settings_preserves_submitted_values_and_maps_field_error(self):
        self._login_owner()
        csrf = csrf_token(self.client, "/settings")
        res = post_csrf(
            self.client,
            "/settings",
            csrf,
            {
                "base_url": "https://api.example.com/v1",
                "model": "example-model",
                "send_temperature": "true",
                "send_max_tokens": "true",
                "max_completion_tokens": "abc",
                "provider": "example-search",
                "scrape_interval_hours": "6",
                "gmail_sync_interval_hours": "8",
                "notify_recipient_email": "owner@example.com",
            },
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('data-field-error-for="max_completion_tokens"', res.text)
        self.assertIn('value="abc"', res.text)
        self.assertIn('value="https://api.example.com/v1"', res.text)
        self.assertIn('value="owner@example.com"', res.text)

    def test_profile_cv_upload_rejects_wrong_format_with_limit_message(self):
        self._login_owner()
        csrf = csrf_token(self.client, "/profile")
        res = self.client.post(
            "/profile/from-cv",
            data={"csrf_token": csrf},
            files={"cv_file": ("notes.txt", b"hello world", "text/plain")},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn(".pdf or .docx", res.text)
        self.assertIn("10 MB", res.text)
        self.assertIn('data-field-error-for="cv-upload-file"', res.text)

    def test_auth_pages_render_single_primary_submit_button(self):
        for path in ("/login", "/register", "/forgot-password"):
            html = self.client.get(path).text
            self.assertIn('class="auth-field-label"', html, path)
            form_match = re.search(r'<form[^>]*class="form auth-form--stitch".*?</form>', html, re.S)
            self.assertIsNotNone(form_match, path)
            submits = re.findall(r'<button[^>]*type="submit"[^>]*>', form_match.group(0))
            self.assertEqual(len(submits), 1, path)


if __name__ == "__main__":
    unittest.main()
