"""Ollama HTTP generate client with injectable transport."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from http.client import HTTPException
from typing import Any, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError

HttpPost = Callable[[str, bytes, float], tuple[int, bytes]]
Sleep = Callable[[float], None]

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


def _retry_backoff_s(settings: Settings, attempt: int) -> float:
    return cast(float, settings.llm_generate_retry_base_s * (2**attempt))


def generate(
    prompt: str,
    *,
    settings: Settings,
    http_post: HttpPost = _default_http_post,
    timeout_s: float | None = None,
    sleep: Sleep = time.sleep,
) -> str:
    """Send a prompt to Ollama ``/api/generate`` and return the model text.

    Retries transient failures (connection errors, timeouts, HTTP 5xx) up to
    ``settings.llm_generate_retry_count`` times with exponential backoff.
    HTTP 4xx responses are not retried.

    Worst-case wall time is roughly ``(retry_count + 1) * timeout`` plus the
    sum of backoff intervals between attempts.
    """
    url = _generate_url(settings)
    timeout = timeout_s if timeout_s is not None else settings.llm_generate_timeout_s
    payload = {
        "model": settings.llm_model,
        "prompt": prompt,
        "stream": False,
    }
    body_bytes = json.dumps(payload).encode()
    max_attempts = settings.llm_generate_retry_count + 1

    for attempt in range(max_attempts):
        try:
            status, body = http_post(url, body_bytes, timeout)
        except HTTPError as exc:
            if 400 <= exc.code < 500:
                raise LLMError(f"Ollama API returned HTTP {exc.code}") from exc
            if attempt + 1 >= max_attempts:
                raise LLMError(f"Ollama API returned HTTP {exc.code}") from exc
            sleep(_retry_backoff_s(settings, attempt))
            continue
        except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
            if attempt + 1 >= max_attempts:
                raise LLMError(f"Cannot reach Ollama at {settings.llm_base_url}") from exc
            sleep(_retry_backoff_s(settings, attempt))
            continue

        if 400 <= status < 500:
            raise LLMError(f"Ollama API returned HTTP {status}")
        if status < 200 or status >= 300:
            if attempt + 1 >= max_attempts:
                raise LLMError(f"Ollama API returned HTTP {status}")
            sleep(_retry_backoff_s(settings, attempt))
            continue

        try:
            decoded: Any = json.loads(body.decode())
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LLMError(f"Ollama API generate response is not valid JSON: {exc}") from exc
        response_text = decoded.get("response")
        if not isinstance(response_text, str):
            raise LLMError("Ollama API generate response missing response text")
        return response_text

    raise LLMError(f"Cannot reach Ollama at {settings.llm_base_url}")


__all__ = ["DEFAULT_GENERATE_TIMEOUT_S", "HttpPost", "Sleep", "generate"]
