"""Tests for saving personal interview preparation notes on the Interview page."""

from __future__ import annotations

import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
    from portal import interview_prep, saas_db
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover - minimal installs
    TestClient = None  # type: ignore[assignment]
    interview_prep = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "notes-owner-password"
SECRET = "notes-test-secret"


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalInterviewNotesTest(unittest.TestCase):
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
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        csrf = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            csrf,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.uid = self.client.get("/api/me").json()["user"]["id"]

    def _seed_prep(self) -> str:
        prep_key = interview_prep.make_prep_key("Tokopedia", "Senior UI Engineer")
        saas_db.upsert_interview_prep(
            self.root,
            self.uid,
            {
                "prep_key": prep_key,
                "company": "Tokopedia",
                "role": "Senior UI Engineer",
                "stage": "technical",
                "questions": {
                    "technical": [
                        {
                            "question": "Bagaimana mengelola token warna?",
                            "reason": "Soroti semantic token.",
                            "has_evidence": True,
                        }
                    ],
                    "behavioral": [],
                    "tough": [],
                },
                "star_stories": [],
                "questions_to_ask": [],
                "company_research": {
                    "summary": "Ringkasan",
                    "projects": "P",
                    "values": "V",
                    "market_position": "M",
                    "team_structure": "T",
                },
            },
        )
        return prep_key

    def test_notes_form_and_autosave_persist_across_prep_regeneration(self):
        prep_key = self._seed_prep()
        page = self.client.get("/interview")
        self.assertEqual(page.status_code, 200)
        self.assertIn('data-interview-note-form', page.text)
        self.assertIn('id="interview-notes"', page.text)
        self.assertIn("Salary expectation", page.text)

        csrf = csrf_token(self.client, "/interview")
        api = self.client.post(
            f"/api/interview/prep/{prep_key}/notes",
            headers={"X-CSRF-Token": csrf},
            json={"notes": "Catatan autosave."},
        )
        self.assertEqual(api.status_code, 200)
        self.assertEqual(api.json()["notes"], "Catatan autosave.")

        form = post_csrf(
            self.client,
            "/interview/notes",
            csrf,
            {"prep_key": prep_key, "notes": "Catatan form."},
            follow_redirects=False,
        )
        self.assertEqual(form.status_code, 303)
        self.assertIn(f"prep={prep_key}", form.headers["location"])

        before = saas_db.get_interview_prep(self.root, self.uid, prep_key)
        self.assertEqual(before["notes"], "Catatan form.")

        saas_db.upsert_interview_prep(self.root, self.uid, before)
        after = saas_db.get_interview_prep(self.root, self.uid, prep_key)
        self.assertEqual(after["notes"], "Catatan form.")

        missing = self.client.post(
            "/api/interview/prep/tidak-ada/notes",
            headers={"X-CSRF-Token": csrf},
            json={"notes": "x"},
        )
        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
