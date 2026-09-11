"""Integration tests for `gmxa chat` (ticket 24)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT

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
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_chat_exits_one_with_install_hint_when_llm_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "gmx_agent.llm.availability.probe_ollama_available",
        lambda _settings: False,
    )

    result = runner.invoke(app, ["chat"])

    assert result.exit_code == 1, result.output
    assert LLM_UNAVAILABLE_HINT.strip() in result.stdout.strip()
    assert "Traceback" not in result.output
    assert "not implemented" not in result.output


def _plan_json(*, skill: str, params: dict[str, object] | None = None) -> str:
    return json.dumps(
        {
            "thought": "demo analysis",
            "trajectory": "demo.dcd",
            "topology": "demo.psf",
            "steps": [
                {
                    "skill": skill,
                    "params": params or {"demo": True},
                    "rationale": "user asked for it",
                }
            ],
        }
    )


def test_chat_two_turns_reuse_run_directory_and_accumulate_artifacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    responses = iter([_plan_json(skill="rmsd"), _plan_json(skill="rmsf")])
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: next(responses))

    result = runner.invoke(
        app,
        ["chat"],
        input="analyze the RMSD of this trajectory\nnow also compute RMSF\nexit\n",
    )

    assert result.exit_code == 0, result.output
    assert "rmsd: ok" in result.output
    assert "rmsf: ok" in result.output

    runs_dir = Path.cwd()  # cwd was chdir'd to tmp_path by the fixture
    run_dirs = list((runs_dir / "runs").iterdir())
    assert len(run_dirs) == 1, "both turns must land in the same run directory"
    trace = json.loads((run_dirs[0] / "trace.json").read_text())
    assert [step["skill"] for step in trace["steps"]] == ["rmsd", "rmsf"]


def test_chat_workers_flag_reaches_compute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json(skill="rmsd")
    )
    seen: dict[str, int | None] = {}
    original = MDAnalysisBackend.compute_rmsd

    def spy(
        self: MDAnalysisBackend,
        *args: object,
        n_workers: int | None = None,
        **kwargs: object,
    ) -> object:
        seen["n_workers"] = n_workers
        return original(self, *args, n_workers=n_workers, **kwargs)

    monkeypatch.setattr(MDAnalysisBackend, "compute_rmsd", spy)
    result = runner.invoke(app, ["chat", "--workers", "3"], input="analyze RMSD\nexit\n")

    assert result.exit_code == 0, result.output
    assert seen["n_workers"] == 3


def test_chat_frame_parallel_flag_reaches_compute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json(skill="rmsd")
    )
    seen: dict[str, bool] = {}
    original = MDAnalysisBackend.compute_rmsd

    def spy(
        self: MDAnalysisBackend,
        *args: object,
        frame_parallel: bool = False,
        **kwargs: object,
    ) -> object:
        seen["frame_parallel"] = frame_parallel
        return original(self, *args, frame_parallel=frame_parallel, **kwargs)

    monkeypatch.setattr(MDAnalysisBackend, "compute_rmsd", spy)
    result = runner.invoke(app, ["chat", "--frame-parallel"], input="analyze RMSD\nexit\n")

    assert result.exit_code == 0, result.output
    assert seen["frame_parallel"] is True


def test_chat_backend_flag_is_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    from gmx_agent.backends.resolution import resolve_run_backend as real_resolve

    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json(skill="rmsd")
    )
    seen: list[str] = []

    def spy(requested: str, **kwargs: object) -> object:
        seen.append(requested)
        return real_resolve(requested, **kwargs)

    monkeypatch.setattr("gmx_agent.backends.resolution.resolve_run_backend", spy)
    result = runner.invoke(app, ["chat", "--backend", "gmx"], input="analyze RMSD\nexit\n")

    assert result.exit_code == 0, result.output
    assert "gmx" in seen


def test_chat_status_command_reports_completed_analyses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json(skill="rmsd")
    )

    result = runner.invoke(
        app,
        ["chat"],
        input="analyze the RMSD of this trajectory\nstatus\nexit\n",
    )

    assert result.exit_code == 0, result.output
    assert "completed analyses: rmsd" in result.output
    assert "rmsd_timeseries.json" in result.output


def test_chat_resume_session_reuses_run_directory_and_completed_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    responses = iter([_plan_json(skill="rmsd"), _plan_json(skill="rmsf")])
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: next(responses))

    first = runner.invoke(
        app,
        ["chat"],
        input="analyze the RMSD of this trajectory\nexit\n",
    )
    assert first.exit_code == 0, first.output
    run_dirs = list((Path.cwd() / "runs").iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    assert (run_dir / "session.json").is_file()

    second = runner.invoke(
        app,
        ["chat", "--resume-session", str(run_dir)],
        input="status\nnow also compute RMSF\nexit\n",
    )
    assert second.exit_code == 0, second.output
    assert "completed analyses: rmsd" in second.output
    assert "rmsf: ok" in second.output
    assert list((Path.cwd() / "runs").iterdir()) == [run_dir]
    trace = json.loads((run_dir / "trace.json").read_text())
    assert [step["skill"] for step in trace["steps"]] == ["rmsd", "rmsf"]


def test_chat_reports_model_error_without_crashing_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: "not valid json")

    result = runner.invoke(app, ["chat"], input="do something\nexit\n")

    # Failed turns must surface to scripted callers after a normal session end.
    assert result.exit_code == 1, result.output
    assert "error:" in result.output
    assert "Traceback" not in result.output


def test_chat_keyboard_interrupt_during_execute_turn_exits_130_with_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.core.run_directory import (
        MANIFEST_FILENAME,
        PLAN_FILENAME,
        REPORT_FILENAME,
        TRACE_FILENAME,
    )
    from gmx_agent.core.run_lifecycle import execute_plan as real_execute_plan

    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    responses = iter([_plan_json(skill="rmsd"), _plan_json(skill="rmsf")])
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: next(responses))

    calls = {"n": 0}

    def interrupt_on_second_turn(*args: object, **kwargs: object) -> None:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise KeyboardInterrupt
        real_execute_plan(*args, **kwargs)

    monkeypatch.setattr("gmx_agent.core.run_lifecycle.execute_plan", interrupt_on_second_turn)

    result = runner.invoke(
        app,
        ["chat"],
        input="analyze the RMSD of this trajectory\nnow also compute RMSF\n",
    )

    assert result.exit_code == 130, result.output
    run_dirs = list((Path.cwd() / "runs").iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    for filename in (MANIFEST_FILENAME, PLAN_FILENAME, TRACE_FILENAME, REPORT_FILENAME):
        assert (run_dir / filename).is_file()
    trace = json.loads((run_dir / TRACE_FILENAME).read_text())
    steps = {step["skill"]: step for step in trace["steps"]}
    assert steps["rmsd"]["status"] == "ok"
    assert any(step["status"] == "interrupted" for step in trace["steps"])
    assert (run_dir / REPORT_FILENAME).read_text()


def test_chat_accepts_output_json_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json(skill="rmsd")
    )

    result = runner.invoke(app, ["chat", "--output", "json"], input="analyze RMSD\nexit\n")

    assert result.exit_code == 0, result.output
    assert "No such option" not in result.output


def test_chat_failed_turn_then_eof_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: "not valid json")

    result = runner.invoke(app, ["chat"], input="do something\n")

    assert result.exit_code == 1, result.output
    assert "error:" in result.output
    assert "Traceback" not in result.output
