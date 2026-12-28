import json
import os
import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import saas_db
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

PASSWORD = "admin-secrets-password"
SECRET = "admin-secrets-secret"
LLM_ENV = "OPENAI_API_KEY"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalAdminSecretsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._env_names = (
            "OPENAI_API_KEY",
            "BRAVE_API_KEY",
            "TAVILY_API_KEY",
            "GMAIL_APP_PASSWORD",
            "NOTION_TOKEN",
        )
        self._env_originals = {name: os.environ.get(name) for name in self._env_names}
        self.addCleanup(self._restore_env)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.csrf = csrf_token(self.client)
        response = post_csrf(
            self.client,
            "/login",
            self.csrf,
            {"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)

    def _restore_env(self):
        for name, value in self._env_originals.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _register_dummy_user(self):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {
                "name": "Non Admin",
                "email": "nonadmin@example.test",
                "password": "dummy-password-123",
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        return client, csrf_token(client, "/billing")

    def test_owner_sees_admin_page_and_nav_link(self):
        page = self.client.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Global secrets", page.text)
        self.assertIn("Save secrets", page.text)
        dashboard = self.client.get("/dashboard").text
        self.assertIn('href="/admin"', dashboard)

    def test_non_owner_cannot_access_admin_page(self):
        client, _csrf = self._register_dummy_user()
        page = client.get("/admin")
        self.assertEqual(page.status_code, 404)
        self.assertNotIn("Global secrets", page.text)

    def test_admin_email_allowlist_grants_access_for_verified_email(self):
        client, _csrf = self._register_dummy_user()
        with saas_db._connect(self.root) as conn:
            conn.execute(
                "UPDATE users SET email_verified = 1 WHERE email = ?",
                ("nonadmin@example.test",),
            )
        with mock.patch.dict(
            os.environ,
            {"JOBSEARCH_PORTAL_ADMIN_EMAILS": "nonadmin@example.test"},
            clear=False,
        ):
            page = client.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Global secrets", page.text)

    def test_admin_save_writes_private_file_and_overrides_environment(self):
        with mock.patch.dict(os.environ, {LLM_ENV: "env-key"}, clear=False):
            res = post_csrf(
                self.client,
                "/admin",
                self.csrf,
                {"llm_api_key": "sk-web-1234"},
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 303)
            self.assertEqual(os.environ[LLM_ENV], "sk-web-1234")
            page = self.client.get(res.headers["location"]).text
            self.assertIn("••••1234", page)
            self.assertNotIn("sk-web-1234", page)

        path = self.app.state.admin_secrets_path
        self.assertTrue(path.is_file())
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["llm_api_key"], "sk-web-1234")

    def test_blank_field_keeps_existing_and_clear_removes_it(self):
        post_csrf(self.client, "/admin", self.csrf, {"llm_api_key": "sk-keep-1111"})
        post_csrf(self.client, "/admin", self.csrf, {"llm_api_key": ""})
        stored = json.loads(self.app.state.admin_secrets_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["llm_api_key"], "sk-keep-1111")

        with mock.patch.dict(os.environ, {LLM_ENV: "sk-keep-1111"}, clear=False):
            res = post_csrf(
                self.client,
                "/admin/clear",
                self.csrf,
                {"key": "llm_api_key"},
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 303)
            self.assertNotIn(LLM_ENV, os.environ)
        stored = json.loads(self.app.state.admin_secrets_path.read_text(encoding="utf-8"))
        self.assertNotIn("llm_api_key", stored)

    def test_new_app_loads_saved_secret(self):
        post_csrf(self.client, "/admin", self.csrf, {"llm_api_key": "sk-restart-2222"})
        with mock.patch.dict(os.environ, {LLM_ENV: ""}, clear=False):
            create_app(
                password=PASSWORD,
                secret=SECRET,
                root=self.root,
                config_path=self.config,
                start_scheduler=False,
            )
            self.assertEqual(os.environ[LLM_ENV], "sk-restart-2222")


if __name__ == "__main__":
    unittest.main()
