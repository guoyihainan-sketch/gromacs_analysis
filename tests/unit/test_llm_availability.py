"""Public availability seam for optional LLM orchestration."""

from __future__ import annotations

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.llm.availability import (
    LLM_UNAVAILABLE_HINT,
    is_llm_available,
    reset_probe_cache,
)


@pytest.fixture(autouse=True)
def _clear_probe_cache() -> None:
    reset_probe_cache()
    yield
    reset_probe_cache()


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


def test_is_llm_available_caches_probe_result_within_ttl() -> None:
    settings = Settings(llm_probe_cache_ttl_s=60.0)
    calls: list[int] = []

    def counting_probe(_settings: Settings) -> bool:
        calls.append(1)
        return True

    assert is_llm_available(settings, probe=counting_probe) is True
    assert is_llm_available(settings, probe=counting_probe) is True
    assert len(calls) == 1


def test_is_llm_available_refreshes_cache_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(llm_probe_cache_ttl_s=10.0)
    calls: list[int] = []
    clock = {"t": 100.0}

    monkeypatch.setattr("gmx_agent.llm.availability.time.monotonic", lambda: clock["t"])

    def counting_probe(_settings: Settings) -> bool:
        calls.append(1)
        return True

    assert is_llm_available(settings, probe=counting_probe) is True
    clock["t"] += 5.0
    assert is_llm_available(settings, probe=counting_probe) is True
    assert len(calls) == 1

    clock["t"] += 6.0
    assert is_llm_available(settings, probe=counting_probe) is True
    assert len(calls) == 2


def test_is_llm_available_opens_circuit_after_consecutive_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_probe_cache_ttl_s=0.0,
        llm_probe_circuit_failure_threshold=2,
        llm_probe_circuit_open_s=30.0,
    )
    calls: list[int] = []
    clock = {"t": 0.0}

    monkeypatch.setattr("gmx_agent.llm.availability.time.monotonic", lambda: clock["t"])

    def failing_probe(_settings: Settings) -> bool:
        calls.append(1)
        return False

    assert is_llm_available(settings, probe=failing_probe) is False
    assert is_llm_available(settings, probe=failing_probe) is False
    assert len(calls) == 2

    assert is_llm_available(settings, probe=failing_probe) is False
    assert len(calls) == 2


def test_reset_probe_cache_clears_cached_state(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(llm_probe_cache_ttl_s=3600.0)
    calls: list[int] = []

    def counting_probe(_settings: Settings) -> bool:
        calls.append(1)
        return True

    assert is_llm_available(settings, probe=counting_probe) is True
    reset_probe_cache()
    assert is_llm_available(settings, probe=counting_probe) is True
    assert len(calls) == 2
