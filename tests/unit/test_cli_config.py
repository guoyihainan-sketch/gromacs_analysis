"""CLI seam for `gmxa config show`: values plus the layer that supplied each."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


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
    ):
        monkeypatch.delenv(key, raising=False)


def test_config_show_exits_zero_and_reports_key_value_and_source_layer() -> None:
    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0
    stdout = result.stdout
    for key in (
        "log_level",
        "log_file",
        "default_backend",
        "run_root",
        "llm_base_url",
        "llm_model",
        "llm_probe_timeout_s",
        "llm_tags_path",
    ):
        assert f"{key}=" in stdout
    assert "source: defaults (code)" in stdout
    assert "log_level=INFO" in stdout
    assert "default_backend=mdanalysis" in stdout
    assert "run_root=runs" in stdout


def test_config_show_names_the_winning_layer_for_each_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    user_file = Path.home() / ".gmx-agent" / "gmxa.toml"
    user_file.parent.mkdir(parents=True)
    user_file.write_text('log_file = "user.log"\n', encoding="utf-8")
    project_file = Path.cwd() / "gmxa.toml"
    project_file.write_text('default_backend = "project-backend"\n', encoding="utf-8")
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "env-runs"))

    result = runner.invoke(app, ["config", "show", "--set", "log_level=DEBUG"])

    assert result.exit_code == 0
    stdout = result.stdout
    assert "log_level=DEBUG" in stdout
    assert "source: cli (log_level)" in stdout
    assert "log_file=user.log" in stdout
    assert f"source: user ({user_file})" in stdout
    assert "default_backend=project-backend" in stdout
    assert f"source: project ({project_file})" in stdout
    assert f"run_root={tmp_path / 'env-runs'}" in stdout
    assert "source: environment (GMXA_RUN_ROOT)" in stdout


def test_config_show_rejects_set_without_equals() -> None:
    result = runner.invoke(app, ["config", "show", "--set", "log_level"])

    assert result.exit_code != 0
    assert "KEY=VALUE" in result.output
    assert "Traceback" not in result.output
