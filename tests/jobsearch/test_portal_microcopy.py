"""Tests for Prompt 61: portal microcopy consistency, MICROCOPY.md guide & template invariants."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import notifier
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    notifier = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "microcopy-owner-password"
SECRET = "microcopy-test-secret"
REPO_ROOT = Path(__file__).resolve().parents[2]


class MicrocopyStaticAuditTest(unittest.TestCase):
    def test_microcopy_guide_covers_all_27_templates_and_rules(self):
        templates = sorted(
            p.name for p in (REPO_ROOT / "portal" / "templates").glob("*.html")
        )
        self.assertEqual(len(templates), 31)

        guide_path = REPO_ROOT / "portal" / "MICROCOPY.md"
        self.assertTrue(guide_path.is_file())
        guide = guide_path.read_text(encoding="utf-8")

        for heading in (
            "Bahasa dan Tata Bahasa",
            "Kamus Istilah Baku",
            "Skala dan Hierarki Teks",
            "Pola Sistemik",
            "Inventarisasi Seluruh 27 Template",
            "Penyimpangan yang Sengaja Dibiarkan",
        ):
            self.assertIn(heading, guide)

        for name in templates:
            self.assertIn(f"portal/templates/{name}", guide)

    def test_all_required_form_fields_have_wajib_flag(self):
        for path in sorted((REPO_ROOT / "portal" / "templates").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                '<span class="field-flag">wajib</span>',
                text,
                f"Old text wajib flag remains in {path.name}",
            )
            self.assertNotIn(
                ' <span class="field-flag"',
                text,
                f"Unexpected space before field-flag in {path.name}",
            )
            self.assertNotIn(
                "(opsional",
                text.lower(),
                f"Unexpected (opsional) marker remains in {path.name}",
            )
            for match in re.finditer(r'<div class="field[^"]*">(.*?)</div>', text, re.S):
                block = match.group(1)
                if " required" in block:
                    self.assertIn(
                        '<span class="field-flag" title="Wajib diisi" aria-hidden="true">*</span>',
                        block,
                        f"Missing required asterisk flag in {path.name}: {block}",
                    )

    def test_css_typography_hierarchy_exists(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".topbar-title", css)
        self.assertIn(".section h2", css)
        self.assertIn(".card-head h2", css)
        self.assertIn(".card-head h3", css)
        self.assertIn(".field-help", css)
        self.assertIn("--field-border", css)
        self.assertIn("1.5px solid var(--field-border)", css)

    def test_brand_is_lamarin_ai_and_no_job_search_in_templates_or_emails(self):
        for path in sorted((REPO_ROOT / "portal" / "templates").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "Job Search",
                text,
                f"Old brand string 'Job Search' remains in {path.name}",
            )
            if "{% block title %}" in text or "<title>" in text:
                self.assertIn("lamarin.ai", text, f"Missing brand lamarin.ai in {path.name}")

        notifier_text = (REPO_ROOT / "portal" / "notifier.py").read_text(encoding="utf-8")
        self.assertNotIn("Job Search", notifier_text)
        self.assertIn("[lamarin.ai]", notifier_text)

    def test_no_footer_tags_in_any_template_and_unused_footer_css_removed(self):
        for path in sorted((REPO_ROOT / "portal" / "templates").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("<footer", text.lower(), f"Unexpected <footer> in {path.name}")
            self.assertNotIn("</footer>", text.lower(), f"Unexpected </footer> in {path.name}")
            self.assertNotIn("footer-links", text, f"Unexpected footer-links in {path.name}")
            self.assertNotIn("brand-corner", text, f"Unexpected brand-corner in {path.name}")

        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertNotIn(".footer", css)
        self.assertNotIn(".brand-corner", css)

        offline_text = (REPO_ROOT / "portal" / "offline_report.py").read_text(encoding="utf-8")
        self.assertNotIn("<footer", offline_text.lower())
        self.assertNotIn("</footer>", offline_text.lower())

    def test_no_badge_elements_or_css_in_portal(self):
        for path in sorted((REPO_ROOT / "portal" / "templates").glob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn('class="badge"', text, f"Unexpected badge class in {path.name}")
            self.assertNotIn("data-status=", text, f"Unexpected data-status in {path.name}")

        offline_text = (REPO_ROOT / "portal" / "offline_report.py").read_text(encoding="utf-8")
        self.assertNotIn('class="badge"', offline_text)
        self.assertNotIn('class=\\"badge\\"', offline_text)
        self.assertNotIn(".badge", offline_text)

        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertNotIn(".badge", css)

    def test_spacing_symmetry_and_table_proportion_rules_and_guides(self):
        guide = (REPO_ROOT / "portal" / "MICROCOPY.md").read_text(encoding="utf-8")
        self.assertIn("Tata Letak, Spasi, dan Proporsi Komponen", guide)
        agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("portal/MICROCOPY.md", agents_md)

        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        for selector in (
            "--space-section",
            ".form-row--inline",
            "table.table--compact",
            "table.table--wide",
            ".col-fit",
            ".col-meta",
            ".col-status",
            ".col-prose",
            ".col-actions",
            ".table-subnote",
            ".card--plan",
        ):
            self.assertIn(selector, css)

        for name in (
            "portals.html",
            "templates.html",
            "salary.html",
            "verify.html",
            "outcome.html",
            "apply.html",
            "interview.html",
            "skill_gaps.html",
        ):
            tpl = (REPO_ROOT / "portal" / "templates" / name).read_text(encoding="utf-8")
            self.assertIn('<section class="section card">', tpl, name)
            self.assertNotRegex(tpl, r'<div class="field[^"]*form-actions', name)

        portals_tpl = (REPO_ROOT / "portal" / "templates" / "portals.html").read_text(encoding="utf-8")
        self.assertIn('class="form-row--inline"', portals_tpl)
        self.assertIn('class="table--compact"', portals_tpl)
        self.assertIn('class="col-status"', portals_tpl)
        self.assertIn('class="col-prose"', portals_tpl)


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalMicrocopyRenderTest(unittest.TestCase):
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
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_updated_labels_and_two_part_errors_render_cleanly(self):
        csrf = csrf_token(self.client, "/login")
        login_res = post_csrf(
            self.client,
            "/login",
            csrf,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(login_res.status_code, 303)

        self.assertIn("Antrean persetujuan", self.client.get("/dashboard").text)
        self.assertIn("Lowongan ditemukan", self.client.get("/scrape").text)
        rank_html = self.client.get("/rank").text
        self.assertIn("Belum ada lowongan yang dinilai.", rank_html)
        self.assertNotIn("Buka aksi cepat lalu pilih", rank_html)
        self.assertIn("URL lowongan", self.client.get("/apply").text)
        self.assertIn("URL halaman portal", self.client.get("/portals").text)
        self.assertIn("Laporan dashboard offline (HTML mandiri)", self.client.get("/report").text)

        # Two-part error validation message on /portals
        csrf_logged = csrf_token(self.client, "/portals")
        err_res = post_csrf(
            self.client,
            "/portals",
            csrf_logged,
            {"url": ""},
            follow_redirects=False,
        )
        self.assertEqual(err_res.status_code, 303)
        portals_err = self.client.get(err_res.headers["location"]).text
        self.assertIn("URL portal wajib diisi. Tempel URL halaman pencarian portal terlebih dahulu.", portals_err)

    def test_brand_renders_lamarin_ai_across_surfaces_and_email_alerts(self):
        # Public surfaces: landing page, pricing, login, register, 404
        for path in ("/", "/pricing", "/login", "/register", "/halaman-tidak-ada"):
            res = self.client.get(path)
            self.assertIn("lamarin.ai", res.text, path)
            self.assertNotIn("Job Search", res.text, path)
            self.assertNotIn("<footer", res.text.lower(), path)
            if path != "/halaman-tidak-ada":
                self.assertNotIn("brand-corner", res.text, path)
                self.assertIn('href="/"', res.text, path)
                if path in ("/login", "/register"):
                    self.assertNotIn("topbar-public-nav", res.text, path)
                    self.assertNotIn('href="/pricing"', res.text, path)
                else:
                    nav_match = re.search(
                        r'<nav class="topbar-public-nav"[^>]*>(.*?)</nav>',
                        res.text,
                        re.S,
                    )
                    self.assertIsNotNone(nav_match, path)
                    nav_html = nav_match.group(1)
                    self.assertIn('href="/login"', nav_html, path)
                    self.assertNotIn('href="/pricing"', nav_html, path)
                    self.assertNotIn('href="/register"', nav_html, path)
                    if path == "/":
                        self.assertIn('href="/pricing"', res.text, path)

        # Authenticated surfaces: sidebar, topbar, bottom-right corner brand, page titles
        csrf = csrf_token(self.client, "/login")
        self.assertEqual(
            post_csrf(
                self.client,
                "/login",
                csrf,
                {"email": "", "password": OWNER_PASSWORD},
                follow_redirects=False,
            ).status_code,
            303,
        )
        for path in ("/dashboard", "/settings", "/apply", "/report"):
            html = self.client.get(path).text
            self.assertIn("lamarin.ai", html, path)
            self.assertNotIn("Job Search", html, path)
            self.assertNotIn("<footer", html.lower(), path)
            self.assertNotIn("brand-corner", html, path)
            # Primary authenticated navigation preserves Dashboard, Pricing, Paket & Kuota
            self.assertIn('href="/dashboard"', html, path)
            self.assertIn('href="/pricing"', html, path)
            self.assertIn('href="/billing"', html, path)

        # Email notifications use [lamarin.ai] subject & body
        captured: list[tuple[str, str]] = []
        with mock.patch.object(
            notifier,
            "_dispatch",
            side_effect=lambda *args, **kwargs: captured.append((kwargs["subject"], kwargs["body"])) or {"sent": True},
        ):
            notifier.notify_new_jobs(
                self.root,
                self.config,
                new_count=1,
                new_jobs=[{"title": "Backend Engineer", "company": "Example Org"}],
                finished_at="2026-12-08T00:00:00Z",
            )
            notifier.notify_draft_ready(
                self.root,
                self.config,
                {"id": "draft-1", "company": "Example Org", "role": "Backend Engineer", "status": "drafted"},
            )
        self.assertEqual(len(captured), 2)
        for subject, body in captured:
            self.assertTrue(subject.startswith("[lamarin.ai]"))
            self.assertNotIn("Job Search", subject + body)
