"""LLM service availability — optional orchestration, never required for analysis."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError
from gmx_agent.llm.probe import fetch_ollama_tags, probe_ollama_available

LLM_UNAVAILABLE_HINT = (
    "LLM features need a local inference service. Optional setup: scripts/setup_ollama.sh"
)


@dataclass
class _ProbeCacheState:
    cached_result: bool | None = None
    cached_at: float = 0.0
    consecutive_failures: int = 0
    circuit_open_until: float = 0.0


_probe_cache: dict[tuple[str, str], _ProbeCacheState] = {}


def reset_probe_cache() -> None:
    """Clear TTL cache and circuit-breaker state (for tests)."""
    _probe_cache.clear()


def _cache_key(settings: Settings) -> tuple[str, str]:
    return (settings.llm_base_url, settings.llm_model)


def _model_in_tags(model: str, tags: Sequence[str]) -> bool:
    wanted = model.strip()
    if not wanted:
        return False
    return any(tag == wanted or tag.startswith(f"{wanted}:") for tag in tags)


def is_llm_available(
    settings: Settings,
    *,
    probe: Callable[[Settings], bool] = probe_ollama_available,
    fetch_tags: Callable[[Settings], list[str]] = fetch_ollama_tags,
) -> bool:
    now = time.monotonic()
    state = _probe_cache.setdefault(_cache_key(settings), _ProbeCacheState())

    if now < state.circuit_open_until:
        return False

    ttl = settings.llm_probe_cache_ttl_s
    if state.cached_result is not None and ttl > 0 and (now - state.cached_at) < ttl:
        return state.cached_result

    result = probe(settings)
    if result:
        try:
            tags = fetch_tags(settings)
        except LLMError:
            result = False
        else:
            result = _model_in_tags(settings.llm_model, tags)

    state.cached_result = result
    state.cached_at = now

    if result:
        state.consecutive_failures = 0
    else:
        state.consecutive_failures += 1
        if state.consecutive_failures >= settings.llm_probe_circuit_failure_threshold:
            state.circuit_open_until = now + settings.llm_probe_circuit_open_s

    return result


__all__ = ["LLM_UNAVAILABLE_HINT", "is_llm_available", "reset_probe_cache"]
