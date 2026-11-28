import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import cli
from jobsearch.agent import AgentRun

from .helpers import make_repo


class CliAgentTest(unittest.TestCase):
    def test_reset_confirm_flag_is_real(self):
        parser = cli.build_parser()
        args, extra = parser.parse_known_args(
            ["reset", "--confirm", "RESET", "profile"]
        )
        self.assertEqual(args.confirm, "RESET")
        self.assertEqual(extra, ["profile"])

    def test_setup_dispatches_to_agent_with_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "setup.md"
            command.parent.mkdir(parents=True)
            command.write_text("Run setup with $ARGUMENTS", encoding="utf-8")
            config_path = root / "config.toml"
            config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")

            captured = {}

            class FakeAgent:
                def __init__(self, **kwargs):
                    captured.update(kwargs)

                def run(self, system, user):
                    captured["system"] = system
                    captured["user"] = user
                    return AgentRun(text="FAKE AGENT DONE", ok=True, steps=1)

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), \
                    mock.patch("jobsearch.cli.Agent", FakeAgent), \
                    contextlib.redirect_stdout(out):
                code = cli.main(
                    [
                        "--config",
                        str(config_path),
                        "--root",
                        str(root),
                        "setup",
                        "--yes",
                        "--max-steps",
                        "3",
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("FAKE AGENT DONE", out.getvalue())
            self.assertIn("Run setup", captured["user"])
            self.assertTrue(captured["auto_approve"])
            self.assertEqual(captured["max_steps"], 3)


if __name__ == "__main__":
    unittest.main()
