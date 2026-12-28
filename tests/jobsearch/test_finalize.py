import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from jobsearch import tracker, workflow_state

from .helpers import (
    copy_tools,
    make_command_repo,
    run_cli,
    tool_call,
)

FINAL = {"role": "assistant", "content": "selesai"}


def assistant_call(call_id, name, arguments):
    return {"role": "assistant", "content": "", "tool_calls": [tool_call(call_id, name, arguments)]}


def read_tracker(root):
    path = root / "job_search_tracker.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def scrape_reply(hit, call_id="1"):
    return [
        assistant_call(call_id, "ScrapeCandidates", {"results": [hit]}),
        FINAL,
    ]


class FinalizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.config = self.root / "config.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def test_scrape_finalizer_writes_once_and_is_idempotent(self):
        root, config = make_command_repo(self.root, "scrape")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        hit = {
            "title": "ML Engineer",
            "company": "Acme",
            "url": "https://example.com/jobs/1",
            "date": "2026-06-01",
            "fit": "high",
            "portal": "test",
            "source": "websearch",
        }

        code, out, err, _ = run_cli(root, config, "scrape", scrape_reply(hit))
        self.assertEqual(code, 0, err)
        state = json.loads((root / "job_scraper" / "seen_jobs.json").read_text())
        self.assertEqual(len(state["seen"]), 1)
        self.assertIn("[state] scrape:", out)

        code, out, err, _ = run_cli(root, config, "scrape", scrape_reply(hit, "2"))
        self.assertEqual(code, 0, err)
        state = json.loads((root / "job_scraper" / "seen_jobs.json").read_text())
        self.assertEqual(len(state["seen"]), 1)

    def test_scrape_write_failure_exits_nonzero(self):
        if sys.platform == "win32":
            self.skipTest("Windows chmod does not make directories unwritable")
        if os.geteuid() == 0:
            self.skipTest("root bypasses directory permissions")
        root, config = make_command_repo(self.root, "scrape")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        job_dir = root / "job_scraper"
        job_dir.mkdir()
        os.chmod(job_dir, 0o500)
        try:
            code, out, err, _ = run_cli(
                root,
                config,
                "scrape",
                scrape_reply(
                    {
                        "title": "ML Engineer",
                        "company": "Acme",
                        "url": "https://example.com/jobs/1",
                        "fit": "high",
                        "portal": "test",
                        "source": "websearch",
                    }
                ),
            )
        finally:
            os.chmod(job_dir, 0o700)
        self.assertNotEqual(code, 0)
        self.assertNotIn("selesai", out)
        self.assertIn("state", err.lower())

    def test_outcome_record_updates_tracker(self):
        root, config = make_command_repo(self.root, "outcome")
        tracker.upsert_application(
            root,
            {
                "company": "Acme",
                "role": "ML Engineer",
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        )
        replies = [
            assistant_call(
                "1",
                "RecordOutcome",
                {
                    "company": "Acme",
                    "role": "ML Engineer",
                    "status": "rejected",
                    "date": "2026-06-20",
                    "notes": "rejected - no feedback",
                },
            ),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "outcome", replies)
        self.assertEqual(code, 0, err)
        rows = read_tracker(root)
        self.assertEqual(rows[0]["status"], "rejected")
        self.assertIn("rejected - no feedback", rows[0]["notes"])

    def test_outcome_fallback_snapshot_detects_bash_write(self):
        root, config = make_command_repo(self.root, "outcome")
        tracker.upsert_application(
            root,
            {
                "company": "Acme",
                "role": "ML Engineer",
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        )
        py = "python" if os.name == "nt" else "python3"
        command = (
            f"{py} -c \"from pathlib import Path; "
            "p = Path('documents/applications/acme_ml_engineer/outcome.md'); "
            "p.parent.mkdir(parents=True, exist_ok=True); "
            "p.write_text('# Outcome: Acme - ML Engineer\\n\\n"
            "**Status:** rejected\\n\\n"
            "**Date resolved:** 2026-06-20\\n\\n"
            "## Notes\\nNo feedback.\\n', encoding='utf-8')\""
        )
        replies = [assistant_call("1", "Bash", {"command": command}), FINAL]
        code, out, err, _ = run_cli(root, config, "outcome", replies)
        self.assertEqual(code, 0, err)
        rows = read_tracker(root)
        self.assertEqual(rows[0]["status"], "rejected")
        self.assertIn("No feedback", rows[0]["notes"])

    def test_apply_record_application_writes_tracker(self):
        root, config = make_command_repo(self.root, "apply")
        (root / "cv").mkdir()
        (root / "cover_letters").mkdir()
        (root / "cv" / "main_acme_ml.tex").write_text("cv", encoding="utf-8")
        (root / "cover_letters" / "cover_acme_ml.tex").write_text(
            "cover", encoding="utf-8"
        )
        replies = [
            assistant_call(
                "1",
                "RecordApplication",
                {
                    "decision": "applied",
                    "company": "Acme",
                    "role": "ML Engineer",
                    "cv_file": "cv/main_acme_ml.tex",
                    "cover_letter_file": "cover_letters/cover_acme_ml.tex",
                    "fit_rating": 82,
                    "source": "https://example.com/jobs/1",
                },
            ),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "apply", replies)
        self.assertEqual(code, 0, err)
        rows = read_tracker(root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "drafted")
        self.assertEqual(rows[0]["fit_rating"], "82")

    def test_apply_skipped_not_fit_marks_seen_jobs_not_tracker(self):
        root, config = make_command_repo(self.root, "apply")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        scratch = root / "scratch"
        scratch.mkdir()
        entry = {
            "title": "ML Engineer",
            "company": "Acme",
            "url": "https://example.com/jobs/1",
            "first_seen": "2026-06-01",
            "posted_date": None,
            "deadline": None,
            "employment_type": None,
            "fit": "low",
            "status": "new",
            "portal": "test",
            "source": "websearch",
        }
        stored = workflow_state.scrape_store(root, scratch, [entry])
        key = stored["added"][0]
        replies = [
            assistant_call(
                "1",
                "RecordApplication",
                {
                    "decision": "skipped_not_fit",
                    "company": "Acme",
                    "role": "ML Engineer",
                    "key": key,
                    "url": "https://example.com/jobs/1",
                    "title": "ML Engineer",
                },
            ),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "apply", replies)
        self.assertEqual(code, 0, err)
        state = json.loads((root / "job_scraper" / "seen_jobs.json").read_text())
        self.assertEqual(state["seen"][key]["status"], "skipped")
        self.assertFalse((root / "job_search_tracker.csv").exists())

    def test_apply_without_record_application_fails(self):
        root, config = make_command_repo(self.root, "apply")
        code, out, err, _ = run_cli(root, config, "apply", [FINAL])
        self.assertNotEqual(code, 0)
        self.assertIn("RecordApplication", err)
        self.assertNotIn("selesai", out)

    def test_rank_no_candidates_is_successful_noop(self):
        root, config = make_command_repo(self.root, "rank")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        (root / "job_scraper").mkdir()
        (root / "job_scraper" / "seen_jobs.json").write_text(
            '{"seen": {}}', encoding="utf-8"
        )
        replies = [
            assistant_call("1", "RankCandidates", {"limit": 10}),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "rank", replies)
        self.assertEqual(code, 0, err)
        self.assertIn("0 kandidat", out)

    def test_rank_apply_finalizer_persists_and_verifies_scores(self):
        root, config = make_command_repo(self.root, "rank")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        scratch = root / "scratch"
        scratch.mkdir()
        stored = workflow_state.scrape_store(
            root,
            scratch,
            [
                {
                    "title": "ML Engineer",
                    "company": "Acme",
                    "url": "https://example.com/jobs/1",
                    "first_seen": "2026-06-01",
                    "posted_date": None,
                    "deadline": None,
                    "employment_type": None,
                    "fit": "high",
                    "status": "new",
                    "portal": "test",
                    "source": "websearch",
                }
            ],
        )
        key = stored["added"][0]
        replies = [
            assistant_call(
                "1",
                "RankApply",
                {
                    "results": [
                        {
                            "key": key,
                            "status": "scored",
                            "scores": {
                                "technical": 80,
                                "experience": 70,
                                "behavioral": 60,
                                "career": 90,
                            },
                            "location_verdict": "PASS",
                            "language_gate": "PASS",
                        }
                    ]
                },
            ),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "rank", replies)
        self.assertEqual(code, 0, err)
        state = json.loads((root / "job_scraper" / "seen_jobs.json").read_text())
        self.assertEqual(state["seen"][key]["rank_score"], 78)
        self.assertIn("[state] rank:", out)

    def test_rank_eligible_without_apply_fails(self):
        root, config = make_command_repo(self.root, "rank")
        copy_tools(root, "scrape_state.py", "rank_state.py", "job_key.py")
        scratch = root / "scratch"
        scratch.mkdir()
        workflow_state.scrape_store(
            root,
            scratch,
            [
                {
                    "title": "ML Engineer",
                    "company": "Acme",
                    "url": "https://example.com/jobs/1",
                    "first_seen": "2026-06-01",
                    "posted_date": None,
                    "deadline": None,
                    "employment_type": None,
                    "fit": "high",
                    "status": "new",
                    "portal": "test",
                    "source": "websearch",
                }
            ],
        )
        replies = [
            assistant_call("1", "RankCandidates", {"limit": 10}),
            FINAL,
        ]
        code, out, err, _ = run_cli(root, config, "rank", replies)
        self.assertNotEqual(code, 0)
        self.assertIn("RankApply", err)


if __name__ == "__main__":
    unittest.main()
