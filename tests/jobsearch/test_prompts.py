import tempfile
import unittest
from pathlib import Path

from jobsearch.errors import JobSearchError
from jobsearch.prompts import build_prompts, core_system_prompt

from .helpers import make_repo


class PromptTest(unittest.TestCase):
    def test_arguments_are_substituted_and_profile_is_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "setup.md"
            command.parent.mkdir(parents=True)
            command.write_text("Hello $ARGUMENTS", encoding="utf-8")
            system, user = build_prompts(root, "setup", "world", root / "scratch")
            self.assertIn("Hello world", user)
            self.assertIn("Test Candidate", system)
            self.assertIn("Run the /setup command", user)

    def test_missing_arguments_are_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "rank.md"
            command.parent.mkdir(parents=True)
            command.write_text("Rank jobs.", encoding="utf-8")
            _, user = build_prompts(root, "rank", "data science", root / "scratch")
            self.assertIn("Invocation arguments", user)
            self.assertIn("data science", user)

    def test_missing_command_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            with self.assertRaises(JobSearchError):
                build_prompts(root, "setup", "", root / "scratch")

    def test_core_prompt_names_scratchpad(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt = core_system_prompt(root, root / "scratch")
            self.assertIn("Scratchpad", prompt)
            self.assertIn("untrusted", prompt.lower())

    def test_gmail_runtime_binding_overrides_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "gmail-sync.md"
            command.parent.mkdir(parents=True)
            command.write_text("MCP instructions", encoding="utf-8")
            _, user = build_prompts(root, "gmail-sync", "", root / "scratch")
            self.assertIn("GmailLabels", user)
            self.assertIn("Runtime binding", user)

    def test_notion_runtime_binding_overrides_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "notion-sync.md"
            command.parent.mkdir(parents=True)
            command.write_text("MCP instructions", encoding="utf-8")
            _, user = build_prompts(root, "notion-sync", "", root / "scratch")
            self.assertIn("NotionAPI", user)
            self.assertIn("Runtime binding", user)


if __name__ == "__main__":
    unittest.main()
