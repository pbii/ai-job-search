"""Tests for Fase 4.4a: Notion adapter contract, dummy provider, /settings UI & per-user isolation."""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import saas_db
    from portal.adapters import (
        DUMMY_NOTION_DATABASE_ID,
        DUMMY_NOTION_TOKEN,
        DummyNotionProvider,
        NotionAdapter,
        NotionProvider,
        PortalAdapter,
        SyncAdapter,
    )
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    DUMMY_NOTION_DATABASE_ID = "DUMMY"
    DUMMY_NOTION_TOKEN = "DUMMY"
    DummyNotionProvider = None  # type: ignore[assignment]
    NotionAdapter = None  # type: ignore[assignment]
    NotionProvider = None  # type: ignore[assignment]
    PortalAdapter = None  # type: ignore[assignment]
    SyncAdapter = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "notion-owner-password"
SECRET = "notion-test-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalNotionAdapterTest(unittest.TestCase):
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

    def _register_and_login(self, email: str, password: str, name: str) -> tuple[TestClient, str]:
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

    def test_adapter_contract_dummy_lifecycle_and_zero_network_calls(self):
        adapter = NotionAdapter()
        self.assertIsInstance(adapter, PortalAdapter)
        self.assertIsInstance(adapter, SyncAdapter)
        self.assertIsInstance(adapter.provider, DummyNotionProvider)
        self.assertTrue(adapter.provider.is_dummy)

        with (
            mock.patch("socket.create_connection", side_effect=AssertionError("No network calls allowed")),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("No urlopen calls allowed")),
        ):
            initial = adapter.status(owner_root=self.root, user_id=saas_db.OWNER_USER_ID)
            self.assertFalse(initial["connected"])
            self.assertEqual(initial["status_label"], "belum terhubung")
            self.assertTrue(initial["is_dummy"])
            self.assertEqual(initial["token_placeholder"], DUMMY_NOTION_TOKEN)
            self.assertEqual(initial["database_id"], DUMMY_NOTION_DATABASE_ID)
            self.assertEqual(
                adapter.list_databases(owner_root=self.root, user_id=saas_db.OWNER_USER_ID),
                [],
            )

            connected = adapter.connect(owner_root=self.root, user_id=saas_db.OWNER_USER_ID)
            self.assertTrue(connected["connected"])
            self.assertEqual(connected["status"], "connected")
            self.assertEqual(connected["status_label"], "Connected (not configured)")
            self.assertTrue(connected["is_dummy"])
            self.assertEqual(connected["token_placeholder"], "DUMMY")

            dbs = adapter.list_databases(owner_root=self.root, user_id=saas_db.OWNER_USER_ID)
            self.assertGreaterEqual(len(dbs), 2)
            self.assertTrue(all(db.get("is_dummy") is True for db in dbs))

            search_res = adapter.search("Tracker").to_dict()
            self.assertEqual(search_res["meta"]["portal"], "notion")
            self.assertTrue(search_res["meta"]["is_dummy"])
            self.assertEqual(len(search_res["results"]), 1)

            detail_res = adapter.detail(dbs[0]["id"]).to_dict()
            self.assertEqual(detail_res["status"], "ok")
            self.assertEqual(detail_res["id"], dbs[0]["id"])

            disconnected = adapter.disconnect(owner_root=self.root, user_id=saas_db.OWNER_USER_ID)
            self.assertFalse(disconnected["connected"])
            self.assertEqual(disconnected["status"], "disconnected")
            self.assertEqual(disconnected["status_label"], "belum terhubung")
            self.assertEqual(
                adapter.list_databases(owner_root=self.root, user_id=saas_db.OWNER_USER_ID),
                [],
            )

    def test_swappable_provider_contract(self):
        class _CustomProvider(NotionProvider):
            provider_name = "custom-mock"
            is_dummy = False

            def connect(self, *, owner_root, user_id, database_id="custom-db"):
                return {"connected": True, "status": "connected", "status_label": "terhubung", "database_id": database_id}

            def disconnect(self, *, owner_root, user_id):
                return {"connected": False, "status": "disconnected", "status_label": "belum terhubung"}

            def status(self, *, owner_root, user_id):
                return {"connected": False, "status": "disconnected", "status_label": "belum terhubung"}

            def list_databases(self, *, owner_root, user_id):
                return [{"id": "custom-1", "title": "Custom DB"}]

        adapter = NotionAdapter(provider=_CustomProvider())
        self.assertFalse(adapter.provider.is_dummy)
        self.assertEqual(adapter.connect(owner_root=self.root, user_id="u1")["database_id"], "custom-db")
        self.assertEqual(adapter.list_databases(owner_root=self.root, user_id="u1")[0]["id"], "custom-1")

    def test_settings_ui_api_csrf_and_user_isolation(self):
        client_a, uid_a = self._register_and_login("usera@example.test", "password-alpha-1", "User Alpha")
        client_b, uid_b = self._register_and_login("userb@example.test", "password-beta-2", "User Beta")

        with (
            mock.patch("socket.create_connection", side_effect=AssertionError("No network calls allowed")),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("No urlopen calls allowed")),
        ):
            # CSRF checks
            self.assertEqual(client_a.post("/settings/notion/connect").status_code, 403)
            self.assertEqual(client_a.post("/api/notion/connect").status_code, 403)

            # Both users initially see disconnected state without internal dummy labels on /settings
            settings_a0 = client_a.get("/settings").text
            self.assertIn("belum terhubung", settings_a0)
            self.assertIn("Notion integration is not configured yet.", settings_a0)
            self.assertNotIn("Connect Notion (Dummy)", settings_a0)
            self.assertIn('action="/settings/notion/connect"', settings_a0)

            # User A connects via /settings/notion/connect
            csrf_a = csrf_token(client_a, "/settings")
            conn_res = post_csrf(
                client_a,
                "/settings/notion/connect",
                csrf_a,
                {"database_id": "DUMMY"},
                follow_redirects=False,
            )
            self.assertEqual(conn_res.status_code, 303)
            self.assertIn("#notion-connection", conn_res.headers["location"])

            settings_a1 = client_a.get("/settings").text
            self.assertIn("Connected (not configured)", settings_a1)
            self.assertIn('action="/settings/notion/disconnect"', settings_a1)
            self.assertIn("DUMMY-db-applications", settings_a1)

            # API status & database list for User A
            api_status_a = client_a.get("/api/notion/status").json()["connection"]
            self.assertTrue(api_status_a["connected"])
            self.assertEqual(api_status_a["user_id"], uid_a)
            api_dbs_a = client_a.get("/api/notion/databases").json()
            self.assertTrue(api_dbs_a["connected"])
            self.assertTrue(api_dbs_a["is_dummy"])
            self.assertGreaterEqual(len(api_dbs_a["databases"]), 2)

            # Isolation: User B remains completely disconnected and sees zero databases!
            settings_b = client_b.get("/settings").text
            self.assertIn("belum terhubung", settings_b)
            self.assertNotIn("DUMMY-db-applications", settings_b)

            api_status_b = client_b.get("/api/notion/status").json()["connection"]
            self.assertFalse(api_status_b["connected"])
            self.assertEqual(api_status_b["user_id"], uid_b)
            self.assertEqual(client_b.get("/api/notion/databases").json()["databases"], [])

            # Disconnecting User B does not affect User A
            csrf_b = csrf_token(client_b, "/settings")
            self.assertEqual(
                client_b.post("/api/notion/disconnect", headers={"X-CSRF-Token": csrf_b}).status_code,
                200,
            )
            self.assertTrue(client_a.get("/api/notion/status").json()["connection"]["connected"])

            # Now disconnect User A via UI route
            csrf_a2 = csrf_token(client_a, "/settings")
            disc_res = post_csrf(
                client_a,
                "/settings/notion/disconnect",
                csrf_a2,
                {},
                follow_redirects=False,
            )
            self.assertEqual(disc_res.status_code, 303)
            self.assertIn("belum terhubung", client_a.get("/settings").text)
            self.assertFalse(client_a.get("/api/notion/status").json()["connection"]["connected"])
