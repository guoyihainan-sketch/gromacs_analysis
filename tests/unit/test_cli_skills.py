"""CLI process-boundary tests for `gmxa skills list` / `gmxa skills show`."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.skills.discovery import FailedEntrypointSkill

runner = CliRunner()


def test_skills_list_includes_rmsd_with_summary_and_validation_status() -> None:
    result = runner.invoke(app, ["skills", "list"])

    assert result.exit_code == 0
    assert "rmsd" in result.stdout
    assert "root-mean-square deviation" in result.stdout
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


def test_skills_list_warns_about_failed_third_party_entry_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A broken third-party plugin must not fail `gmxa skills list` -- it
    shows up as a warning alongside the skills that did load."""
    monkeypatch.setattr(
        "gmx_agent.cli.skills.failed_entrypoint_skills",
        lambda: [FailedEntrypointSkill(name="broken-plugin", reason="boom: cannot import")],
    )

    result = runner.invoke(app, ["skills", "list"])

    assert result.exit_code == 0
    assert "rmsd" in result.stdout  # built-in skills still listed
    assert "broken-plugin" in result.stdout
    assert "boom: cannot import" in result.stdout
