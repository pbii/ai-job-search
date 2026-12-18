import unittest

from jobsearch.security import Decision

from .helpers import ScriptedProvider, make_agent, make_repo, tool_call


class AgentTest(unittest.TestCase):
    def test_returns_final_text_without_tools(self):
        with self.subTest("no tools"):
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                root = make_repo(tmp)
                provider = ScriptedProvider(
                    [{"role": "assistant", "content": "selesai"}]
                )
                agent = make_agent(root, provider)
                result = agent.run("system", "user")
                self.assertTrue(result.ok)
                self.assertEqual(result.text, "selesai")
                self.assertEqual(len(provider.calls), 1)

    def test_executes_tool_then_returns_text(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            provider = ScriptedProvider(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            tool_call(
                                "call-1",
                                "Write",
                                {"file_path": "notes.txt", "content": "hello"},
                            )
                        ],
                    },
                    {"role": "assistant", "content": "berkas dibuat"},
                ]
            )
            agent = make_agent(root, provider)
            result = agent.run("system", "user")

            self.assertTrue(result.ok)
            self.assertEqual(result.text, "berkas dibuat")
            self.assertEqual((root / "notes.txt").read_text(encoding="utf-8"), "hello")
            self.assertEqual(len(provider.calls), 2)
            tool_messages = [
                message
                for message in provider.calls[1]["messages"]
                if message.get("role") == "tool"
            ]
            self.assertEqual(tool_messages[0]["name"], "Write")
            self.assertIn("Wrote", tool_messages[0]["content"])

    def test_verbose_traces_go_to_log_callback_without_tool_arguments(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            provider = ScriptedProvider(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            tool_call(
                                "call-1",
                                "Write",
                                {"file_path": "notes.txt", "content": "hello"},
                            )
                        ],
                    },
                    {"role": "assistant", "content": "berkas dibuat"},
                ]
            )
            lines: list[str] = []
            agent = make_agent(root, provider, verbose=True, log=lines.append)
            result = agent.run("system", "user")

        self.assertTrue(result.ok)
        self.assertTrue(any("[agent] langkah 1/" in line for line in lines))
        self.assertIn("[tool] Write", lines)
        self.assertFalse(any("hello" in line for line in lines))

    def test_denied_tool_returns_error_and_model_can_continue(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            provider = ScriptedProvider(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            tool_call(
                                "call-1",
                                "Read",
                                {"file_path": ".env"},
                            )
                        ],
                    },
                    {"role": "assistant", "content": "tidak bisa membaca .env"},
                ]
            )
            agent = make_agent(root, provider)
            result = agent.run("system", "user")

            self.assertTrue(result.ok)
            tool_messages = [
                message
                for message in provider.calls[1]["messages"]
                if message.get("role") == "tool"
            ]
            self.assertIn("ditolak", tool_messages[0]["content"])

    def test_ask_tool_is_denied_when_not_interactive(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            provider = ScriptedProvider(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            tool_call(
                                "call-1",
                                "Bash",
                                {"command": "ls"},
                            )
                        ],
                    },
                    {"role": "assistant", "content": "butuh izin"},
                ]
            )
            agent = make_agent(root, provider)
            result = agent.run("system", "user")
            self.assertTrue(result.ok)
            tool_messages = [
                message
                for message in provider.calls[1]["messages"]
                if message.get("role") == "tool"
            ]
            self.assertIn("persetujuan", tool_messages[0]["content"])

    def test_auto_approve_allows_ask_tools(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            provider = ScriptedProvider(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            tool_call("call-1", "Bash", {"command": "printf hi"})
                        ],
                    },
                    {"role": "assistant", "content": "ok"},
                ]
            )
            agent = make_agent(root, provider, auto_approve=True)
            result = agent.run("system", "user")
            self.assertTrue(result.ok)
            tool_messages = [
                message
                for message in provider.calls[1]["messages"]
                if message.get("role") == "tool"
            ]
            self.assertIn("exit_code: 0", tool_messages[0]["content"])
            self.assertIn("hi", tool_messages[0]["content"])

    def test_max_steps_returns_not_ok(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            reply = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    tool_call("call-1", "Glob", {"pattern": "*.md"}),
                ],
            }
            provider = ScriptedProvider([reply, reply])
            agent = make_agent(root, provider, max_steps=2)
            result = agent.run("system", "user")
            self.assertFalse(result.ok)
            self.assertEqual(result.steps, 2)


if __name__ == "__main__":
    unittest.main()
