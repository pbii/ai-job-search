"""Tests for Prompt 66: forgot-password and single-use reset-password flows."""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import notifier, saas_db
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    notifier = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "reset-test-owner-password"
SECRET = "reset-test-session-secret"
USER_EMAIL = "casey.reset@example.test"
USER_OLD_PASSWORD = "OldPassword123!"
USER_NEW_PASSWORD = "NewPassword456!"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalPasswordResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text(
            '[llm]\nmodel = "fake"\n\n[gmail]\nusername = "portal.sender@example.test"\n',
            encoding="utf-8",
        )

    def _new_app(
        self,
        *,
        config_path: Path | None = None,
        dev_mode: bool = False,
        secure_cookies: bool = False,
    ):
        return create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=config_path if config_path is not None else self.config,
            dev_mode=dev_mode,
            secure_cookies=secure_cookies,
            start_scheduler=False,
        )

    def test_login_page_links_to_forgot_password(self):
        app = self._new_app()
        with TestClient(app) as client:
            html = client.get("/login").text
            self.assertIn('href="/forgot-password"', html)
            self.assertIn("Forgot password?", html)

    def test_unconfigured_smtp_shows_clean_english_message_without_system_details(self):
        no_smtp_cfg = self.root / "no_smtp_config.toml"
        no_smtp_cfg.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        clean_env = {k: v for k, v in os.environ.items() if k != "GMAIL_APP_PASSWORD"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            app = self._new_app(config_path=no_smtp_cfg)
            with TestClient(app) as client:
                get_res = client.get("/forgot-password")
                self.assertEqual(get_res.status_code, 200)
                self.assertIn("auth-card--stitch", get_res.text)
                self.assertIn("auth-logo-box", get_res.text)
                self.assertIn("unavailable", get_res.text.lower())
                self.assertNotIn("SMTP", get_res.text)
                self.assertNotIn("JOBSEARCH_PORTAL_PASSWORD", get_res.text)

                token = csrf_token(client, "/forgot-password")
                post_res = post_csrf(
                    client,
                    "/forgot-password",
                    token,
                    {"email": USER_EMAIL},
                    follow_redirects=False,
                )
                self.assertEqual(post_res.status_code, 200)
                self.assertIn("unavailable", post_res.text.lower())
                self.assertNotIn("SMTP", post_res.text)

    def test_registered_vs_unknown_email_same_response_and_full_reset_flow(self):
        saas_db.register_user(
            self.root,
            email=USER_EMAIL,
            password=USER_OLD_PASSWORD,
            name="Casey Reset",
        )
        sent_emails: list[dict[str, str]] = []

        def fake_smtp(*, sender: str, password: str, recipient: str, subject: str, body: str) -> None:
            sent_emails.append(
                {
                    "sender": sender,
                    "recipient": recipient,
                    "subject": subject,
                    "body": body,
                }
            )

        with (
            mock.patch.dict(os.environ, {"GMAIL_APP_PASSWORD": "dummy-app-password"}),
            mock.patch.object(notifier, "_send_via_smtp", side_effect=fake_smtp),
        ):
            app = self._new_app()
            with TestClient(app) as client:
                # 1. Unknown email -> generic response, no email sent, no leak.
                token1 = csrf_token(client, "/forgot-password")
                unknown_res = post_csrf(
                    client,
                    "/forgot-password",
                    token1,
                    {"email": "unknown.nobody@example.test"},
                    follow_redirects=False,
                )
                self.assertEqual(unknown_res.status_code, 200)
                self.assertEqual(len(sent_emails), 0)

                # 2. Owner email -> generic response, no email sent (owner controlled by env var).
                owner_res = post_csrf(
                    client,
                    "/forgot-password",
                    token1,
                    {"email": saas_db.DEFAULT_OWNER_EMAIL},
                    follow_redirects=False,
                )
                self.assertEqual(owner_res.status_code, 200)
                self.assertEqual(len(sent_emails), 0)

                # 3. Registered email -> identical response, email sent with reset link, token hashed in DB.
                reg_res = post_csrf(
                    client,
                    "/forgot-password",
                    token1,
                    {"email": USER_EMAIL},
                    follow_redirects=False,
                )
                self.assertEqual(reg_res.status_code, 200)
                self.assertEqual(unknown_res.text, reg_res.text)
                self.assertEqual(owner_res.text, reg_res.text)
                self.assertEqual(len(sent_emails), 1)
                self.assertEqual(sent_emails[0]["recipient"], USER_EMAIL)

                match = re.search(r"/reset-password\?token=([^\s]+)", sent_emails[0]["body"])
                self.assertIsNotNone(match)
                raw_token = match.group(1)

                # DB stores SHA-256 hash, never raw token.
                with contextlib.closing(sqlite3.connect(saas_db.db_path(self.root))) as conn:
                    rows = conn.execute("SELECT token_hash, used_at FROM password_reset_tokens").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertNotEqual(rows[0][0], raw_token)
                self.assertIsNone(rows[0][1])

                # 4. GET /reset-password?token=... renders Stitch English new-password form.
                reset_get = client.get(f"/reset-password?token={raw_token}")
                self.assertEqual(reset_get.status_code, 200)
                self.assertIn("auth-card--stitch", reset_get.text)
                self.assertIn('name="password"', reset_get.text)
                self.assertIn('name="password_confirm"', reset_get.text)
                self.assertNotIn("JOBSEARCH_PORTAL_PASSWORD", reset_get.text)

                # Mismatched confirmation is rejected without consuming token.
                reset_csrf = csrf_token(client, f"/reset-password?token={raw_token}")
                mismatch = post_csrf(
                    client,
                    "/reset-password",
                    reset_csrf,
                    {
                        "token": raw_token,
                        "password": USER_NEW_PASSWORD,
                        "password_confirm": "DifferentPass123!",
                    },
                    follow_redirects=False,
                )
                self.assertEqual(mismatch.status_code, 400)
                self.assertIn("do not match", mismatch.text)

                # 5. Valid submission updates password with scrypt and spends token.
                reset_ok = post_csrf(
                    client,
                    "/reset-password",
                    reset_csrf,
                    {
                        "token": raw_token,
                        "password": USER_NEW_PASSWORD,
                        "password_confirm": USER_NEW_PASSWORD,
                    },
                    follow_redirects=False,
                )
                self.assertEqual(reset_ok.status_code, 200)
                self.assertIn("has been updated", reset_ok.text)

                # 6. Token cannot be reused a second time.
                reuse_get = client.get(f"/reset-password?token={raw_token}")
                self.assertEqual(reuse_get.status_code, 400)
                reuse_post = post_csrf(
                    client,
                    "/reset-password",
                    reset_csrf,
                    {
                        "token": raw_token,
                        "password": "AnotherPassword999!",
                        "password_confirm": "AnotherPassword999!",
                    },
                    follow_redirects=False,
                )
                self.assertEqual(reuse_post.status_code, 400)

                # 7. Old password fails, new password logs in cleanly.
                login_csrf = csrf_token(client, "/login")
                old_login = post_csrf(
                    client,
                    "/login",
                    login_csrf,
                    {"email": USER_EMAIL, "password": USER_OLD_PASSWORD},
                    follow_redirects=False,
                )
                self.assertEqual(old_login.status_code, 200)
                self.assertIn("Incorrect", old_login.text)

                new_login = post_csrf(
                    client,
                    "/login",
                    login_csrf,
                    {"email": USER_EMAIL, "password": USER_NEW_PASSWORD},
                    follow_redirects=False,
                )
                self.assertEqual(new_login.status_code, 303)
                self.assertEqual(new_login.headers["location"], "/dashboard")

    def test_expired_reset_token_is_rejected(self):
        saas_db.register_user(
            self.root,
            email=USER_EMAIL,
            password=USER_OLD_PASSWORD,
            name="Casey Reset",
        )
        created_at = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        token_info = saas_db.create_password_reset_token(
            self.root, email=USER_EMAIL, now=created_at
        )
        assert token_info is not None
        raw_token = token_info["token"]

        # Valid 59 minutes later
        self.assertIsNotNone(
            saas_db.verify_password_reset_token(
                self.root, raw_token, now=created_at + timedelta(minutes=59)
            )
        )
        # Expired > 1 hour later
        expired_time = created_at + timedelta(hours=1, seconds=1)
        self.assertIsNone(
            saas_db.verify_password_reset_token(self.root, raw_token, now=expired_time)
        )
        with self.assertRaises(ValueError):
            saas_db.consume_password_reset_token(
                self.root,
                raw_token,
                new_password=USER_NEW_PASSWORD,
                now=expired_time,
            )

        # Also test HTTP rejection when expired token is stored in DB.
        with contextlib.closing(sqlite3.connect(saas_db.db_path(self.root))) as conn:
            conn.execute(
                "UPDATE password_reset_tokens SET expires_at = ?",
                ("2020-01-01T00:00:00Z",),
            )
            conn.commit()
        app = self._new_app()
        with TestClient(app) as client:
            res = client.get(f"/reset-password?token={raw_token}")
            self.assertEqual(res.status_code, 400)
            self.assertIn("expired", res.text.lower())

    def test_local_dev_mode_provides_reset_preview_only_on_local_http(self):
        saas_db.register_user(
            self.root,
            email=USER_EMAIL,
            password=USER_OLD_PASSWORD,
            name="Casey Dev",
        )
        no_smtp_cfg = self.root / "no_smtp_dev.toml"
        no_smtp_cfg.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        clean_env = {k: v for k, v in os.environ.items() if k != "GMAIL_APP_PASSWORD"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            # 1. Local dev mode works end-to-end without SMTP.
            dev_app = self._new_app(config_path=no_smtp_cfg, dev_mode=True)
            with TestClient(dev_app) as client:
                res = client.get("/forgot-password")
                self.assertEqual(res.status_code, 200)
                self.assertNotIn("unavailable", res.text.lower())

                token = csrf_token(client, "/forgot-password")
                post_res = post_csrf(
                    client,
                    "/forgot-password",
                    token,
                    {"email": USER_EMAIL},
                    follow_redirects=False,
                )
                self.assertEqual(post_res.status_code, 200)
                self.assertIn("auth-dev-preview", post_res.text)
                match = re.search(r'/reset-password\?token=([^"&]+)', post_res.text)
                self.assertIsNotNone(match)
                raw_token = match.group(1)

                reset_csrf = csrf_token(client, f"/reset-password?token={raw_token}")
                done = post_csrf(
                    client,
                    "/reset-password",
                    reset_csrf,
                    {
                        "token": raw_token,
                        "password": USER_NEW_PASSWORD,
                        "password_confirm": USER_NEW_PASSWORD,
                    },
                    follow_redirects=False,
                )
                self.assertEqual(done.status_code, 200)
                self.assertIn("has been updated", done.text)

                login_csrf = csrf_token(client, "/login")
                login_res = post_csrf(
                    client,
                    "/login",
                    login_csrf,
                    {"email": USER_EMAIL, "password": USER_NEW_PASSWORD},
                    follow_redirects=False,
                )
                self.assertEqual(login_res.status_code, 303)
                self.assertEqual(login_res.headers["location"], "/dashboard")

                # Non-local Host header must NOT expose dev mode even if dev_mode=True.
                client.get("/logout", follow_redirects=False)
                spoof = client.get(
                    "/forgot-password",
                    headers={"host": "example.com"},
                )
                self.assertEqual(spoof.status_code, 200)
                self.assertIn("unavailable", spoof.text.lower())

            # 2. secure_cookies=True disables dev mode even on localhost.
            https_app = self._new_app(
                config_path=no_smtp_cfg,
                dev_mode=True,
                secure_cookies=True,
            )
            with TestClient(https_app) as https_client:
                res = https_client.get("/forgot-password")
                self.assertEqual(res.status_code, 200)
                self.assertIn("unavailable", res.text.lower())

    def test_forgot_password_is_rate_limited(self):
        with mock.patch.dict(os.environ, {"GMAIL_APP_PASSWORD": "dummy-app-password"}):
            app = self._new_app()
            with TestClient(app) as client:
                token = csrf_token(client, "/forgot-password")
                for attempt in range(5):
                    res = post_csrf(
                        client,
                        "/forgot-password",
                        token,
                        {"email": f"user{attempt}@example.test"},
                        follow_redirects=False,
                    )
                    self.assertEqual(res.status_code, 200)
                blocked = post_csrf(
                    client,
                    "/forgot-password",
                    token,
                    {"email": "user5@example.test"},
                    follow_redirects=False,
                )
                self.assertEqual(blocked.status_code, 429)


if __name__ == "__main__":
    unittest.main()
