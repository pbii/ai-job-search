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

    def test_new_account_dashboard_readonly_summary_dedup_and_compact_attention(self):
        client, _ = self._register_and_login(
            "fresh@example.test", "password-fresh-1", "Candidate Fresh"
        )
        html = client.get("/dashboard").text

        # 1. No #next-action banner and no redundant FAB
        self.assertNotIn('id="next-action"', html)
        self.assertNotIn('class="eyebrow"', html)
        self.assertNotIn('class="section-copy"', html)
        self.assertNotIn("data-fab-toggle", html)
        self.assertNotIn("fab-toggle-label", html)
        self.assertNotIn("Aktivitas terakhir", html)

        # No redundant onboarding checklist card
        self.assertNotIn('id="setup-checklist"', html)

        # 2 & 6. Focused 4 non-clickable KPIs without navigation links/text
        kpi_match = re.search(
            r'<section[^>]*id="overview-kpi"[^>]*>(.*?)</section>', html, re.S
        )
        self.assertIsNotNone(kpi_match)
        kpi_sec = kpi_match.group(1)
        self.assertNotIn("href=", kpi_sec)
        self.assertNotIn("stat-card--link", kpi_sec)
        self.assertNotIn("Buka Rank", kpi_sec)
        self.assertNotIn("Buka Apply", kpi_sec)
        self.assertNotIn("Rincian status di Report", kpi_sec)
        self.assertNotIn('data-count="no_response"', kpi_sec)

        # Quota summary strip is omitted from /dashboard (lives on /billing)
        self.assertNotIn('id="quota-summary"', html)
        self.assertNotIn("quota-strip", html)
        self.assertNotIn("Paket &amp; Kuota —", html)

        # 3. Scrape status distinguishes scheduler status vs last scrape status concisely without navigation links
        scrape_match = re.search(
            r'<article[^>]*id="scrape-status"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(scrape_match)
        scrape_sec = scrape_match.group(1)
        self.assertNotIn("Penjadwal:", scrape_sec)
        self.assertIn("Last scrape", scrape_sec)
        self.assertIn("never", scrape_sec)
        self.assertRegex(scrape_sec, r"in ~\d+\s*[hm]|soon")
        self.assertNotIn("href=", scrape_sec)
        self.assertNotIn("Jalankan scrape", scrape_sec)
        self.assertNotIn("Kelola penjadwal", scrape_sec)

        # 4. Approval empty state has no navigation links + 0-item Attention box omitted completely
        approval_match = re.search(
            r'<article[^>]*id="approval-queue"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(approval_match)
        approval_sec = approval_match.group(1)
        self.assertIn("No drafts awaiting approval.", approval_sec)
        self.assertNotIn("href=", approval_sec)
        self.assertNotIn("Buka Rank", approval_sec)
        self.assertNotIn("Buka Apply", approval_sec)
        self.assertNotIn("0 pending", approval_sec)
        self.assertNotIn("Pending Gmail Sync proposals", approval_sec)
        self.assertNotIn("Gmail Sync", approval_sec)

        self.assertNotIn('id="attention-list"', html)
        self.assertNotIn("0 item", html)

        # Only /download links (if any) may exist inside .content-inner on /dashboard
        content_match = re.search(
            r'<div class="content-inner">(.*?)</div>\s*</main>', html, re.S
        )
        self.assertIsNotNone(content_match)
        hrefs = re.findall(r'href="([^"]+)"', content_match.group(1))
        for href in hrefs:
            self.assertTrue(href.startswith("/download?path="), f"Unexpected dashboard link: {href}")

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

        # No #next-action banner
        self.assertNotIn('id="next-action"', html)

        # Approval queue count appears ONCE inside #approval-queue without links
        approval_match = re.search(
            r'<article[^>]*id="approval-queue"[^>]*>(.*?)</article>', html, re.S
        )
        self.assertIsNotNone(approval_match)
        approval_sec = approval_match.group(1)
        self.assertEqual(approval_sec.count("1 pending"), 1)
        self.assertIn("Backend Engineer — ExampleTech Alpha", approval_sec)
        self.assertNotIn("href=", approval_sec)

        # Non-zero stat value does NOT have stat-value--zero while zero count does
        self.assertIn('class="stat-value" data-count="drafted">1<', html)
        self.assertIn('class="stat-value stat-value--zero" data-count="active_applications">0<', html)

    def test_recent_applications_uses_view_document_modal_and_inline_pdf_preview(self):
        client, uid = self._register_and_login(
            "pdfuser@example.test", "password-pdf-1", "Candidate PDF"
        )
        t_root = tenants.ensure_tenant_workspace(self.root, uid)
        cv_rel = "cv/main_exampletech_backend.pdf"
        cv_path = t_root / cv_rel
        cv_path.parent.mkdir(parents=True, exist_ok=True)
        cv_path.write_bytes(b"%PDF-1.4\n% minimal test pdf\n%%EOF\n")

        tracker_csv = t_root / "job_search_tracker.csv"
        tracker_csv.write_text(
            "date,company,role,portal,status,fit_rating,cv_file,cover_letter_file\n"
            f"2026-12-10,ExampleTech,Backend Engineer,remote,applied,88,{cv_rel},\n",
            encoding="utf-8",
        )

        html = client.get("/dashboard").text
        self.assertIn("View document", html)
        self.assertIn("data-pdf-preview-trigger", html)
        self.assertIn(f'data-pdf-path="{cv_rel}"', html)
        self.assertIn('id="pdf-preview-modal"', html)
        self.assertIn('role="dialog"', html)
        self.assertIn('aria-label="Close preview"', html)
        self.assertIn("data-pdf-download", html)
        # No direct /download link inside the Recent applications row itself
        table_match = re.search(r"<tbody>(.*?)</tbody>", html, re.S)
        self.assertIsNotNone(table_match)
        self.assertNotIn("/download?path=", table_match.group(1))

        # Inline preview endpoint serves inline PDF; default /download stays attachment
        inline_res = client.get(f"/download?path={cv_rel}&inline=1")
        self.assertEqual(inline_res.status_code, 200)
        self.assertIn("inline", inline_res.headers.get("content-disposition", "").lower())
        self.assertIn("application/pdf", inline_res.headers.get("content-type", "").lower())
        self.assertEqual(inline_res.headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", inline_res.headers.get("content-security-policy", ""))

        dl_res = client.get(f"/download?path={cv_rel}")
        self.assertEqual(dl_res.status_code, 200)
        self.assertIn("attachment", dl_res.headers.get("content-disposition", "").lower())

    def test_tex_only_documents_are_greyed_out_until_pdf_exists(self):
        client, uid = self._register_and_login(
            "texuser@example.test", "password-tex-1", "Candidate TeX"
        )
        t_root = tenants.ensure_tenant_workspace(self.root, uid)
        cv_tex = "cv/main_exampletech_backend.tex"
        cover_tex = "cover_letters/cover_exampletech_backend.tex"
        for rel in (cv_tex, cover_tex):
            path = t_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\\documentclass{article}", encoding="utf-8")
        tracker_csv = t_root / "job_search_tracker.csv"
        tracker_csv.write_text(
            "date,company,role,portal,status,fit_rating,cv_file,cover_letter_file\n"
            f"2026-12-10,ExampleTech,Backend Engineer,remote,applied,88,{cv_tex},{cover_tex}\n",
            encoding="utf-8",
        )

        html = client.get("/dashboard").text
        self.assertIn("View document", html)
        self.assertIn("Cover letter", html)
        self.assertNotIn(f'data-pdf-path="{cv_tex}"', html)
        self.assertNotIn(f'data-pdf-path="{cover_tex}"', html)
        self.assertEqual(
            html.count('disabled aria-disabled="true" title="PDF not ready yet"'), 2
        )
        self.assertEqual(
            client.get("/download", params={"path": cv_tex}).status_code, 403
        )
        self.assertEqual(
            client.get("/download", params={"path": cv_tex, "inline": 1}).status_code, 403
        )

        cv_pdf = "cv/main_exampletech_backend.pdf"
        pdf_path = t_root / cv_pdf
        pdf_path.write_bytes(b"%PDF-1.4\n% minimal test pdf\n%%EOF\n")
        html = client.get("/dashboard").text
        self.assertIn(f'data-pdf-path="{cv_pdf}"', html)
        self.assertNotIn(f'data-pdf-path="{cv_tex}"', html)
        self.assertEqual(
            html.count('disabled aria-disabled="true" title="PDF not ready yet"'), 1
        )
        self.assertEqual(
            client.get("/download", params={"path": cv_pdf}).status_code, 200
        )
