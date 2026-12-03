import json
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import config, provider


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeTextResponse:
    def __init__(self, text):
        self.text = text

    def read(self):
        return self.text.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def make_config():
    return config.Config(
        path=Path("/tmp/jobsearch-test.toml"),
        llm=config.LLMConfig(
            base_url="https://example.test/v1",
            api_key_env="JOBSEARCH_TEST_KEY",
            model="test-model",
        ),
    )


class ProviderTest(unittest.TestCase):
    def test_missing_api_key_raises(self):
        client = provider.OpenAICompatibleProvider(make_config(), api_key="")
        with self.assertRaises(provider.ProviderError):
            client.chat([{"role": "user", "content": "hi"}])

    def test_chat_sends_openai_payload(self):
        response = FakeResponse(
            {"choices": [{"message": {"role": "assistant", "content": "hello"}}]}
        )
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        messages = [{"role": "user", "content": "hi"}]
        with mock.patch("jobsearch.provider.urlopen", return_value=response) as urlopen:
            message = client.chat(messages)

        self.assertEqual(message["content"], "hello")
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "https://example.test/v1/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"], messages)
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["temperature"], 0.2)
        self.assertEqual(payload["max_tokens"], 8192)
        self.assertNotIn("max_completion_tokens", payload)

    def test_send_temperature_false_omits_temperature(self):
        cfg = make_config()
        cfg.llm.send_temperature = False
        client = provider.OpenAICompatibleProvider(cfg, api_key="secret")
        payload = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertNotIn("temperature", payload)
        self.assertEqual(payload["max_tokens"], 8192)

    def test_send_max_tokens_false_omits_max_tokens(self):
        cfg = make_config()
        cfg.llm.send_max_tokens = False
        client = provider.OpenAICompatibleProvider(cfg, api_key="secret")
        payload = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertNotIn("max_tokens", payload)
        self.assertEqual(payload["temperature"], 0.2)

    def test_max_completion_tokens_replaces_max_tokens(self):
        cfg = make_config()
        cfg.llm.max_completion_tokens = 4096
        client = provider.OpenAICompatibleProvider(cfg, api_key="secret")
        payload = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertEqual(payload["max_completion_tokens"], 4096)
        self.assertNotIn("max_tokens", payload)
        self.assertEqual(payload["temperature"], 0.2)

    def test_reasoning_style_payload_omits_temperature(self):
        cfg = make_config()
        cfg.llm.send_temperature = False
        cfg.llm.send_max_tokens = False
        cfg.llm.max_completion_tokens = 4096
        client = provider.OpenAICompatibleProvider(cfg, api_key="secret")
        payload = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertNotIn("temperature", payload)
        self.assertNotIn("max_tokens", payload)
        self.assertEqual(payload["max_completion_tokens"], 4096)

    def test_both_token_keys_can_be_omitted(self):
        cfg = make_config()
        cfg.llm.send_temperature = False
        cfg.llm.send_max_tokens = False
        client = provider.OpenAICompatibleProvider(cfg, api_key="secret")
        payload = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertEqual(set(payload), {"model", "messages", "stream"})
        self.assertIs(payload["stream"], False)

    def test_tools_are_forwarded(self):
        response = FakeResponse({"choices": [{"message": {"role": "assistant", "content": ""}}]})
        tools = [{"type": "function", "function": {"name": "Read", "parameters": {}}}]
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        with mock.patch("jobsearch.provider.urlopen", return_value=response) as urlopen:
            client.chat([{"role": "user", "content": "hi"}], tools=tools, tool_choice="auto")
        payload = json.loads(urlopen.call_args[0][0].data)
        self.assertEqual(payload["tools"], tools)
        self.assertEqual(payload["tool_choice"], "auto")

    def test_tool_calls_are_parsed(self):
        message = {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "Read",
                        "arguments": '{"file_path": "CLAUDE.md"}',
                    },
                }
            ],
        }
        calls = provider.OpenAICompatibleProvider.tool_calls(message)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].id, "call-1")
        self.assertEqual(calls[0].name, "Read")
        self.assertEqual(calls[0].arguments, {"file_path": "CLAUDE.md"})

    def test_invalid_tool_arguments_are_kept_raw(self):
        message = {
            "tool_calls": [
                {"id": "x", "function": {"name": "Bash", "arguments": "not-json"}}
            ]
        }
        calls = provider.OpenAICompatibleProvider.tool_calls(message)
        self.assertEqual(calls[0].arguments, {"_raw": "not-json"})

    def test_legacy_function_call_is_parsed(self):
        message = {"function_call": {"name": "Glob", "arguments": '{"pattern": "*.md"}'}}
        calls = provider.OpenAICompatibleProvider.tool_calls(message)
        self.assertEqual(calls[0].name, "Glob")
        self.assertEqual(calls[0].arguments, {"pattern": "*.md"})

    def test_build_payload_always_disables_streaming(self):
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        base = client.build_payload([{"role": "user", "content": "hi"}])
        self.assertIs(base["stream"], False)
        with_tools = client.build_payload(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "Read", "parameters": {}}}],
            response_format={"type": "json_object"},
        )
        self.assertIs(with_tools["stream"], False)

    def test_chat_parses_sse_content_chunks_and_done(self):
        sse = "\n".join(
            [
                'data: {"id":"1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant"}}]}',
                "",
                'data: {"id":"1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"Hel"}}]}',
                'data: {"id":"1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"lo!"}}]}',
                "data: [DONE]",
                "",
            ]
        )
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        with mock.patch("jobsearch.provider.urlopen", return_value=FakeTextResponse(sse)):
            message = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(message["role"], "assistant")
        self.assertEqual(message["content"], "Hello!")

    def test_chat_parses_sse_tool_call_chunks(self):
        sse = "\n".join(
            [
                'data: {"choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"Read","arguments":"{\\"file_"}}]}}]}',
                'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"path\\": \\"CLAUDE.md\\"}"}}]}}]}',
                "data: [DONE]",
            ]
        )
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        with mock.patch("jobsearch.provider.urlopen", return_value=FakeTextResponse(sse)):
            message = client.chat([{"role": "user", "content": "hi"}])
        calls = provider.OpenAICompatibleProvider.tool_calls(message)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].id, "call_1")
        self.assertEqual(calls[0].name, "Read")
        self.assertEqual(calls[0].arguments, {"file_path": "CLAUDE.md"})

    def test_invalid_or_empty_sse_raises_provider_error(self):
        client = provider.OpenAICompatibleProvider(make_config(), api_key="secret")
        for body in ("data: [DONE]\n", "data: not-json\n\n", "plain text failure"):
            with self.subTest(body=body):
                with mock.patch(
                    "jobsearch.provider.urlopen", return_value=FakeTextResponse(body)
                ):
                    with self.assertRaises(provider.ProviderError):
                        client.chat([{"role": "user", "content": "hi"}])


if __name__ == "__main__":
    unittest.main()
