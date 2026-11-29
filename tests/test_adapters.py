"""Live adapter request shapes, response extraction and error mapping (mocked HTTP)."""

from __future__ import annotations

import json

import httpx
import pytest

from modelshift.adapters import (
    AnthropicAdapter,
    GeminiAdapter,
    OpenAICompatibleAdapter,
    build_adapter,
    resolve_api_key,
)
from modelshift.models import CaseMessage

MESSAGES = [
    CaseMessage(role="system", content="Be terse."),
    CaseMessage(role="user", content="Say OK"),
]


def _adapter(cls, handler, **kwargs):
    return cls(
        api_key="sk-test-key",
        base_url="https://api.example.test",
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        **kwargs,
    )


def test_openai_request_shape_and_extraction():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    adapter = _adapter(OpenAICompatibleAdapter, handler)
    response = adapter.complete(
        "gpt-4o-mini",
        [CaseMessage(role="user", content="hi")],
        {"temperature": 0, "model": "ignored", "stream": True},
    )

    assert response.text == "OK"
    assert response.status_code == 200
    assert response.error is None
    assert captured["url"] == "https://api.example.test/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer sk-test-key"
    assert captured["body"] == {
        "temperature": 0,
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
    }


def test_openai_retries_once_on_rate_limit():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    adapter = _adapter(OpenAICompatibleAdapter, handler, max_retries=1)
    response = adapter.complete("gpt-4o-mini", MESSAGES, {})
    assert response.text == "OK"
    assert calls["count"] == 2


def test_rate_limit_is_reported_after_retries():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    adapter = _adapter(OpenAICompatibleAdapter, handler, max_retries=0)
    response = adapter.complete("gpt-4o-mini", MESSAGES, {})
    assert response.text is None
    assert response.error_code == "rate_limited"
    assert "429" in (response.error or "")


def test_timeout_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("boom")

    adapter = _adapter(OpenAICompatibleAdapter, handler, max_retries=0, timeout=5.0)
    response = adapter.complete("gpt-4o-mini", MESSAGES, {})
    assert response.error_code == "timeout"
    assert "timed out" in (response.error or "")


def test_provider_error_body_is_redacted():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="rejected key sk-test-secret-0123456789")

    adapter = _adapter(OpenAICompatibleAdapter, handler, max_retries=0)
    response = adapter.complete("gpt-4o-mini", MESSAGES, {})
    assert response.error_code == "provider_error"
    assert "sk-test-secret-0123456789" not in (response.error or "")
    assert "[REDACTED]" in (response.error or "")


def test_unexpected_response_shape_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    adapter = _adapter(OpenAICompatibleAdapter, handler, max_retries=0)
    response = adapter.complete("gpt-4o-mini", MESSAGES, {})
    assert response.error_code == "provider_error"
    assert "assistant text" in (response.error or "")


def test_anthropic_request_shape_and_extraction():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "OK"}, {"type": "text", "text": "!"}]},
        )

    adapter = _adapter(AnthropicAdapter, handler)
    response = adapter.complete("claude-sonnet-4-20250514", MESSAGES, {"temperature": 0})

    assert response.text == "OK!"
    assert captured["url"] == "https://api.example.test/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-test-key"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    body = captured["body"]
    assert body["model"] == "claude-sonnet-4-20250514"
    assert body["max_tokens"] == 1024
    assert body["system"] == "Be terse."
    assert body["messages"] == [{"role": "user", "content": "Say OK"}]
    assert body["temperature"] == 0


def test_gemini_request_shape_and_extraction():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
        )

    adapter = _adapter(GeminiAdapter, handler)
    response = adapter.complete(
        "gemini-2.0-flash",
        [*MESSAGES, CaseMessage(role="assistant", content="Sure")],
        {"temperature": 0, "max_tokens": 64},
    )

    assert response.text == "OK"
    assert captured["url"] == "https://api.example.test/models/gemini-2.0-flash:generateContent"
    assert captured["headers"]["x-goog-api-key"] == "sk-test-key"
    body = captured["body"]
    assert [item["role"] for item in body["contents"]] == ["user", "model"]
    assert body["contents"][0]["parts"][0]["text"].startswith("Be terse.")
    assert body["generationConfig"] == {"temperature": 0, "maxOutputTokens": 64}


def test_build_adapter_rejects_unknown_names():
    with pytest.raises(ValueError):
        build_adapter("not-a-provider", api_key="x")


def test_api_key_resolution_prefers_generic_variable(monkeypatch):
    monkeypatch.setenv("MODELSHIFT_API_KEY", "generic-key")
    monkeypatch.setenv("OPENAI_API_KEY", "provider-key")
    assert resolve_api_key("openai") == ("generic-key", "MODELSHIFT_API_KEY")

    monkeypatch.delenv("MODELSHIFT_API_KEY")
    assert resolve_api_key("openai") == ("provider-key", "OPENAI_API_KEY")

    monkeypatch.delenv("OPENAI_API_KEY")
    assert resolve_api_key("openai") == (None, None)
