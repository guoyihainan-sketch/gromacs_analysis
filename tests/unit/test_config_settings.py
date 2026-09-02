"""Config resolution seam: the resolved Settings object given environment inputs.

The full five-layer precedence chain (CLI > env > project file > user file >
defaults) is ticket 07's. This only confirms the slice ticket 03 needs: code
defaults, and environment-variable overrides via pydantic-settings.
"""

import pytest

from gmx_agent.config.settings import LogLevel, Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("GMXA_LOG_LEVEL", "GMXA_DEFAULT_BACKEND", "GMXA_WORKERS"):
        monkeypatch.delenv(key, raising=False)


def test_defaults_apply_when_no_environment_variables_are_set() -> None:
    settings = Settings()

    assert settings.log_level == LogLevel.INFO
    assert settings.default_backend == "mdanalysis"
    assert settings.workers == 1


def test_environment_variable_overrides_the_code_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMXA_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("GMXA_WORKERS", "4")

    settings = Settings()

    assert settings.log_level == LogLevel.DEBUG
    assert settings.workers == 4


def test_workers_must_be_at_least_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMXA_WORKERS", "0")

    with pytest.raises(ValueError):
        Settings()
