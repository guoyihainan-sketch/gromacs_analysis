"""CLI process-boundary tests for `gmxa skills list` / `gmxa skills show`."""

from __future__ import annotations

from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


def test_skills_list_includes_rmsd_with_summary_and_validation_status() -> None:
    result = runner.invoke(app, ["skills", "list"])

    assert result.exit_code == 0
    assert "rmsd" in result.stdout
    assert "Root-mean-square deviation" in result.stdout
    assert "[integration-tested]" in result.stdout


def test_skills_show_rmsd_includes_body_and_parameter_table() -> None:
    result = runner.invoke(app, ["skills", "show", "rmsd"])

    assert result.exit_code == 0
    assert result.stdout.count("# rmsd") == 1
    assert "requires:" in result.stdout
    assert "produces: timeseries" in result.stdout
    assert "--selection" in result.stdout
    assert "--demo" in result.stdout


def test_skills_show_unknown_name_is_actionable_user_error() -> None:
    result = runner.invoke(app, ["skills", "show", "does-not-exist"])

    assert result.exit_code != 0
    assert "rmsd" in result.output  # lists known skills
