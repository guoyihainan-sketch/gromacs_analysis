"""Public availability seam for optional LLM orchestration."""

from __future__ import annotations

from gmx_agent.config.settings import Settings
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available


def test_is_llm_available_delegates_to_injected_probe() -> None:
    settings = Settings()
    seen: list[Settings] = []

    def fake_probe(arg: Settings) -> bool:
        seen.append(arg)
        return True

    assert is_llm_available(settings, probe=fake_probe) is True
    assert seen == [settings]


def test_llm_unavailable_hint_references_optional_install_script() -> None:
    assert "setup_ollama.sh" in LLM_UNAVAILABLE_HINT
