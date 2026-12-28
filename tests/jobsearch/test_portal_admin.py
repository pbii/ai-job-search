import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import config as config_module
from jobsearch import scoring
from jobsearch.commands import AGENT_COMMANDS
from jobsearch.cli import CommandExecution
from portal import pipeline
from .helpers import ScriptedProvider, assistant_call

from .helpers import csrf_token, post_csrf, make_repo

PASSWORD = "admin-password"
SECRET = "admin-secret"

LANGUAGES = """| Language | Level |
|---|---|
| English | C1 |
| Indonesian | Native |
"""


def make_admin_repo(tmp):
    root = make_repo(tmp)
    for name, spec in AGENT_COMMANDS.items():
        path = root / spec.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Follow the {name} workflow.", encoding="utf-8")
    profile_dir = root / ".claude" / "skills" / "job-application-assistant"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "01-candidate-profile.md").write_text(
        "# Candidate Profile\n\n### Languages\n\n" + LANGUAGES,
        encoding="utf-8",
    )
    (root / "CLAUDE.md").write_text(
        "# Profile\n\n### Identity\n- **Name:** Test Candidate\n\n"
        "### Languages\n\n" + LANGUAGES,
        encoding="utf-8",
    )
    (root / ".agents" / "skills" / "demo-search").mkdir(parents=True, exist_ok=True)
    (root / ".agents" / "skills" / "demo-search" / "SKILL.md").write_text(
        "---\nname: demo-search\ndescription: Demo portal skill\n---\n",
        encoding="utf-8",
    )
    (root / "templates" / "cv" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "templates" / "cv" / "demo" / "TEMPLATE.md").write_text(
        "# Template: demo\n", encoding="utf-8"
    )
    config_path = root / "config.toml"
    config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config_path


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalAdminTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, self.config = make_admin_repo(self.tmp.name)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
        )
        self.client = TestClient(self.app)
        self.csrf = csrf_token(self.client)
        post_csrf(self.client, "/login", self.csrf, {"password": PASSWORD})

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_admin_pages_render_when_logged_in(self):
        for path in (
            "/portals",
            "/templates",
            "/integrations",
            "/settings",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)

        redirect = self.client.get("/setup", follow_redirects=False)
        self.assertEqual(redirect.status_code, 303)
        self.assertEqual(redirect.headers["location"], "/settings#profile")
        self.assertEqual(self.client.get("/setup").status_code, 200)

    def test_profile_edit_roundtrip_and_path_safety(self):
        page = self.client.get("/settings")
        self.assertIn("Test Candidate", page.text)
        self.assertIn("English", page.text)

        content = "# Profile\n\n### Languages\n\n" + LANGUAGES
        crlf_content = content.replace("\n", "\r\n")
        response = post_csrf(self.client, "/setup/profile", self.csrf,
            data={"file": "CLAUDE.md", "content": crlf_content},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["location"].startswith("/settings?"))
        self.assertTrue(response.headers["location"].endswith("#profile"))
        followed = self.client.get(response.headers["location"])
        self.assertEqual(followed.status_code, 200)
        self.assertIn("Profil disimpan: CLAUDE.md", followed.text)
        self.assertIn("English", (self.root / "CLAUDE.md").read_text())
        self.assertIn(
            "English",
            scoring.profile_from_repo(self.root)["languages"],
        )

        before = (self.root / "CLAUDE.md").read_text()
        rejected = post_csrf(self.client, "/setup/profile", self.csrf,
            data={"file": "../README.md", "content": "bad"},
            follow_redirects=True,
        )
        self.assertEqual(rejected.status_code, 404)
        self.assertEqual((self.root / "CLAUDE.md").read_text(), before)

    def test_settings_invalid_keeps_config(self):
        before = self.config.read_bytes()
        response = post_csrf(self.client, "/settings", self.csrf,
            data={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "send_temperature": "ya",
                "send_max_tokens": "true",
                "max_completion_tokens": "",
                "provider": "duckduckgo",
                "fallback_providers": "brave,tavily",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertIn("send_temperature", response.text)
        self.assertIn('id="profile"', response.text)
        self.assertIn('action="/setup/profile"', response.text)

    def test_settings_valid_saves_and_doctor_runs(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JOBSEARCH_BASE_URL", None)
            os.environ.pop("JOBSEARCH_MODEL", None)
            response = post_csrf(self.client, "/settings", self.csrf,
                data={
                    "base_url": "https://example.test/v1",
                    "model": "model-x",
                    "send_temperature": "false",
                    "send_max_tokens": "false",
                    "max_completion_tokens": "4096",
                    "provider": "brave",
                    "fallback_providers": "tavily,duckduckgo",
                },
            )
            self.assertEqual(response.status_code, 200)
            cfg = config_module.load(self.config)
        self.assertEqual(cfg.llm.base_url, "https://example.test/v1")
        self.assertEqual(cfg.llm.model, "model-x")
        self.assertFalse(cfg.llm.send_temperature)
        self.assertFalse(cfg.llm.send_max_tokens)
        self.assertEqual(cfg.llm.max_completion_tokens, 4096)
        self.assertEqual(cfg.search.provider, "brave")
        self.assertEqual(cfg.search.fallback_providers, ["tavily", "duckduckgo"])
        self.assertIn("Settings saved.", response.text)

    def test_settings_doctor_shows_health_summary(self):
        response = self.client.get("/settings")
        self.assertEqual(response.status_code, 200)
        self.assertIn("System check", response.text)
        self.assertIn("configured", response.text)
        self.assertIn("Check output", response.text)
        self.assertNotIn("Tidak ada masalah yang terdeteksi.", response.text)

    def test_settings_doctor_import_failure_shows_attention_state(self):
        with mock.patch(
            "portal.pipeline.importlib.import_module",
            side_effect=ModuleNotFoundError("No module named 'jobsearch'"),
        ):
            response = self.client.get("/settings")
        self.assertEqual(response.status_code, 200)
        self.assertIn("needs attention", response.text)
        self.assertIn("Could not load system configuration.", response.text)
        self.assertNotIn("No module named 'jobsearch'", response.text)
        self.assertNotIn("Traceback", response.text)

    def test_reset_requires_literal_confirmation(self):
        before = (self.root / "CLAUDE.md").read_text()
        response = post_csrf(self.client, "/settings/reset", self.csrf,
            data={"scope": "profile", "confirm": "reset"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual((self.root / "CLAUDE.md").read_text(), before)
        self.assertIn("RESET", response.text)
        self.assertIn('id="profile"', response.text)
        self.assertIn('action="/setup/profile"', response.text)

    def test_reset_with_full_confirmation_runs(self):
        marker = self.root / "documents" / "acme_ml" / "marker.txt"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("personal data", encoding="utf-8")
        provider = ScriptedProvider(
            [
                assistant_call(
                    "1",
                    "Bash",
                    {
                        "command": (
                            "python3 -c \"from pathlib import Path; "
                            "Path('documents/acme_ml/marker.txt').unlink(missing_ok=True)\""
                        )
                    },
                ),
                {"role": "assistant", "content": "reset selesai"},
            ]
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ):
            response = post_csrf(self.client, "/settings/reset", self.csrf,
                data={"scope": "documents", "confirm": "RESET"},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            job = parse_qs(urlparse(response.headers["location"]).query)["job"][0]
            deadline = time.monotonic() + 5
            record = None
            while time.monotonic() < deadline:
                record = self.client.get(f"/api/jobs/{job}").json()
                if record["status"] in {"done", "error"}:
                    break
                time.sleep(0.02)
        self.assertEqual(record["status"], "done", record)
        self.assertFalse(marker.exists())

    def test_interactive_error_message_points_to_terminal(self):
        with mock.patch(
            "portal.pipeline.execute_agent_command",
            return_value=CommandExecution(
                1,
                "ERROR: terminal tidak interaktif. Jalankan secara interaktif.",
                None,
                [],
            ),
        ):
            with self.assertRaises(pipeline.PipelineError) as raised:
                pipeline.run_setup(self.app.state, lambda message: None)
        self.assertIn("terminal", str(raised.exception))

    def test_portals_and_templates_lists_render(self):
        portals = self.client.get("/portals")
        self.assertEqual(portals.status_code, 200)
        self.assertIn("demo-search", portals.text)
        templates = self.client.get("/templates")
        self.assertEqual(templates.status_code, 200)
        self.assertIn("demo", templates.text)

    def test_integrations_hides_secrets(self):
        response = self.client.get("/integrations")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Gmail", response.text)
        self.assertIn("Notion", response.text)
        self.assertNotIn("GMAIL_APP_PASSWORD=", response.text)
        self.assertNotIn("NOTION_TOKEN=", response.text)


if __name__ == "__main__":
    unittest.main()
