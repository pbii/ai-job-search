import tempfile
import unittest
from pathlib import Path

from jobsearch.security import Decision, SecurityPolicy

from .helpers import make_repo


class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        self.policy = SecurityPolicy(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_allowlisted_bash(self):
        decision, _ = self.policy.check(
            "Bash", {"command": "python3 tools/posting_guard.py --text"}
        )
        self.assertEqual(decision, Decision.ALLOW)

    def test_raw_fetch_bash_is_denied(self):
        for command in (
            "python3 tools/fetch_page.py https://example.com",
            "curl https://example.com",
            "wget https://example.com",
        ):
            with self.subTest(command=command):
                decision, _ = self.policy.check("Bash", {"command": command})
                self.assertEqual(decision, Decision.DENY)

    def test_state_scripts_are_denied(self):
        for command in (
            "python3 tools/scrape_state.py store --results x.json",
            "python3 tools/rank_state.py apply --results x.json",
            "python3 -c \"open('job_scraper/seen_jobs.json','w')\"",
        ):
            with self.subTest(command=command):
                decision, _ = self.policy.check("Bash", {"command": command})
                self.assertEqual(decision, Decision.DENY)

    def test_direct_seen_jobs_write_is_denied(self):
        decision, _ = self.policy.check(
            "Write", {"file_path": "job_scraper/seen_jobs.json"}
        )
        self.assertEqual(decision, Decision.DENY)

    def test_denied_bash(self):
        decision, _ = self.policy.check("Bash", {"command": "rm -rf build"})
        self.assertEqual(decision, Decision.DENY)

    def test_ask_bash(self):
        decision, _ = self.policy.check("Bash", {"command": "git push origin main"})
        self.assertEqual(decision, Decision.ASK)

    def test_unlisted_bash_defaults_to_ask(self):
        decision, _ = self.policy.check("Bash", {"command": "make build"})
        self.assertEqual(decision, Decision.ASK)

    def test_read_env_is_denied(self):
        decision, _ = self.policy.check("Read", {"file_path": ".env"})
        self.assertEqual(decision, Decision.DENY)

    def test_read_normal_file_is_allowed(self):
        decision, _ = self.policy.check("Read", {"file_path": "CLAUDE.md"})
        self.assertEqual(decision, Decision.ALLOW)

    def test_write_outside_repo_is_denied(self):
        decision, _ = self.policy.check("Write", {"file_path": "../outside.txt"})
        self.assertEqual(decision, Decision.DENY)

    def test_write_git_is_denied(self):
        decision, _ = self.policy.check("Write", {"file_path": ".git/config"})
        self.assertEqual(decision, Decision.DENY)

    def test_write_tools_asks(self):
        decision, _ = self.policy.check("Write", {"file_path": "tools/x.py"})
        self.assertEqual(decision, Decision.ASK)

    def test_write_normal_file_is_allowed(self):
        decision, _ = self.policy.check("Write", {"file_path": "cv/main_acme.tex"})
        self.assertEqual(decision, Decision.ALLOW)

    def test_glob_outside_repo_is_denied(self):
        decision, _ = self.policy.check("Glob", {"pattern": "*", "path": "/"})
        self.assertEqual(decision, Decision.DENY)

    def test_missing_settings_defaults_to_ask_for_bash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "CLAUDE.md").write_text("# x", encoding="utf-8")
            (root / ".claude").mkdir()
            policy = SecurityPolicy(root)
            decision, _ = policy.check("Bash", {"command": "ls"})
            self.assertEqual(decision, Decision.ASK)


if __name__ == "__main__":
    unittest.main()
