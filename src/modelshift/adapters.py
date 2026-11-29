"""Provider adapters used only by an explicitly requested live run (FR-07).

Keys are read from the environment, never logged and never written to a report. Requests
are capped by the runner, retried a bounded number of times and every outcome (including
failures) is stored.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import httpx

from .models import CaseMessage
from .redact import redact

_API_KEY_ENV: dict[str, tuple[str, ...]] = {
    "openai": ("MODELSHIFT_API_KEY", "OPENAI_API_KEY"),
    "anthropic": ("MODELSHIFT_API_KEY", "ANTHROPIC_API_KEY"),
    "gemini": ("MODELSHIFT_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
}
_BASE_URL_ENV: dict[str, str] = {
    "openai": "OPENAI_BASE_URL",
    "anthropic": "ANTHROPIC_BASE_URL",
    "gemini": "GEMINI_BASE_URL",
}
_RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass
class AdapterResponse:
    text: str | None = None
    error: str | None = None
    error_code: str | None = None
    latency_ms: float = 0.0
    status_code: int | None = None


def resolve_api_key(adapter_name: str) -> tuple[str | None, str | None]:
    """Return (key, env var name) without ever printing the value."""
    for env_name in _API_KEY_ENV.get(adapter_name, ("MODELSHIFT_API_KEY",)):
        value = os.environ.get(env_name)
        if value:
            return value, env_name
    return None, None


class HttpChatAdapter:
    """Shared HTTP behaviour for the three supported adapters."""

    name = "base"
    default_base_url = ""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        self.base_url = (base_url or self.default_base_url).rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self._transport = transport
        self._sleep = sleep

    # -- provider specifics ------------------------------------------------------
    def _request_spec(
        self, model_id: str, messages: Sequence[CaseMessage], parameters: dict[str, Any]
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        raise NotImplementedError

    def _extract_text(self, data: dict[str, Any]) -> str | None:
        raise NotImplementedError

    # -- shared ------------------------------------------------------------------
    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self.timeout,
            transport=self._transport,
            follow_redirects=True,
        )

    def complete(
        self, model_id: str, messages: Sequence[CaseMessage], parameters: dict[str, Any]
    ) -> AdapterResponse:
        path, headers, body = self._request_spec(model_id, messages, parameters)
        url = f"{self.base_url}{path}"
        started = time.perf_counter()
        last_error: str | None = None
        last_code: str | None = None
        status_code: int | None = None

        for attempt in range(self.max_retries + 1):
            try:
                with self._client() as client:
                    response = client.post(url, headers=headers, json=body)
            except httpx.TimeoutException:
                last_error, last_code = f"request timed out after {self.timeout:.0f}s", "timeout"
            except httpx.HTTPError as exc:
                last_error, last_code = f"request failed: {exc}", "provider_error"
            else:
                status_code = response.status_code
                if response.status_code < 400:
                    try:
                        data = response.json()
                    except ValueError:
                        last_error, last_code = "provider returned a non-JSON response", "provider_error"
                    else:
                        try:
                            text = self._extract_text(data)
                        except (KeyError, IndexError, TypeError):
                            text = None
                        if text is None:
                            last_error, last_code = (
                                "provider response did not contain assistant text",
                                "provider_error",
                            )
                        else:
                            return AdapterResponse(
                                text=text,
                                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                                status_code=response.status_code,
                            )
                elif response.status_code == 429:
                    last_error, last_code = "provider rate limit (HTTP 429)", "rate_limited"
                else:
                    snippet = redact(response.text[:300]) or ""
                    last_error = f"provider returned HTTP {response.status_code}: {snippet}".strip()
                    last_code = "provider_error"
                if response.status_code not in _RETRY_STATUS:
                    break
            if attempt < self.max_retries:
                self._sleep(min(2.0, 0.5 * (2**attempt)))
        return AdapterResponse(
            error=redact(last_error),
            error_code=last_code or "provider_error",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            status_code=status_code,
        )


class OpenAICompatibleAdapter(HttpChatAdapter):
    """OpenAI ``/chat/completions`` shape, also used by compatible gateways."""

    name = "openai"
    default_base_url = "https://api.openai.com/v1"

    def _request_spec(
        self, model_id: str, messages: Sequence[CaseMessage], parameters: dict[str, Any]
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        body: dict[str, Any] = {
            key: value
            for key, value in parameters.items()
            if key not in {"model", "messages", "stream"}
        }
        body["model"] = model_id
        body["messages"] = [message.model_dump() for message in messages]
        return (
            "/chat/completions",
            {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
            body,
        )

    def _extract_text(self, data: dict[str, Any]) -> str | None:
        message = data["choices"][0]["message"]
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") in (None, "text")
            ]
            joined = "".join(parts).strip()
            return joined or None
        return None


class AnthropicAdapter(HttpChatAdapter):
    """Anthropic Messages API."""

    name = "anthropic"
    default_base_url = "https://api.anthropic.com"

    def _request_spec(
        self, model_id: str, messages: Sequence[CaseMessage], parameters: dict[str, Any]
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        system_text = "\n\n".join(
            message.content for message in messages if message.role == "system"
        )
        conversation = [
            {"role": message.role, "content": message.content}
            for message in messages
            if message.role != "system"
        ]
        if not conversation:
            conversation = [{"role": "user", "content": system_text or ""}]
        body: dict[str, Any] = {
            key: value
            for key, value in parameters.items()
            if key not in {"model", "messages", "system", "max_tokens", "stream"}
        }
        body["model"] = model_id
        body["messages"] = conversation
        body["max_tokens"] = int(parameters.get("max_tokens", 1024))
        if system_text:
            body["system"] = system_text
        return (
            "/v1/messages",
            {
                "x-api-key": self._api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            body,
        )

    def _extract_text(self, data: dict[str, Any]) -> str | None:
        blocks = data["content"]
        text = "".join(
            block.get("text", "") for block in blocks if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        return text or None


class GeminiAdapter(HttpChatAdapter):
    """Google Gemini ``generateContent`` API."""

    name = "gemini"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"

    def _request_spec(
        self, model_id: str, messages: Sequence[CaseMessage], parameters: dict[str, Any]
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        system_text = "\n\n".join(
            message.content for message in messages if message.role == "system"
        )
        contents: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "system":
                continue
            contents.append(
                {
                    "role": "model" if message.role == "assistant" else "user",
                    "parts": [{"text": message.content}],
                }
            )
        if not contents:
            contents = [{"role": "user", "parts": [{"text": system_text or ""}]}]
        elif system_text:
            contents[0]["parts"].insert(0, {"text": system_text + "\n\n"})
        max_tokens = parameters.get("max_tokens") if "max_tokens" in parameters else None
        body: dict[str, Any] = {"contents": contents}
        generation: dict[str, Any] = {
            key: value
            for key, value in parameters.items()
            if key in {"temperature", "top_p", "top_k", "stop_sequences"}
        }
        if max_tokens is not None:
            generation["maxOutputTokens"] = max_tokens
        if generation:
            body["generationConfig"] = generation
        model_path = model_id if "/" in model_id else f"models/{model_id}"
        return (
            f"/{model_path.lstrip('/')}:generateContent",
            {"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
            body,
        )

    def _extract_text(self, data: dict[str, Any]) -> str | None:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
        return text or None


ADAPTERS: dict[str, type[HttpChatAdapter]] = {
    "openai": OpenAICompatibleAdapter,
    "anthropic": AnthropicAdapter,
    "gemini": GeminiAdapter,
}


def build_adapter(
    name: str,
    *,
    api_key: str,
    base_url: str | None = None,
    timeout: float = 30.0,
    max_retries: int = 2,
    transport: httpx.BaseTransport | None = None,
) -> HttpChatAdapter:
    adapter_class = ADAPTERS.get(name)
    if adapter_class is None:
        raise ValueError(f"unknown adapter '{name}'; choose from {', '.join(sorted(ADAPTERS))}")
    if base_url is None:
        base_url = os.environ.get(_BASE_URL_ENV.get(name, ""), None) or None
    return adapter_class(
        api_key=api_key,
        base_url=base_url,
        timeout=timeout,
        max_retries=max_retries,
        transport=transport,
    )


__all__ = [
    "ADAPTERS",
    "AdapterResponse",
    "AnthropicAdapter",
    "GeminiAdapter",
    "HttpChatAdapter",
    "OpenAICompatibleAdapter",
    "build_adapter",
    "resolve_api_key",
]
