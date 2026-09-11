"""Run lifecycle seam: exception-path metadata must keep parsed inputs."""

from __future__ import annotations

import inspect
import json
from pathlib import Path

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.errors import BackendError
from gmx_agent.core.orchestrator import PlanExecutionHooks, StepExecution
from gmx_agent.core.run_directory import MANIFEST_FILENAME, TRACE_FILENAME
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    StartedRun,
    apply_backend_warnings,
    execute_plan,
    persist_exception_failure,
)
from gmx_agent.core.skill import SkillResult, SkillStatus


def test_execute_plan_hooks_are_typed_like_plan_execution_hooks() -> None:
    """Public hooks must match PlanExecutionHooks; Any is a mypy-strict hole."""
    execute_params = inspect.signature(execute_plan).parameters
    hook_params = inspect.signature(PlanExecutionHooks).parameters
    for name in ("on_step_cached", "on_step_start", "on_step_done"):
        annotation = execute_params[name].annotation
        text = annotation if isinstance(annotation, str) else str(annotation)
        assert "Any" not in text
        assert annotation == hook_params[name].annotation


def test_persist_exception_failure_records_parsed_input_files(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    trajectory = tmp_path / "traj.dcd"
    input_file = InputFile(path=trajectory, size_bytes=42, mtime_ns=123)
    started = StartedRun(
        run_dir=run_dir,
        created_at="2026-01-01T00:00:00+00:00",
        backend=resolve_backend("mdanalysis"),
        backend_warnings=(),
        resumed_from=None,
        plan=ExecutionPlan(
            targets=("rmsd",),
            layers=(("rmsd",),),
            steps=(PlanStep(skill="rmsd", requires=(), auto_added=False),),
        ),
    )

    persist_exception_failure(
        started,
        trace_id="exc-trace",
        settings=Settings(),
        duration_s=0.1,
        error=BackendError("boom"),
        input_files=[input_file],
    )

    data = json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert data["inputs"] == [
        {"path": str(trajectory), "size_bytes": 42, "mtime_ns": 123},
    ]


def test_persist_exception_failure_keeps_completed_steps(tmp_path: Path) -> None:
    """An uncaught exception must append a synthetic failure, not wipe OK steps."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    started = StartedRun(
        run_dir=run_dir,
        created_at="2026-01-01T00:00:00+00:00",
        backend=resolve_backend("mdanalysis"),
        backend_warnings=(),
        resumed_from=None,
        plan=ExecutionPlan(
            targets=("rmsd", "rmsf"),
            layers=(("rmsd",), ("rmsf",)),
            steps=(
                PlanStep(skill="rmsd", requires=(), auto_added=False),
                PlanStep(skill="rmsf", requires=(), auto_added=False),
            ),
        ),
    )
    completed = StepExecution(
        skill="rmsd",
        result=SkillResult(
            skill="rmsd",
            status=SkillStatus.OK,
            metrics={},
            backend_used="mdanalysis",
            duration_s=0.4,
        ),
        error=None,
        duration_s=0.4,
        fingerprint="ok-step-fingerprint-literal-001",
        input_files=(),
    )

    persist_exception_failure(
        started,
        trace_id="keep-steps-trace",
        settings=Settings(),
        executions=[completed],
        duration_s=0.25,
        error=BackendError("uncaught boom"),
    )

    trace = json.loads((run_dir / TRACE_FILENAME).read_text(encoding="utf-8"))
    steps = trace["steps"]
    assert len(steps) == 2
    assert steps[0]["skill"] == "rmsd"
    assert steps[0]["status"] == "ok"
    assert steps[0]["fingerprint"] == "ok-step-fingerprint-literal-001"
    assert steps[1]["skill"] == "<run>"
    assert steps[1]["status"] == "failed"
    assert steps[1]["error"] == {"type": "BackendError", "message": "uncaught boom"}


def test_run_plan_prepares_executes_and_finalizes(tmp_path: Path) -> None:
    """Public seam: one request runs prepare → execute → finalize → persist."""
    from gmx_agent.core.run_lifecycle import RunPlanRequest, run_plan
    from gmx_agent.core.skill import SkillStatus
    from gmx_agent.skills.rmsd.skill import RmsdParams

    settings = Settings(run_root=tmp_path / "runs")
    result = run_plan(
        RunPlanRequest(
            targets=["rmsd"],
            settings=settings,
            trace_id="run-plan-seam",
            params_by_skill={"rmsd": RmsdParams(demo=True)},
        )
    )

    assert list(inspect.signature(run_plan).parameters) == ["request"]
    assert "executor_factory" not in RunPlanRequest.__dataclass_fields__
    assert result.started.run_dir.is_dir()
    assert result.started.run_dir.parent == settings.run_root
    assert len(result.outcome.executions) == 1
    execution = result.outcome.executions[0]
    assert execution.skill == "rmsd"
    assert execution.result is not None
    assert execution.result.status is SkillStatus.OK
    assert result.trace_steps[0].skill == "rmsd"
    assert result.trace_steps[0].status == "ok"
    trace_path = result.started.run_dir / TRACE_FILENAME
    assert trace_path.is_file()
    payload = json.loads(trace_path.read_text(encoding="utf-8"))
    assert payload["steps"][0]["skill"] == "rmsd"
    assert payload["steps"][0]["status"] == "ok"


def test_execute_plan_fires_start_and_done_without_cache(tmp_path: Path) -> None:
    from gmx_agent.config.settings import Settings
    from gmx_agent.core.dag import build_execution_plan
    from gmx_agent.skills.registry import get_skill
    from gmx_agent.skills.rmsd.skill import RmsdParams

    plan = build_execution_plan(["rmsd"], get_skill=get_skill)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    started = StartedRun(
        run_dir=run_dir,
        created_at="2026-01-01T00:00:00+00:00",
        backend=resolve_backend("mdanalysis"),
        backend_warnings=(),
        resumed_from=None,
        plan=plan,
    )
    events: list[str] = []
    outcome = RunOutcome(executions=[], all_input_files=[])
    execute_plan(
        plan,
        params_by_skill={"rmsd": RmsdParams(demo=True)},
        trace_id="hook-wire-trace",
        started=started,
        strict_hash=False,
        workers=None,
        frame_parallel=False,
        previous_trace=None,
        use_process_pool=False,
        outcome=outcome,
        settings=Settings(),
        on_step_start=lambda name: events.append(f"start:{name}"),
        on_step_done=lambda ex: events.append(f"done:{ex.skill}"),
    )
    assert events == ["start:rmsd", "done:rmsd"]


def _ok_execution(*, warnings: list[str]) -> StepExecution:
    return StepExecution(
        skill="rmsd",
        result=SkillResult(
            skill="rmsd",
            status=SkillStatus.OK,
            metrics={},
            backend_used="mdanalysis",
            duration_s=0.1,
            warnings=warnings,
        ),
        error=None,
        duration_s=0.1,
        fingerprint="k4-fingerprint-literal-001",
        input_files=(),
    )


def test_apply_backend_warnings_prepends_prefix_on_first_apply() -> None:
    execution = _ok_execution(warnings=["skill"])

    patched = apply_backend_warnings([execution], ("backend-warn",))

    assert patched[0].result is not None
    assert patched[0].result.warnings == ["backend-warn", "skill"]


def test_apply_backend_warnings_is_idempotent_for_same_prefix() -> None:
    """Resume cache hits already carry last finalize's backend prefix."""
    execution = _ok_execution(warnings=["backend-warn", "skill"])

    patched = apply_backend_warnings([execution], ("backend-warn",))

    assert patched[0].result is not None
    assert patched[0].result.warnings == ["backend-warn", "skill"]


def test_apply_backend_warnings_does_not_mutate_input_result() -> None:
    execution = StepExecution(
        skill="rmsd",
        result=SkillResult(
            skill="rmsd",
            status=SkillStatus.OK,
            metrics={},
            backend_used="mdanalysis",
            duration_s=0.1,
            warnings=["skill"],
        ),
        error=None,
        duration_s=0.1,
        fingerprint="k5-fingerprint-literal-001",
        input_files=(),
    )
    assert execution.result is not None
    original = execution.result.warnings

    patched = apply_backend_warnings([execution], ("backend warning",))

    assert execution.result.warnings is original
    assert original == ["skill"]
    assert patched[0].result is not None
    assert patched[0].result.warnings == ["backend warning", "skill"]
