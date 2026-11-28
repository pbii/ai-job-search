import csv
import tempfile
import unittest
from pathlib import Path

from jobsearch import tracker
from jobsearch.errors import CriticalToolError

from .helpers import make_repo


def read_rows(root):
    path = root / "job_search_tracker.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_mapping_table(self):
        cases = [
            ("in_progress", True, "interview"),
            ("in_progress", False, "applied"),
            ("hired", False, "hired"),
            ("offer_declined", False, "offer_declined"),
            ("rejected", False, "rejected"),
            ("no_response", False, "no_response"),
            ("interview_only", False, "no_response"),
        ]
        for status, stages, expected in cases:
            with self.subTest(status=status, stages=stages):
                self.assertEqual(
                    tracker.map_outcome_status(status, stages_ticked=stages),
                    expected,
                )

    def test_application_upsert_is_idempotent(self):
        record = {
            "company": "Acme",
            "role": "ML Engineer",
            "cv_file": "cv/main_acme_ml.tex",
            "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            "fit_rating": 82,
        }
        tracker.upsert_application(self.root, record)
        tracker.upsert_application(self.root, record)
        rows = read_rows(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "drafted")
        self.assertEqual(rows[0]["fit_rating"], "82")

    def test_outcome_upsert_updates_existing_row(self):
        tracker.upsert_application(
            self.root,
            {
                "company": "Acme",
                "role": "ML Engineer",
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        )
        record = {
            "company": "Acme",
            "role": "ML Engineer",
            "status": "rejected",
            "date": "2026-06-20",
            "notes": "rejected - no feedback",
        }
        tracker.upsert_outcome(self.root, record)
        tracker.upsert_outcome(self.root, record)
        rows = read_rows(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "rejected")
        self.assertEqual(rows[0]["date"], "2026-06-20")
        self.assertEqual(rows[0]["notes"].count("rejected - no feedback"), 1)

    def test_outcome_md_validation_and_interview_only_mapping(self):
        path = (
            self.root
            / "documents"
            / "applications"
            / "acme_ml_engineer"
            / "outcome.md"
        )
        path.parent.mkdir(parents=True)
        path.write_text(
            "# Outcome: Acme — ML Engineer\n\n"
            "**Status:** interview_only\n\n"
            "## Interview stages reached\n"
            "- [x] Phone screen (2026-06-01)\n"
            "- [ ] Technical interview\n\n"
            "## Notes\n"
            "Process stalled after the first call.\n",
            encoding="utf-8",
        )
        record = tracker.record_from_outcome_md(path)
        self.assertEqual(record["company"], "Acme")
        self.assertEqual(record["role"], "ML Engineer")
        self.assertEqual(record["source_status"], "interview_only")
        self.assertEqual(record["status"], "no_response")
        self.assertIn("Phone screen", record["notes"])

    def test_outcome_md_requires_company_role_and_status(self):
        path = self.root / "documents" / "applications" / "bad" / "outcome.md"
        path.parent.mkdir(parents=True)
        path.write_text("# Outcome: Acme\n\nNo status here.\n", encoding="utf-8")
        with self.assertRaises(CriticalToolError):
            tracker.record_from_outcome_md(path)


if __name__ == "__main__":
    unittest.main()
