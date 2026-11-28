import json
import os
import tempfile
import unittest
from unittest import mock

from jobsearch.agent_tools import integrations

from .helpers import ScriptedProvider, make_agent, make_repo


class FakeIMAP:
    def __init__(self, *args, **kwargs):
        self.selected = None
        self.logged_out = False

    def login(self, user, password):
        self.user = user
        self.password = password

    def select(self, mailbox, readonly=True):
        self.selected = (mailbox, readonly)
        return "OK", [b"1"]

    def list(self):
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren) "/" "[Gmail]/All Mail"',
        ]

    def uid(self, command, *args):
        if command == "search":
            return "OK", [b"1 2"]
        if command == "fetch":
            uid = args[0]
            mode = args[1]
            if mode == "(RFC822)":
                raw = (
                    f"Subject: Subject {uid}\nFrom: Acme <jobs@acme.com>\n"
                    f"To: me@example.com\nDate: Mon, 1 Jan 2026 10:00:00 +0000\n\n"
                    f"Hello from {uid}\n"
                ).encode()
                return "OK", [(b"1 (RFC822 {123}", raw), b")"]
            header = (
                f"Subject: Subject {uid}\nFrom: Acme <jobs@acme.com>\n"
                f"Date: Mon, 1 Jan 2026 10:00:00 +0000\n"
                f"Message-ID: <{uid}@example.com>\n\n"
            ).encode()
            return "OK", [(b"1 (X-GM-THRID 99 RFC822.HEADER {123}", header), b")"]
        return "OK", [b""]

    def logout(self):
        self.logged_out = True


class GmailTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        self.agent = make_agent(self.root, ScriptedProvider([]))
        self.agent.config.gmail.username = "me@example.com"
        self.agent.config.gmail.password_env = "TEST_GMAIL_PASSWORD"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_credentials(self):
        self.agent.config.gmail.username = ""
        result = integrations.gmail_labels(self.agent, {})
        self.assertIn("gmail.username", result)

    def test_labels(self):
        with mock.patch.dict(os.environ, {"TEST_GMAIL_PASSWORD": "pw"}, clear=False), \
                mock.patch.object(integrations.imaplib, "IMAP4_SSL", FakeIMAP):
            result = integrations.gmail_labels(self.agent, {})
        labels = json.loads(result)["labels"]
        self.assertIn("INBOX", labels)

    def test_search_and_get(self):
        with mock.patch.dict(os.environ, {"TEST_GMAIL_PASSWORD": "pw"}, clear=False), \
                mock.patch.object(integrations.imaplib, "IMAP4_SSL", FakeIMAP):
            search = json.loads(integrations.gmail_search(self.agent, {"query": "newer_than:30d"}))
            self.assertEqual(len(search["messages"]), 2)
            self.assertEqual(search["messages"][0]["subject"], "Subject 1")
            self.assertEqual(search["messages"][0]["thread_id"], "99")

            message = json.loads(integrations.gmail_get(self.agent, {"id": "1"}))
            self.assertEqual(message["subject"], "Subject 1")
            self.assertIn("Hello from 1", message["body"])


class NotionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        self.agent = make_agent(self.root, ScriptedProvider([]))
        self.agent.config.notion.token_env = "TEST_NOTION_TOKEN"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_token(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TEST_NOTION_TOKEN", None)
            result = integrations.notion_api(
                self.agent, {"method": "POST", "path": "/search", "body": {}}
            )
        self.assertIn("token Notion kosong", result)

    def test_api_call(self):
        response = mock.MagicMock()
        response.read.return_value = json.dumps({"object": "list", "results": []}).encode()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with mock.patch.dict(os.environ, {"TEST_NOTION_TOKEN": "secret"}, clear=False), \
                mock.patch.object(integrations, "urlopen", return_value=response) as urlopen:
            result = integrations.notion_api(
                self.agent,
                {"method": "POST", "path": "/search", "body": {"query": "Job"}},
            )
        self.assertIn('"object": "list"', result)
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.notion.com/v1/search")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(request.get_header("Notion-version"), "2022-06-28")


if __name__ == "__main__":
    unittest.main()
