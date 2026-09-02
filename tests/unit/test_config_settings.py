"""Config resolution seam: the resolved Settings object given environment inputs.

The full five-layer precedence chain (CLI > env > project file > user file >
defaults) is ticket 07's. This only confirms the slice ticket 03 needs: code
defaults, and environment-variable overrides via pydantic-settings.
"""

import pytest

from gmx_agent.config.settings import LogLevel, Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("GMXA_LOG_LEVEL", "GMXA_DEFAULT_BACKEND"):
        monkeypatch.delenv(key, raising=False)


def test_defaults_apply_when_no_environment_variables_are_set() -> None:
    settings = Settings()

    assert settings.log_level == LogLevel.INFO
    assert settings.default_backend == "mdanalysis"


def test_environment_variable_overrides_the_code_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMXA_LOG_LEVEL", "DEBUG")

    settings = Settings()

    assert settings.log_level == LogLevel.DEBUG
