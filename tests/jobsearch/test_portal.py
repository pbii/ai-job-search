import os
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

from .helpers import csrf_token, post_csrf

TEST_PASSWORD = "test-password"
TEST_SECRET = "test-secret"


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
        self.assertIn("Copilot pencarian kerja pribadi", body)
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
        self.assertIn("@media", response.text)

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


if __name__ == "__main__":
    unittest.main()
