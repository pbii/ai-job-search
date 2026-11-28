import json
import tempfile
from pathlib import Path

from jobsearch.agent import Agent
from jobsearch.config import Config
from jobsearch.provider import OpenAICompatibleProvider
from jobsearch.security import SecurityPolicy

DEFAULT_SETTINGS = {
    "permissions": {
        "allow": [
            "Skill(job-application-assistant)",
            "Bash(python3 tools/rank_state.py:*)",
        ],
        "ask": [
            "Edit(tools/**)",
            "Bash(git push:*)",
        ],
        "deny": [
            "Read(.env)",
            "Bash(rm:*)",
        ],
    }
}


def make_repo(tmp, settings=None):
    root = Path(tmp).resolve()
    (root / "CLAUDE.md").write_text("# Profile\n\nName: Test Candidate\n", encoding="utf-8")
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text(
        json.dumps(settings or DEFAULT_SETTINGS), encoding="utf-8"
    )
    return root


def make_config(root):
    return Config(path=root / "jobsearch.toml")


def make_agent(root, provider, **kwargs):
    scratch = Path(tempfile.mkdtemp(prefix="jobsearch-test-scratch-"))
    return Agent(
        root=root,
        config=make_config(root),
        provider=provider,
        security=SecurityPolicy(root),
        scratchpad=scratch,
        interactive=False,
        **kwargs,
    )


class ScriptedProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(
            {"messages": [dict(message) for message in messages], "kwargs": kwargs}
        )
        if not self.replies:
            raise AssertionError("provider kehabisan balasan scripted")
        return self.replies.pop(0)

    @staticmethod
    def tool_calls(message):
        return OpenAICompatibleProvider.tool_calls(message)


def tool_call(call_id, name, arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }
