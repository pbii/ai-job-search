"""Tests for Fase 3.4: /pricing, / landing page, dynamic plans, and public navigation."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import billing
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    billing = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "pricing-owner-password"
SECRET = "pricing-test-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalPricingAndLandingTest(unittest.TestCase):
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

    def _register_dummy(self, client: TestClient, email: str, name: str) -> str:
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {"name": name, "email": email, "password": "dummy-password-123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        return client.get("/api/me").json()["user"]["id"]

    def test_landing_page_public_honest_copy_and_logged_in_redirects_to_dashboard(self):
        with TestClient(self.app) as client:
            res = client.get("/")
            self.assertEqual(res.status_code, 200)
            html = res.text
            # Target audience + honest approve-first mode (no auto-apply claim)
            self.assertIn("Indonesia", html)
            self.assertIn("ASEAN", html)
            self.assertIn("kirim setelah Anda setujui", html)
            self.assertIn("tanpa kirim otomatis sebelum persetujuan Anda", html)
            # 5 workflow steps
            for step in ("setup", "scrape", "rank", "apply", "outcome"):
                self.assertIn(step, html)
            # Core features (Bento layout) + privacy FAQ (§3.12)
            self.assertIn("bento-grid", html)
            self.assertIn("Keunggulan Platform", html)
            self.assertIn("Antrean Persetujuan Penuh", html)
            self.assertIn("Penyesuaian CV ATS", html)
            self.assertIn("Kurasi Lowongan Berkala", html)
            self.assertIn("Skor Kecocokan Objektif", html)
            self.assertIn("Pelacakan Terpusat", html)
            self.assertNotIn("cdn.tailwindcss.com", html.lower())
            self.assertNotIn('id="faq"', html)
            self.assertNotIn("Pertanyaan yang sering diajukan", html)
            # Plan summary section (Stitch Section 4)
            self.assertIn("plan-summary-grid", html)
            self.assertIn("Pilihan Paket", html)
            self.assertIn("Mulai gratis, tingkatkan saat Anda siap", html)
            self.assertIn("Mulai Gratis", html)
            self.assertIn("Coba Pro", html)
            self.assertNotIn("plan-btn", html)
            self.assertNotIn("<button", re.search(r'id="paket".*?</section>', html, re.S).group(0))
            # Hero omits action buttons; public topbar keeps only Masuk
            hero_html = re.search(r'<section class="hero">(.*?)</section>', html, re.S).group(1)
            self.assertNotIn('class="actions"', hero_html)
            self.assertNotIn("Mulai Trial Pro", hero_html)
            self.assertNotIn("Lihat Paket &amp; Pricing", hero_html)
            nav_html = re.search(r'<nav class="topbar-public-nav"[^>]*>(.*?)</nav>', html, re.S).group(1)
            self.assertIn('href="/login"', nav_html)
            self.assertNotIn('href="/pricing"', nav_html)
            self.assertNotIn('href="/register"', nav_html)
            # Public links across / include /pricing, /register, /login
            self.assertIn('href="/pricing"', html)
            self.assertIn('href="/register"', html)
            self.assertIn('href="/login"', html)
            # No invented Rupiah price for Pro
            self.assertIn("Segera hadir", html)
            self.assertNotIn("149000", html)
            self.assertNotIn("149.000", html)

            # All internal links on / and /pricing resolve cleanly (no dead links)
            for page_html in (html, client.get("/pricing").text):
                hrefs = set(re.findall(r'href="(/[^"#?]*)(?:[?#][^"]*)?"', page_html))
                for href in hrefs:
                    if href.startswith("/static/"):
                        continue
                    check = client.get(href, follow_redirects=False)
                    self.assertNotEqual(check.status_code, 404, f"Dead link found: {href}")

            # Logged-in user visiting / is redirected to /dashboard
            self._register_dummy(client, "siti.landing@example.test", "Siti Landing")
            logged_in_home = client.get("/", follow_redirects=False)
            self.assertEqual(logged_in_home.status_code, 303)
            self.assertEqual(logged_in_home.headers["location"], "/dashboard")

    def test_pricing_reads_plans_data_dynamically_and_shows_tbd_placeholder(self):
        with TestClient(self.app) as client:
            res = client.get("/pricing")
            self.assertEqual(res.status_code, 200)
            html = res.text
            self.assertIn("5 lamaran / bulan", html)
            self.assertIn("50 lamaran / bulan", html)
            self.assertIn("1 sumber lowongan", html)
            self.assertIn("Semua sumber lowongan", html)
            self.assertIn("Setiap 8 jam", html)
            self.assertIn("Setiap 2 jam", html)
            self.assertIn("7 hari gratis tanpa kartu kredit", html)
            self.assertIn("Segera hadir", html)
            self.assertNotIn("149000", html)
            self.assertNotIn("149.000", html)
            self.assertIn('href="/register"', html)
            self.assertIn('href="/register?plan=pro"', html)

            # Mutate plans data via JOBSEARCH_PLANS_FILE -> /pricing updates without code change
            custom_plans = Path(self.tmp.name) / "custom_plans.json"
            custom_plans.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "plans": {
                            "free": {
                                "id": "free",
                                "name": "Gratis",
                                "monthly_price_idr": 0,
                                "monthly_applications_limit": 9,
                                "portal_sources_limit": 2,
                                "scrape_interval_hours": 12,
                                "trial_days": 0,
                                "description": "Custom free",
                            },
                            "pro": {
                                "id": "pro",
                                "name": "Pro",
                                "monthly_price_idr": 99000,
                                "monthly_applications_limit": 75,
                                "portal_sources_limit": None,
                                "scrape_interval_hours": 1,
                                "trial_days": 14,
                                "description": "Custom pro",
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"JOBSEARCH_PLANS_FILE": str(custom_plans)}):
                updated_res = client.get("/pricing")
                self.assertEqual(updated_res.status_code, 200)
                updated_html = updated_res.text
                self.assertIn("9 lamaran / bulan", updated_html)
                self.assertIn("75 lamaran / bulan", updated_html)
                self.assertIn("2 sumber lowongan", updated_html)
                self.assertIn("Setiap 12 jam", updated_html)
                self.assertIn("Setiap 1 jam", updated_html)
                self.assertIn("14 hari gratis tanpa kartu kredit", updated_html)
                self.assertIn("Rp 99.000 / bulan", updated_html)

    def test_pricing_buttons_adapt_to_logged_in_free_trial_and_pro_users(self):
        with TestClient(self.app) as client:
            uid = self._register_dummy(client, "budi.pricing@example.test", "Budi Pricing")

            # New user starts on Pro Trial -> shows active Pro trial status, not repeat purchase CTA
            trial_html = client.get("/pricing").text
            self.assertIn("Paket aktif: Pro (Trial", trial_html)
            self.assertIn('href="/billing"', trial_html)
            self.assertNotIn('action="/billing/upgrade"', trial_html)

            # Expire trial -> user is on Gratis -> Pro card triggers Upgrade ke Pro on card click
            billing.resolve_subscription(
                self.root, uid, now=datetime.now(timezone.utc) + timedelta(days=9)
            )
            free_html = client.get("/pricing").text
            self.assertIn("Paket aktif Anda", free_html)
            self.assertIn('action="/billing/upgrade"', free_html)
            self.assertIn("Upgrade ke Pro", free_html)
            self.assertIn('data-card-submit="1"', free_html)
            self.assertNotIn("pricing-actions", free_html)
            pricing_grid = re.search(r'class="section grid grid--2 pricing-grid".*?</section>', free_html, re.S).group(0)
            self.assertNotIn("<button", pricing_grid)

            # Upgrade to active Pro -> shows active Pro status, no repeat buy/upgrade prompt
            csrf = csrf_token(client, "/pricing")
            up = post_csrf(client, "/billing/upgrade", csrf, follow_redirects=False)
            self.assertEqual(up.status_code, 303)
            pro_html = client.get("/pricing").text
            self.assertIn("Paket aktif Anda", pro_html)
            self.assertIn("Kelola Paket &amp; Kuota", pro_html)
            self.assertNotIn('action="/billing/upgrade"', pro_html)

    def test_responsive_css_covers_mobile_and_desktop_for_pricing_and_landing(self):
        with TestClient(self.app) as client:
            css = client.get("/static/style.css").text
            for selector in (
                ".topbar-public-nav",
                ".pricing-card",
                ".pricing-table",
                "@media (max-width: 768px)",
                "@media (max-width: 480px)",
                ".card--clickable",
            ):
                self.assertIn(selector, css)


if __name__ == "__main__":
    unittest.main()
