import io
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

from jobsearch.agent_tools import web

from .helpers import ScriptedProvider, make_agent, make_repo

VALID_HTML = (
    '<a class="result__a" href="https://example.com/job">Example Job</a>'
    '<a class="result__snippet">A great role</a>'
)
CHANGED_HTML = '<html><body><div class="brand-new-result">No known markup</div></body></html>'


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def rate_limit_error():
    return urllib.error.HTTPError(
        "https://html.duckduckgo.com/html/",
        429,
        "Too Many Requests",
        {},
        io.BytesIO(b"rate limited"),
    )


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self.tmp.name)
        self.agent = make_agent(self.root, ScriptedProvider([]))

    def tearDown(self):
        self.tmp.cleanup()

    def test_changed_duckduckgo_markup_is_an_error_not_empty(self):
        self.agent.config.search.provider = "duckduckgo"
        self.agent.config.search.fallback_providers = []
        with mock.patch("jobsearch.agent_tools.web.urlopen", return_value=FakeResponse(CHANGED_HTML)):
            result = web.search(self.agent, {"query": "engineer"})
        self.assertTrue(result.startswith("ERROR:"))
        self.assertIn("format hasil DuckDuckGo berubah", result)
        self.assertNotIn("Tidak ada hasil", result)

    def test_primary_failure_falls_back_to_second_provider(self):
        self.agent.config.search.provider = "brave"
        self.agent.config.search.fallback_providers = ["tavily"]
        calls = []

        def fake_run(name, query, count, key):
            calls.append(name)
            if name == "brave":
                raise web.SearchProviderError("brave", "HTTP 500")
            return [{"title": "Tavily Job", "url": "https://example.com/t", "snippet": "found"}]

        with mock.patch.dict(
            os.environ,
            {"BRAVE_API_KEY": "brave-key", "TAVILY_API_KEY": "tavily-key"},
            clear=False,
        ), mock.patch.object(web, "_run_provider", fake_run):
            result = web.search(self.agent, {"query": "engineer"})

        self.assertEqual(calls, ["brave", "tavily"])
        self.assertIn("Tavily Job", result)
        self.assertIn("tavily", result)
        self.assertIn("Fallback", result)

    def test_fallback_does_not_repeat_primary(self):
        self.agent.config.search.provider = "duckduckgo"
        self.agent.config.search.fallback_providers = ["duckduckgo", "brave"]
        calls = []

        def fake_run(name, query, count, key):
            calls.append(name)
            if name == "duckduckgo":
                raise web.SearchFormatError("duckduckgo", "format berubah")
            return [{"title": "Brave Job", "url": "https://example.com/b", "snippet": "found"}]

        with mock.patch.dict(os.environ, {"BRAVE_API_KEY": "brave-key"}, clear=False), \
                mock.patch.object(web, "_run_provider", fake_run):
            result = web.search(self.agent, {"query": "engineer"})

        self.assertEqual(calls, ["duckduckgo", "brave"])
        self.assertIn("Brave Job", result)

    def test_429_is_retried_once_then_succeeds(self):
        self.agent.config.search.provider = "duckduckgo"
        self.agent.config.search.fallback_providers = []
        responses = [rate_limit_error(), FakeResponse(VALID_HTML)]
        with mock.patch("jobsearch.agent_tools.web.urlopen", side_effect=responses), \
                mock.patch("jobsearch.agent_tools.web.time.sleep") as sleep:
            result = web.search(self.agent, {"query": "engineer"})
        self.assertIn("Example Job", result)
        sleep.assert_called_once()

    def test_all_providers_fail_returns_actionable_error(self):
        self.agent.config.search.provider = "brave"
        self.agent.config.search.fallback_providers = ["tavily"]

        def fake_run(name, query, count, key):
            raise web.SearchProviderError(name, f"{name} down")

        with mock.patch.dict(
            os.environ,
            {"BRAVE_API_KEY": "brave-key", "TAVILY_API_KEY": "tavily-key"},
            clear=False,
        ), mock.patch.object(web, "_run_provider", fake_run):
            result = web.search(self.agent, {"query": "engineer"})

        self.assertTrue(result.startswith("ERROR:"))
        self.assertIn("brave", result)
        self.assertIn("tavily", result)
        self.assertIn("Saran", result)
        self.assertNotIn("Tidak ada hasil", result)

    def test_valid_empty_api_result_is_not_treated_as_format_change(self):
        self.agent.config.search.provider = "brave"
        self.agent.config.search.fallback_providers = ["tavily"]
        with mock.patch.dict(os.environ, {"BRAVE_API_KEY": "brave-key"}, clear=False), \
                mock.patch.object(web, "_run_provider", return_value=[]):
            result = web.search(self.agent, {"query": "engineer"})
        self.assertIn("Tidak ada hasil", result)


if __name__ == "__main__":
    unittest.main()
