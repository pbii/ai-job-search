import tempfile
import unittest
from pathlib import Path

from jobsearch import scoring
from jobsearch.scoring import DEFAULT_WEIGHTS, score_posting

from .helpers import make_repo


def profile(languages=None):
    return {"languages": languages or {"English": "C1"}}


def posting(scores, **extra):
    data = {
        "scores": scores,
        "reasons": {
            "technical": "core stack matches",
            "experience": "same domain",
            "behavioral": "mixed signals",
            "career": "grows toward goals",
        },
        "location_verdict": "PASS",
        "language_gate": "PASS",
        "language_note": "",
    }
    data.update(extra)
    return data


SCORES = {"technical": 80, "experience": 70, "behavioral": 60, "career": 90}


class ScoringTest(unittest.TestCase):
    def test_total_matches_manual_weighted_sum(self):
        result = score_posting(profile(), posting(SCORES))
        expected = (80 * 30 + 70 * 25 + 60 * 15 + 90 * 30) / 100
        self.assertEqual(result.total, round(expected))
        self.assertEqual(result.total, 78)
        self.assertEqual(result.verdict, "Strong Fit")
        self.assertEqual(result.weights, DEFAULT_WEIGHTS)
        self.assertFalse(result.vetoed)
        self.assertTrue(result.shortlisted)
        self.assertEqual(result.reasons["technical"], "core stack matches")

    def test_scoring_is_deterministic(self):
        first = score_posting(profile(), posting(SCORES))
        second = score_posting(profile(), posting(SCORES))
        self.assertEqual(first.to_dict(), second.to_dict())

    def test_custom_weights_are_used(self):
        weights = {"technical": 50, "experience": 50, "behavioral": 0, "career": 0}
        result = score_posting(profile(), posting(SCORES), weights=weights)
        self.assertEqual(result.total, 75)
        self.assertEqual(result.weights["technical"], 50.0)

    def test_missing_required_language_vetoes_even_with_high_technical(self):
        result = score_posting(
            profile({"English": "C1"}),
            posting(
                {"technical": 95, "experience": 95, "behavioral": 95, "career": 95},
                required_languages=["Polish"],
                language_gate="PASS",
            ),
        )
        self.assertGreaterEqual(result.scores["technical"], 90)
        self.assertTrue(result.vetoed)
        self.assertFalse(result.shortlisted)
        self.assertEqual(result.language_gate, "FAIL")
        self.assertTrue(any("Polish" in reason for reason in result.veto_reasons))
        self.assertEqual(result.veto_status, "FAIL")

    def test_relocation_veto(self):
        result = score_posting(
            profile(),
            posting(
                {"technical": 95, "experience": 90, "behavioral": 90, "career": 90},
                requires_relocation=True,
            ),
        )
        self.assertTrue(result.vetoed)
        self.assertFalse(result.shortlisted)
        self.assertEqual(result.location_verdict, "FAIL")
        self.assertTrue(any("relocation" in reason for reason in result.veto_reasons))

    def test_language_flag_does_not_veto(self):
        result = score_posting(
            profile({"English": "B2"}),
            posting(
                SCORES,
                language_gate="FLAG",
                language_note="posting asks for fluent English",
                required_languages=["English"],
            ),
        )
        self.assertFalse(result.vetoed)
        self.assertTrue(result.shortlisted)
        self.assertEqual(result.veto_status, "FLAG")
        self.assertTrue(result.flags)

    def test_missing_gate_is_an_error(self):
        data = posting(SCORES)
        del data["language_gate"]
        with self.assertRaises(ValueError):
            score_posting(profile(), data)

    def test_profile_from_repo_reads_languages_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            path = (
                root
                / ".claude"
                / "skills"
                / "job-application-assistant"
                / "01-candidate-profile.md"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "### Languages\n\n"
                "| Language | Level | Notes |\n"
                "|---|---|---|\n"
                "| English | C1 | |\n"
                "| Indonesian | Native | |\n",
                encoding="utf-8",
            )
            parsed = scoring.profile_from_repo(root)
            self.assertEqual(parsed["languages"]["English"], "C1")
            self.assertEqual(parsed["languages"]["Indonesian"], "Native")


if __name__ == "__main__":
    unittest.main()
