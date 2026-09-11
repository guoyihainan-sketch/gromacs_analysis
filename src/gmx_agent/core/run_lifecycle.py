"""Run directory lifecycle: prepare, execute bookkeeping, persist metadata.

Owns the durable write path from "about to run" through manifest/plan/trace/
report on disk. CLI layers translate Typer flags into these calls and attach
rendering callbacks for terminal/JSON output.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.backends.resolution import BackendResolution, resolve_backend_for_plan
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile, dedupe_input_files
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import GmxAgentError, classify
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
    plan_step_records,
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
from gmx_agent.skills.registry import get_skill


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


@dataclass(frozen=True)
class RunPlanRequest:
    """Sole public input to `run_plan`. Entry points fill this; they do not
    reimplement prepare → execute → finalize themselves."""

    targets: Sequence[str]
    settings: Settings
    trace_id: str
    params_by_skill: Mapping[str, BaseModel]
    backend_choice: str | None = None
    resume: Path | None = None
    run_dir: Path | None = None
    created_at: str | None = None
    previous_trace: TraceRecord | None = None
    thought: str | None = None
    generation: dict[str, object] | None = None
    rationales: Mapping[str, str] | None = None
    strict_hash: bool = False
    workers: int | None = None
    frame_parallel: bool = False
    use_process_pool: bool = False
    step_timeout_s: float | None = None
    on_step_cached: Callable[[StepExecution], None] | None = None
    on_step_start: Callable[[str], None] | None = None
    on_step_done: Callable[[StepExecution], None] | None = None
    around_execute: Callable[[Callable[[], None]], None] | None = None
    interpret: Callable[[list[StepExecution]], ReportInterpretation | None] | None = None
    persist: bool = True
    initial_input_files: Sequence[InputFile] = ()
    on_backend_resolved: Callable[[BackendResolution], None] | None = None


@dataclass(frozen=True)
class RunPlanResult:
    started: StartedRun
    outcome: RunOutcome
    trace_steps: list[TraceStep]
    input_files: list[InputFile]


class RunPlanInterrupted(KeyboardInterrupt):
    """Ctrl-C after the kernel has assembled interrupt progress for callers.

    Re-raised so `except KeyboardInterrupt` still matches. CLI maps this to
    exit 130; core does not import typer.
    """

    def __init__(self, result: RunPlanResult) -> None:
        super().__init__()
        self.result = result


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
    step_timeout_s: float | None = None,
    on_step_cached: Callable[[StepExecution], None] | None = None,
    on_step_start: Callable[[str], None] | None = None,
    on_step_done: Callable[[StepExecution], None] | None = None,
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


def _attach_run_progress(
    exc: BaseException,
    *,
    started: StartedRun | None,
    outcome: RunOutcome | None,
    finalized: bool,
) -> None:
    try:
        exc.run_plan_started = started  # type: ignore[attr-defined]
        exc.run_plan_outcome = outcome  # type: ignore[attr-defined]
        exc.run_plan_finalized = finalized  # type: ignore[attr-defined]
    except (AttributeError, TypeError):
        return


def _interrupt_result(
    started: StartedRun,
    outcome: RunOutcome | None,
    finalized: tuple[list[TraceStep], list[InputFile]] | None,
) -> RunPlanResult:
    if finalized is not None:
        trace_steps, input_files = finalized
        resolved_outcome = outcome if outcome is not None else RunOutcome([], [])
        return RunPlanResult(
            started=started,
            outcome=resolved_outcome,
            trace_steps=trace_steps,
            input_files=input_files,
        )
    resolved_outcome = outcome if outcome is not None else RunOutcome([], [])
    return RunPlanResult(
        started=started,
        outcome=resolved_outcome,
        trace_steps=interrupted_trace_steps(started, outcome),
        input_files=list(resolved_outcome.all_input_files),
    )


def run_plan(request: RunPlanRequest) -> RunPlanResult:
    """Prepare, execute, finalize, and (by default) persist one run.

    Interpretation is injected (`request.interpret`); this module does not
    import `gmx_agent.llm` or `gmx_agent.cli`. KeyboardInterrupt is persisted
    when `request.persist` is true, then re-raised as `RunPlanInterrupted`.
    """
    started: StartedRun | None = None
    outcome: RunOutcome | None = None
    finalized: tuple[list[TraceStep], list[InputFile]] | None = None
    start = time.monotonic()
    try:
        plan = build_execution_plan(list(request.targets), get_skill=get_skill)
        resolution = resolve_backend_for_plan(plan, request.settings, request.backend_choice)
        if request.on_backend_resolved is not None:
            request.on_backend_resolved(resolution)
        rationales = dict(request.rationales) if request.rationales is not None else None
        prepared, prepared_trace = prepare_started_run(
            settings=request.settings,
            trace_id=request.trace_id,
            plan=plan,
            resolved_backend=resolution.backend,
            backend_warnings=resolution.warnings,
            resume=request.resume,
            plan_step_records=plan_step_records(plan, rationales=rationales),
            thought=request.thought,
            generation=request.generation,
            run_dir=request.run_dir,
            created_at=request.created_at,
        )
        started = prepared
        previous_trace = (
            request.previous_trace if request.previous_trace is not None else prepared_trace
        )
        running = RunOutcome(
            executions=[],
            all_input_files=list(request.initial_input_files),
        )
        outcome = running
        effective_timeout = (
            request.step_timeout_s
            if request.step_timeout_s is not None
            else request.settings.step_timeout_s
        )

        def _execute() -> None:
            execute_plan(
                plan,
                params_by_skill=dict(request.params_by_skill),
                trace_id=request.trace_id,
                started=prepared,
                strict_hash=request.strict_hash,
                workers=request.workers,
                frame_parallel=request.frame_parallel,
                previous_trace=previous_trace,
                use_process_pool=request.use_process_pool,
                outcome=running,
                settings=request.settings,
                step_timeout_s=effective_timeout,
                on_step_cached=request.on_step_cached,
                on_step_start=request.on_step_start,
                on_step_done=request.on_step_done,
            )

        if request.around_execute is not None:
            request.around_execute(_execute)
        else:
            _execute()

        patched, trace_steps, input_files = finalize_successful_outcome(prepared, running)
        outcome = patched
        finalized = (trace_steps, input_files)
        interpretation = (
            request.interpret(patched.executions) if request.interpret is not None else None
        )
        if request.persist:
            persist_run_metadata(
                prepared,
                trace_id=request.trace_id,
                settings=request.settings,
                trace_steps=trace_steps,
                input_files=input_files,
                interpretation=interpretation,
            )
        return RunPlanResult(
            started=prepared,
            outcome=patched,
            trace_steps=trace_steps,
            input_files=input_files,
        )
    except KeyboardInterrupt as exc:
        if started is None:
            raise
        result = _interrupt_result(started, outcome, finalized)
        if request.persist:
            persist_run_metadata(
                started,
                trace_id=request.trace_id,
                settings=request.settings,
                trace_steps=result.trace_steps,
                input_files=result.input_files,
            )
        raise RunPlanInterrupted(result) from exc
    except SystemExit:
        raise
    except Exception as exc:
        if started is not None and request.persist and finalized is None:
            persist_exception_failure(
                started,
                trace_id=request.trace_id,
                settings=request.settings,
                duration_s=time.monotonic() - start,
                error=classify(exc),
                input_files=outcome.all_input_files if outcome is not None else [],
                executions=outcome.executions if outcome is not None else None,
            )
        _attach_run_progress(
            exc,
            started=started,
            outcome=outcome,
            finalized=finalized is not None,
        )
        raise


__all__ = [
    "RunOutcome",
    "RunPlanInterrupted",
    "RunPlanRequest",
    "RunPlanResult",
    "StartedRun",
    "apply_backend_warnings",
    "execute_plan",
    "failed_trace_step",
    "finalize_successful_outcome",
    "interrupted_trace_steps",
    "persist_exception_failure",
    "persist_run_metadata",
    "prepare_started_run",
    "run_plan",
    "trace_steps_from_executions",
]
