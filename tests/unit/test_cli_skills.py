"""CLI process-boundary tests for `gmxa skills list` / `gmxa skills show`."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.skills.discovery import FailedEntrypointSkill
from gmx_agent.skills.registry import all_skills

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


def test_skills_json_schema_properties_match_params_model_fields() -> None:
    """Every registered skill's JSON tool schema must be Params, not a parallel table."""
    for name, skill_cls in all_skills().items():
        result = runner.invoke(app, ["skills", "show", name, "--output", "json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout)
        properties = payload["parameters"]["properties"]
        assert set(properties) == set(skill_cls.Params.model_fields), name
        assert payload["name"] == name
        assert payload["description"] == skill_cls.description
        assert payload["parameters"] == skill_cls.Params.model_json_schema()
        assert payload["requires"] == list(skill_cls.requires)
        assert payload["produces"] == list(skill_cls.produces)
        assert payload["required_capabilities"] == sorted(
            capability.value for capability in skill_cls.required_capabilities
        )
        assert payload["supports_frame_parallel"] is skill_cls.supports_frame_parallel
        assert payload["calls_backend"] is skill_cls.calls_backend
        assert payload["validation"]


def test_skills_list_json_includes_every_registered_skill_schema() -> None:
    result = runner.invoke(app, ["skills", "list", "--output", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    listed = {item["name"]: item for item in payload["skills"]}
    assert set(listed) == set(all_skills())
    for name, skill_cls in all_skills().items():
        assert set(listed[name]["parameters"]["properties"]) == set(skill_cls.Params.model_fields)
