import os
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover - exercised in minimal installs
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import tracker

from .helpers import csrf_token, make_repo, post_csrf

TEST_PASSWORD = "test-password"
TEST_SECRET = "test-secret"

PAGES = (
    "/dashboard",
    "/scrape",
    "/rank",
    "/salary",
    "/verify",
    "/apply",
    "/interview",
    "/outcome",
    "/report",
    "/portals",
    "/templates",
    "/integrations",
    "/settings",
)


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(password=TEST_PASSWORD, secret=TEST_SECRET)
        self.client = TestClient(self.app)
        self.csrf = csrf_token(self.client)

    def tearDown(self):
        self.client.close()

    def login(self):
        return post_csrf(
            self.client,
            "/login",
            self.csrf,
            {"password": TEST_PASSWORD},
            follow_redirects=False,
        )

    def test_landing_page_renders(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        body = response.text
        self.assertIn("Curate remote roles, tailor ATS CVs, send only after you approve.", body)
        self.assertNotIn("Copilot", body)
        self.assertIn('href="/login"', body)
        for step in ("setup", "scrape", "rank", "apply", "outcome"):
            self.assertIn(step, body)

    def test_health_endpoint(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_static_stylesheet_loads(self):
        response = self.client.get("/static/style.css")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/css", response.headers["content-type"])
        css = response.text
        self.assertIn("@media", css)
        self.assertIn("padding: 0 0 clamp(2rem, 5vw, 3.5rem);", css)
        self.assertIn(".content-inner > .section:first-child", css)
        self.assertIn(".content-inner > .stat-section:first-child", css)
        self.assertIn(
            ".content-inner > .section:first-child > :first-child", css
        )
        self.assertIn(
            ".content-inner > .stat-section:first-child > :first-child", css
        )
        self.assertIn(
            ".content-inner > .section:first-child:not(:has(> *)) + *", css
        )
        self.assertIn(
            ".content-inner > .section:first-child:has(.fab) + .section", css
        )
        self.assertIn("--content-max: 85rem;", css)
        self.assertIn(
            "width: min(100% - 3.5rem, var(--content-max));", css
        )
        self.assertIn(".content:has(.fab) .content-inner", css)
        self.assertIn("padding-bottom: 5.5rem;", css)
        self.assertIn("justify-content: flex-end;", css)
        self.assertIn(".actions--end", css)

    def test_expand_and_upskill_pages_are_gone(self):
        # /upskill stays removed (404); /expand was revived in Fase 4.3.
        logged_out_expand = self.client.get("/expand", follow_redirects=False)
        self.assertEqual(logged_out_expand.status_code, 303)
        for logged_in in (False, True):
            if logged_in:
                self.assertEqual(self.login().status_code, 303)
            response = self.client.get("/upskill")
            self.assertEqual(response.status_code, 404)
            self.assertIn("text/html", response.headers["content-type"])
            self.assertIn("Page not found", response.text)

        logged_in_expand = self.client.get("/expand")
        self.assertEqual(logged_in_expand.status_code, 200)
        self.assertIn("Expand profile", logged_in_expand.text)

    def test_sidebar_has_no_expand_or_upskill_links(self):
        self.assertEqual(self.login().status_code, 303)
        html = self.client.get("/settings").text
        self.assertNotIn('href="/expand"', html)
        self.assertNotIn('href="/upskill"', html)

    def test_sidebar_has_three_groups_fourteen_menus_and_profile_link(self):
        self.assertEqual(self.login().status_code, 303)
        html = self.client.get("/dashboard").text
        sidebar_match = re.search(
            r'<aside class="sidebar" id="sidebar">(.*?)</aside>', html, re.DOTALL
        )
        self.assertIsNotNone(sidebar_match)
        sidebar = sidebar_match.group(1)

        headings = re.findall(
            r'<p class="nav-heading"><span class="nav-label">([^<]+)</span></p>',
            sidebar,
        )
        self.assertEqual(headings, ["Pipeline", "Applications", "Settings"])
        self.assertNotIn(">Data<", sidebar)
        self.assertNotIn('href="/setup"', sidebar)

        links = re.findall(
            r'<a class="nav-link[^"]*" href="([^"]+)"[^>]*>.*?<span class="nav-label">([^<]+)</span></a>',
            sidebar,
            re.DOTALL,
        )
        self.assertEqual(
            links,
            [
                ("/dashboard", "Dashboard"),
                ("/scrape", "Scrape"),
                ("/rank", "Rank"),
                ("/salary", "Salary"),
                ("/verify", "Verify"),
                ("/apply", "Apply"),
                ("/activity", "Activity"),
                ("/interview", "Interview"),
                ("/outcome", "Outcome"),
                ("/report", "Report"),
                ("/portals", "Portals"),
                ("/templates", "Templates"),
                ("/integrations", "Integrations"),
                ("/settings", "Settings"),
                ("/admin", "Admin"),
            ],
        )
        self.assertIn(
            '<a class="user-menu-item" role="menuitem" tabindex="-1" href="/settings#profile">My profile</a>',
            html,
        )
        self.assertNotIn('href="/setup">Profil saya</a>', html)

    def test_nav_toggle_renders_panel_icon_with_button_system_classes(self):
        self.assertEqual(self.login().status_code, 303)
        html = self.client.get("/dashboard").text
        match = re.search(
            r'<button[^>]*data-nav-toggle[^>]*>.*?</button>', html, re.DOTALL
        )
        self.assertIsNotNone(match)
        tag = match.group(0)
        classes = re.search(r'class="([^"]*)"', tag).group(1).split()
        for expected in ("button", "button--secondary", "button--icon", "nav-toggle"):
            self.assertIn(expected, classes)
        self.assertIn('aria-controls="sidebar"', tag)
        self.assertIn('aria-expanded="false"', tag)
        self.assertIn('aria-label="Toggle sidebar"', tag)
        self.assertIn('viewBox="0 0 24 24"', tag)
        self.assertIn('stroke="currentColor"', tag)
        self.assertNotIn("<span></span>", tag)

    def test_setup_redirects_to_settings_profil_and_job_panel_renders_once(self):
        self.assertEqual(self.login().status_code, 303)
        redirect = self.client.get("/setup", follow_redirects=False)
        self.assertEqual(redirect.status_code, 303)
        self.assertEqual(redirect.headers["location"], "/settings#profile")

        with_query = self.client.get("/setup?job=job-123", follow_redirects=False)
        self.assertEqual(with_query.status_code, 303)
        self.assertEqual(with_query.headers["location"], "/settings?job=job-123#profile")

        setup_job = self.app.state.jobs.submit("setup", lambda log: {"ok": True})
        setup_page = self.client.get(f"/settings?job={setup_job}").text
        self.assertEqual(setup_page.count('id="job-panel"'), 1)

        reset_job = self.app.state.jobs.submit("reset", lambda log: {"ok": True})
        reset_page = self.client.get(f"/settings?job={reset_job}").text
        self.assertEqual(reset_page.count('id="job-panel"'), 1)

    def test_sidebar_cookie_renders_collapsed_body(self):
        self.assertEqual(self.login().status_code, 303)
        self.client.cookies.set("sidebar_collapsed", "1")
        collapsed = self.client.get("/dashboard")
        self.assertEqual(collapsed.status_code, 200)
        self.assertIn('<body class="sidebar-collapsed">', collapsed.text)

        self.client.cookies.set("sidebar_collapsed", "0")
        expanded = self.client.get("/dashboard")
        self.assertIn('<body class="">', expanded.text)

        self.client.cookies.delete("sidebar_collapsed")
        default = self.client.get("/dashboard")
        self.assertIn('<body class="">', default.text)

    def test_sidebar_cookie_ignored_while_logged_out(self):
        self.client.cookies.set("sidebar_collapsed", "1")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('<body class="public-body">', response.text)

    def test_expand_and_upskill_post_return_job_json(self):
        self.assertEqual(self.login().status_code, 303)
        for path, name in (("/expand", "expand"), ("/upskill", "upskill")):
            with self.subTest(path=path), mock.patch(
                f"portal.pipeline.run_{name}", return_value={"summary": "ok"}
            ):
                response = self.client.post(
                    path,
                    headers={
                        "X-CSRF-Token": self.csrf,
                        "Accept": "application/json",
                    },
                )
                self.assertEqual(response.status_code, 202)
                job_id = response.json()["job_id"]
                deadline = time.monotonic() + 5
                record = None
                while time.monotonic() < deadline:
                    record = self.client.get(f"/api/jobs/{job_id}").json()
                    if record["status"] in {"done", "error"}:
                        break
                    time.sleep(0.02)
                self.assertEqual(record["status"], "done", record)

    def test_expand_and_upskill_post_require_csrf(self):
        self.assertEqual(self.login().status_code, 303)
        for path in ("/expand", "/upskill"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path).status_code, 403)

    def test_latest_job_endpoint_filters_by_name(self):
        self.assertEqual(self.login().status_code, 303)
        self.assertEqual(
            self.client.get("/api/jobs/latest?name=expand").status_code, 404
        )
        job_id = self.app.state.jobs.submit(
            "expand", lambda log: {"summary": "ok"}
        )
        response = self.client.get("/api/jobs/latest?name=expand")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], job_id)
        self.assertEqual(
            self.client.get("/api/jobs/latest?name=upskill").status_code, 404
        )

    def test_setup_fab_exposes_expand_upskill_modal(self):
        self.assertEqual(self.login().status_code, 303)
        html = self.client.get("/settings").text
        self.assertIn('type="button" data-action="expand"', html)
        self.assertIn('type="button" data-action="upskill"', html)
        self.assertIn('role="dialog"', html)
        self.assertIn('aria-modal="true"', html)
        self.assertIn("setup-actions.js", html)
        self.assertIn('id="profile"', html)

    def test_download_dirs_include_upskill(self):
        from portal.paths import DOWNLOAD_DIRS

        self.assertIn("upskill", DOWNLOAD_DIRS)

    def test_upskill_result_links_report_from_that_run(self):
        from pathlib import Path
        from types import SimpleNamespace

        from portal import pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = SimpleNamespace(root=root)

            def fake_execute(name, extra, current_state, log):
                (root / "upskill").mkdir(exist_ok=True)
                (root / "upskill" / "report-2026-12-01.md").write_text("x")
                return SimpleNamespace(finalizer=None, text="ok")

            with mock.patch("portal.pipeline._execute", side_effect=fake_execute):
                result = pipeline.run_upskill(state, lambda message: None)
            self.assertEqual(result["report_path"], "upskill/report-2026-12-01.md")

    def test_job_runner_reports_running_then_done(self):
        started = threading.Event()
        release = threading.Event()

        def target(log):
            log("working")
            started.set()
            if not release.wait(5):
                raise RuntimeError("test release timed out")
            log("finished")
            return {"ok": True}

        self.login()
        job_id = self.app.state.jobs.submit("dummy", target)
        self.assertTrue(started.wait(2))
        record = self.client.get(f"/api/jobs/{job_id}").json()
        self.assertEqual(record["status"], "running")
        self.assertIn("working", record["log"])

        release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.client.get(f"/api/jobs/{job_id}").json()
            if record["status"] == "done":
                break
            time.sleep(0.02)

        self.assertEqual(record["status"], "done")
        self.assertEqual(record["result"], {"ok": True})
        self.assertIn("finished", record["log"])
        self.assertIsNotNone(record["started_at"])
        self.assertIsNotNone(record["finished_at"])

    def test_unknown_job_returns_404(self):
        self.login()
        response = self.client.get("/api/jobs/not-a-job")
        self.assertEqual(response.status_code, 404)

    def test_secret_is_stored_in_app_state(self):
        with mock.patch.dict(
            os.environ, {"JOBSEARCH_PORTAL_SECRET": "s3cret"}, clear=False
        ):
            app = create_app(password=TEST_PASSWORD, secret="s3cret")
        self.assertEqual(app.state.secret, "s3cret")

    def test_error_job_records_status_and_log(self):
        def target(log):
            log("about to fail")
            raise ValueError("boom")

        self.login()
        job_id = self.app.state.jobs.submit("failing", target)
        record = None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.client.get(f"/api/jobs/{job_id}").json()
            if record["status"] == "error":
                break
            time.sleep(0.02)
        self.assertEqual(record["status"], "error")
        self.assertIn("ERROR: ValueError: boom", record["log"])
        self.assertEqual(record["result"], {"error": "ValueError: boom"})


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=TEST_PASSWORD,
            secret=TEST_SECRET,
            root=self.root,
            config_path=self.config,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.csrf = csrf_token(self.client)

    def login(self, password=TEST_PASSWORD):
        return post_csrf(
            self.client,
            "/login",
            self.csrf,
            {"password": password},
            follow_redirects=False,
        )

    def test_landing_is_public_and_dashboard_requires_login(self):
        landing = self.client.get("/")
        self.assertEqual(landing.status_code, 200)

        dashboard = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login")

    def test_wrong_password_shows_error_without_session(self):
        response = self.login("wrong-password")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Incorrect password", response.text)

        dashboard = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login")

    def test_correct_password_creates_session(self):
        response = self.login()
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/dashboard")

        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Dashboard", dashboard.text)

    def test_dashboard_omits_redundant_fab_and_navigation_links(self):
        self.assertEqual(self.login().status_code, 303)
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn("<h2>Aksi cepat</h2>", dashboard.text)
        self.assertNotIn('<div class="actions">', dashboard.text)
        self.assertNotIn("data-fab", dashboard.text)
        self.assertNotIn('id="next-action"', dashboard.text)
        self.assertIn('id="overview-kpi"', dashboard.text)
        self.assertNotIn('id="quota-summary"', dashboard.text)
        content_match = re.search(
            r'<div class="content-inner">(.*?)</div>\s*</main>',
            dashboard.text,
            re.S,
        )
        self.assertIsNotNone(content_match)
        content_html = content_match.group(1)
        for href in ("/scrape", "/rank", "/apply", "/outcome", "/report", "/billing", "/integrations"):
            with self.subTest(href=href):
                self.assertNotIn(f'href="{href}', content_html)

        other = self.client.get("/salary")
        self.assertNotIn("data-fab", other.text)

    def test_primary_action_pages_use_fab_submit(self):
        self.assertEqual(self.login().status_code, 303)
        targets = (
            ("/scrape", "/scrape", "Find jobs", "Scraping…"),
            ("/rank", "/rank", "Rank jobs", "Ranking jobs…"),
            (
                "/report",
                "/report",
                "Regenerate report",
                "Regenerating report…",
            ),
            ("/settings", "/setup/run", "Start setup", "Running setup…"),
        )
        for path, action, label, busy in targets:
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertEqual(page.status_code, 200)
                html = page.text
                self.assertIn("data-fab", html)
                self.assertIn('data-fab-toggle aria-expanded="false"', html)
                self.assertIn(f'action="{action}"', html)
                self.assertIn('name="csrf_token"', html)
                self.assertIn(
                    f'class="button button--ghost button--sm fab-action" type="submit" '
                    f'data-busy-label="{busy}" aria-label="{label}"',
                    html,
                )
                self.assertNotIn(
                    f'<button class="button" type="submit" '
                    f'data-busy-label="{busy}"',
                    html,
                )

        settings = self.client.get("/settings").text
        self.assertIn('action="/setup/profile"', settings)
        for path in ("/settings", "/outcome"):
            with self.subTest(save=path):
                page = self.client.get(path).text
                self.assertIn('data-busy-label="Saving…"', page)
                self.assertIn(">Save</button>", page)

        report_dir = self.root / "reports"
        report_dir.mkdir(exist_ok=True)
        (report_dir / "application-dashboard.html").write_text(
            "<html></html>", encoding="utf-8"
        )
        report = self.client.get("/report").text
        self.assertIn('href="/report/view">Open report</a>', report)

    def test_logout_clears_session(self):
        self.assertEqual(self.login().status_code, 303)
        logout = self.client.get("/logout", follow_redirects=False)
        self.assertEqual(logout.status_code, 303)
        self.assertEqual(logout.headers["location"], "/")

        dashboard = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login")

    def test_every_page_renders_when_logged_in(self):
        self.assertEqual(self.login().status_code, 303)
        for path in PAGES:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn("text/html", response.headers["content-type"])

    def test_outcome_submission_updates_tracker_and_dashboard(self):
        tracker.upsert_application(
            self.root,
            {
                "company": "Acme",
                "role": "ML Engineer",
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        )
        self.assertEqual(self.login().status_code, 303)

        response = post_csrf(
            self.client,
            "/outcome",
            self.csrf,
            {
                "company": "Acme",
                "role": "ML Engineer",
                "status": "interview",
                "date": "2026-06-21",
                "notes": "technical interview scheduled",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)

        rows = tracker.load_tracker(self.root)[1]
        self.assertEqual(rows[0]["status"], "interview")
        self.assertIn("technical interview scheduled", rows[0]["notes"])

        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('data-count="active_applications">1<', dashboard.text)
        self.assertIn("1 interview", dashboard.text)
        self.assertIn("Acme", dashboard.text)
        self.assertIn("ML Engineer", dashboard.text)
        report = self.client.get("/report")
        self.assertEqual(report.status_code, 200)
        self.assertIn('data-count="interview">1<', report.text)


if __name__ == "__main__":
    unittest.main()
