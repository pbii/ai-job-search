import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from jobsearch import cli
from jobsearch.agent import AgentRun

from .helpers import make_repo


class FatalCliTest(unittest.TestCase):
    def test_agent_failure_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            command = root / ".claude" / "commands" / "setup.md"
            command.parent.mkdir(parents=True)
            command.write_text("Run setup.", encoding="utf-8")
            config_path = root / "config.toml"
            config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")

            class FailingAgent:
                def __init__(self, **kwargs):
                    pass

                def run(self, system, user):
                    return AgentRun(text="ERROR: guard gagal", ok=False, steps=1)

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), \
                    mock.patch("jobsearch.cli.Agent", FailingAgent), \
                    contextlib.redirect_stdout(out):
                code = cli.main(
                    [
                        "--config",
                        str(config_path),
                        "--root",
                        str(root),
                        "setup",
                        "--yes",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertIn("guard gagal", out.getvalue())


if __name__ == "__main__":
    unittest.main()
