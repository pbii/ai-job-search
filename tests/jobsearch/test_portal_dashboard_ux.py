"""Tests for Prompt 64: Dashboard UI/UX improvements (primary CTA, dedup, status, empty state, onboarding)."""

from __future__ import annotations

import re
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
    from portal import approvals, saas_db, tenants
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "dashboard-owner-password"
SECRET = "dashboard-test-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalDashboardUXTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )

    def _register_and_login(
        self, email: str, password: str, name: str
    ) -> tuple[TestClient, str]:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        reg_csrf = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            reg_csrf,
            {"name": name, "email": email, "password": password},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        return client, uid

    def test_new_account_dashboard_onboarding_primary_cta_dedup_and_compact_attention(self):
        client, _ = self._register_and_login(
            "fresh@example.test", "password-fresh-1", "Candidate Fresh"
        )
        html = client.get("/dashboard").text

        # 1. Primary CTA points to Cari lowongan (/scrape) + FAB toggle keeps compact '+' button
        next_match = re.search(
            r'<section[^>]*id="next-action"[^>]*>(.*?)</section>', html, re.S
        )
        self.assertIsNotNone(next_match)
        next_sec = next_match.group(1)
        self.assertIn("Cari lowongan", next_sec)
        self.assertIn('href="/scrape"', next_sec)
        self.assertIn('data-fab-toggle aria-expanded="false"', html)
        self.assertIn('aria-label="Buka aksi cepat"', html)
        self.assertNotIn("fab-toggle-label", html)

        # 7. Onboarding setup checklist visible on new account
        self.assertIn('id="setup-checklist"', html)
        for label in ("Lengkapi profil", "Atur kriteria", "Cari lowongan", "Tinjau &amp; setujui"):
            self.assertIn(label, html)

        # 2 & 6. Quota card appears subtle, zero duplication of 0/50, plain-language labels
        quota_match = re.search(
            r'<section[^>]*id="quota-summary"[^>]*>(.*?)</section>', html, re.S
        )
        self.assertIsNotNone(quota_match)
        quota_sec = quota_match.group(1)
        self.assertEqual(quota_sec.count("0/50"), 1)
        self.assertIn("Sisa kuota bulan ini", quota_sec)
        self.assertIn("Bantuan AI bulan ini", quota_sec)
        self.assertIn("Pencarian lowongan bulan ini", quota_sec)
        self.assertIn("Interval refresh", quota_sec)
        self.assertNotIn("Token LLM bulan ini", quota_sec)
        self.assertNotIn("Query SERP bulan ini", quota_sec)

        # 3. Scrape status distinguishes scheduler status vs last scrape status + relative next run
        scrape_match = re.search(
            r'<article[^>]*id="scrape-status"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(scrape_match)
        scrape_sec = scrape_match.group(1)
        self.assertIn("Penjadwal: aktif", scrape_sec)
        self.assertIn("Scrape terakhir", scrape_sec)
        self.assertIn("belum pernah", scrape_sec)
        self.assertRegex(scrape_sec, r"dalam ~\d+\s+(jam|menit)|sebentar lagi")
        self.assertIn('<a class="button button--secondary" href="/scrape">Jalankan scrape</a>', scrape_sec)

        # 4. Approval empty state uses buttons + Attention 0-item renders compact one-liner
        approval_match = re.search(
            r'<article[^>]*id="approval-queue"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(approval_match)
        approval_sec = approval_match.group(1)
        self.assertIn('<a class="button button--secondary" href="/rank">Buka Rank</a>', approval_sec)
        self.assertIn('<a class="button button--secondary" href="/apply">Buka Apply</a>', approval_sec)
        self.assertNotIn("0 menunggu", approval_sec)
        self.assertEqual(approval_sec.count("Proposal Gmail Sync menunggu"), 1)

        self.assertIn('<p class="attention-compact" id="attention-list">', html)
        self.assertIn("0 item", html)

        # 5. Zero stat values are muted via stat-value--zero
        self.assertIn('class="stat-value stat-value--zero" data-count="drafted">0<', html)

    def test_active_account_hides_checklist_switches_cta_and_renders_approval_count_once(self):
        client, uid = self._register_and_login(
            "active@example.test", "password-active-1", "Candidate Active"
        )
        t_root = tenants.ensure_tenant_workspace(self.root, uid)
        approvals.record_draft(
            t_root,
            company="ExampleTech Alpha",
            role="Backend Engineer",
            url="https://jobs.example.test/alpha-1",
            user_id=uid,
            db_root=self.root,
        )

        html = client.get("/dashboard").text

        # Onboarding checklist disappears once activity/draft exists
        self.assertNotIn('id="setup-checklist"', html)

        # Primary CTA points to Tinjau antrean persetujuan (/apply?status=drafted)
        next_match = re.search(
            r'<section[^>]*id="next-action"[^>]*>(.*?)</section>', html, re.S
        )
        self.assertIsNotNone(next_match)
        next_sec = next_match.group(1)
        self.assertIn("Tinjau antrean persetujuan", next_sec)
        self.assertIn('href="/apply?status=drafted"', next_sec)

        # Approval queue count appears ONCE inside #approval-queue
        approval_match = re.search(
            r'<article[^>]*id="approval-queue"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(approval_match)
        approval_sec = approval_match.group(1)
        self.assertEqual(approval_sec.count("1 menunggu"), 1)
        self.assertIn("Backend Engineer — ExampleTech Alpha", approval_sec)

        # Non-zero stat value does NOT have stat-value--zero while zero count does
        self.assertIn('class="stat-value" data-count="drafted">1<', html)
        self.assertIn('class="stat-value stat-value--zero" data-count="applied">0<', html)
