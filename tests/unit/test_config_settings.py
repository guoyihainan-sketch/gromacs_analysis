"""Config resolution seam: the resolved Settings object given environment inputs.

The full five-layer precedence chain (CLI > env > project file > user file >
defaults) is ticket 07's. This only confirms the slice ticket 03 needs: code
defaults, and environment-variable overrides via pydantic-settings.
"""

from pathlib import Path

import pytest

from gmx_agent.config.settings import LogLevel, Settings, load_settings
from gmx_agent.core.errors import UserInputError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("GMXA_LOG_LEVEL", "GMXA_DEFAULT_BACKEND", "GMXA_RUN_ROOT"):
        monkeypatch.delenv(key, raising=False)


def test_defaults_apply_when_no_environment_variables_are_set() -> None:
    settings = Settings()

    assert settings.log_level == LogLevel.INFO
    assert settings.default_backend == "mdanalysis"
    assert settings.run_root == Path("runs")


def test_run_root_environment_variable_overrides_the_code_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "custom-runs"))

    settings = Settings()

    assert settings.run_root == tmp_path / "custom-runs"


def test_environment_variable_overrides_the_code_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMXA_LOG_LEVEL", "DEBUG")

    settings = Settings()

    assert settings.log_level == LogLevel.DEBUG


def test_load_settings_translates_bad_env_var_into_actionable_user_input_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMXA_LOG_LEVEL", "NOT_A_LEVEL")

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert "GMXA_LOG_LEVEL" in message  # the env var the user set, not the field name
    assert "NOT_A_LEVEL" in message  # what they supplied
    assert "\n" not in message  # single line
    assert "input_type=" not in message  # no pydantic internals
    assert "errors.pydantic.dev" not in message  # no pydantic docs URL
