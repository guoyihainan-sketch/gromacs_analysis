"""Ollama HTTP probe with timeout and injectable transport."""

from __future__ import annotations

import json
from collections.abc import Callable
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError

HttpGet = Callable[[str, float], tuple[int, bytes]]


def _tags_url(settings: Settings) -> str:
    return f"{settings.llm_base_url.rstrip('/')}/{settings.llm_tags_path.lstrip('/')}"


def _default_http_get(url: str, timeout: float) -> tuple[int, bytes]:
    request = Request(url, method="GET")
    with urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def probe_ollama_available(
    settings: Settings,
    *,
    http_get: HttpGet = _default_http_get,
) -> bool:
    """Return whether the configured Ollama tags endpoint responds successfully.

    Never raises: connection failures, timeouts, non-2xx responses, and a
    malformed `llm_base_url` (which makes `urlopen` raise a bare
    `ValueError`, not a `URLError`) all mean "not available" for
    optional-feature guidance, not an error.
    """
    try:
        status, _body = http_get(_tags_url(settings), settings.llm_probe_timeout_s)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, HTTPException):
        return False
    return 200 <= status < 300


def fetch_ollama_tags(
    settings: Settings,
    *,
    http_get: HttpGet = _default_http_get,
) -> list[str]:
    """Return model names from Ollama. Raises `LLMError` when the service responds with failure."""
    url = _tags_url(settings)
    timeout = settings.llm_probe_timeout_s
    try:
        status, body = http_get(url, timeout)
    except HTTPError as exc:
        raise LLMError(f"Ollama API returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, ValueError, HTTPException) as exc:
        raise LLMError(f"Cannot reach Ollama at {settings.llm_base_url}") from exc

    if status < 200 or status >= 300:
        raise LLMError(f"Ollama API returned HTTP {status}")

    try:
        payload: Any = json.loads(body.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LLMError(f"Ollama API tags response is not valid JSON: {exc}") from exc
    models = payload.get("models")
    if not isinstance(models, list):
        raise LLMError("Ollama API tags response missing models list")

    names: list[str] = []
    for entry in models:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            names.append(entry["name"])
    return names
