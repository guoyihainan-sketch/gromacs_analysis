"""Run directory lifecycle: prepare, execute bookkeeping, persist metadata.

Owns the durable write path from "about to run" through manifest/plan/trace/
report on disk. CLI layers translate Typer flags into these calls and attach
rendering callbacks for terminal/JSON output.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile, dedupe_input_files
from gmx_agent.core.dag import ExecutionPlan
from gmx_agent.core.errors import GmxAgentError
from gmx_agent.core.orchestrator import (
    PlanExecutionHooks,
    StepExecution,
    default_worker_count,
    execute_execution_plan,
)
from gmx_agent.core.run_directory import (
    PlanStepRecord,
    ReportInterpretation,
    TraceRecord,
    TraceStep,
    create_run_directory,
    read_manifest,
    read_trace,
    resolve_resume_directory,
    write_manifest,
    write_plan,
    write_report,
    write_trace,
)
from gmx_agent.core.run_serialization import (
    run_step_cache_policy,
    trace_step_from_execution,
    trace_steps_for_interrupted_plan,
)
from gmx_agent.core.skill import SkillStatus
from gmx_agent.core.version import tool_version


@dataclass(frozen=True)
class StartedRun:
    """Everything known once a run directory has been created/resumed.

    Bundles `plan` in alongside `run_dir`/`created_at`/`backend`/
    `resumed_from` so a single `is not None` check narrows all five,
    instead of a separate `Optional` local plus `assert` for `plan` (see
    the narrowing convention documented in `core/skill.py`).
    """

    run_dir: Path
    created_at: str
    backend: Backend
    backend_warnings: tuple[str, ...]
    resumed_from: str | None
    plan: ExecutionPlan


@dataclass(frozen=True)
class RunOutcome:
    executions: list[StepExecution]
    all_input_files: list[InputFile]


def apply_backend_warnings(
    executions: list[StepExecution], backend_warnings: tuple[str, ...]
) -> list[StepExecution]:
    if not backend_warnings:
        return executions
    prefix = list(backend_warnings)
    patched: list[StepExecution] = []
    for execution in executions:
        if execution.result is None or execution.blocked:
            patched.append(execution)
            continue
        existing = execution.result.warnings
        if existing[: len(prefix)] == prefix:
            patched.append(execution)
            continue
        result = replace(execution.result, warnings=[*prefix, *existing])
        patched.append(replace(execution, result=result))
    return patched


def prepare_started_run(
    *,
    settings: Settings,
    trace_id: str,
    plan: ExecutionPlan,
    resolved_backend: Backend,
    backend_warnings: tuple[str, ...],
    resume: Path | None,
    plan_step_records: list[PlanStepRecord],
    thought: str | None = None,
    generation: dict[str, object] | None = None,
    run_dir: Path | None = None,
    created_at: str | None = None,
) -> tuple[StartedRun, TraceRecord | None]:
    previous_trace: TraceRecord | None = None
    if resume is not None:
        resume_dir = resolve_resume_directory(resume)
        previous_manifest = read_manifest(resume_dir)
        previous_trace = read_trace(resume_dir)
        started = StartedRun(
            run_dir=resume_dir,
            created_at=previous_manifest.created_at,
            backend=resolved_backend,
            backend_warnings=backend_warnings,
            resumed_from=previous_trace.trace_id,
            plan=plan,
        )
    elif run_dir is not None:
        # Reuse an existing directory without the --resume cache load.
        # Callers that want cache hits pass previous_trace to execute_plan.
        started = StartedRun(
            run_dir=run_dir,
            created_at=created_at if created_at is not None else read_manifest(run_dir).created_at,
            backend=resolved_backend,
            backend_warnings=backend_warnings,
            resumed_from=None,
            plan=plan,
        )
    else:
        new_dir, new_created_at = create_run_directory(settings.run_root, trace_id=trace_id)
        started = StartedRun(
            run_dir=new_dir,
            created_at=new_created_at,
            backend=resolved_backend,
            backend_warnings=backend_warnings,
            resumed_from=None,
            plan=plan,
        )

    write_plan(
        started.run_dir,
        trace_id=trace_id,
        targets=list(plan.targets),
        layers=[list(layer) for layer in plan.layers],
        steps=plan_step_records,
        thought=thought,
        generation=generation,
    )
    return started, previous_trace


def trace_steps_from_executions(
    executions: list[StepExecution],
    *,
    backend_name: str,
) -> list[TraceStep]:
    return [
        trace_step_from_execution(execution, backend_name=backend_name) for execution in executions
    ]


def persist_run_metadata(
    started: StartedRun,
    *,
    trace_id: str,
    settings: Settings,
    trace_steps: list[TraceStep],
    input_files: list[InputFile],
    interpretation: ReportInterpretation | None = None,
) -> None:
    write_manifest(
        started.run_dir,
        trace_id=trace_id,
        tool_version=tool_version(),
        settings=settings,
        input_files=input_files,
        created_at=started.created_at,
    )
    write_trace(
        started.run_dir,
        trace_id=trace_id,
        resumed_from=started.resumed_from,
        steps=trace_steps,
    )
    write_report(
        started.run_dir,
        trace_id=trace_id,
        resumed_from=started.resumed_from,
        steps=trace_steps,
        interpretation=interpretation,
    )


def persist_interrupted_metadata(
    started: StartedRun,
    *,
    trace_id: str,
    settings: Settings,
    trace_steps: list[TraceStep],
    input_files: list[InputFile],
) -> None:
    persist_run_metadata(
        started,
        trace_id=trace_id,
        settings=settings,
        trace_steps=trace_steps,
        input_files=input_files,
    )


def failed_trace_step(
    *,
    skill_name: str,
    backend_name: str,
    duration_s: float,
    error: GmxAgentError,
) -> TraceStep:
    return TraceStep(
        skill=skill_name,
        status=SkillStatus.FAILED.value,
        backend=backend_name,
        duration_s=duration_s,
        cache_hit=False,
        warnings=[],
        artifacts=[],
        error={"type": type(error).__name__, "message": error.message},
        fingerprint="",
    )


def persist_exception_failure(
    started: StartedRun,
    *,
    trace_id: str,
    settings: Settings,
    duration_s: float,
    error: GmxAgentError,
    input_files: list[InputFile] | None = None,
    executions: Sequence[StepExecution] | None = None,
) -> list[TraceStep]:
    completed_steps = (
        trace_steps_from_executions(list(executions), backend_name=started.backend.name)
        if executions
        else []
    )
    failed_trace_steps = [
        *completed_steps,
        failed_trace_step(
            skill_name="<run>",
            backend_name=started.backend.name,
            duration_s=duration_s,
            error=error,
        ),
    ]
    write_manifest(
        started.run_dir,
        trace_id=trace_id,
        tool_version=tool_version(),
        settings=settings,
        input_files=input_files or [],
        created_at=started.created_at,
    )
    write_trace(
        started.run_dir,
        trace_id=trace_id,
        resumed_from=started.resumed_from,
        steps=failed_trace_steps,
    )
    write_report(
        started.run_dir,
        trace_id=trace_id,
        resumed_from=started.resumed_from,
        steps=failed_trace_steps,
    )
    return failed_trace_steps


def finalize_successful_outcome(
    started: StartedRun,
    outcome: RunOutcome,
) -> tuple[RunOutcome, list[TraceStep], list[InputFile]]:
    patched_executions = apply_backend_warnings(outcome.executions, started.backend_warnings)
    finalized = RunOutcome(
        executions=patched_executions,
        all_input_files=outcome.all_input_files,
    )
    trace_steps = trace_steps_from_executions(
        finalized.executions,
        backend_name=started.backend.name,
    )
    deduped_inputs = dedupe_input_files(finalized.all_input_files)
    return finalized, trace_steps, deduped_inputs


def execute_plan(
    plan: ExecutionPlan,
    *,
    params_by_skill: dict[str, BaseModel],
    trace_id: str,
    started: StartedRun,
    strict_hash: bool,
    workers: int | None,
    frame_parallel: bool,
    previous_trace: TraceRecord | None,
    use_process_pool: bool,
    outcome: RunOutcome,
    settings: Settings,
    executor_factory: Any | None = None,
    step_timeout_s: float | None = None,
    on_step_cached: Any | None = None,
    on_step_start: Any | None = None,
    on_step_done: Any | None = None,
) -> None:
    """Runs `plan` layer by layer, appending into `outcome` as steps finish.

    `outcome` is mutated in place (not built locally and returned) so that a
    `KeyboardInterrupt`/`SystemExit` raised mid-layer still
    leaves the caller with every step completed so far -- the caller's
    `outcome` reference survives the exception unwinding this function.
    """
    cache_policy = (
        run_step_cache_policy(previous_trace, run_dir=started.run_dir) if previous_trace else None
    )
    hooks = None
    if any(callback is not None for callback in (on_step_cached, on_step_start, on_step_done)):
        hooks = PlanExecutionHooks(
            on_step_cached=on_step_cached,
            on_step_start=on_step_start,
            on_step_done=on_step_done,
        )
    execute_execution_plan(
        plan,
        params_by_skill=params_by_skill,
        trace_id=trace_id,
        run_dir=started.run_dir,
        backend_name=started.backend.name,
        settings=settings,
        strict_hash=strict_hash,
        max_workers=default_worker_count(
            step_count=max(len(layer) for layer in plan.layers),
            workers_override=workers,
        ),
        frame_parallel=frame_parallel,
        n_workers=workers,
        executor_factory=executor_factory,
        step_timeout_s=step_timeout_s,
        step_cache_policy=cache_policy,
        hooks=hooks,
        use_process_pool=use_process_pool,
        all_input_files=outcome.all_input_files,
        outcomes=outcome.executions,
    )


def interrupted_trace_steps(
    started: StartedRun,
    outcome: RunOutcome | None,
) -> list[TraceStep]:
    return trace_steps_for_interrupted_plan(
        started.plan.steps,
        outcome.executions if outcome is not None else [],
        backend_name=started.backend.name,
    )


__all__ = [
    "RunOutcome",
    "StartedRun",
    "apply_backend_warnings",
    "execute_plan",
    "failed_trace_step",
    "finalize_successful_outcome",
    "interrupted_trace_steps",
    "persist_exception_failure",
    "persist_interrupted_metadata",
    "persist_run_metadata",
    "prepare_started_run",
    "trace_steps_from_executions",
]
