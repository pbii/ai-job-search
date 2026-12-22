"""Tests for Prompt 65: login page redesign, remember-me cookie, and Google/GitHub OAuth."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx

try:
    from fastapi.testclient import TestClient
    from portal import oauth, saas_db
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    oauth = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "login-oauth-owner-secret"
SECRET = "login-oauth-session-secret"
REPO_ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalLoginRedesignAndOAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)

    def _new_app(self, *, session_days: int = 7):
        return create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            session_days=session_days,
            root=self.root,
            start_scheduler=False,
        )

    def test_login_shows_disabled_social_buttons_when_oauth_env_unset(self):
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not any(tag in k for tag in ("GOOGLE_CLIENT", "GITHUB_CLIENT"))
        }
        with mock.patch.dict(os.environ, clean_env, clear=True):
            app = self._new_app()
            with TestClient(app) as client:
                res = client.get("/login")
                self.assertEqual(res.status_code, 200)
                html = res.text
                self.assertIn("Google", html)
                self.assertIn("GitHub", html)
                self.assertIn("OR WITH EMAIL", html)
                self.assertIn('aria-disabled="true"', html)
                self.assertIn('title="Google OAuth is not configured yet"', html)
                self.assertNotIn('href="/auth/google"', html)
                self.assertNotIn('href="/auth/github"', html)
                self.assertIn("auth-card--stitch", html)
                self.assertIn("auth-input", html)
                self.assertIn("data-password-toggle", html)
                self.assertIn('name="remember_me"', html)
                self.assertIn("button--full", html)
                self.assertIn('href="/register">Create an account</a>', html)
                self.assertIn("your own server", html.lower())
                # Unconfigured OAuth routes reject cleanly.
                self.assertEqual(client.get("/auth/google", follow_redirects=False).status_code, 404)
                self.assertEqual(client.get("/auth/github", follow_redirects=False).status_code, 404)

    def test_login_renders_full_reference_structure_and_keeps_portal_tokens(self):
        oauth_env = {
            "JOBSEARCH_GOOGLE_CLIENT_ID": "dummy-google-id",
            "JOBSEARCH_GOOGLE_CLIENT_SECRET": "dummy-google-secret",
            "JOBSEARCH_GITHUB_CLIENT_ID": "dummy-github-id",
            "JOBSEARCH_GITHUB_CLIENT_SECRET": "dummy-github-secret",
        }
        with mock.patch.dict(os.environ, oauth_env):
            app = self._new_app()
            with TestClient(app) as client:
                res = client.get("/login")
                self.assertEqual(res.status_code, 200)
                html = res.text
                self.assertIn("auth-card--stitch", html)
                self.assertIn("auth-logo-box", html)
                self.assertIn("brand-mark", html)
                self.assertIn("auth-social", html)
                self.assertIn('href="/auth/google"', html)
                self.assertIn('href="/auth/github"', html)
                self.assertIn("OR WITH EMAIL", html)
                self.assertIn("auth-input", html)
                self.assertIn("data-password-toggle", html)
                self.assertIn('name="remember_me"', html)
                self.assertIn("button--full button--lg", html)
                self.assertIn("Sign in", html)
                self.assertIn('href="/register">Create an account</a>', html)
                self.assertIn('href="/forgot-password">Forgot password?</a>', html)
                self.assertIn('href="/terms">Terms</a>', html)
                self.assertIn("auth-reassurance", html)
                # No external CDN / Agy branding / privacy link / footer tag.
                lowered = html.lower()
                self.assertNotIn("to agy", lowered)
                self.assertNotIn("agy workspace", lowered)
                self.assertNotIn("agy security", lowered)
                self.assertNotIn("cdn.tailwindcss.com", lowered)
                self.assertNotIn("privacy", lowered)
                self.assertNotIn("<footer", lowered)

                css = client.get("/static/style.css").text
                self.assertIn("--accent: #65d01e;", css)
                self.assertIn("--accent-hover: #77dc32;", css)
                self.assertIn("max-width: 28rem;", css)
                self.assertIn(".auth-stitch-bar", css)
                self.assertIn("#061b0d", css.lower())
                self.assertIn("#00652c", css.lower())
                self.assertIn("#f6fbf2", css.lower())

                js = client.get("/static/forms.js").text
                self.assertIn("data-password-toggle", js)

    def test_oauth_flow_creates_new_user_links_by_email_and_rejects_bad_state(self):
        oauth_env = {
            "JOBSEARCH_GOOGLE_CLIENT_ID": "dummy-google-id",
            "JOBSEARCH_GOOGLE_CLIENT_SECRET": "dummy-google-secret",
            "JOBSEARCH_GITHUB_CLIENT_ID": "dummy-github-id",
            "JOBSEARCH_GITHUB_CLIENT_SECRET": "dummy-github-secret",
        }
        with mock.patch.dict(os.environ, oauth_env):
            app = self._new_app()

            # 1. Brand-new Google user is created and authenticated.
            with TestClient(app) as client:
                start = client.get("/auth/google", follow_redirects=False)
                self.assertEqual(start.status_code, 302)
                parsed = urlparse(start.headers["location"])
                self.assertEqual(parsed.netloc, "accounts.google.com")
                query = parse_qs(parsed.query)
                self.assertEqual(query["client_id"], ["dummy-google-id"])
                state = query["state"][0]

                # Mismatched state is rejected (anti-CSRF) without setting session.
                bad = client.get(
                    f"/auth/google/callback?code=dummy-code&state=wrong-state",
                    follow_redirects=False,
                )
                self.assertEqual(bad.status_code, 403)
                self.assertEqual(
                    client.get("/dashboard", follow_redirects=False).status_code, 303
                )

                # Re-initiate so session holds fresh state, then complete valid callback.
                start2 = client.get("/auth/google", follow_redirects=False)
                state2 = parse_qs(urlparse(start2.headers["location"]).query)["state"][0]
                mock_profile = oauth.OAuthProfile(
                    provider="google",
                    provider_user_id="google-sub-001",
                    email="alex.dummy@example.test",
                    name="Alex Dummy",
                )
                with mock.patch.object(
                    oauth, "exchange_code_for_profile", return_value=mock_profile
                ):
                    cb = client.get(
                        f"/auth/google/callback?code=valid-code&state={state2}",
                        follow_redirects=False,
                    )
                self.assertEqual(cb.status_code, 303)
                self.assertEqual(cb.headers["location"], "/dashboard")
                me = client.get("/api/me").json()
                self.assertEqual(me["user"]["email"], "alex.dummy@example.test")
                self.assertEqual(me["user"]["name"], "Alex Dummy")
                # New OAuth user starts with empty profile/criteria (no owner data leak).
                self.assertEqual(me["profile"]["name"], "")
                self.assertEqual(me["criteria"]["roles"], [])
                created_uid = me["user"]["id"]

            # 2. Existing user logging in via GitHub with same email gets linked (same user_id).
            with TestClient(app) as gh_client:
                gh_start = gh_client.get("/auth/github", follow_redirects=False)
                self.assertEqual(gh_start.status_code, 302)
                gh_parsed = urlparse(gh_start.headers["location"])
                self.assertEqual(gh_parsed.netloc, "github.com")
                gh_state = parse_qs(gh_parsed.query)["state"][0]

                gh_profile = oauth.OAuthProfile(
                    provider="github",
                    provider_user_id="gh-id-999",
                    email="alex.dummy@example.test",
                    name="Alex GitHub",
                )
                with mock.patch.object(
                    oauth, "exchange_code_for_profile", return_value=gh_profile
                ):
                    gh_cb = gh_client.get(
                        f"/auth/github/callback?code=gh-code&state={gh_state}",
                        follow_redirects=False,
                    )
                self.assertEqual(gh_cb.status_code, 303)
                self.assertEqual(gh_cb.headers["location"], "/dashboard")
                gh_me = gh_client.get("/api/me").json()
                self.assertEqual(gh_me["user"]["id"], created_uid)

            # 3. Repeat login via provider ID works even if email changes upstream.
            with TestClient(app) as repeat_client:
                r_start = repeat_client.get("/auth/github", follow_redirects=False)
                r_state = parse_qs(urlparse(r_start.headers["location"]).query)["state"][0]
                repeat_profile = oauth.OAuthProfile(
                    provider="github",
                    provider_user_id="gh-id-999",
                    email="alex.updated@example.test",
                    name="Alex GitHub",
                )
                with mock.patch.object(
                    oauth, "exchange_code_for_profile", return_value=repeat_profile
                ):
                    r_cb = repeat_client.get(
                        f"/auth/github/callback?code=gh-code-2&state={r_state}",
                        follow_redirects=False,
                    )
                self.assertEqual(r_cb.status_code, 303)
                self.assertEqual(repeat_client.get("/api/me").json()["user"]["id"], created_uid)

    def test_oauth_http_exchange_parses_google_and_github_fallback_emails(self):
        def google_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://oauth2.googleapis.com/token":
                return httpx.Response(200, json={"access_token": "g-tok-123"})
            if str(request.url) == "https://openidconnect.googleapis.com/v1/userinfo":
                return httpx.Response(
                    200,
                    json={
                        "sub": "g-sub-42",
                        "email": "taylor.dev@example.test",
                        "email_verified": True,
                        "name": "Taylor Dev",
                    },
                )
            return httpx.Response(404)

        google_cfg = oauth.get_provider_config(
            "google",
            env={
                "JOBSEARCH_GOOGLE_CLIENT_ID": "gid",
                "JOBSEARCH_GOOGLE_CLIENT_SECRET": "gsec",
            },
        )
        assert google_cfg is not None
        with httpx.Client(transport=httpx.MockTransport(google_handler)) as hc:
            g_prof = oauth.exchange_code_for_profile(
                google_cfg,
                code="c1",
                redirect_uri="http://127.0.0.1:8000/auth/google/callback",
                http_client=hc,
            )
        self.assertEqual(g_prof.provider, "google")
        self.assertEqual(g_prof.provider_user_id, "g-sub-42")
        self.assertEqual(g_prof.email, "taylor.dev@example.test")
        self.assertEqual(g_prof.name, "Taylor Dev")

        # GitHub private-email fallback via /user/emails
        def github_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://github.com/login/oauth/access_token":
                return httpx.Response(200, json={"access_token": "gh-tok-123"})
            if str(request.url) == "https://api.github.com/user":
                return httpx.Response(200, json={"id": 777, "login": "taylor-dev", "email": None})
            if str(request.url) == "https://api.github.com/user/emails":
                return httpx.Response(
                    200,
                    content=json.dumps(
                        [
                            {"email": "unverified@example.test", "primary": False, "verified": False},
                            {"email": "taylor.primary@example.test", "primary": True, "verified": True},
                        ]
                    ),
                )
            return httpx.Response(404)

        github_cfg = oauth.get_provider_config(
            "github",
            env={
                "JOBSEARCH_GITHUB_CLIENT_ID": "ghid",
                "JOBSEARCH_GITHUB_CLIENT_SECRET": "ghsec",
            },
        )
        assert github_cfg is not None
        with httpx.Client(transport=httpx.MockTransport(github_handler)) as hc:
            gh_prof = oauth.exchange_code_for_profile(
                github_cfg,
                code="c2",
                redirect_uri="http://127.0.0.1:8000/auth/github/callback",
                http_client=hc,
            )
        self.assertEqual(gh_prof.provider, "github")
        self.assertEqual(gh_prof.provider_user_id, "777")
        self.assertEqual(gh_prof.email, "taylor.primary@example.test")
        self.assertEqual(gh_prof.name, "taylor-dev")

    def test_email_password_login_and_remember_me_cookie_duration(self):
        app = self._new_app(session_days=3)
        saas_db.register_user(
            self.root,
            email="jordan.user@example.test",
            password="UserPassword123!",
            name="Jordan User",
        )
        with TestClient(app) as client:
            # Unchecked remember_me -> browser session cookie (no Max-Age).
            token = csrf_token(client, "/login")
            short_res = post_csrf(
                client,
                "/login",
                token,
                {"email": "jordan.user@example.test", "password": "UserPassword123!"},
                follow_redirects=False,
            )
            self.assertEqual(short_res.status_code, 303)
            short_cookie = short_res.headers.get("set-cookie", "").lower()
            self.assertIn("jobsearch_session=", short_cookie)
            self.assertNotIn("max-age=", short_cookie)

            client.get("/logout", follow_redirects=False)

            # Checked remember_me -> persistent cookie matching session_days * 86400.
            token2 = csrf_token(client, "/login")
            long_res = post_csrf(
                client,
                "/login",
                token2,
                {
                    "email": "jordan.user@example.test",
                    "password": "UserPassword123!",
                    "remember_me": "1",
                },
                follow_redirects=False,
            )
            self.assertEqual(long_res.status_code, 303)
            long_cookie = long_res.headers.get("set-cookie", "").lower()
            self.assertIn(f"max-age={3 * 86400}", long_cookie)

    def test_local_dev_mode_enables_local_google_and_github_simulator(self):
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not any(tag in k for tag in ("GOOGLE_CLIENT", "GITHUB_CLIENT"))
        }
        with mock.patch.dict(os.environ, clean_env, clear=True):
            dev_app = create_app(
                password=OWNER_PASSWORD,
                secret=SECRET,
                root=self.root,
                dev_mode=True,
                start_scheduler=False,
            )
            with TestClient(dev_app) as client:
                login_html = client.get("/login").text
                self.assertIn('href="/auth/google"', login_html)
                self.assertIn('href="/auth/github"', login_html)

                # Non-local Host header must disable dev simulator even when dev_mode=True.
                self.assertEqual(
                    client.get(
                        "/auth/google",
                        headers={"host": "example.com"},
                        follow_redirects=False,
                    ).status_code,
                    404,
                )

                start = client.get("/auth/google", follow_redirects=False)
                self.assertEqual(start.status_code, 200)
                self.assertIn("[DEV] Google sign-in", start.text)
                self.assertIn('action="/auth/google/dev"', start.text)

                import re
                state_match = re.search(r'name="state" value="([^"]+)"', start.text)
                self.assertIsNotNone(state_match)
                state = state_match.group(1)

                # Invalid state is rejected.
                csrf = csrf_token(client, "/login")
                bad = post_csrf(
                    client,
                    "/auth/google/dev",
                    csrf,
                    {"state": "bad-state", "email": "dev.user@example.test"},
                    follow_redirects=False,
                )
                self.assertEqual(bad.status_code, 403)

                # Re-open simulator and complete sign-in.
                start2 = client.get("/auth/google", follow_redirects=False)
                state2 = re.search(r'name="state" value="([^"]+)"', start2.text).group(1)
                csrf2 = csrf_token(client, "/login")
                ok = post_csrf(
                    client,
                    "/auth/google/dev",
                    csrf2,
                    {
                        "state": state2,
                        "email": "dev.user@example.test",
                        "name": "Dev User",
                    },
                    follow_redirects=False,
                )
                self.assertEqual(ok.status_code, 303)
                self.assertEqual(ok.headers["location"], "/dashboard")
                me = client.get("/api/me").json()
                self.assertEqual(me["user"]["email"], "dev.user@example.test")
                self.assertEqual(me["user"]["name"], "Dev User")


if __name__ == "__main__":
    unittest.main()
