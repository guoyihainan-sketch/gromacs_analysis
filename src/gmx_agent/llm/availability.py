"""LLM service availability — optional orchestration, never required for analysis."""

from __future__ import annotations

from collections.abc import Callable

from gmx_agent.config.settings import Settings
from gmx_agent.llm.probe import probe_ollama_available

LLM_UNAVAILABLE_HINT = (
    "LLM features need a local inference service. Optional setup: scripts/setup_ollama.sh"
)


def is_llm_available(
    settings: Settings,
    *,
    probe: Callable[[Settings], bool] = probe_ollama_available,
) -> bool:
    return probe(settings)
