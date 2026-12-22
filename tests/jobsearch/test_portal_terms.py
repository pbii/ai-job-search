"""Tests for Prompt 67: public /terms page and Terms links on login & register."""

from __future__ import annotations

import re
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import make_repo

OWNER_PASSWORD = "terms-test-owner-password"
SECRET = "terms-test-session-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalTermsPageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_terms_page_is_public_and_reflects_actual_product_behavior(self):
        res = self.client.get("/terms")
        self.assertEqual(res.status_code, 200)
        html = res.text
        self.assertIn("lamarin.ai", html)
        self.assertIn("Terms", html)
        self.assertIn("approve-first", html.lower())
        self.assertIn("server running this portal", html.lower())
        self.assertIn('href="/pricing"', html)

        # Must NOT contain invented prices, quota numbers, legal entities, or contacts.
        body_match = re.search(r"<main class=\"content\">(.*?)</main>", html, re.S)
        self.assertIsNotNone(body_match)
        main_text = re.sub(r"<[^>]+>", " ", body_match.group(1))
        lowered = main_text.lower()
        for forbidden in ("rp ", "rp.", "idr", "usd", "$", "149.000", "99.000", "pt ", "inc.", "llc", "@", "jl."):
            self.assertNotIn(forbidden, lowered, f"Unexpected invented content {forbidden!r}")

    def test_login_and_register_link_to_terms(self):
        login_html = self.client.get("/login").text
        self.assertIn("auth-reassurance", login_html)
        reassurance_match = re.search(
            r'<p class="auth-reassurance[^"]*">(.*?)</p>', login_html, re.S
        )
        self.assertIsNotNone(reassurance_match)
        self.assertIn('href="/terms"', reassurance_match.group(1))

        register_html = self.client.get("/register").text
        self.assertIn('href="/terms"', register_html)


if __name__ == "__main__":
    unittest.main()
