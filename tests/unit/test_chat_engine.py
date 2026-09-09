"""Unit tests for the `cli.chat` turn-resolution and execution seams (ticket 24)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gmx_agent.cli.chat import execute_turn, render_status, resolve_turn_plan
from gmx_agent.config.settings import Settings
from gmx_agent.core.plan import UserPlan
from gmx_agent.core.run_directory import TRACE_FILENAME, read_trace
from gmx_agent.core.session import ChatSession


def _plan_json(*, skill: str, trajectory: str = "traj.dcd", topology: str = "topo.psf") -> str:
    return json.dumps(
        {
            "thought": "test thought",
            "trajectory": trajectory,
            "topology": topology,
            "steps": [
                {"skill": skill, "params": {"demo": True}, "rationale": "because the user asked"}
            ],
        }
    )


def test_resolve_turn_plan_returns_validated_plan() -> None:
    session = ChatSession()

    def fake_generate(_prompt: str) -> str:
        return _plan_json(skill="rmsd")

    plan, _prompt = resolve_turn_plan(
        "analyze RMSD of this trajectory", session, fake_generate, "catalog"
    )

    assert isinstance(plan, UserPlan)
    assert plan.steps[0].skill == "rmsd"


def test_second_turn_prompt_includes_trajectory_set_in_first_turn() -> None:
    """Checklist item: second-round prompt must contain the trajectory the
    first round set, resolved from structured session state (not history)."""
    session = ChatSession()
    session.update_inputs(trajectory=Path("data/traj.dcd"), topology=Path("data/topo.psf"))
    session.record_capability("rmsd")

    captured: dict[str, str] = {}

    def fake_generate(prompt: str) -> str:
        captured["prompt"] = prompt
        return _plan_json(skill="hbond", trajectory="data/traj.dcd", topology="data/topo.psf")

    resolve_turn_plan("now also compute hydrogen bonds", session, fake_generate, "catalog")

    assert "data/traj.dcd" in captured["prompt"]
    assert "data/topo.psf" in captured["prompt"]


def test_resolve_turn_plan_rejects_non_json_output() -> None:
    session = ChatSession()

    def fake_generate(_prompt: str) -> str:
        return "not json"

    from gmx_agent.cli import chat as chat_mod
    from gmx_agent.core.errors import UserInputError

    with pytest.raises(UserInputError) as exc_info:
        resolve_turn_plan("do something", session, fake_generate, "catalog")
    # Dedicated ChatTurnError had zero importers; raise the taxonomy class.
    assert type(exc_info.value) is UserInputError
    assert not hasattr(chat_mod, "ChatTurnError")


@pytest.fixture
def _settings(tmp_path: Path) -> Settings:
    return Settings(run_root=tmp_path / "runs")


def test_execute_turn_creates_run_directory_on_first_call(_settings: Settings) -> None:
    session = ChatSession()
    plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))

    trace_steps = execute_turn(session, plan, settings=_settings, trace_id="abc123456789")

    assert session.run_dir is not None
    assert session.run_dir.is_dir()
    assert trace_steps[0].skill == "rmsd"
    assert trace_steps[0].status == "ok"
    assert "rmsd" in session.completed_capabilities
    assert session.artifacts  # produced artifacts recorded


def test_execute_turn_reuses_same_run_directory_across_turns(_settings: Settings) -> None:
    session = ChatSession()
    first_plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))
    execute_turn(session, first_plan, settings=_settings, trace_id="abc123456789")
    run_dir_after_first = session.run_dir

    second_plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsf")))
    execute_turn(session, second_plan, settings=_settings, trace_id="abc123456789")

    assert session.run_dir == run_dir_after_first
    assert session.completed_capabilities == ["rmsd", "rmsf"]


def test_execute_turn_second_identical_skill_is_cache_hit(_settings: Settings) -> None:
    session = ChatSession()
    plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))
    first = execute_turn(session, plan, settings=_settings, trace_id="abc123456789")
    assert first[0].cache_hit is False

    second = execute_turn(session, plan, settings=_settings, trace_id="abc123456789")

    assert second[0].skill == "rmsd"
    assert second[0].cache_hit is True
    assert session.run_dir is not None
    record = read_trace(session.run_dir)
    assert [step.skill for step in record.steps] == ["rmsd", "rmsd"]
    assert record.steps[0].cache_hit is False
    assert record.steps[1].cache_hit is True


def test_execute_turn_forwards_workers_to_compute(
    _settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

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
    session = ChatSession()
    plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))

    execute_turn(session, plan, settings=_settings, trace_id="abc123456789", workers=3)

    assert seen["n_workers"] == 3


def test_execute_turn_forwards_frame_parallel_to_compute(
    _settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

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
    session = ChatSession()
    plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))

    execute_turn(session, plan, settings=_settings, trace_id="abc123456789", frame_parallel=True)

    assert seen["frame_parallel"] is True


def test_execute_turn_honors_step_timeout(_settings: Settings) -> None:
    from gmx_agent.core.errors import BackendError

    session = ChatSession()
    plan = UserPlan.model_validate(json.loads(_plan_json(skill="rmsd")))

    with pytest.raises(BackendError, match="--step-timeout"):
        execute_turn(session, plan, settings=_settings, trace_id="abc123456789", step_timeout=0.001)


def test_execute_turn_accumulates_trace_steps_instead_of_overwriting(_settings: Settings) -> None:
    session = ChatSession()
    execute_turn(
        session,
        UserPlan.model_validate(json.loads(_plan_json(skill="rmsd"))),
        settings=_settings,
        trace_id="abc123456789",
    )
    execute_turn(
        session,
        UserPlan.model_validate(json.loads(_plan_json(skill="rmsf"))),
        settings=_settings,
        trace_id="abc123456789",
    )

    assert session.run_dir is not None
    record = read_trace(session.run_dir)
    assert [step.skill for step in record.steps] == ["rmsd", "rmsf"]
    assert (session.run_dir / TRACE_FILENAME).is_file()


def test_execute_turn_does_not_reread_trace_on_follow_up(
    _settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[Path] = []

    def _spy_read(run_dir: Path) -> object:
        reads.append(run_dir)
        from gmx_agent.core.run_directory import read_trace as real_read

        return real_read(run_dir)

        monkeypatch.setattr("gmx_agent.core.run_directory.read_trace", _spy_read)

    session = ChatSession()
    execute_turn(
        session,
        UserPlan.model_validate(json.loads(_plan_json(skill="rmsd"))),
        settings=_settings,
        trace_id="abc123456789",
    )
    execute_turn(
        session,
        UserPlan.model_validate(json.loads(_plan_json(skill="rmsf"))),
        settings=_settings,
        trace_id="abc123456789",
    )
    execute_turn(
        session,
        UserPlan.model_validate(json.loads(_plan_json(skill="gyrate"))),
        settings=_settings,
        trace_id="abc123456789",
    )
    assert reads == []
    assert session.run_dir is not None
    assert [step.skill for step in read_trace(session.run_dir).steps] == ["rmsd", "rmsf", "gyrate"]


def test_render_status_reports_completed_analyses_and_artifact_locations() -> None:
    session = ChatSession()
    session.record_capability("rmsd")
    from gmx_agent.core.artifact import Artifact

    session.artifacts.append(
        Artifact(
            kind="timeseries",
            path=Path("artifacts/rmsd/rmsd_timeseries.json"),
            producer="rmsd",
            units="nm",
            meta={},
            fingerprint="abc",
        )
    )

    status = render_status(session)

    assert "rmsd" in status
    assert "artifacts/rmsd/rmsd_timeseries.json" in status
