import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import cli
from portal import secret, server

from .helpers import REPO_ROOT


class PortalSettingsTest(unittest.TestCase):
    def test_resolve_settings_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            host, port = server.resolve_settings()
        self.assertEqual(host, "127.0.0.1")
        self.assertEqual(port, 8000)

    def test_resolve_settings_env_and_override(self):
        with mock.patch.dict(
            os.environ,
            {"JOBSEARCH_PORTAL_HOST": "0.0.0.0", "JOBSEARCH_PORTAL_PORT": "9123"},
            clear=False,
        ):
            self.assertEqual(server.resolve_settings(), ("0.0.0.0", 9123))
            self.assertEqual(
                server.resolve_settings(host="127.0.0.1", port=8765),
                ("127.0.0.1", 8765),
            )

    def test_invalid_port_is_a_clear_error(self):
        for value in (0, 70000, "not-a-port"):
            with self.subTest(value=value):
                with self.assertRaises(server.PortalError):
                    server.resolve_settings(port=value)

    def test_missing_dependencies_message(self):
        with mock.patch.object(server, "missing_dependencies", return_value=["fastapi"]):
            with self.assertRaises(server.PortalDependencyError) as raised:
                server.serve(host="127.0.0.1", port=8000)
        self.assertIn("pip install -r portal/requirements.txt", str(raised.exception))

    def test_public_bind_warning(self):
        for host in ("0.0.0.0", "::", "*", "[::]"):
            with self.subTest(host=host):
                warning = server.public_bind_warning(host)
                self.assertIsNotNone(warning)
                self.assertIn("terbuka ke jaringan", warning)
                self.assertIn("reverse proxy + TLS", warning)
        for host in ("127.0.0.1", "localhost"):
            with self.subTest(host=host):
                self.assertIsNone(server.public_bind_warning(host))

    def test_serve_prints_warning_for_public_bind(self):
        err = io.StringIO()
        with mock.patch.object(
            server,
            "require_dependencies",
            side_effect=server.PortalDependencyError("stop"),
        ), contextlib.redirect_stderr(err):
            with self.assertRaises(server.PortalDependencyError):
                server.serve(host="0.0.0.0", port=8000)
        self.assertIn("PERINGATAN", err.getvalue())
        self.assertIn("reverse proxy + TLS", err.getvalue())

    def test_portal_cli_missing_dependency_is_friendly(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(
            server,
            "serve",
            side_effect=server.PortalDependencyError(
                "Dependency portal belum terpasang. Jalankan: "
                "python -m pip install -r portal/requirements.txt"
            ),
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["portal"])
        self.assertEqual(code, 1)
        self.assertIn("pip install -r portal/requirements.txt", err.getvalue())
        self.assertNotIn("ImportError", err.getvalue())

    def test_python_m_portal_help_works_without_dependencies(self):
        result = subprocess.run(
            [sys.executable, "-m", "portal", "--help"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("python -m portal", result.stdout)

    def test_jobsearch_portal_help_works_without_dependencies(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["portal", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("jobsearch portal", out.getvalue())


class PortalSecretTest(unittest.TestCase):
    def test_env_secret_wins_without_creating_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "portal_secret"
            value = secret.resolve_secret(
                path=path, env={"JOBSEARCH_PORTAL_SECRET": "env-secret"}
            )
            self.assertEqual(value, "env-secret")
            self.assertFalse(path.exists())

    def test_empty_env_creates_file_once_with_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "portal_secret"
            value = secret.resolve_secret(
                path=path, env={"JOBSEARCH_PORTAL_SECRET": "  "}
            )
            self.assertTrue(value)
            self.assertTrue(path.is_file())
            if sys.platform != "win32":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                secret.resolve_secret(path=path, env={"JOBSEARCH_PORTAL_SECRET": ""}),
                value,
            )

    def test_existing_file_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "portal_secret"
            path.write_text("file-secret\n", encoding="utf-8")
            self.assertEqual(
                secret.resolve_secret(path=path, env={}),
                "file-secret",
            )

    def test_empty_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "portal_secret"
            path.write_text("   \n", encoding="utf-8")
            with self.assertRaises(secret.PortalSecretError):
                secret.resolve_secret(path=path, env={})


if __name__ == "__main__":
    unittest.main()
