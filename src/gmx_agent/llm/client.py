"""Ollama HTTP generate client with injectable transport."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError

HttpPost = Callable[[str, bytes, float], tuple[int, bytes]]

GENERATE_PATH = "api/generate"
DEFAULT_GENERATE_TIMEOUT_S = 60.0


def _generate_url(settings: Settings) -> str:
    return f"{settings.llm_base_url.rstrip('/')}/{GENERATE_PATH.lstrip('/')}"


def _default_http_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    request = Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def generate(
    prompt: str,
    *,
    settings: Settings,
    http_post: HttpPost = _default_http_post,
    timeout_s: float | None = None,
) -> str:
    """Send a prompt to Ollama ``/api/generate`` and return the model text."""
    url = _generate_url(settings)
    timeout = timeout_s if timeout_s is not None else DEFAULT_GENERATE_TIMEOUT_S
    payload = {
        "model": settings.llm_model,
        "prompt": prompt,
        "stream": False,
    }
    try:
        status, body = http_post(url, json.dumps(payload).encode(), timeout)
    except HTTPError as exc:
        raise LLMError(f"Ollama API returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"Cannot reach Ollama at {settings.llm_base_url}") from exc

    if status < 200 or status >= 300:
        raise LLMError(f"Ollama API returned HTTP {status}")

    decoded: Any = json.loads(body.decode())
    response_text = decoded.get("response")
    if not isinstance(response_text, str):
        raise LLMError("Ollama API generate response missing response text")
    return response_text


__all__ = ["DEFAULT_GENERATE_TIMEOUT_S", "HttpPost", "generate"]
