from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class LLMReply:
    content: str
    tool_calls: list[dict[str, Any]]
    raw: dict[str, Any]


class OpenAICompatibleLLM:
    """Tiny OpenAI-compatible chat-completions client using only the standard library."""

    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        model: str,
        provider: str = "openai",
        required_key: str = "OPENAI_API_KEY",
        dotenv_path: str | None = None,
        timeout: int = 120,
        min_seconds_between_calls: float = 0.0,
        max_retries: int = 3,
    ) -> None:
        if not api_key:
            dotenv_hint = f" or add it to {dotenv_path}" if dotenv_path else ""
            raise RuntimeError(
                f"{required_key} is required for real {provider} LLM mode. "
                f"Export it{dotenv_hint}. "
                "Use --offline-demo only for local smoke tests without an API key."
            )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.min_seconds_between_calls = max(0.0, min_seconds_between_calls)
        self.max_retries = max(0, max_retries)
        self._last_call_started_at = 0.0
        self._lock = threading.Lock()

    def _sleep_before_call_if_needed(self) -> None:
        if self.min_seconds_between_calls <= 0:
            return
        with self._lock:
            now = time.monotonic()
            wait = self.min_seconds_between_calls - (now - self._last_call_started_at)
            if wait > 0:
                time.sleep(wait)
            self._last_call_started_at = time.monotonic()

    def _retry_delay(self, exc: urllib.error.HTTPError, body: str, attempt: int) -> float | None:
        if exc.code != 429:
            return None
        retry_after = exc.headers.get("Retry-After")
        if retry_after:
            try:
                return min(float(retry_after), 120.0)
            except ValueError:
                pass
        match = re.search(r"try again in ([0-9.]+)s", body, flags=re.IGNORECASE)
        if match:
            return min(float(match.group(1)) + 1.0, 120.0)
        return min(2.0**attempt, 60.0)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> LLMReply:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        elif tool_choice is not None:
            payload["tool_choice"] = tool_choice

        raw = None
        for attempt in range(self.max_retries + 1):
            self._sleep_before_call_if_needed()
            request = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0 Safari/537.36 meridian-deep-research/0.1"
                    ),
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = json.loads(response.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                delay = self._retry_delay(exc, body, attempt)
                if delay is not None and attempt < self.max_retries:
                    print(f"LLM API 429 rate limit. Sleeping {delay:.1f}s before retry {attempt + 1}/{self.max_retries}.")
                    time.sleep(delay)
                    continue
                hint = ""
                if exc.code == 403 and "1010" in body and "api.groq.com" in self.base_url:
                    hint = (
                        "\n\nHint: Groq is behind Cloudflare, and error 1010 means the request was "
                        "blocked based on the client/browser signature. This client sends a browser-like "
                        "User-Agent; if the error persists, try a different network/VPN setting or the "
                        "official Groq SDK."
                    )
                if exc.code == 429:
                    hint = (
                        "\n\nHint: Groq rate limits are usually per-minute. The client retried automatically. "
                        "To slow every LLM call, set MERIDIAN_LLM_MIN_SECONDS_BETWEEN_CALLS=35."
                    )
                raise RuntimeError(f"LLM API error {exc.code}: {body}{hint}") from exc
            except urllib.error.URLError as exc:
                raise RuntimeError(f"LLM API connection failed: {exc}") from exc

        if raw is None:
            raise RuntimeError("LLM API call failed without a response.")

        message = raw["choices"][0]["message"]
        tool_calls: list[dict[str, Any]] = []
        for call in message.get("tool_calls") or []:
            function = call.get("function", {})
            raw_args = function.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {"_raw_arguments": raw_args}
            tool_calls.append(
                {
                    "id": call.get("id"),
                    "name": function.get("name"),
                    "arguments": args,
                    "raw": call,
                }
            )
        return LLMReply(content=message.get("content") or "", tool_calls=tool_calls, raw=raw)
