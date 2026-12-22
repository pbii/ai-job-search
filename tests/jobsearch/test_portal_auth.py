import logging
import os
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app
    from portal.auth import PortalPasswordError

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PortalPasswordError = RuntimeError  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, post_csrf

PASSWORD = "correct-horse-battery-staple"
SECRET = "test-session-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalAuthTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(password=PASSWORD, secret=SECRET)
        self.client = TestClient(self.app)
        self.csrf = csrf_token(self.client)

    def tearDown(self):
        self.client.close()

    def test_dashboard_redirects_when_logged_out(self):
        response = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")

    def test_login_page_is_public_and_has_form(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="password"', response.text)
        self.assertIn('action="/login"', response.text)
        self.assertIn("auth-card--stitch", response.text)
        self.assertIn("auth-logo-box", response.text)
        self.assertIn("auth-input", response.text)
        self.assertIn("data-password-toggle", response.text)
        self.assertIn('name="remember_me"', response.text)
        self.assertIn("button--full", response.text)
        self.assertIn("Sign in", response.text)
        self.assertIn('href="/register">Create an account</a>', response.text)
        self.assertIn('href="/forgot-password"', response.text)
        self.assertIn("Forgot password?", response.text)

    def test_wrong_password_shows_error_without_session(self):
        response = post_csrf(self.client, "/login", self.csrf,
            data={"password": "wrong-password"},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Incorrect password", response.text)
        self.assertNotIn("wrong-password", response.text)
        dashboard = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login")

    def test_correct_password_sets_session_cookie_and_dashboard(self):
        response = post_csrf(self.client, "/login", self.csrf,
            data={"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/dashboard")
        cookie = response.headers.get("set-cookie", "").lower()
        self.assertIn("jobsearch_session=", cookie)
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Dashboard", dashboard.text)

    def test_logout_clears_session(self):
        post_csrf(self.client, "/login", self.csrf, data={"password": PASSWORD})
        response = self.client.get("/logout", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/")
        dashboard = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login")

    def test_six_failed_logins_are_rate_limited(self):
        for attempt in range(5):
            response = post_csrf(self.client, "/login", self.csrf,
                data={"password": "wrong-password"},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 200, f"attempt {attempt + 1}")
        blocked = post_csrf(self.client, "/login", self.csrf,
            data={"password": "wrong-password"},
            follow_redirects=False,
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertNotIn("wrong-password", blocked.text)

    def test_success_resets_failed_login_counter(self):
        for _ in range(4):
            post_csrf(self.client, "/login", self.csrf, data={"password": "wrong-password"})
        success = post_csrf(self.client, "/login", self.csrf,
            data={"password": PASSWORD}, follow_redirects=False
        )
        self.assertEqual(success.status_code, 303)
        self.client.get("/logout")
        self.csrf = csrf_token(self.client)
        for attempt in range(5):
            response = post_csrf(self.client, "/login", self.csrf,
                data={"password": "wrong-password"}, follow_redirects=False
            )
            self.assertEqual(response.status_code, 200, f"attempt {attempt + 1}")

    def test_new_routes_are_protected_by_middleware(self):
        app = create_app(password=PASSWORD, secret=SECRET)

        @app.get("/future-page")
        def future_page():
            return {"ok": True}

        client = TestClient(app)
        try:
            response = client.get("/future-page", follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers["location"], "/login")
        finally:
            client.close()

    def test_password_never_appears_in_response_or_logs(self):
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        logger = logging.getLogger()
        handler = Capture()
        logger.addHandler(handler)
        try:
            response = post_csrf(self.client, "/login", self.csrf,
                data={"password": PASSWORD + "-wrong"}, follow_redirects=False
            )
        finally:
            logger.removeHandler(handler)
        self.assertNotIn(PASSWORD, response.text)
        self.assertNotIn(PASSWORD, "\n".join(records))

    def test_missing_password_refuses_start(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PortalPasswordError):
                create_app(secret=SECRET)
        with self.assertRaises(PortalPasswordError):
            create_app(password="   ", secret=SECRET)

    def test_password_is_not_stored_in_plaintext(self):
        self.assertNotEqual(self.app.state.password_hash, PASSWORD.encode())
        self.assertNotEqual(self.app.state.password_salt, b"")
        self.assertFalse(hasattr(self.app.state, "password"))

    def test_session_days_sets_cookie_max_age_when_remember_me_checked(self):
        app = create_app(password=PASSWORD, secret=SECRET, session_days=1)
        client = TestClient(app)
        try:
            response = post_csrf(
                client,
                "/login",
                csrf_token(client),
                {"password": PASSWORD, "remember_me": "1"},
                follow_redirects=False,
            )
            cookie = response.headers.get("set-cookie", "").lower()
            self.assertIn("max-age=86400", cookie)
        finally:
            client.close()

    def test_login_without_remember_me_sets_browser_session_cookie(self):
        app = create_app(password=PASSWORD, secret=SECRET, session_days=1)
        client = TestClient(app)
        try:
            response = post_csrf(
                client,
                "/login",
                csrf_token(client),
                {"password": PASSWORD},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            cookie = response.headers.get("set-cookie", "").lower()
            self.assertIn("jobsearch_session=", cookie)
            self.assertNotIn("max-age=", cookie)
            self.assertNotIn("expires=", cookie)
            # Session cookie still works within the active browser session.
            dash = client.get("/dashboard", follow_redirects=False)
            self.assertEqual(dash.status_code, 200)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
