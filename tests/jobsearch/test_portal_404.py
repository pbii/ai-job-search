import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover - exercised in minimal installs
    TestClient = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, post_csrf

PASSWORD = "not-found-password"
SECRET = "not-found-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalNotFoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=Path(self.tmp.name),
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def login(self):
        token = csrf_token(self.client)
        response = post_csrf(
            self.client,
            "/login",
            token,
            {"password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)

    def assert_security_headers(self, response):
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
        self.assertIn(
            "default-src 'self'",
            response.headers.get("content-security-policy", ""),
        )

    def assert_not_found_page(self, response):
        self.assertEqual(response.status_code, 404)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("lamarin.ai", response.text)
        self.assertNotIn("Job Search", response.text)
        self.assertIn("Halaman Tidak Ditemukan", response.text)
        self.assertIn(
            "Halaman yang Anda cari mungkin sudah dihapus, namanya diubah, "
            "atau sementara tidak tersedia.",
            response.text,
        )
        self.assertIn('href="/dashboard"', response.text)
        self.assertIn("Kembali ke Dashboard", response.text)
        self.assertNotIn('class="sidebar"', response.text)
        self.assertNotIn('class="topbar"', response.text)
        self.assert_security_headers(response)

    def test_unknown_page_shows_404_without_login(self):
        self.assert_not_found_page(self.client.get("/halaman-tidak-ada"))

    def test_unknown_page_shows_404_when_logged_in(self):
        self.login()
        self.assert_not_found_page(self.client.get("/halaman-tidak-ada"))

    def test_api_job_404_stays_json(self):
        self.login()
        response = self.client.get("/api/jobs/not-a-job")
        self.assertEqual(response.status_code, 404)
        self.assertIn("application/json", response.headers["content-type"])
        self.assertEqual(response.json(), {"detail": "job not found"})


if __name__ == "__main__":
    unittest.main()
