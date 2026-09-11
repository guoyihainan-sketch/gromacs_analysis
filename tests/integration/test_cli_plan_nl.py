"""Integration: ``gmxa plan "<nl request>"`` with injectable LLM (ticket 23)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _valid_plan_response(*, skill: str = "rmsd") -> str:
    import json as json_mod

    return json_mod.dumps(
        {
            "thought": "Stability check.",
            "trajectory": "traj.dcd",
            "topology": "topo.psf",
            "steps": [
                {
                    "skill": skill,
                    "params": {"demo": True},
                    "rationale": "Backbone RMSD.",
                }
            ],
        }
    )


def test_plan_nl_without_llm_service_exits_with_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "gmx_agent.cli.plan.is_llm_available",
        lambda _settings: False,
    )

    result = runner.invoke(app, ["plan", "check trajectory stability"])

    assert result.exit_code != 0
    assert LLM_UNAVAILABLE_HINT.strip() in result.output.strip()


def test_plan_from_file_still_works_without_llm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "gmx_agent.llm.availability.probe_ollama_available",
        lambda _settings: False,
    )
    plan_path = tmp_path / "plan.yaml"
    plan_path.write_text(
        yaml.safe_dump(
            {
                "trajectory": "traj.dcd",
                "topology": "topo.psf",
                "thought": "demo",
                "steps": [
                    {
                        "skill": "rmsd",
                        "params": {"demo": True},
                        "rationale": "smoke",
                    }
                ],
            }
        )
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "rmsd" in result.stdout


def test_plan_nl_and_from_file_mutually_exclusive(tmp_path: Path) -> None:
    plan_path = tmp_path / "plan.yaml"
    plan_path.write_text("thought: x\nsteps: []\n")

    result = runner.invoke(
        app,
        ["plan", "analyze", "--from-file", str(plan_path)],
    )

    assert result.exit_code != 0
    assert "not both" in result.output.lower() or "either" in result.output.lower()


def test_plan_nl_dry_run_prints_retry_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        if len(calls) == 1:
            return _valid_plan_response(skill="invalid-skill-xyz")
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "check stability and hydrogen bonds", "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert len(calls) == 2
    assert "attempt" in result.stdout.lower() or "retry" in result.stdout.lower()
    assert "rmsd" in result.stdout


def test_plan_nl_dry_run_degraded_lists_candidate_skills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)

    def always_invalid(_prompt: str, **_kwargs: object) -> str:
        return _valid_plan_response(skill="always-invalid-skill-name")

    monkeypatch.setattr("gmx_agent.cli.plan.generate", always_invalid)

    result = runner.invoke(app, ["plan", "do analysis", "--dry-run"])

    assert result.exit_code != 0, result.output
    assert "rmsd" in result.output
    assert "degrad" in result.output.lower() or "Could not produce a valid plan" in result.output


def test_plan_nl_degraded_reports_failure_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)

    def always_invalid(_prompt: str, **_kwargs: object) -> str:
        return _valid_plan_response(skill="always-invalid-skill-name")

    monkeypatch.setattr("gmx_agent.cli.plan.generate", always_invalid)

    result = runner.invoke(app, ["plan", "do analysis", "--dry-run"])

    assert result.exit_code != 0, result.output
    degradation = "Could not produce a valid plan after 4 attempts"
    assert result.output.count(degradation) == 1


def test_plan_nl_degraded_writes_run_directory_with_plan_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)

    def always_invalid(_prompt: str, **_kwargs: object) -> str:
        return _valid_plan_response(skill="always-invalid-skill-name")

    monkeypatch.setattr("gmx_agent.cli.plan.generate", always_invalid)

    result = runner.invoke(app, ["plan", "do analysis"])

    assert result.exit_code != 0
    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 1
    plan_json = json.loads((run_dirs[0] / "plan.json").read_text())
    assert plan_json["generation"]["mode"] == "natural_language"
    assert plan_json["generation"]["degraded"] is True
    assert plan_json["generation"]["attempt_count"] == 4
    assert plan_json["steps"] == []


def test_plan_nl_execute_writes_generation_metadata_to_plan_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.plan.generate",
        lambda _prompt, **_kwargs: _valid_plan_response(),
    )

    result = runner.invoke(app, ["plan", "run rmsd demo"])

    assert result.exit_code == 0, result.output
    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 1
    plan_json = json.loads((run_dirs[0] / "plan.json").read_text())
    assert plan_json["generation"]["mode"] == "natural_language"
    assert plan_json["generation"]["attempt_count"] == 1
    assert plan_json["generation"]["degraded"] is False
