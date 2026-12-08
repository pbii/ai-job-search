import io
import json
import os
import shutil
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

from jobsearch import tracker

from .helpers import (
    COMMAND_PROMPTS,
    REPO_ROOT,
    ScriptedProvider,
    assistant_call,
    copy_tools,
    csrf_token,
    make_repo,
    post_csrf,
)

PASSWORD = "tracking-password"
SECRET = "tracking-secret"
FINAL = {"role": "assistant", "content": "selesai"}


def make_portal_repo(tmp):
    root = make_repo(tmp)
    for command in ("scrape", "rank", "apply", "outcome", "interview"):
        path = root / COMMAND_PROMPTS[command]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Follow the {command} workflow.", encoding="utf-8")
    copy_tools(
        root,
        "scrape_state.py",
        "rank_state.py",
        "job_key.py",
        "posting_guard.py",
        "page_decode.py",
        "html_report.py",
        "report_data.py",
        "verify_pdf.py",
        "verify_layout.py",
    )
    shutil.copy2(REPO_ROOT / "salary_lookup.py", root / "salary_lookup.py")
    config = root / "config.toml"
    config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config


def job_id(location):
    return parse_qs(urlparse(location).query)["job"][0]


def seed_application(root):
    tracker.upsert_application(
        root,
        {
            "company": "Acme",
            "role": "ML Engineer",
            "cv_file": "cv/main_acme_ml.tex",
            "cover_letter_file": "cover_letters/cover_acme_ml.tex",
        },
    )


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalTrackingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, self.config = make_portal_repo(self.tmp.name)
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

    def poll_job(self, job, timeout=8):
        deadline = time.monotonic() + timeout
        record = None
        while time.monotonic() < deadline:
            record = self.client.get(f"/api/jobs/{job}").json()
            if record["status"] in {"done", "error"}:
                return record
            time.sleep(0.02)
        self.fail(f"job {job} tidak selesai: {record}")

    def test_tracking_pages_render_when_logged_in(self):
        for path in ("/interview", "/outcome", "/report", "/salary", "/verify"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)

    def test_outcome_updates_tracker(self):
        seed_application(self.root)
        response = post_csrf(self.client, "/outcome", self.csrf,
            data={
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
        page = self.client.get("/outcome")
        self.assertIn("technical interview scheduled", page.text)

    def test_report_regenerate_and_view(self):
        seed_application(self.root)
        response = post_csrf(self.client, "/report", self.csrf, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/report/view")
        report = self.root / "reports" / "application-dashboard.html"
        self.assertTrue(report.is_file())
        view = self.client.get("/report/view")
        self.assertEqual(view.status_code, 200)
        self.assertIn("<html", view.text.lower())

    def test_salary_page_help_and_missing_data(self):
        page = self.client.get("/salary")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Perusahaan", page.text)
        self.assertNotIn("Cari acuan gaji dari data yang Anda simpan.", page.text)
        self.assertIn("Kota", page.text)
        self.assertNotIn("(opsional)", page.text)
        self.assertNotIn('for="role"', page.text)

        response = post_csrf(self.client, "/salary", self.csrf,
            data={"company": "Acme", "city": "Jakarta"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Data gaji belum ada", response.text)
        self.assertNotIn("convert_salary_excel.py", response.text)

    def test_salary_benchmark_renders(self):
        (self.root / "salary_data.json").write_text(
            json.dumps(
                {
                    "metadata": {"index_baseline": 100, "index_label": "Index"},
                    "companies": [
                        {
                            "company": "Acme",
                            "city": "Jakarta",
                            "categories": {
                                "all_employees": {"count": 10, "index": 105.0}
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        response = post_csrf(self.client, "/salary", self.csrf,
            data={"company": "Acme", "city": "Jakarta"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Acme", response.text)
        self.assertIn("105", response.text)

    def test_verify_existing_upload_and_restrictions(self):
        (self.root / "cv").mkdir(exist_ok=True)
        (self.root / "cv" / "dummy.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

        existing = post_csrf(self.client, "/verify", self.csrf, data={"existing": "cv/dummy.pdf"})
        self.assertEqual(existing.status_code, 200)
        self.assertIn("Hasil verifikasi", existing.text)

        upload = post_csrf(self.client, "/verify", self.csrf,
            files={"upload": ("dummy.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
        )
        self.assertEqual(upload.status_code, 200)
        self.assertIn("Hasil verifikasi", upload.text)

        bad_upload = post_csrf(self.client, "/verify", self.csrf,
            files={"upload": ("bad.exe", b"MZ", "application/octet-stream")},
        )
        self.assertEqual(bad_upload.status_code, 400)

        traversal = post_csrf(self.client, "/verify", self.csrf, data={"existing": "../README.md"})
        self.assertEqual(traversal.status_code, 404)

    def test_interview_job_generates_prep_pack(self):
        seed_application(self.root)
        provider = ScriptedProvider(
            [
                assistant_call(
                    "1",
                    "Write",
                    {
                        "file_path": "documents/applications/acme_ml_engineer/interview_prep_technical.md",
                        "content": "# Prep pack\nTechnical interview questions.",
                    },
                ),
                FINAL,
            ]
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ):
            response = post_csrf(self.client, "/interview", self.csrf,
                data={"application": "0", "stage": "technical"},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            job = job_id(response.headers["location"])
            record = self.poll_job(job)

        self.assertEqual(record["status"], "done", record)
        self.assertIn("Prep pack", record["result"]["prep_text"])
        page = self.client.get(f"/interview?job={job}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Prep pack", page.text)


if __name__ == "__main__":
    unittest.main()
