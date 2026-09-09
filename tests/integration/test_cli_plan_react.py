"""Integration: ``gmxa plan "<request>" --react`` (ticket 25).

Experimental autonomous mode, off by default -- see `core/react.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.core.react import DEFAULT_MAX_STEPS, REACT_TRACE_FILENAME
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _run_rmsd_action() -> str:
    return json.dumps(
        {
            "done": False,
            "skill": "rmsd",
            "params": {"demo": True},
            "rationale": "check backbone stability",
        }
    )


def _done_action(summary: str = "analysis complete") -> str:
    return json.dumps({"done": True, "summary": summary})


def test_react_without_llm_service_exits_with_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: False)

    result = runner.invoke(app, ["plan", "check stability", "--react"])

    assert result.exit_code != 0
    assert LLM_UNAVAILABLE_HINT.strip() in result.output.strip()


def test_react_and_from_file_are_incompatible(tmp_path: Path) -> None:
    plan_path = tmp_path / "plan.yaml"
    plan_path.write_text("thought: x\nsteps: []\n")

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--react"])

    assert result.exit_code != 0
    assert "--react" in result.output


def test_react_and_dry_run_are_incompatible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)

    result = runner.invoke(app, ["plan", "check stability", "--react", "--dry-run"])

    assert result.exit_code != 0
    assert "--react" in result.output


def test_react_runs_a_skill_then_stops_on_declared_completion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    responses = [_run_rmsd_action(), _done_action("rmsd computed and stable")]
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return responses[len(calls) - 1]

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(app, ["plan", "check trajectory stability", "--react"])

    assert result.exit_code == 0, result.output
    assert len(calls) == 2
    assert "rmsd" in result.stdout
    assert "declared done" in result.stdout.lower()

    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 1
    trace_path = run_dirs[0] / REACT_TRACE_FILENAME
    assert trace_path.is_file()
    trace = json.loads(trace_path.read_text())
    assert trace["stopped_reason"] == "declared_done"
    assert trace["step_limit_hit"] is False


def test_react_honors_backend_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from gmx_agent.backends.resolution import resolve_run_backend as real_resolve

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    responses = [_run_rmsd_action(), _done_action("rmsd computed")]
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return responses[len(calls) - 1]

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)
    seen: list[str] = []

    def spy(requested: str, **kwargs: object) -> object:
        seen.append(requested)
        return real_resolve(requested, **kwargs)

    monkeypatch.setattr("gmx_agent.backends.resolution.resolve_run_backend", spy)
    result = runner.invoke(
        app, ["plan", "check trajectory stability", "--react", "--backend", "gmx"]
    )

    assert result.exit_code == 0, result.output
    assert "gmx" in seen


def test_react_forced_stop_at_step_limit_warns_and_writes_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def never_done(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _run_rmsd_action()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", never_done)

    result = runner.invoke(app, ["plan", "keep checking forever", "--react"])

    assert result.exit_code == 0, result.output
    assert len(calls) == DEFAULT_MAX_STEPS
    assert "warning" in result.stdout.lower()
    assert str(DEFAULT_MAX_STEPS) in result.stdout

    run_dirs = list((tmp_path / "runs").iterdir())
    trace = json.loads((run_dirs[0] / REACT_TRACE_FILENAME).read_text())
    assert trace["step_limit_hit"] is True
    assert trace["step_count"] == DEFAULT_MAX_STEPS


def test_react_max_steps_is_configurable_via_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def never_done(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _run_rmsd_action()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", never_done)

    result = runner.invoke(app, ["plan", "keep checking forever", "--react", "--max-steps", "3"])

    assert result.exit_code == 0, result.output
    assert len(calls) == 3

    run_dirs = list((tmp_path / "runs").iterdir())
    trace = json.loads((run_dirs[0] / REACT_TRACE_FILENAME).read_text())
    assert trace["step_count"] == 3
    assert trace["max_steps"] == 3


def test_default_plan_path_never_enters_react_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression anchor: without --react, plan_command must not touch the
    react machinery at all -- the deterministic plan-then-execute path is
    the repository default and must be unaffected by this ticket."""

    def _fail_if_called(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("run_react_loop must not be called without --react")

    monkeypatch.setattr("gmx_agent.cli.plan.run_react_loop", _fail_if_called)
    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        return json.dumps(
            {
                "thought": "Stability check.",
                "trajectory": "traj.dcd",
                "topology": "topo.psf",
                "steps": [
                    {"skill": "rmsd", "params": {"demo": True}, "rationale": "Backbone RMSD."}
                ],
            }
        )

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(app, ["plan", "check stability", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "rmsd" in result.stdout
