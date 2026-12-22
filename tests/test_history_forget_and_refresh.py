"""Tests for deleting job history and refreshing stale entries on re-import/re-scrape (Prompt 72)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from jobsearch import cli, deterministic, history, ingest, workflow_state
from portal import approvals, saas_db, tenants
from portal.adapters.base import JobDetail, PortalAdapter, SearchHit, SearchResponse
from portal.adapters.registry import run_multi_portal_scrape
from portal.app import create_app

from tests.jobsearch.helpers import csrf_token, make_repo, post_csrf

PASSWORD = "test-owner-password"
SECRET = "test-session-secret-0123456789abcdef"


def _make_html_posting(*, title: str, company: str, url: str, body: str) -> bytes:
    payload = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": title,
        "hiringOrganization": {"@type": "Organization", "name": company},
        "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": "Remote"}},
        "datePosted": "2026-12-12",
        "description": body,
    }
    return (
        f"<!doctype html><html><head>"
        f"<title>{title} - {company}</title>"
        f'<link rel="canonical" href="{url}">'
        f'<script type="application/ld+json">{json.dumps(payload)}</script>'
        f"</head><body><h1>{title}</h1><p>{body}</p></body></html>"
    ).encode("utf-8")


VALID_BODY_V1 = (
    "We need a Backend Engineer to build reliable Python REST services, PostgreSQL "
    "queries, caching pipelines, automated integration suites, and cloud deployments."
)
VALID_BODY_V2 = (
    "Updated full posting: Senior Backend Engineer designing distributed message queues, "
    "PostgreSQL sharding, observability dashboards, and resilient Python APIs."
)


def _setup_workspace(tmp_dir: str) -> tuple[Path, Path]:
    root = make_repo(tmp_dir)
    (root / "job_scraper").mkdir(exist_ok=True)
    (root / "job_scraper" / "seen_jobs.json").write_text(
        json.dumps({"seen": {}}, indent=2), encoding="utf-8"
    )
    (root / "tools").mkdir(exist_ok=True)
    repo_root = Path(__file__).resolve().parents[1]
    for src in (repo_root / "tools").glob("*.py"):
        (root / "tools" / src.name).write_bytes(src.read_bytes())
    (root / ".claude" / "skills" / "job-application-assistant").mkdir(parents=True, exist_ok=True)
    (root / ".claude" / "skills" / "job-application-assistant" / "01-candidate-profile.md").write_text(
        "# Candidate Profile\nName: Bintang Contoh\n", encoding="utf-8"
    )
    cfg = root / "config.toml"
    cfg.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, cfg


class HistoryForgetCliAndDedupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="history-cli-")
        self.addCleanup(self.tmp.cleanup)
        self.root, _ = _setup_workspace(self.tmp.name)

    def test_cli_forget_without_db_deletes_seen_and_archives_and_allows_reimport(self):
        url = "https://careers.example.com/jobs/be-1"
        html_v1 = _make_html_posting(
            title="Backend Engineer",
            company="Example Karya",
            url=url,
            body=VALID_BODY_V1,
        )
        res1 = ingest.ingest_html_bytes(self.root, html_v1)
        self.assertTrue(res1.added)
        raw_path = self.root / res1.raw_capture_path
        self.assertTrue(raw_path.is_file())
        self.assertFalse((self.root / "job_scraper" / "saas.db").exists())

        # Create dummy documents/postings archive as well
        post_archive = self.root / "documents" / "postings" / "be1.txt"
        post_archive.parent.mkdir(parents=True, exist_ok=True)
        post_archive.write_text("archived text", encoding="utf-8")
        doc, seen = workflow_state.load_state(self.root)
        seen[res1.key]["posting_path"] = "documents/postings/be1.txt"
        workflow_state._write_state_atomic(self.root / "job_scraper" / "seen_jobs.json", doc)

        # CLI `jobsearch forget <url>` works cleanly even with NO saas.db present
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), "forget", url])
        self.assertEqual(code, 0)
        self.assertFalse(raw_path.exists())
        self.assertFalse(post_archive.exists())
        _, seen_after = workflow_state.load_state(self.root)
        self.assertEqual(seen_after, {})

        # Re-importing the exact same URL succeeds as a brand new `new` entry with new content
        html_v2 = _make_html_posting(
            title="Backend Engineer",
            company="Example Karya",
            url=url,
            body=VALID_BODY_V2,
        )
        res2 = ingest.ingest_html_bytes(self.root, html_v2)
        self.assertTrue(res2.added)
        self.assertFalse(res2.updated)
        new_capture = json.loads((self.root / res2.raw_capture_path).read_text(encoding="utf-8"))
        self.assertIn("Updated full posting", new_capture["raw_text"])

    def test_reimport_refreshes_unreachable_across_all_three_identity_paths_and_protects_healthy(self):
        # Seed three unreachable/broken entries + one ranked entry + one tracked/applied entry
        stale_capture = self.root / "job_scraper" / "raw_postings" / "by-key-old.json"
        stale_capture.parent.mkdir(parents=True, exist_ok=True)
        stale_capture.write_text(json.dumps({"raw_text": ""}), encoding="utf-8")

        seen_seed = {
            "match_by_url_key": {
                "title": "Old Broken Role",
                "company": "Old Co",
                "url": "https://careers.example.com/jobs/match-url",
                "first_seen": "2026-11-10",
                "status": "unreachable",
                "last_fetch_error": "Cloudflare Just a moment",
                "fetch_attempts": 2,
                "first_unreachable": "2026-11-10T00:00:00Z",
                "fit": None,
            },
            "match_by_pair_key": {
                "title": "Data Platform Engineer",
                "company": "Data Contoh",
                "url": "https://old-host.example.com/expired-link",
                "first_seen": "2026-11-12",
                "status": "unreachable",
                "last_fetch_error": "HTTP 403",
                "fit": None,
            },
            "data-contoh_platform-architect": {
                "title": "Platform Architect",
                "company": "Data Contoh",
                "url": "https://other.example.com/1",
                "first_seen": "2026-11-14",
                "status": "new",
                "raw_capture_path": "job_scraper/raw_postings/by-key-old.json",
                "fit": "medium",
            },
            "healthy_ranked_key": {
                "title": "Ranked Backend",
                "company": "Healthy Corp",
                "url": "https://careers.example.com/jobs/healthy-ranked",
                "first_seen": "2026-11-20",
                "status": "ranked",
                "rank_score": 88,
                "score_shortlisted": True,
                "fit": "high",
            },
        }
        workflow_state._write_state_atomic(
            self.root / "job_scraper" / "seen_jobs.json", {"seen": seen_seed}
        )
        (self.root / "job_search_tracker.csv").write_text(
            "date,company,role,status\n2026-12-01,Tracked Corp,Staff Engineer,applied\n",
            encoding="utf-8",
        )

        # 1) Match by URL (even with different title/company) -> updates match_by_url_key
        res_url = ingest.ingest_html_bytes(
            self.root,
            _make_html_posting(
                title="Fresh Engineer Title",
                company="Fresh Name",
                url="https://careers.example.com/jobs/match-url",
                body=VALID_BODY_V2,
            ),
        )
        self.assertTrue(res_url.updated)
        self.assertFalse(res_url.added)
        self.assertEqual(res_url.key, "match_by_url_key")
        _, seen_after = workflow_state.load_state(self.root)
        updated_url_entry = seen_after["match_by_url_key"]
        self.assertEqual(updated_url_entry["status"], "new")
        self.assertEqual(updated_url_entry["first_seen"], "2026-11-10")
        self.assertNotIn("last_fetch_error", updated_url_entry)
        self.assertNotIn("fetch_attempts", updated_url_entry)
        self.assertEqual(updated_url_entry["title"], "Fresh Engineer Title")

        # 2) Match by company+title pair (different URL) -> updates match_by_pair_key
        res_pair = ingest.ingest_html_bytes(
            self.root,
            _make_html_posting(
                title="Data Platform Engineer",
                company="Data Contoh",
                url="https://new-host.example.com/jobs/999",
                body=VALID_BODY_V2,
            ),
        )
        self.assertTrue(res_pair.updated)
        self.assertEqual(res_pair.key, "match_by_pair_key")
        _, seen_after2 = workflow_state.load_state(self.root)
        self.assertEqual(seen_after2["match_by_pair_key"]["status"], "new")
        self.assertEqual(seen_after2["match_by_pair_key"]["first_seen"], "2026-11-12")
        self.assertEqual(
            seen_after2["match_by_pair_key"]["url"],
            "https://new-host.example.com/jobs/999",
        )
        self.assertNotIn("last_fetch_error", seen_after2["match_by_pair_key"])

        # 3) Match by canonical key with empty raw capture -> refreshes
        res_key = ingest.ingest_html_bytes(
            self.root,
            _make_html_posting(
                title="Platform Architect",
                company="Data Contoh",
                url="https://canonical-refresh.example.com/arch",
                body=VALID_BODY_V2,
            ),
        )
        self.assertTrue(res_key.updated)
        self.assertEqual(res_key.key, "data-contoh_platform-architect")

        # 4) Healthy ranked entry is NOT overwritten
        res_healthy = ingest.ingest_html_bytes(
            self.root,
            _make_html_posting(
                title="Ranked Backend",
                company="Healthy Corp",
                url="https://careers.example.com/jobs/healthy-ranked",
                body=VALID_BODY_V2,
            ),
        )
        self.assertFalse(res_healthy.added)
        self.assertFalse(res_healthy.updated)
        self.assertEqual(res_healthy.already_seen, 1)
        _, seen_after3 = workflow_state.load_state(self.root)
        self.assertEqual(seen_after3["healthy_ranked_key"]["status"], "ranked")
        self.assertEqual(seen_after3["healthy_ranked_key"]["rank_score"], 88)

        # 5) Tracked/applied entry is skipped cleanly (already_applied)
        res_tracked = ingest.ingest_html_bytes(
            self.root,
            _make_html_posting(
                title="Staff Engineer",
                company="Tracked Corp",
                url="https://careers.example.com/jobs/tracked",
                body=VALID_BODY_V2,
            ),
        )
        self.assertFalse(res_tracked.added)
        self.assertFalse(res_tracked.updated)
        self.assertEqual(res_tracked.already_applied, 1)

    def test_scrape_adapter_refresh_replaces_unreachable_preserves_first_seen_and_skips_ranked(self):
        class FakeAdapter(PortalAdapter):
            name = "fake_board"
            display_name = "Fake Board"
            adapter_tier = 1
            enabled = True

            def search(self, query, *, location="", jobage_days=14, page=1, limit=20):
                return SearchResponse(
                    meta={"status": "ok", "count": 2},
                    results=[
                        SearchHit(
                            id="1",
                            portal="fake_board",
                            source="api",
                            title="Cloud Engineer",
                            company="Awan Karya",
                            url="https://fake.example.com/jobs/cloud-1",
                            location="Remote",
                            date="2026-12-12",
                        ),
                        SearchHit(
                            id="2",
                            portal="fake_board",
                            source="api",
                            title="Ranked Role",
                            company="Healthy Co",
                            url="https://fake.example.com/jobs/healthy-1",
                            location="Remote",
                            date="2026-12-12",
                        ),
                    ],
                )

            def detail(self, url, *, query=""):
                return JobDetail(
                    id="1",
                    portal="fake_board",
                    source="api",
                    title="Cloud Engineer",
                    company="Awan Karya",
                    url=url,
                    canonical_url=url,
                    location="Remote",
                    date="2026-12-12",
                    employment_type="full_time",
                    description_text=VALID_BODY_V2,
                    raw_text=VALID_BODY_V2,
                    status="ok",
                )

        workflow_state._write_state_atomic(
            self.root / "job_scraper" / "seen_jobs.json",
            {
                "seen": {
                    "awan-karya_cloud-engineer": {
                        "title": "Cloud Engineer",
                        "company": "Awan Karya",
                        "url": "https://fake.example.com/jobs/cloud-1",
                        "first_seen": "2026-11-01",
                        "status": "unreachable",
                        "last_fetch_error": "timeout",
                        "fit": None,
                    },
                    "healthy-co_ranked-role": {
                        "title": "Ranked Role",
                        "company": "Healthy Co",
                        "url": "https://fake.example.com/jobs/healthy-1",
                        "first_seen": "2026-11-05",
                        "status": "ranked",
                        "rank_score": 82,
                        "fit": "high",
                    },
                }
            },
        )
        report = run_multi_portal_scrape(
            self.root,
            saas_db.OWNER_USER_ID,
            owner_root=self.root,
            adapters=[FakeAdapter()],
            now=datetime(2026, 12, 18, tzinfo=timezone.utc),
        )
        self.assertIn("awan-karya_cloud-engineer", report["updated"])
        self.assertEqual(report["dedup_stats"]["already_seen"], 1)
        _, seen_after = workflow_state.load_state(self.root)
        self.assertEqual(seen_after["awan-karya_cloud-engineer"]["status"], "new")
        self.assertEqual(seen_after["awan-karya_cloud-engineer"]["first_seen"], "2026-11-01")
        self.assertNotIn("last_fetch_error", seen_after["awan-karya_cloud-engineer"])
        self.assertEqual(seen_after["healthy-co_ranked-role"]["rank_score"], 82)


class PortalHistoryForgetIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="history-portal-")
        self.root, self.config_path = _setup_workspace(self.tmp.name)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "JOBSEARCH_PORTAL_PASSWORD": PASSWORD,
                "JOBSEARCH_PORTAL_SECRET": SECRET,
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config_path,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.app.state.jobs.shutdown(timeout=2.0)
        self.tmp.cleanup()

    def _login_owner(self, client: TestClient) -> str:
        token = csrf_token(client, "/login")
        res = post_csrf(
            client,
            "/login",
            token,
            {"email": "", "password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        return csrf_token(client, "/scrape")

    def _register_user(self, client: TestClient, *, name: str, email: str) -> tuple[str, str]:
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {"name": name, "email": email, "password": "user-password-123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        return uid, csrf_token(client, "/scrape")

    def test_delete_single_tracked_job_keeps_tracker_and_draft_and_logs_activity(self):
        csrf = self._login_owner(self.client)
        url = "https://careers.example.com/jobs/tracked-delete"
        ing = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": csrf},
            files={
                "html_file": (
                    "j.html",
                    _make_html_posting(
                        title="Staff Engineer",
                        company="Contoh Karya",
                        url=url,
                        body=VALID_BODY_V1,
                    ),
                    "text/html",
                )
            },
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)
        _, seen = workflow_state.load_state(self.root)
        key = next(iter(seen.keys()))

        # Record draft + tracker entry connected to this posting
        draft = approvals.record_draft(
            self.root,
            company="Contoh Karya",
            role="Staff Engineer",
            url=url,
            cv_file="cv/main_contoh.tex",
            cover_letter_file="cover_letters/cover_contoh.tex",
            fit_rating=85,
            user_id=saas_db.OWNER_USER_ID,
            db_root=self.root,
        )
        tracker_csv = self.root / "job_search_tracker.csv"
        tracker_csv.write_text(
            "date,company,role,status\n2026-12-18,Contoh Karya,Staff Engineer,drafted\n",
            encoding="utf-8",
        )
        draft_file = self.root / "documents" / "applications" / "contoh-staff" / "cv.pdf"
        draft_file.parent.mkdir(parents=True, exist_ok=True)
        draft_file.write_bytes(b"%PDF-1.4\ndummy\n")

        # Scrape page shows confirmation mentioning title, company, irreversible warning, and tracker protection
        scrape_html = self.client.get("/scrape").text
        self.assertIn("Delete history", scrape_html)
        self.assertIn("Staff Engineer", scrape_html)
        self.assertIn("Contoh Karya", scrape_html)
        self.assertIn("cannot be undone", scrape_html.lower())
        self.assertIn("tracker", scrape_html.lower())

        # Delete from scrape history
        del_res = post_csrf(
            self.client,
            f"/scrape/jobs/{key}/delete",
            csrf,
            follow_redirects=False,
        )
        self.assertEqual(del_res.status_code, 303)

        # Removed from seen_jobs, raw_postings, and DB scraped_jobs mirror
        _, seen_after = workflow_state.load_state(self.root)
        self.assertEqual(seen_after, {})
        self.assertIsNone(saas_db.get_scraped_job(self.root, saas_db.OWNER_USER_ID, key))
        self.assertEqual(list((self.root / "job_scraper" / "raw_postings").glob("*.json")), [])

        # Tracker CSV, approvals draft, and draft documents remain completely intact!
        self.assertIn("Contoh Karya,Staff Engineer", tracker_csv.read_text(encoding="utf-8"))
        self.assertEqual(len(approvals.list_applications(self.root, user_id=saas_db.OWNER_USER_ID, db_root=self.root)), 1)
        self.assertEqual(approvals.list_applications(self.root, user_id=saas_db.OWNER_USER_ID, db_root=self.root)[0]["id"], draft["id"])
        self.assertTrue(draft_file.is_file())

        # Deletion was recorded as an activity
        acts = self.client.get("/api/activities?kind=forget_job").json()["activities"]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["job_key"], key)
        self.assertTrue(acts[0]["result"]["tracker_protected"])

    def test_reimport_unreachable_via_portal_updates_entry_and_shows_updated_message(self):
        csrf = self._login_owner(self.client)
        url = "https://careers.example.com/jobs/cf-retry"
        doc = {
            "seen": {
                "awal_backend-engineer": {
                    "title": "Backend Engineer",
                    "company": "Awal Tech",
                    "url": url,
                    "first_seen": "2026-12-01",
                    "status": "unreachable",
                    "last_fetch_error": "Cloudflare challenge",
                    "fetch_attempts": 1,
                    "fit": None,
                }
            }
        }
        workflow_state._write_state_atomic(self.root / "job_scraper" / "seen_jobs.json", doc)

        res = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": csrf},
            files={
                "html_file": (
                    "fixed.html",
                    _make_html_posting(
                        title="Backend Engineer",
                        company="Awal Tech",
                        url=url,
                        body=VALID_BODY_V2,
                    ),
                    "text/html",
                )
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.assertIn("updated", res.headers["location"].lower())

        _, seen_after = workflow_state.load_state(self.root)
        entry = seen_after["awal_backend-engineer"]
        self.assertEqual(entry["status"], "new")
        self.assertEqual(entry["first_seen"], "2026-12-01")
        self.assertNotIn("last_fetch_error", entry)

    def test_clear_all_and_tenant_isolation(self):
        c1 = TestClient(self.app)
        c2 = TestClient(self.app)
        self.addCleanup(c1.close)
        self.addCleanup(c2.close)

        u1, csrf1 = self._register_user(c1, name="User One", email="u1@example.com")
        u2, csrf2 = self._register_user(c2, name="User Two", email="u2@example.com")
        t1 = tenants.tenant_root(self.root, u1)
        t2 = tenants.tenant_root(self.root, u2)
        for tr in (t1, t2):
            (tr / "tools").mkdir(parents=True, exist_ok=True)
            for src in (self.root / "tools").glob("*.py"):
                (tr / "tools" / src.name).write_bytes(src.read_bytes())

        html1 = _make_html_posting(
            title="Role One", company="Corp One", url="https://example.com/1", body=VALID_BODY_V1
        )
        html2 = _make_html_posting(
            title="Role Two", company="Corp Two", url="https://example.com/2", body=VALID_BODY_V2
        )
        self.assertEqual(
            c1.post("/scrape/ingest-html", data={"csrf_token": csrf1}, files={"html_file": ("1.html", html1, "text/html")}, follow_redirects=False).status_code,
            303,
        )
        self.assertEqual(
            c2.post("/scrape/ingest-html", data={"csrf_token": csrf2}, files={"html_file": ("2.html", html2, "text/html")}, follow_redirects=False).status_code,
            303,
        )

        # User 2 CANNOT delete User 1's entry
        u1_key = next(iter(workflow_state.load_state(t1)[1].keys()))
        cross_del = post_csrf(c2, f"/scrape/jobs/{u1_key}/delete", csrf2, follow_redirects=False)
        self.assertEqual(cross_del.status_code, 303)
        self.assertIn("history_error=", cross_del.headers["location"])
        self.assertEqual(len(workflow_state.load_state(t1)[1]), 1)

        # Wrong two-step confirmation for bulk clear is rejected cleanly
        bad_clear = post_csrf(
            c1, "/scrape/history/clear", csrf1, {"confirm_text": "SALAH"}, follow_redirects=False
        )
        self.assertEqual(bad_clear.status_code, 303)
        self.assertIn("history_error=", bad_clear.headers["location"])
        self.assertEqual(len(workflow_state.load_state(t1)[1]), 1)

        # Valid bulk clear deletes ONLY User 1's history, leaving User 2's history untouched
        ok_clear = post_csrf(
            c1, "/scrape/history/clear", csrf1, {"confirm_text": "DELETE"}, follow_redirects=False
        )
        self.assertEqual(ok_clear.status_code, 303)
        self.assertEqual(workflow_state.load_state(t1)[1], {})
        self.assertEqual(saas_db.list_scraped_jobs(self.root, u1), [])
        self.assertEqual(len(workflow_state.load_state(t2)[1]), 1)
        self.assertEqual(len(saas_db.list_scraped_jobs(self.root, u2)), 1)


if __name__ == "__main__":
    unittest.main()
