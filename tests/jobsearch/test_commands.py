import unittest
from pathlib import Path

from jobsearch.commands import AGENT_COMMANDS
from jobsearch.repo import find_root


class CommandMappingTest(unittest.TestCase):
    def test_all_expected_commands_are_registered(self):
        expected = {
            "setup",
            "scrape",
            "rank",
            "apply",
            "reset",
            "interview",
            "outcome",
            "expand",
            "upskill",
            "add-portal",
            "add-template",
            "gmail-sync",
            "notion-sync",
        }
        self.assertEqual(set(AGENT_COMMANDS), expected)

    def test_every_source_file_exists(self):
        root = find_root(Path(__file__).resolve().parents[2])
        for name, spec in AGENT_COMMANDS.items():
            with self.subTest(command=name):
                self.assertTrue(
                    (root / spec.path).exists(),
                    f"{name} menunjuk ke {spec.path} yang tidak ada",
                )


if __name__ == "__main__":
    unittest.main()
