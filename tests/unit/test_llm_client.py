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
    assert captured["body"] == {"model": "test-model", "prompt": "say hi", "stream": False}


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
