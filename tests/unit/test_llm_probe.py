"""LLM probe seam: availability check with timeout and injectable HTTP."""

from __future__ import annotations

from urllib.error import HTTPError

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError
from gmx_agent.llm.probe import fetch_ollama_tags, probe_ollama_available


def test_probe_returns_true_when_http_get_succeeds_with_200() -> None:
    settings = Settings()

    def ok_get(url: str, timeout: float) -> tuple[int, bytes]:
        assert timeout == settings.llm_probe_timeout_s
        assert url.endswith("api/tags")
        return 200, b'{"models":[]}'

    assert probe_ollama_available(settings, http_get=ok_get) is True


def test_probe_returns_false_on_timeout_without_raising() -> None:
    settings = Settings()

    def timeout_get(url: str, timeout: float) -> tuple[int, bytes]:
        raise TimeoutError("timed out")

    assert probe_ollama_available(settings, http_get=timeout_get) is False


def test_probe_returns_false_on_connection_error_without_raising() -> None:
    settings = Settings()

    def refused_get(url: str, timeout: float) -> tuple[int, bytes]:
        raise OSError("connection refused")

    assert probe_ollama_available(settings, http_get=refused_get) is False


def test_probe_returns_false_on_non_success_status_without_raising() -> None:
    settings = Settings()

    def server_error_get(url: str, timeout: float) -> tuple[int, bytes]:
        return 503, b"unavailable"

    assert probe_ollama_available(settings, http_get=server_error_get) is False


def test_probe_returns_false_on_malformed_base_url_without_raising() -> None:
    """A malformed `llm_base_url` makes `urlopen` raise a bare `ValueError`
    ("unknown url type"), not one of the network-error types. The default
    HTTP transport (not an injected fake) is what surfaces that error.
    """
    settings = Settings(llm_base_url="garbage")

    assert probe_ollama_available(settings) is False


def test_fetch_tags_raises_llm_error_when_service_responds_with_http_error() -> None:
    settings = Settings()

    def http_error_get(url: str, timeout: float) -> tuple[int, bytes]:
        raise HTTPError(url, 500, "Internal Server Error", hdrs=None, fp=None)

    with pytest.raises(LLMError, match="500"):
        fetch_ollama_tags(settings, http_get=http_error_get)


def test_fetch_tags_raises_llm_error_on_non_success_status_code() -> None:
    settings = Settings()

    def bad_status_get(url: str, timeout: float) -> tuple[int, bytes]:
        return 502, b"bad gateway"

    with pytest.raises(LLMError, match="502"):
        fetch_ollama_tags(settings, http_get=bad_status_get)


def test_fetch_tags_raises_llm_error_on_truncated_non_json_body() -> None:
    settings = Settings()

    def truncated_get(url: str, timeout: float) -> tuple[int, bytes]:
        return 200, b"<html>not json</html>"

    with pytest.raises(LLMError):
        fetch_ollama_tags(settings, http_get=truncated_get)


def test_fetch_tags_raises_llm_error_on_non_utf8_body() -> None:
    settings = Settings()

    def bad_encoding_get(url: str, timeout: float) -> tuple[int, bytes]:
        return 200, b"\xff\xfe not utf-8"

    with pytest.raises(LLMError):
        fetch_ollama_tags(settings, http_get=bad_encoding_get)
