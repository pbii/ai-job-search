"""Tests for Fase 4.4b: Manual Notion sync, canonical field mapping, read-only & user isolation."""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from jobsearch import tracker
    from portal import approvals, notion_sync, saas_db, tenants
    from portal.adapters import NotionAdapter, NotionProvider
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    tracker = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    notion_sync = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    NotionAdapter = None  # type: ignore[assignment]
    NotionProvider = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "notion-sync-owner-password"
SECRET = "notion-sync-test-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalNotionSyncTest(unittest.TestCase):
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

    def _seed_user_applications(self, uid: str) -> None:
        t_root = tenants.ensure_tenant_workspace(self.root, uid)
        approvals.record_draft(
            t_root,
            company="ExampleTech Alpha",
            role="Backend Engineer",
            url="https://jobs.example.test/alpha-1",
            user_id=uid,
            db_root=self.root,
        )
        approvals.approve_application(
            t_root,
            approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
            user_id=uid,
            db_root=self.root,
        )
        approvals.mark_applied(
            t_root,
            approvals.make_app_id("ExampleTech Alpha", "Backend Engineer"),
            applied_date="2026-12-01",
            user_id=uid,
            db_root=self.root,
        )
        approvals.record_draft(
            t_root,
            company="SampleSoft Beta",
            role="Platform Engineer",
            url="https://jobs.example.test/beta-2",
            user_id=uid,
            db_root=self.root,
        )

    def test_single_canonical_field_mapping(self):
        mapped = notion_sync.map_application_to_notion_row(
            {
                "id": "exampletech-alpha--backend-engineer",
                "company": "  ExampleTech   Alpha ",
                "role": "Backend Engineer",
                "status": "applied",
                "applied_at": "2026-12-01T08:30:00Z",
                "url": "https://jobs.example.test/alpha-1",
            }
        )
        self.assertEqual(
            mapped,
            {
                "external_id": "exampletech-alpha--backend-engineer",
                "company": "ExampleTech Alpha",
                "role": "Backend Engineer",
                "status": "applied",
                "date": "2026-12-01",
                "source": "https://jobs.example.test/alpha-1",
                "read_only": True,
            },
        )

    def test_manual_sync_status_error_and_readonly_behavior(self):
        client_a, uid_a = self._register_and_login(
            "alpha@example.test", "password-alpha-1", "Candidate Alpha"
        )
        self._seed_user_applications(uid_a)

        with (
            mock.patch(
                "socket.create_connection",
                side_effect=AssertionError("No network calls allowed"),
            ),
            mock.patch(
                "urllib.request.urlopen",
                side_effect=AssertionError("No urlopen calls allowed"),
            ),
        ):
            # Sync while disconnected fails cleanly and records error status + timestamp
            csrf_a = csrf_token(client_a, "/settings")
            fail_api = client_a.post(
                "/api/notion/sync",
                json={"database_id": "DUMMY"},
                headers={"X-CSRF-Token": csrf_a},
            )
            self.assertEqual(fail_api.status_code, 400)
            fail_payload = fail_api.json()
            self.assertFalse(fail_payload["ok"])
            self.assertEqual(fail_payload["sync_status"], "error")
            self.assertEqual(fail_payload["synced_count"], 0)
            self.assertIn("belum terhubung", fail_payload["error"])
            self.assertTrue(fail_payload["synced_at"])

            # Connect dummy Notion via UI
            conn_res = post_csrf(
                client_a,
                "/settings/notion/connect",
                csrf_a,
                {"database_id": "DUMMY"},
                follow_redirects=False,
            )
            self.assertEqual(conn_res.status_code, 303)

            # Trigger manual sync from UI button
            csrf_a2 = csrf_token(client_a, "/settings")
            sync_res = post_csrf(
                client_a,
                "/settings/notion/sync",
                csrf_a2,
                {"database_id": "DUMMY"},
                follow_redirects=False,
            )
            self.assertEqual(sync_res.status_code, 303)
            self.assertIn("#notion-connection", sync_res.headers["location"])

            settings_html = client_a.get("/settings").text
            self.assertIn("berhasil", settings_html)
            self.assertIn("ExampleTech Alpha", settings_html)
            self.assertIn("SampleSoft Beta", settings_html)
            self.assertIn("read-only", settings_html)

            rows_res = client_a.get("/api/notion/rows").json()
            self.assertEqual(rows_res["last_sync_status"], "ok")
            self.assertEqual(rows_res["last_sync_count"], 2)
            self.assertEqual(rows_res["last_sync_error"], "")
            self.assertTrue(rows_res["last_sync_at"])
            by_company = {row["company"]: row for row in rows_res["rows"]}
            self.assertEqual(by_company["ExampleTech Alpha"]["role"], "Backend Engineer")
            self.assertEqual(by_company["ExampleTech Alpha"]["status"], "applied")
            self.assertEqual(by_company["ExampleTech Alpha"]["date"], "2026-12-01")
            self.assertEqual(
                by_company["ExampleTech Alpha"]["source"],
                "https://jobs.example.test/alpha-1",
            )
            self.assertTrue(by_company["ExampleTech Alpha"]["read_only"])

            # Read-only guarantee: tampering Notion-side rows MUST NOT alter portal applications or tracker!
            saas_db.set_dummy_notion_rows(
                self.root,
                uid_a,
                [
                    {
                        "external_id": "tampered-id",
                        "company": "Tampered Notion Org",
                        "role": "Injected Role",
                        "status": "hired",
                        "date": "2026-12-05",
                        "source": "notion",
                        "read_only": False,
                    }
                ],
            )
            t_root_a = tenants.tenant_root(self.root, uid_a)
            portal_apps = approvals.list_applications(
                t_root_a, user_id=uid_a, db_root=self.root
            )
            portal_companies = {app["company"] for app in portal_apps}
            self.assertEqual(portal_companies, {"ExampleTech Alpha", "SampleSoft Beta"})
            self.assertNotIn("Tampered Notion Org", portal_companies)
            _, tr_rows = tracker.load_tracker(t_root_a)
            self.assertTrue(all(r.get("company") != "Tampered Notion Org" for r in tr_rows))

            # Re-sync overwrites Notion-side tamper with authoritative portal records
            resync = client_a.post(
                "/api/notion/sync",
                json={"database_id": "DUMMY"},
                headers={"X-CSRF-Token": csrf_token(client_a, "/settings")},
            ).json()
            self.assertTrue(resync["ok"])
            self.assertEqual(
                {r["company"] for r in resync["rows"]},
                {"ExampleTech Alpha", "SampleSoft Beta"},
            )

    def test_swappable_provider_sync_and_error_handling(self):
        client_a, uid_a = self._register_and_login(
            "swap@example.test", "password-swap-1", "Candidate Swap"
        )
        self._seed_user_applications(uid_a)

        pushed: list[dict] = []

        class _RecordingLiveProvider(NotionProvider):
            provider_name = "live-mock"
            is_dummy = False

            def connect(self, *, owner_root, user_id, database_id=None):
                return {"connected": True, "status": "connected", "database_id": database_id or "live-db"}

            def disconnect(self, *, owner_root, user_id):
                return {"connected": False, "status": "disconnected"}

            def status(self, *, owner_root, user_id):
                return {"connected": True, "status": "connected", "is_dummy": False, "database_id": "live-db"}

            def list_databases(self, *, owner_root, user_id):
                return [{"id": "live-db", "title": "Live DB"}]

            def sync_rows(self, *, owner_root, user_id, database_id, rows):
                pushed.extend(rows)
                return {"synced_rows": rows}

        res = notion_sync.sync_applications_to_notion(
            self.root,
            uid_a,
            adapter=NotionAdapter(provider=_RecordingLiveProvider()),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["synced_count"], 2)
        self.assertEqual(len(pushed), 2)

        class _FailingProvider(_RecordingLiveProvider):
            def sync_rows(self, *, owner_root, user_id, database_id, rows):
                raise RuntimeError("Rate limit Notion 429 simulasi")

        err_res = notion_sync.sync_applications_to_notion(
            self.root,
            uid_a,
            adapter=NotionAdapter(provider=_FailingProvider()),
        )
        self.assertFalse(err_res["ok"])
        self.assertEqual(err_res["sync_status"], "error")
        self.assertIn("Rate limit Notion 429 simulasi", err_res["error"])

    def test_multiuser_isolation_of_synced_rows_and_status(self):
        client_a, uid_a = self._register_and_login(
            "user1@example.test", "password-one-11", "Candidate One"
        )
        client_b, uid_b = self._register_and_login(
            "user2@example.test", "password-two-22", "Candidate Two"
        )
        self._seed_user_applications(uid_a)

        t_root_b = tenants.ensure_tenant_workspace(self.root, uid_b)
        approvals.record_draft(
            t_root_b,
            company="AnotherOrg Gamma",
            role="Data Engineer",
            url="https://jobs.example.test/gamma-9",
            user_id=uid_b,
            db_root=self.root,
        )

        # User A connects and syncs
        csrf_a = csrf_token(client_a, "/settings")
        client_a.post(
            "/api/notion/connect",
            json={"database_id": "DUMMY"},
            headers={"X-CSRF-Token": csrf_a},
        )
        res_a = client_a.post(
            "/api/notion/sync",
            json={"database_id": "DUMMY"},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        self.assertEqual(res_a["synced_count"], 2)

        # User B must see zero synced rows and 'never' sync status
        rows_b0 = client_b.get("/api/notion/rows").json()
        self.assertEqual(rows_b0["last_sync_status"], "never")
        self.assertEqual(rows_b0["last_sync_count"], 0)
        self.assertEqual(rows_b0["rows"], [])
        self.assertNotIn("ExampleTech Alpha", client_b.get("/settings").text)

        # User B connects and syncs only User B's application
        csrf_b = csrf_token(client_b, "/settings")
        client_b.post(
            "/api/notion/connect",
            json={"database_id": "DUMMY"},
            headers={"X-CSRF-Token": csrf_b},
        )
        res_b = client_b.post(
            "/api/notion/sync",
            json={"database_id": "DUMMY"},
            headers={"X-CSRF-Token": csrf_b},
        ).json()
        self.assertEqual(res_b["synced_count"], 1)
        self.assertEqual([r["company"] for r in res_b["rows"]], ["AnotherOrg Gamma"])

        # User A's rows remain isolated
        rows_a1 = client_a.get("/api/notion/rows").json()["rows"]
        self.assertEqual(
            {r["company"] for r in rows_a1},
            {"ExampleTech Alpha", "SampleSoft Beta"},
        )
