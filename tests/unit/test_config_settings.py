"""Config resolution seam: five-layer Settings plus layer-attributed errors.

Precedence, highest first: CLI > environment > project file > user file >
code defaults. Tests isolate every file layer under tmp_path so they never
touch a real ~/.gmx-agent/ or a real cwd gmxa.toml.
"""

from pathlib import Path

import pytest

from gmx_agent.config.settings import (
    LogLevel,
    Settings,
    load_settings,
    resolve_settings,
)
from gmx_agent.core.errors import UserInputError


@pytest.fixture(autouse=True)
def _isolate_config_layers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)
    for key in (
        "GMXA_LOG_LEVEL",
        "GMXA_LOG_FILE",
        "GMXA_DEFAULT_BACKEND",
        "GMXA_RUN_ROOT",
        "GMXA_LLM_BASE_URL",
        "GMXA_LLM_MODEL",
        "GMXA_LLM_PROBE_TIMEOUT_S",
        "GMXA_LLM_TAGS_PATH",
        "GMXA_PREFER_GMX",
        "GMXA_LANG",
        "GMXA_LLM_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_defaults_apply_when_no_environment_variables_are_set() -> None:
    settings = Settings()

    assert settings.log_level == LogLevel.INFO
    assert settings.default_backend == "mdanalysis"
    assert settings.run_root == Path("runs")
    assert settings.llm_base_url == "http://127.0.0.1:11434"
    assert settings.llm_model == "llama3.2"
    assert settings.llm_probe_timeout_s == 2.0
    assert settings.llm_tags_path == "api/tags"
    assert settings.llm_generate_timeout_s == 60.0
    assert settings.llm_generate_retry_count == 2
    assert settings.llm_generate_retry_base_s == 0.5
    assert settings.llm_interpretation_timeout_s == 15.0
    assert settings.llm_probe_cache_ttl_s == 30.0
    assert settings.llm_probe_circuit_failure_threshold == 3
    assert settings.llm_probe_circuit_open_s == 60.0
    assert settings.react_max_duration_s == 900.0
    assert settings.tool_result_max_bytes == 65_536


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


def _write_toml(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_highest_layer_wins_when_all_five_set_the_same_key_then_fallbacks_unwind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    user_file = Path.home() / ".gmx-agent" / "gmxa.toml"
    project_file = Path.cwd() / "gmxa.toml"
    _write_toml(user_file, 'default_backend = "gmx"\n')
    _write_toml(project_file, 'default_backend = "auto"\n')
    monkeypatch.setenv("GMXA_DEFAULT_BACKEND", "mdanalysis")

    resolved = resolve_settings(cli_overrides={"default_backend": "auto"})
    assert resolved.settings.default_backend == "auto"
    assert resolved.sources["default_backend"].layer == "cli"

    resolved = resolve_settings()
    assert resolved.settings.default_backend == "mdanalysis"
    assert resolved.sources["default_backend"].layer == "environment"
    assert resolved.sources["default_backend"].origin == "GMXA_DEFAULT_BACKEND"

    monkeypatch.delenv("GMXA_DEFAULT_BACKEND")
    resolved = resolve_settings()
    assert resolved.settings.default_backend == "auto"
    assert resolved.sources["default_backend"].layer == "project"
    assert resolved.sources["default_backend"].origin == str(project_file)

    project_file.unlink()
    resolved = resolve_settings()
    assert resolved.settings.default_backend == "gmx"
    assert resolved.sources["default_backend"].layer == "user"
    assert resolved.sources["default_backend"].origin == str(user_file)

    user_file.unlink()
    resolved = resolve_settings()
    assert resolved.settings.default_backend == "mdanalysis"
    assert resolved.sources["default_backend"].layer == "defaults"
    assert load_settings().default_backend == "mdanalysis"


def test_five_layers_contribute_distinct_fields_in_one_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_file = Path.home() / ".gmx-agent" / "gmxa.toml"
    project_file = Path.cwd() / "gmxa.toml"
    _write_toml(user_file, 'lang = "zh"\n')
    _write_toml(project_file, 'default_backend = "gmx"\n')
    monkeypatch.setenv("GMXA_PREFER_GMX", "true")

    resolved = resolve_settings(cli_overrides={"llm_model": "cli-model"})

    assert resolved.settings.llm_model == "cli-model"
    assert resolved.sources["llm_model"].layer == "cli"
    assert resolved.settings.prefer_gmx is True
    assert resolved.sources["prefer_gmx"].layer == "environment"
    assert resolved.settings.default_backend == "gmx"
    assert resolved.sources["default_backend"].layer == "project"
    assert resolved.settings.lang == "zh"
    assert resolved.sources["lang"].layer == "user"
    assert resolved.settings.log_level == LogLevel.INFO
    assert resolved.sources["log_level"].layer == "defaults"


def test_malformed_project_file_names_the_file_and_key() -> None:
    path = Path.cwd() / "gmxa.toml"
    _write_toml(path, 'log_level = "NOT_A_LEVEL"\n')

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "log_level" in message
    assert "NOT_A_LEVEL" in message
    assert "GMXA_LOG_LEVEL" not in message
    assert "\n" not in message
    assert "errors.pydantic.dev" not in message


def test_malformed_user_file_names_the_file_and_key() -> None:
    path = Path.home() / ".gmx-agent" / "gmxa.toml"
    _write_toml(path, 'log_level = "NOT_A_LEVEL"\n')

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "log_level" in message
    assert "NOT_A_LEVEL" in message
    assert "GMXA_LOG_LEVEL" not in message


def test_malformed_cli_override_names_the_cli_key() -> None:
    with pytest.raises(UserInputError) as exc_info:
        load_settings(cli_overrides={"log_level": "NOT_A_LEVEL"})

    message = str(exc_info.value)
    assert "CLI" in message
    assert "log_level" in message
    assert "NOT_A_LEVEL" in message
    assert "GMXA_LOG_LEVEL" not in message


def test_unknown_cli_override_is_rejected() -> None:
    with pytest.raises(UserInputError) as exc_info:
        load_settings(cli_overrides={"workers": "4"})

    assert "workers" in str(exc_info.value)
    assert "CLI" in str(exc_info.value)


def test_unknown_toml_keys_are_ignored() -> None:
    path = Path.cwd() / "gmxa.toml"
    _write_toml(path, 'workers = 8\ndefault_backend = "mdanalysis"\n')

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "workers" in message


def test_unknown_toml_typo_names_the_file_key_and_closest_field() -> None:
    path = Path.cwd() / "gmxa.toml"
    _write_toml(path, 'deafult_backend = "mdanalysis"\n')

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "deafult_backend" in message
    assert "default_backend" in message


def test_default_backend_auto_is_accepted_from_project_file() -> None:
    _write_toml(Path.cwd() / "gmxa.toml", 'default_backend = "auto"\n')

    settings = load_settings()

    assert settings.default_backend == "auto"


def test_default_backend_rejects_unknown_name() -> None:
    path = Path.cwd() / "gmxa.toml"
    _write_toml(path, 'default_backend = "numpy"\n')

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "default_backend" in message
    assert "numpy" in message


def test_invalid_toml_syntax_names_the_project_file() -> None:
    path = Path.cwd() / "gmxa.toml"
    _write_toml(path, "log_level = [unterminated\n")

    with pytest.raises(UserInputError) as exc_info:
        load_settings()

    message = str(exc_info.value)
    assert str(path) in message
    assert "TOML" in message
