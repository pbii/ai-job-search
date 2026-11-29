import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover - exercised in minimal installs
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, post_csrf

PASSWORD = "security-password"
SECRET = "security-session-secret"
PROFILE_REL = ".claude/skills/job-application-assistant/01-candidate-profile.md"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalSecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.outside = self.base / "outside.txt"
        self.outside.write_text("outside secret", encoding="utf-8")
        (self.root / "README.md").write_text("# repo\n", encoding="utf-8")
        for directory in ("cv", "cover_letters", "documents", "reports"):
            (self.root / directory).mkdir()
        (self.root / "cv" / "valid.txt").write_text("ok", encoding="utf-8")
        (self.root / "cv" / "valid.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (self.root / "CLAUDE.md").write_text("# Profile\n", encoding="utf-8")
        profile = self.root / PROFILE_REL
        profile.parent.mkdir(parents=True)
        profile.write_text("# Candidate Profile\n", encoding="utf-8")

        self.app = create_app(password=PASSWORD, secret=SECRET, root=self.root)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def login(self, client=None):
        client = client or self.client
        token = csrf_token(client)
        response = post_csrf(
            client,
            "/login",
            token,
            {"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        return token

    def assert_security_headers(self, response, *, csp_exception=False):
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
        csp = response.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        if csp_exception:
            self.assertIn("script-src 'self' 'unsafe-inline'", csp)
            self.assertIn("style-src 'self' 'unsafe-inline'", csp)
        else:
            self.assertNotIn("unsafe-inline", csp)

    def symlink(self, link, target):
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlink tidak didukung pada platform ini")

    def test_post_without_csrf_token_is_403(self):
        response = self.client.post(
            "/login", data={"password": PASSWORD}, follow_redirects=False
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.text)
        self.assert_security_headers(response)

    def test_post_with_wrong_csrf_token_is_403(self):
        token = csrf_token(self.client)
        response = self.client.post(
            "/login",
            data={"password": PASSWORD, "csrf_token": token + "-wrong"},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.text)
        self.assert_security_headers(response)

    def test_post_with_valid_csrf_token_continues(self):
        token = csrf_token(self.client)
        response = post_csrf(
            self.client,
            "/login",
            token,
            {"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/dashboard")

    def test_csrf_tokens_are_per_session(self):
        other = TestClient(self.app)
        try:
            self.assertNotEqual(csrf_token(self.client), csrf_token(other))
        finally:
            other.close()

    def test_security_headers_on_common_responses(self):
        for path in ("/", "/health", "/login", "/static/style.css"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assert_security_headers(response)

        redirect = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(redirect.status_code, 303)
        self.assert_security_headers(redirect)

        forbidden = self.client.post(
            "/login", data={"password": PASSWORD}, follow_redirects=False
        )
        self.assertEqual(forbidden.status_code, 403)
        self.assert_security_headers(forbidden)

        self.login()
        missing = self.client.get("/missing", follow_redirects=False)
        self.assertEqual(missing.status_code, 404)
        self.assert_security_headers(missing)

    def test_report_view_csp_exception_is_limited_to_report(self):
        self.login()
        report = self.root / "reports" / "application-dashboard.html"
        report.write_text(
            "<!doctype html><style>body{}</style><script>void 0;</script>",
            encoding="utf-8",
        )
        response = self.client.get("/report/view")
        self.assertEqual(response.status_code, 200)
        self.assert_security_headers(response, csp_exception=True)

    def test_secure_cookie_flag_from_env(self):
        with mock.patch.dict(
            os.environ, {"JOBSEARCH_PORTAL_SECURE_COOKIES": "true"}, clear=False
        ):
            app = create_app(password=PASSWORD, secret=SECRET, root=self.root)
        client = TestClient(app)
        try:
            token = csrf_token(client)
            response = post_csrf(
                client,
                "/login",
                token,
                {"password": PASSWORD},
                follow_redirects=False,
            )
            cookie = response.headers.get("set-cookie", "").lower()
            self.assertIn("httponly", cookie)
            self.assertIn("samesite=lax", cookie)
            self.assertIn("; secure", cookie)
        finally:
            client.close()

    def test_default_cookie_is_not_secure_on_localhost(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            app = create_app(password=PASSWORD, secret=SECRET, root=self.root)
        client = TestClient(app)
        try:
            token = csrf_token(client)
            response = post_csrf(
                client,
                "/login",
                token,
                {"password": PASSWORD},
                follow_redirects=False,
            )
            cookie = response.headers.get("set-cookie", "").lower()
            self.assertIn("httponly", cookie)
            self.assertIn("samesite=lax", cookie)
            self.assertNotIn("; secure", cookie)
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
            token = csrf_token(self.client)
            response = post_csrf(
                self.client,
                "/login",
                token,
                {"password": PASSWORD + "-wrong"},
                follow_redirects=False,
            )
        finally:
            logger.removeHandler(handler)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(PASSWORD, response.text)
        self.assertNotIn(PASSWORD, "\n".join(records))

    def test_error_page_does_not_leak_secret_or_password(self):
        app = self.app

        @app.get("/security-boom")
        def boom():
            raise RuntimeError(f"{app.state.secret} {PASSWORD}")

        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        logger = logging.getLogger()
        handler = Capture()
        logger.addHandler(handler)
        client = TestClient(app)
        try:
            self.login(client)
            response = client.get("/security-boom")
        finally:
            logger.removeHandler(handler)
            client.close()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn(SECRET, response.text)
        self.assertNotIn(PASSWORD, response.text)
        self.assertNotIn(SECRET, "\n".join(records))
        self.assertNotIn(PASSWORD, "\n".join(records))
        self.assert_security_headers(response)

    def test_download_rejects_traversal_absolute_and_symlink_escape(self):
        self.login()
        valid = self.client.get("/download", params={"path": "cv/valid.txt"})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.text, "ok")

        for raw_path in ("../outside.txt", "../README.md", str(self.outside), "/etc/passwd"):
            with self.subTest(path=raw_path):
                response = self.client.get("/download", params={"path": raw_path})
                self.assertEqual(response.status_code, 404)

        escaped = self.root / "cv" / "escape.txt"
        self.symlink(escaped, self.outside)
        self.assertEqual(
            self.client.get("/download", params={"path": "cv/escape.txt"}).status_code,
            404,
        )

        wrong_dir = self.root / "cv" / "readme.txt"
        self.symlink(wrong_dir, self.root / "README.md")
        self.assertEqual(
            self.client.get("/download", params={"path": "cv/readme.txt"}).status_code,
            404,
        )

    def test_verify_rejects_traversal_absolute_and_symlink_escape(self):
        token = self.login()
        for raw_path in ("../outside.txt", str(self.outside), "/etc/passwd"):
            with self.subTest(path=raw_path):
                response = post_csrf(
                    self.client,
                    "/verify",
                    token,
                    {"existing": raw_path},
                )
                self.assertEqual(response.status_code, 404)

        escaped = self.root / "cv" / "escape.pdf"
        self.symlink(escaped, self.outside)
        response = post_csrf(
            self.client,
            "/verify",
            token,
            {"existing": "cv/escape.pdf"},
        )
        self.assertEqual(response.status_code, 404)

    def test_report_view_rejects_symlink_escape(self):
        self.login()
        report = self.root / "reports" / "application-dashboard.html"
        report.write_text("<html>valid</html>", encoding="utf-8")
        self.assertEqual(self.client.get("/report/view").status_code, 200)

        report.unlink()
        self.symlink(report, self.outside)
        response = self.client.get("/report/view")
        self.assertEqual(response.status_code, 404)

    def test_profile_edit_rejects_traversal_absolute_and_symlink_escape(self):
        token = self.login()
        for raw_path in ("../outside.txt", str(self.outside), "/etc/passwd"):
            with self.subTest(path=raw_path):
                response = post_csrf(
                    self.client,
                    "/setup/profile",
                    token,
                    {"file": raw_path, "content": "# bad"},
                )
                self.assertEqual(response.status_code, 404)

        profile = self.root / PROFILE_REL
        profile.unlink()
        self.symlink(profile, self.outside)
        response = post_csrf(
            self.client,
            "/setup/profile",
            token,
            {"file": PROFILE_REL, "content": "# bad"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.outside.read_text(encoding="utf-8"), "outside secret")


if __name__ == "__main__":
    unittest.main()
