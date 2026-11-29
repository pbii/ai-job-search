import contextlib
import io
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from jobsearch.agent import Agent
from jobsearch.config import Config
from jobsearch.provider import OpenAICompatibleProvider
from jobsearch.security import SecurityPolicy

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_SETTINGS = {
    "permissions": {
        "allow": [
            "Skill(job-application-assistant)",
            "Bash(python3 tools/posting_guard.py:*)",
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


def copy_tools(root, *names):
    tools = root / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy2(REPO_ROOT / "tools" / name, tools / name)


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


def assistant_call(call_id, name, arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [tool_call(call_id, name, arguments)],
    }


COMMAND_PROMPTS = {
    "scrape": ".claude/skills/job-scraper/SKILL.md",
    "rank": ".claude/commands/rank.md",
    "apply": ".claude/commands/apply.md",
    "outcome": ".claude/commands/outcome.md",
    "interview": ".claude/commands/interview.md",
}


def make_command_repo(tmp, command):
    root = make_repo(tmp)
    prompt = root / COMMAND_PROMPTS[command]
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text(f"Follow the {command} workflow.", encoding="utf-8")
    config_path = root / "config.toml"
    config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config_path


def run_cli(root, config_path, command, replies, extra=None):
    from jobsearch import cli

    provider = ScriptedProvider(replies)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch(
        "jobsearch.cli.OpenAICompatibleProvider", return_value=provider
    ), mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(
            [
                "--config",
                str(config_path),
                "--root",
                str(root),
                command,
                "--yes",
                *(extra or []),
            ]
        )
    return code, out.getvalue(), err.getvalue(), provider


def csrf_token(client, path="/login"):
    response = client.get(path)
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if not match:
        raise AssertionError(
            f"CSRF token tidak ditemukan di {path} (status {response.status_code})"
        )
    return match.group(1)


def post_csrf(client, path, token, data=None, **kwargs):
    values = dict(data or {})
    values["csrf_token"] = token
    return client.post(path, data=values, **kwargs)
