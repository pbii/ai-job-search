import contextlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, gmail_proposals, notifier, saas_db, tenants, tokens
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    gmail_proposals = None  # type: ignore[assignment]
    notifier = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    tokens = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import tracker, workflow_state
from jobsearch.commands import AGENT_COMMANDS

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "owner-password-123"
SITI_EMAIL = "siti.dummy@example.test"
SITI_PASSWORD = "siti-dummy-password-123"
SECRET = "multiuser-test-secret"


def _make_multiuser_repo(tmp: str) -> tuple[Path, Path]:
    root = make_repo(tmp)
    for name, spec in AGENT_COMMANDS.items():
        path = root / spec.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Follow the {name} workflow.", encoding="utf-8")
    profile_dir = root / ".claude" / "skills" / "job-application-assistant"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "01-candidate-profile.md").write_text(
        """---
framework_version: 1.1.1
---
# Candidate Profile
## Identity
- **Name:** Budi Santoso
- **Location:** Jakarta, Indonesia
- **Phone:** +62 812-0000-0000
- **Email:** budi.santoso.test@example.com
### Languages
| Language | Level | Notes |
|---|---|---|
| Indonesian | Native | |
| English | Fluent (C1) | |
## Technical Skills
### Programming & ML
- Java, Python, PostgreSQL, Docker
""",
        encoding="utf-8",
    )
    (root / "CLAUDE.md").write_text(
        """# Job Application Assistant for Budi Santoso
## Candidate Profile
### Identity
- **Name:** Budi Santoso
- **Location:** Jakarta, Indonesia
- **LinkedIn headline:** "Backend Engineer Dummy"
- **Languages:**
  | Language | Level |
  |---|---|
  | Indonesian | Native |
  | English | Fluent (C1) |
""",
        encoding="utf-8",
    )
    config_path = root / "config.toml"
    config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config_path


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalMultiUserIsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = _make_multiuser_repo(self.tmp.name)

        # Seed User #1 (owner) legacy single-user data before startup migration.
        (self.root / "cv").mkdir(parents=True, exist_ok=True)
        (self.root / "cv" / "main_acme_backend.pdf").write_bytes(b"%PDF-1.4\n%owner-cv\n")
        (self.root / "cover_letters").mkdir(parents=True, exist_ok=True)
        (self.root / "cover_letters" / "cover_acme_backend.pdf").write_bytes(b"%PDF-1.4\n%owner-cover\n")

        seen_path = self.root / "job_scraper" / "seen_jobs.json"
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        seen_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "seen": {
                        "acme_backend": {
                            "url": "https://example.test/jobs/acme-backend",
                            "title": "Backend Engineer",
                            "company": "Acme Owner Corp",
                            "location": "Remote",
                            "posted_date": "2026-12-01",
                            "status": "ranked",
                            "rank_score": 88,
                            "rank_verdict": "Strong Fit",
                            "score_shortlisted": True,
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        tracker.upsert_outcome(
            self.root,
            {
                "company": "Acme Owner Corp",
                "role": "Backend Engineer",
                "status": "drafted",
                "date": "2026-12-03",
                "cv_file": "cv/main_acme_backend.pdf",
                "cover_letter_file": "cover_letters/cover_acme_backend.pdf",
                "source": "https://example.test/jobs/acme-backend",
            },
        )
        self.owner_draft = approvals.record_draft(
            self.root,
            company="Acme Owner Corp",
            role="Backend Engineer",
            url="https://example.test/jobs/acme-backend",
            cv_file="cv/main_acme_backend.pdf",
            cover_letter_file="cover_letters/cover_acme_backend.pdf",
            fit_rating=88,
            tailoring_decisions=["Owner backend decision"],
        )
        gmail_proposals._save_store(
            self.root,
            {
                "version": 1,
                "generated_at": "2026-12-03T10:00:00Z",
                "proposals": [
                    {
                        "id": "prop-owner-1",
                        "company": "Acme Owner Corp",
                        "role": "Backend Engineer",
                        "signal": "interview",
                        "stage": "Technical interview",
                        "current_status": "drafted",
                        "proposed_status": "interview",
                        "email_subject": "Owner Interview Invite",
                        "email_sender": "hr@acme.example.test",
                        "email_date": "2026-12-03",
                        "message_id": "msg-owner-1",
                        "summary": "Owner interview invitation",
                        "status": "pending",
                    }
                ],
                "conflicts": [],
                "unmatched": [],
            },
        )
        (self.root / "job_scraper" / "notifications_sent.json").write_text(
            json.dumps({"version": 1, "sent": {"owner-notif-1": "2026-12-03T11:00:00Z"}}),
            encoding="utf-8",
        )
        self.owner_raw_token, self.owner_token_meta = tokens.generate_token(
            self.root, label="Owner Extension"
        )

        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )

    def _new_client(self) -> TestClient:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        return client

    def _login_owner(self, client: TestClient) -> str:
        token = csrf_token(client, "/login")
        res = post_csrf(
            client,
            "/login",
            token,
            {"password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        return token

    def _register_siti(self, client: TestClient) -> tuple[str, str]:
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {
                "name": "Siti Dummy",
                "email": SITI_EMAIL,
                "password": SITI_PASSWORD,
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/profile")
        me = client.get("/api/me").json()
        return me["user"]["id"], csrf_token(client, "/profile")

    def test_owner_migration_preserves_phase2_data_and_registers_empty_new_user(self):
        # Owner logs in and sees migrated Budi Santoso profile + Phase 2 queues.
        owner_client = self._new_client()
        self._login_owner(owner_client)

        owner_me = owner_client.get("/api/me").json()
        self.assertEqual(owner_me["user"]["id"], saas_db.OWNER_USER_ID)
        self.assertEqual(owner_me["profile"]["name"], "Budi Santoso")
        self.assertEqual(owner_me["criteria"]["preset_name"], "Remote ASEAN (junior/mid)")

        dash = owner_client.get("/dashboard").text
        self.assertIn("Acme Owner Corp", dash)
        self.assertIn("Proposal Gmail Sync menunggu: <strong>1</strong>", dash)
        self.assertEqual(len(owner_client.get("/api/applications").json()["applications"]), 1)
        self.assertEqual(owner_client.get("/api/gmail/proposals").json()["pending_count"], 1)
        self.assertEqual(owner_client.get("/api/notifications").json()["count"], 1)
        self.assertEqual(owner_client.get("/api/jobs/scraped").json()["count"], 1)

        # Register User #2 ("Siti Dummy")
        siti_client = self._new_client()
        siti_id, _ = self._register_siti(siti_client)
        self.assertNotEqual(siti_id, saas_db.OWNER_USER_ID)

        # Password is never stored in plaintext in SQLite.
        with contextlib.closing(sqlite3.connect(saas_db.db_path(self.root))) as conn:
            row = conn.execute(
                "SELECT password_hash FROM users WHERE id = ?", (siti_id,)
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn(SITI_PASSWORD, row[0])
        self.assertTrue(row[0].startswith("scrypt$"))

        # Duplicate email registration is rejected cleanly.
        dup_client = self._new_client()
        dup_csrf = csrf_token(dup_client, "/register")
        dup_res = post_csrf(
            dup_client,
            "/register",
            dup_csrf,
            {"name": "Dup", "email": SITI_EMAIL, "password": SITI_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(dup_res.status_code, 400)
        self.assertIn("sudah terdaftar", dup_res.text)

        # Register page must not advertise or apply default criteria presets,
        # and uses the unified Stitch auth card without public nav or social buttons.
        reg_html = self._new_client().get("/register").text
        self.assertNotIn("preset kriteria", reg_html.casefold())
        self.assertNotIn("Remote ASEAN", reg_html)
        self.assertNotIn('class="section-copy"', reg_html)
        self.assertIn("auth-card--stitch", reg_html)
        self.assertIn("auth-logo-box", reg_html)
        self.assertIn("auth-input", reg_html)
        self.assertIn("data-password-toggle", reg_html)
        self.assertIn("Create an account", reg_html)
        self.assertNotIn("topbar-public-nav", reg_html)
        self.assertNotIn("auth-social", reg_html)
        self.assertIn('href="/terms">Terms</a>', reg_html)

        # New user gets an EMPTY profile (no Budi Santoso) AND EMPTY criteria (no preset).
        siti_me = siti_client.get("/api/me").json()
        self.assertEqual(siti_me["profile"]["name"], "")
        self.assertEqual(siti_me["profile"]["email"], "")
        self.assertEqual(siti_me["profile"]["skills"], [])
        self.assertNotIn("Budi Santoso", json.dumps(siti_me["profile"]))

        crit = siti_me["criteria"]
        self.assertEqual(crit["preset_name"], "")
        self.assertEqual(crit["roles"], [])
        self.assertEqual(crit["skills"], [])
        self.assertEqual(crit["locations"], [])
        self.assertFalse(crit["remote_only"])
        self.assertEqual(crit["experience_level"], "")
        self.assertEqual(crit["employment_type"], "")

        # Optional preset on /profile is available as an opt-in choice, NOT pre-selected.
        prof_html = siti_client.get("/profile").text
        self.assertIn('<option value="" selected>', prof_html)
        self.assertIn('value="remote_asean_junior_mid"', prof_html)

        # Skipping preset leaves criteria empty.
        skip_res = post_csrf(
            siti_client,
            "/profile/criteria/preset",
            csrf_token(siti_client, "/profile"),
            {"preset_key": ""},
            follow_redirects=False,
        )
        self.assertEqual(skip_res.status_code, 303)
        after_skip = siti_client.get("/api/criteria").json()
        self.assertEqual(after_skip["preset_name"], "")
        self.assertEqual(after_skip["roles"], [])

        # Explicitly choosing an optional preset applies it cleanly.
        apply_res = post_csrf(
            siti_client,
            "/profile/criteria/preset",
            csrf_token(siti_client, "/profile"),
            {"preset_key": "remote_asean_junior_mid"},
            follow_redirects=False,
        )
        self.assertEqual(apply_res.status_code, 303)
        after_preset = siti_client.get("/api/criteria").json()
        self.assertEqual(after_preset["preset_name"], "Remote ASEAN (junior/mid)")
        self.assertTrue(after_preset["remote_only"])
        self.assertIn("Indonesia", after_preset["locations"])

        # Existing owner account criteria remain untouched.
        self.assertEqual(
            owner_client.get("/api/criteria").json()["preset_name"],
            "Remote ASEAN (junior/mid)",
        )

        # Logout + login with email & password works.
        siti_client.get("/logout", follow_redirects=False)
        self.assertEqual(siti_client.get("/dashboard", follow_redirects=False).status_code, 303)
        login_csrf = csrf_token(siti_client, "/login")
        login_res = post_csrf(
            siti_client,
            "/login",
            login_csrf,
            {"email": SITI_EMAIL, "password": SITI_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(login_res.status_code, 303)
        self.assertEqual(siti_client.get("/api/me").json()["user"]["id"], siti_id)

    def test_cross_user_isolation_across_api_portal_files_and_extension(self):
        owner_client = self._new_client()
        owner_csrf = self._login_owner(owner_client)
        owner_job_id = self.app.state.jobs.submit(
            "scrape", lambda log: {"summary": "owner-job"}, user_id=saas_db.OWNER_USER_ID
        )

        siti_client = self._new_client()
        siti_id, siti_csrf = self._register_siti(siti_client)

        # Siti's dashboard & lists do NOT contain owner's jobs, applications, proposals, or profile.
        siti_dash = siti_client.get("/dashboard").text
        self.assertNotIn("Acme Owner Corp", siti_dash)
        self.assertNotIn("Budi Santoso", siti_dash)
        self.assertIn("Belum ada draf menunggu persetujuan.", siti_dash)
        self.assertNotIn("Buka Rank", siti_dash)
        self.assertNotIn("Buka Apply", siti_dash)
        self.assertNotIn("Proposal Gmail Sync menunggu", siti_dash)

        self.assertEqual(siti_client.get("/api/applications").json()["applications"], [])
        self.assertEqual(siti_client.get("/api/jobs/scraped").json()["jobs"], [])
        self.assertEqual(siti_client.get("/api/gmail/proposals").json()["pending_count"], 0)
        self.assertEqual(siti_client.get("/api/notifications").json()["notifications"], [])

        # Direct API/action reads & mutations of owner's IDs by Siti are rejected (404).
        owner_app_id = self.owner_draft["id"]
        self.assertEqual(siti_client.get(f"/api/applications/{owner_app_id}").status_code, 404)
        self.assertEqual(
            post_csrf(siti_client, f"/apply/{owner_app_id}/approve", siti_csrf).status_code,
            404,
        )
        self.assertEqual(
            post_csrf(siti_client, f"/apply/{owner_app_id}/skip", siti_csrf).status_code,
            404,
        )
        self.assertEqual(
            post_csrf(siti_client, f"/apply/{owner_app_id}/mark-applied", siti_csrf).status_code,
            404,
        )
        self.assertEqual(siti_client.get("/api/jobs/scraped/acme_backend").status_code, 404)
        self.assertEqual(siti_client.get(f"/api/jobs/{owner_job_id}").status_code, 404)
        self.assertEqual(siti_client.get("/api/jobs/latest?name=scrape").status_code, 404)
        self.assertEqual(
            post_csrf(siti_client, "/integrations/gmail/prop-owner-1/approve", siti_csrf).status_code,
            404,
        )
        self.assertEqual(
            post_csrf(siti_client, "/integrations/gmail/prop-owner-1/skip", siti_csrf).status_code,
            404,
        )
        self.assertEqual(
            post_csrf(
                siti_client,
                f"/settings/tokens/{self.owner_token_meta['id']}/revoke",
                siti_csrf,
            ).status_code,
            404,
        )
        # Siti cannot download Owner's CV PDF.
        self.assertEqual(
            siti_client.get("/download?path=cv/main_acme_backend.pdf").status_code,
            404,
        )
        self.assertEqual(
            owner_client.get("/download?path=cv/main_acme_backend.pdf").status_code,
            200,
        )

        # Owner's application status & token remain intact.
        self.assertEqual(
            owner_client.get(f"/api/applications/{owner_app_id}").json()["status"],
            "drafted",
        )
        self.assertIsNotNone(tokens.verify_token(self.root, self.owner_raw_token))

        # Extension token isolation: Siti's token returns only Siti's profile & writes only to Siti's tenant.
        post_csrf(
            siti_client,
            "/settings/tokens",
            siti_csrf,
            {"label": "Siti Chrome"},
            follow_redirects=False,
        )
        # Generate raw token via tokens module scoped to Siti to inspect Bearer endpoint.
        siti_raw_token, _ = tokens.generate_token(
            tenants.tenant_root(self.root, siti_id),
            label="Siti Bearer",
            user_id=siti_id,
            db_root=self.root,
        )
        siti_client.post(
            "/api/profile/me",
            headers={"X-CSRF-Token": siti_csrf},
            json={
                "name": "Siti Dummy",
                "email": SITI_EMAIL,
                "location": "Bandung, Indonesia",
                "skills": ["Python", "FastAPI"],
                "languages": [{"language": "Indonesian", "level": "Native"}],
            },
        )
        ext_profile = siti_client.get(
            "/api/profile",
            headers={"Authorization": f"Bearer {siti_raw_token}"},
        )
        self.assertEqual(ext_profile.status_code, 200)
        self.assertEqual(ext_profile.json()["identity"]["name"], "Siti Dummy")
        self.assertNotIn("Budi Santoso", ext_profile.text)

        sub_res = siti_client.post(
            "/api/extension/submission",
            headers={"Authorization": f"Bearer {siti_raw_token}"},
            json={
                "url": "https://example.test/jobs/siti-1",
                "company": "Siti Target Co",
                "role": "Junior Python Engineer",
            },
        )
        self.assertEqual(sub_res.status_code, 200)
        # Owner's tracker does NOT contain Siti's submission.
        _, owner_rows = tracker.load_tracker(self.root)
        self.assertFalse(any(r.get("company") == "Siti Target Co" for r in owner_rows))
        # Owner's Bearer token returns Budi Santoso, not Siti Dummy.
        owner_ext_profile = owner_client.get(
            "/api/profile",
            headers={"Authorization": f"Bearer {self.owner_raw_token}"},
        )
        self.assertEqual(owner_ext_profile.status_code, 200)
        self.assertEqual(owner_ext_profile.json()["identity"]["name"], "Budi Santoso")

    def test_profile_versioning_and_criteria_update_for_future_scrapes(self):
        siti_client = self._new_client()
        siti_id, siti_csrf = self._register_siti(siti_client)

        # Edit Siti's profile twice -> version increments v1 -> v2 -> v3 and updates tenant Markdown.
        res1 = siti_client.post(
            "/api/profile/me",
            headers={"X-CSRF-Token": siti_csrf},
            json={"name": "Siti Dummy", "skills": ["Python"]},
        )
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.json()["profile"]["version"], 2)

        res2 = siti_client.post(
            "/api/profile/me",
            headers={"X-CSRF-Token": siti_csrf},
            json={
                "name": "Siti Dummy v3",
                "summary": "Backend engineer focused on FastAPI and PostgreSQL",
                "skills": ["Python", "FastAPI", "PostgreSQL"],
                "salary_expectation": "USD 1800/month",
                "location": "Surabaya, Indonesia",
            },
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["profile"]["version"], 3)

        siti_root = tenants.tenant_root(self.root, siti_id)
        self.assertIn("Siti Dummy v3", (siti_root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("FastAPI", (siti_root / ".claude" / "skills" / "job-application-assistant" / "01-candidate-profile.md").read_text(encoding="utf-8"))

        # Check /profile HTML transparency page for Siti Dummy.
        prof_html = siti_client.get("/profile").text
        self.assertIn("Versi v3", prof_html)
        self.assertIn("Siti Dummy v3", prof_html)
        self.assertNotIn("Budi Santoso", prof_html)

        # HTML form submission for criteria & invalid fresh_days guard.
        bad_crit = post_csrf(
            siti_client,
            "/profile/criteria",
            siti_csrf,
            {"experience_level": "invalid-level", "fresh_days": "14"},
            follow_redirects=False,
        )
        self.assertEqual(bad_crit.status_code, 303)
        self.assertIn("error=", bad_crit.headers["location"])

        # Seed a previously scraped job for Siti, then change her criteria -> old job stays unchanged.
        saas_db.upsert_scraped_job(
            self.root,
            siti_id,
            "old_asean_job",
            {
                "url": "https://example.test/jobs/old-asean",
                "title": "Junior Backend",
                "company": "Old ASEAN Co",
                "status": "new",
            },
        )
        crit_res = siti_client.post(
            "/api/criteria",
            headers={"X-CSRF-Token": siti_csrf},
            json={
                "preset_name": "Custom Senior Go",
                "roles": ["Senior Backend Engineer"],
                "skills": ["Go", "Kubernetes"],
                "locations": ["Singapore"],
                "remote_only": False,
                "experience_level": "senior",
                "employment_type": "contract",
                "fresh_days": 7,
            },
        )
        self.assertEqual(crit_res.status_code, 200)
        self.assertEqual(crit_res.json()["criteria"]["experience_level"], "senior")
        self.assertEqual(crit_res.json()["criteria"]["fresh_days"], 7)

        # Stored job from before criteria change is untouched.
        old_job = siti_client.get("/api/jobs/scraped/old_asean_job").json()
        self.assertEqual(old_job["title"], "Junior Backend")

        # Next scrape receives Siti's updated criteria; owner's criteria remain unchanged.
        from portal import pipeline

        captured: list[list[str]] = []

        def fake_execute(name, extra, state, log, **kwargs):
            captured.append(list(extra))
            return mock.MagicMock(exit_code=0, text="ok", finalizer=None, tool_history=[])

        with mock.patch.object(pipeline, "_execute", side_effect=fake_execute):
            ctx = tenants.context_for_user(self.app.state, siti_id)
            pipeline.run_scrape(ctx, lambda m: None)
        self.assertEqual(len(captured), 1)
        self.assertIn("Custom Senior Go", captured[0][0])
        self.assertIn("fresh_days=7", captured[0][0])

        owner_client = self._new_client()
        self._login_owner(owner_client)
        self.assertEqual(
            owner_client.get("/api/criteria").json()["preset_name"],
            "Remote ASEAN (junior/mid)",
        )

    def test_delete_account_removes_all_user_data_and_preserves_other_users(self):
        owner_client = self._new_client()
        self._login_owner(owner_client)

        siti_client = self._new_client()
        siti_id, siti_csrf = self._register_siti(siti_client)
        siti_root = tenants.tenant_root(self.root, siti_id)

        # Populate every tenant table for Siti.
        saas_db.upsert_scraped_job(
            self.root,
            siti_id,
            "siti_job_1",
            {"url": "https://example.test/jobs/siti-1", "title": "Dev", "company": "SitiCo"},
        )
        approvals.record_draft(
            siti_root,
            company="SitiCo",
            role="Dev",
            url="https://example.test/jobs/siti-1",
            cv_file="cv/main_sitico_dev.pdf",
            user_id=siti_id,
            db_root=self.root,
        )
        saas_db.record_notification(
            self.root, siti_id, event_key="siti-notif-1", subject="Siti Draft Ready"
        )
        tokens.generate_token(siti_root, label="Siti Token", user_id=siti_id, db_root=self.root)
        siti_job_id = self.app.state.jobs.submit(
            "scrape", lambda log: {"summary": "siti"}, user_id=siti_id
        )
        self.assertTrue(siti_root.is_dir())

        # Delete Siti's account via API.
        del_res = siti_client.delete(
            "/api/account",
            headers={"X-CSRF-Token": siti_csrf},
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertTrue(del_res.json()["ok"])

        # Session cleared; tenant dir gone; login fails; all DB rows for Siti gone.
        self.assertEqual(siti_client.get("/dashboard", follow_redirects=False).status_code, 303)
        self.assertFalse(siti_root.exists())
        self.assertIsNone(saas_db.get_user(self.root, siti_id))
        self.assertIsNone(self.app.state.jobs.get(siti_job_id))
        self.assertIsNone(
            saas_db.authenticate_user(self.root, email=SITI_EMAIL, password=SITI_PASSWORD)
        )
        with contextlib.closing(sqlite3.connect(saas_db.db_path(self.root))) as conn:
            for table, col in (
                ("users", "id"),
                ("profiles", "user_id"),
                ("search_criteria", "user_id"),
                ("scraped_jobs", "user_id"),
                ("applications", "user_id"),
                ("documents", "user_id"),
                ("notifications", "user_id"),
                ("gmail_proposals", "user_id"),
                ("extension_tokens", "user_id"),
                ("user_settings", "user_id"),
                ("jobs_log", "user_id"),
            ):
                count = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (siti_id,)
                ).fetchone()[0]
                self.assertEqual(count, 0, f"stale rows left in {table}")

        # Owner's account and data remain untouched.
        self.assertEqual(owner_client.get("/api/me").json()["user"]["id"], saas_db.OWNER_USER_ID)
        self.assertEqual(len(owner_client.get("/api/applications").json()["applications"]), 1)
        self.assertEqual(owner_client.get("/api/jobs/scraped").json()["count"], 1)


if __name__ == "__main__":
    unittest.main()
