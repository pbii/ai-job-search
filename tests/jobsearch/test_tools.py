import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch.agent_tools import bash, files, interaction, web

from .helpers import ScriptedProvider, make_agent, make_repo


class FileToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        self.agent = make_agent(self.root, ScriptedProvider([]))

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_read_edit(self):
        files.write(self.agent, {"file_path": "notes/a.txt", "content": "hello world"})
        self.assertTrue((self.root / "notes/a.txt").exists())
        read = files.read(self.agent, {"file_path": "notes/a.txt"})
        self.assertIn("hello world", read)
        result = files.edit(
            self.agent,
            {"file_path": "notes/a.txt", "old_string": "world", "new_string": "there"},
        )
        self.assertIn("Edited", result)
        self.assertEqual((self.root / "notes/a.txt").read_text(encoding="utf-8"), "hello there")

    def test_edit_ambiguous_fails(self):
        files.write(self.agent, {"file_path": "a.txt", "content": "x x"})
        result = files.edit(
            self.agent, {"file_path": "a.txt", "old_string": "x", "new_string": "y"}
        )
        self.assertIn("muncul 2 kali", result)

    def test_glob_and_grep(self):
        files.write(self.agent, {"file_path": "a.md", "content": "alpha"})
        files.write(self.agent, {"file_path": "b.txt", "content": "beta"})
        globbed = files.glob(self.agent, {"pattern": "*.md"})
        self.assertIn("a.md", globbed)
        self.assertNotIn("b.txt", globbed)
        hits = files.grep(self.agent, {"pattern": "alpha", "include": "*.md"})
        self.assertIn("a.md:1: alpha", hits)

    def test_bash_runs_only_with_approval(self):
        agent = make_agent(self.root, ScriptedProvider([]), auto_approve=True)
        result = agent.execute("Bash", {"command": "printf hi"})
        self.assertIn("exit_code: 0", result)
        self.assertIn("hi", result)

    def test_bash_denied_by_policy(self):
        result = self.agent.execute("Bash", {"command": "rm -rf build"})
        self.assertIn("ditolak", result)


class WebToolsTest(unittest.TestCase):
    def test_duckduckgo_parser(self):
        page = """
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fjob">Example Job</a>
        <a class="result__snippet">A great role</a>
        """
        response = mock.MagicMock()
        response.read.return_value = page.encode("utf-8")
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with mock.patch("jobsearch.agent_tools.web.urlopen", return_value=response):
            results = web._duckduckgo("engineer", 5)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Example Job")
        self.assertEqual(results[0]["url"], "https://example.com/job")
        self.assertEqual(results[0]["snippet"], "A great role")

    def test_search_empty_query_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            agent = make_agent(root, ScriptedProvider([]))
            with self.assertRaises(ValueError):
                web.search(agent, {"query": ""})


class InteractionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_frontmatter_parse(self):
        meta, body = interaction._frontmatter(
            "---\nname: x\ntools: Read, Glob\n---\nBody text"
        )
        self.assertEqual(meta["name"], "x")
        self.assertEqual(meta["tools"], "Read, Glob")
        self.assertEqual(body, "Body text")

    def test_skill_loads_markdown(self):
        skill_dir = self.root / ".claude" / "skills" / "demo"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("# Demo skill\n", encoding="utf-8")
        agent = make_agent(self.root, ScriptedProvider([]))
        result = interaction.skill(agent, {"name": "demo"})
        self.assertIn("Demo skill", result)

    def test_ask_user_non_interactive(self):
        agent = make_agent(self.root, ScriptedProvider([]))
        result = interaction.ask_user(
            agent,
            {
                "questions": [
                    {"header": "H", "question": "Q?", "options": []}
                ]
            },
        )
        self.assertIn("tidak interaktif", result)

    def test_subagent_uses_definition_and_returns_text(self):
        agent_dir = self.root / ".claude" / "agents"
        agent_dir.mkdir(parents=True)
        (agent_dir / "demo-agent.md").write_text(
            "---\nname: demo-agent\ntools: Read, Glob\n---\nYou are a demo subagent.",
            encoding="utf-8",
        )
        provider = ScriptedProvider([{"role": "assistant", "content": "subagent done"}])
        agent = make_agent(self.root, provider)
        result = interaction.spawn_agent(
            agent,
            {
                "description": "demo",
                "prompt": "do the task",
                "subagent_type": "demo-agent",
            },
        )
        self.assertEqual(result, "subagent done")
        self.assertEqual(len(provider.calls), 1)


if __name__ == "__main__":
    unittest.main()
