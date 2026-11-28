"""Minimal OpenAI-compatible chat client (stdlib only).

Supports the ``/v1/chat/completions`` shape used by OpenAI, OpenRouter,
DeepSeek, Groq, Ollama, LM Studio and similar servers, including tool calls.
"""

from __future__ import annotations

import json
import time
import urllib.error
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.request import Request, urlopen

from .config import Config
from .errors import JobSearchError


class ProviderError(JobSearchError):
    """The LLM endpoint failed, or returned an unusable response."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str


class OpenAICompatibleProvider:
    def __init__(self, config: Config, *, api_key: str | None = None) -> None:
        self.config = config
        self.llm = config.llm
        self.api_key = config.api_key() if api_key is None else api_key

    def endpoint(self) -> str:
        base = self.llm.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build the chat/completions payload without sending it."""
        payload: dict[str, Any] = {
            "model": self.llm.model,
            "messages": messages,
        }
        if self.llm.send_temperature:
            payload["temperature"] = self.llm.temperature
        if self.llm.max_completion_tokens is not None:
            payload["max_completion_tokens"] = self.llm.max_completion_tokens
        elif self.llm.send_max_tokens:
            payload["max_tokens"] = self.llm.max_tokens
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        if response_format is not None:
            payload["response_format"] = response_format
        return payload

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        retries: int = 2,
    ) -> dict[str, Any]:
        """Send a chat request and return the assistant message dict."""
        if not self.api_key:
            raise ProviderError(
                f"API key kosong: set environment variable {self.llm.api_key_env}",
                hint=(
                    "Contoh: export "
                    f"{self.llm.api_key_env}=... lalu jalankan ulang. "
                    "Atau jalankan `jobsearch init` untuk memilih nama variabelnya."
                ),
            )

        payload = self.build_payload(
            messages,
            tools=tools,
            tool_choice=tool_choice,
            response_format=response_format,
        )

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        request = Request(self.endpoint(), data=body, headers=headers, method="POST")

        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                with urlopen(request, timeout=self.llm.timeout) as response:
                    raw = response.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:500]
                if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                    time.sleep(2**attempt)
                    continue
                raise ProviderError(
                    f"HTTP {exc.code} dari LLM: {detail or exc.reason}",
                    hint=f"Endpoint: {self.endpoint()} (model {self.llm.model})",
                ) from exc
            except urllib.error.URLError as exc:
                last_error = exc
                if attempt < retries:
                    time.sleep(2**attempt)
                    continue
                raise ProviderError(
                    f"gagal terhubung ke LLM: {exc.reason}",
                    hint=f"Periksa llm.base_url: {self.endpoint()}",
                ) from exc

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ProviderError(
                    f"respons LLM bukan JSON: {raw[:300]!r}",
                    hint=f"Endpoint: {self.endpoint()}",
                ) from exc
            return self._parse(data)

        raise ProviderError(f"LLM gagal setelah {retries + 1} percobaan: {last_error}")

    @staticmethod
    def _parse(data: dict[str, Any]) -> dict[str, Any]:
        choices = data.get("choices") or []
        if not choices:
            message = data.get("error") or data
            raise ProviderError(f"respons LLM tanpa choices: {str(message)[:300]}")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise ProviderError("respons LLM tanpa message yang valid")
        return message

    @staticmethod
    def tool_calls(message: dict[str, Any]) -> list[ToolCall]:
        """Extract tool calls from an assistant message, including legacy shape."""
        raw_calls: Iterable[Any]
        if message.get("tool_calls"):
            raw_calls = message["tool_calls"]
        elif message.get("function_call"):
            raw_calls = [
                {
                    "id": "legacy",
                    "type": "function",
                    "function": message["function_call"],
                }
            ]
        else:
            return []

        calls: list[ToolCall] = []
        for call in raw_calls:
            function = call.get("function") or {}
            raw_arguments = function.get("arguments") or "{}"
            if isinstance(raw_arguments, dict):
                arguments = raw_arguments
                raw_arguments = json.dumps(raw_arguments, ensure_ascii=False)
            else:
                try:
                    arguments = json.loads(raw_arguments)
                except json.JSONDecodeError:
                    arguments = {"_raw": raw_arguments}
            calls.append(
                ToolCall(
                    id=str(call.get("id", "")),
                    name=str(function.get("name", "")),
                    arguments=arguments,
                    raw_arguments=str(raw_arguments),
                )
            )
        return calls
