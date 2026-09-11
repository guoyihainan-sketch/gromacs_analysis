"""Inherited GMXA_* must not leak into Settings during the test suite.

A developer who exported a Settings-backed variable before `pytest` used to
poison every file whose local `_isolate_config_layers` forgot that key.
`GMXA_TOOL_RESULT_MAX_BYTES` was the worst offender: only one of seven copies
cleared it. This module plants that leak the way a shell export does — before
function-scoped isolation — and then checks `load_settings()` / `Settings()`
for the documented code default (65536), not a recomputed env-var list.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from gmx_agent.config.settings import Settings, load_settings

# Distinct from the code default of 65536.
_LEAKED_TOOL_RESULT_MAX_BYTES = "12345"


@pytest.fixture(scope="module", autouse=True)
def _plant_inherited_tool_result_max_bytes() -> Iterator[None]:
    patcher = pytest.MonkeyPatch()
    patcher.setenv("GMXA_TOOL_RESULT_MAX_BYTES", _LEAKED_TOOL_RESULT_MAX_BYTES)
    yield
    patcher.undo()


def test_inherited_tool_result_max_bytes_does_not_reach_settings() -> None:
    settings = Settings()

    assert settings.tool_result_max_bytes == 65_536


def test_inherited_tool_result_max_bytes_does_not_reach_load_settings() -> None:
    settings = load_settings()

    assert settings.tool_result_max_bytes == 65_536


def test_explicit_setenv_after_isolation_still_reaches_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMXA_TOOL_RESULT_MAX_BYTES", "4096")

    assert Settings().tool_result_max_bytes == 4096
    assert load_settings().tool_result_max_bytes == 4096
