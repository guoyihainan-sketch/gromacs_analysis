"""LLM generate client seam (ticket 23)."""

from __future__ import annotations

import json

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError
from gmx_agent.llm.client import generate


def test_generate_posts_to_ollama_generate_endpoint_with_stream_false() -> None:
    settings = Settings(llm_model="test-model", llm_base_url="http://127.0.0.1:11434")
    captured: dict[str, object] = {}

    def fake_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        captured["url"] = url
        captured["timeout"] = timeout
        captured["body"] = json.loads(body.decode())
        return 200, json.dumps({"response": "hello from model"}).encode()

    text = generate("say hi", settings=settings, http_post=fake_post)

    assert text == "hello from model"
    assert captured["url"] == "http://127.0.0.1:11434/api/generate"
    assert captured["body"] == {
        "model": "test-model",
        "prompt": "say hi",
        "stream": False,
        "format": "json",
    }


def test_generate_raises_llm_error_on_non_success_status() -> None:
    settings = Settings()

    def bad_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        return 500, b"error"

    with pytest.raises(LLMError, match="500"):
        generate("x", settings=settings, http_post=bad_post)


def test_generate_raises_llm_error_when_response_field_missing() -> None:
    settings = Settings()

    def empty_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        return 200, json.dumps({}).encode()

    with pytest.raises(LLMError, match="response"):
        generate("x", settings=settings, http_post=empty_post)


def test_generate_raises_llm_error_on_truncated_non_json_body() -> None:
    """A 200 response whose body isn't valid JSON (truncated, an HTML error
    page, non-UTF-8 bytes) is an external-service fault, not a framework bug:
    it must classify as LLMError, not escape as a bare JSONDecodeError."""
    settings = Settings()

    def truncated_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        return 200, b"<html>not json</html>"

    with pytest.raises(LLMError):
        generate("x", settings=settings, http_post=truncated_post)


def test_generate_uses_settings_timeout_when_timeout_s_not_overridden() -> None:
    settings = Settings(llm_generate_timeout_s=42.0)
    captured: dict[str, float] = {}

    def fake_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        captured["timeout"] = timeout
        return 200, json.dumps({"response": "ok"}).encode()

    generate("x", settings=settings, http_post=fake_post)

    assert captured["timeout"] == 42.0


def test_generate_timeout_s_overrides_settings_default() -> None:
    settings = Settings(llm_generate_timeout_s=42.0)
    captured: dict[str, float] = {}

    def fake_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        captured["timeout"] = timeout
        return 200, json.dumps({"response": "ok"}).encode()

    generate("x", settings=settings, http_post=fake_post, timeout_s=7.0)

    assert captured["timeout"] == 7.0


def test_generate_retries_on_5xx_then_succeeds() -> None:
    settings = Settings(llm_generate_retry_count=2, llm_generate_retry_base_s=0.01)
    attempts: list[int] = []

    def flaky_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        attempts.append(1)
        if len(attempts) < 3:
            return 503, b"unavailable"
        return 200, json.dumps({"response": "recovered"}).encode()

    text = generate("x", settings=settings, http_post=flaky_post, sleep=lambda _s: None)

    assert text == "recovered"
    assert len(attempts) == 3


def test_generate_does_not_retry_on_4xx() -> None:
    settings = Settings(llm_generate_retry_count=3)
    attempts: list[int] = []

    def client_error_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        attempts.append(1)
        return 404, b"not found"

    with pytest.raises(LLMError, match="404"):
        generate("x", settings=settings, http_post=client_error_post, sleep=lambda _s: None)

    assert len(attempts) == 1


def test_generate_retries_on_connection_error() -> None:
    settings = Settings(llm_generate_retry_count=1, llm_generate_retry_base_s=0.01)
    attempts: list[int] = []

    def flaky_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("timed out")
        return 200, json.dumps({"response": "ok"}).encode()

    text = generate("x", settings=settings, http_post=flaky_post, sleep=lambda _s: None)

    assert text == "ok"
    assert len(attempts) == 2


def test_generate_raises_llm_error_on_non_utf8_body() -> None:
    settings = Settings()

    def bad_encoding_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        return 200, b"\xff\xfe not utf-8"

    with pytest.raises(LLMError):
        generate("x", settings=settings, http_post=bad_encoding_post)
