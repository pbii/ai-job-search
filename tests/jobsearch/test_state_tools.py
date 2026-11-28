import json
import tempfile
import unittest

from jobsearch import workflow_state
from jobsearch.errors import CriticalToolError

from .helpers import ScriptedProvider, copy_tools, make_agent, make_repo


def job(url="https://example.com/job/"):
    return {
        "title": "Machine Learning Engineer",
        "company": "Acme",
        "url": url,
        "first_seen": "2026-01-01",
        "posted_date": None,
        "deadline": None,
        "employment_type": None,
        "fit": "high",
        "status": "new",
        "portal": "test-portal",
        "source": "websearch",
    }


class StateToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        copy_tools(self.root, "job_key.py", "rank_state.py", "scrape_state.py")
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_make_key_is_stable(self):
        first = workflow_state.make_key(
            self.root, "Acme", "Machine Learning Engineer", "https://example.com/job/"
        )
        second = workflow_state.make_key(
            self.root, "Acme", "Machine Learning Engineer", "https://example.com/job"
        )
        self.assertEqual(first, second)
        self.assertTrue(first)

    def test_same_url_is_stored_once(self):
        first = workflow_state.scrape_store(self.root, self.scratch, [job()])
        second = workflow_state.scrape_store(
            self.root, self.scratch, [job("https://example.com/job")]
        )
        self.assertEqual(len(first["added"]), 1)
        self.assertEqual(second["added"], [])
        self.assertEqual(second["already_seen"], 1)

        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(state["seen"]), 1)
        self.assertIn(first["added"][0], state["seen"])

    def test_agent_exposes_scrape_store_tool(self):
        agent = make_agent(self.root, ScriptedProvider([]))
        output = agent.execute("ScrapeStore", {"results": [job()]})
        self.assertIn('"added"', output)
        self.assertTrue((self.root / "job_scraper" / "seen_jobs.json").exists())

    def test_agent_exposes_score_posting_tool(self):
        agent = make_agent(self.root, ScriptedProvider([]))
        output = agent.execute(
            "ScorePosting",
            {
                "scores": {
                    "technical": 80,
                    "experience": 70,
                    "behavioral": 60,
                    "career": 90,
                },
                "reasons": {
                    "technical": "core",
                    "experience": "domain",
                    "behavioral": "mixed",
                    "career": "growth",
                },
                "location_verdict": "PASS",
                "language_gate": "PASS",
            },
        )
        payload = json.loads(output)
        self.assertEqual(payload["total"], 78)
        self.assertFalse(payload["vetoed"])
        self.assertTrue(payload["shortlisted"])

    def test_agent_exposes_rank_apply_tool(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        key = stored["added"][0]
        agent = make_agent(self.root, ScriptedProvider([]))
        output = agent.execute(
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
        )
        payload = json.loads(output)
        self.assertEqual(payload["score_audit"][key]["total"], 78)
        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["seen"][key]["rank_score"], 78)

    def test_candidates_after_store_returns_nothing(self):
        workflow_state.scrape_store(self.root, self.scratch, [job()])
        result = workflow_state.scrape_candidates(
            self.root, self.scratch, [job("https://example.com/job")]
        )
        self.assertEqual(result["selected"], [])
        self.assertEqual(result["already_seen"], 1)

    def test_rank_candidates_selects_new_jobs(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        result = workflow_state.rank_candidates(self.root)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["selected"][0]["key"], stored["added"][0])

    def test_scrape_history_counts_entries(self):
        workflow_state.scrape_store(self.root, self.scratch, [job()])
        result = workflow_state.scrape_history(
            self.root, "test-portal", "example.com"
        )
        self.assertEqual(result["prior_entries"], 1)

    def test_rank_apply_writes_scores(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        key = stored["added"][0]
        result = workflow_state.rank_apply(
            self.root,
            self.scratch,
            [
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
                    "deadline": None,
                    "strengths": ["strong Python"],
                    "gaps": ["no domain experience"],
                    "language": "en",
                    "guard": "clean",
                }
            ],
        )
        self.assertEqual(len(result["ranked"]), 1)
        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        entry = state["seen"][key]
        self.assertEqual(entry["status"], "ranked")
        self.assertEqual(entry["rank_score"], 78)

    def test_rank_apply_scored_stores_audit(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        key = stored["added"][0]
        profile = {
            "languages": {"English": "C1"},
            "weights": {"technical": 30, "experience": 25, "behavioral": 15, "career": 30},
        }
        result = workflow_state.rank_apply_scored(
            self.root,
            self.scratch,
            [
                {
                    "key": key,
                    "status": "scored",
                    "scores": {
                        "technical": 80,
                        "experience": 70,
                        "behavioral": 60,
                        "career": 90,
                    },
                    "reasons": {
                        "technical": "core stack",
                        "experience": "same domain",
                        "behavioral": "mixed",
                        "career": "good growth",
                    },
                    "location_verdict": "PASS",
                    "language_gate": "PASS",
                    "required_languages": ["English"],
                }
            ],
            profile,
        )
        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        entry = state["seen"][key]
        self.assertEqual(entry["rank_score"], 78)
        self.assertEqual(entry["score_reasons"]["technical"], "core stack")
        self.assertEqual(entry["score_weights"]["technical"], 30.0)
        self.assertFalse(entry["score_vetoed"])
        self.assertTrue(entry["score_shortlisted"])
        self.assertEqual(result["score_audit"][key]["total"], 78)

    def test_rank_apply_scored_vetoes_undeclared_language(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        key = stored["added"][0]
        result = workflow_state.rank_apply_scored(
            self.root,
            self.scratch,
            [
                {
                    "key": key,
                    "status": "scored",
                    "scores": {
                        "technical": 95,
                        "experience": 95,
                        "behavioral": 95,
                        "career": 95,
                    },
                    "location_verdict": "PASS",
                    "language_gate": "PASS",
                    "required_languages": ["Polish"],
                }
            ],
            {"languages": {"English": "C1"}},
        )
        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        entry = state["seen"][key]
        self.assertEqual(entry["rank_score"], 95)
        self.assertTrue(entry["score_vetoed"])
        self.assertFalse(entry["score_shortlisted"])
        self.assertEqual(entry["language_gate"], "FAIL")
        self.assertEqual([row["key"] for row in result["vetoed"]], [key])

    def test_rank_apply_scored_uses_configurable_weights(self):
        stored = workflow_state.scrape_store(self.root, self.scratch, [job()])
        key = stored["added"][0]
        workflow_state.rank_apply_scored(
            self.root,
            self.scratch,
            [
                {
                    "key": key,
                    "status": "scored",
                    "scores": {
                        "technical": 10,
                        "experience": 10,
                        "behavioral": 10,
                        "career": 90,
                    },
                    "location_verdict": "PASS",
                    "language_gate": "PASS",
                }
            ],
            {
                "languages": {"English": "C1"},
                "weights": {
                    "technical": 0,
                    "experience": 0,
                    "behavioral": 0,
                    "career": 100,
                },
            },
        )
        state = json.loads(
            (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["seen"][key]["rank_score"], 90)

    def test_rank_apply_error_is_fatal(self):
        workflow_state.scrape_store(self.root, self.scratch, [job()])
        before = (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        with self.assertRaises(CriticalToolError):
            workflow_state.rank_apply(
                self.root,
                self.scratch,
                [{"key": "missing-key", "status": "scored", "scores": {}}],
            )
        after = (self.root / "job_scraper" / "seen_jobs.json").read_text(encoding="utf-8")
        self.assertEqual(before, after)

    def test_missing_state_script_is_fatal(self):
        (self.root / "tools" / "rank_state.py").unlink()
        with self.assertRaises(CriticalToolError):
            workflow_state.rank_candidates(self.root)


if __name__ == "__main__":
    unittest.main()
