"""The `gmxa run <skill>` command group.

Each registered skill gets its own subcommand, built dynamically from its
`Params` model (see `cli.params`). This is a breaking structural change from
ticket 01's flat `run` placeholder, budgeted for by this ticket.

Multi-skill DAG runs use ``gmxa run rmsd rmsf`` (two or more skill names
before options). Shared CLI fields with the same name apply to every skill
in the run.
"""

from __future__ import annotations

import inspect
import io
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer
from pydantic import BaseModel
from pydantic_core import PydanticUndefined
from rich.console import Console
from rich.table import Table

from gmx_agent.backends.base import Backend
from gmx_agent.backends.resolution import resolve_run_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.params import build_params_signature
from gmx_agent.cli.run_group import RunSkillGroup
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, ArtifactStore, InputFile
from gmx_agent.core.capability import Capability
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import BackendError, InternalError, LLMError, classify
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.core.i18n import Locale, resolve_locale, translate
from gmx_agent.core.orchestrator import (
    StepExecution,
    default_worker_count,
    execute_plan_layer,
    run_skill_in_process,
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
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.core.version import tool_version
from gmx_agent.llm.availability import is_llm_available
from gmx_agent.llm.client import generate
from gmx_agent.llm.interpretation import StepMetricsSummary, generate_report_interpretation
from gmx_agent.skills.registry import all_skills, get_skill

run_app = typer.Typer(
    cls=RunSkillGroup,
    no_args_is_help=True,
    help="Run one or more analysis skills against a trajectory, or --demo for a built-in sample.",
)

_logger = logging.getLogger("gmx_agent.cli.run")


def _console() -> Console:
    return Console()


def _rich_terminal_output() -> bool:
    """True when stdout is an interactive terminal, not a pipe or test capture buffer."""
    return sys.stdout.isatty() and not isinstance(sys.stdout, io.StringIO)


_REUSABLE_STATUSES = frozenset({SkillStatus.OK.value, SkillStatus.SKIPPED.value})


@dataclass(frozen=True)
class _StartedRun:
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
class _RunOutcome:
    executions: list[StepExecution]
    all_input_files: list[InputFile]


def validate_skill_capabilities(skill_cls: type[Skill[Any]], backend: Backend) -> None:
    missing = skill_cls.required_capabilities - backend.capabilities
    if missing:
        names = ", ".join(sorted(capability.value for capability in missing))
        raise BackendError(
            f"backend '{backend.name}' does not support required capability: {names}"
        )


def _collect_required_capabilities(plan: ExecutionPlan) -> frozenset[Capability]:
    required: set[Capability] = set()
    for step in plan.steps:
        required.update(get_skill(step.skill).required_capabilities)
    return frozenset(required)


def _apply_backend_warnings(
    executions: list[StepExecution], backend_warnings: tuple[str, ...]
) -> list[StepExecution]:
    if not backend_warnings:
        return executions
    patched: list[StepExecution] = []
    for execution in executions:
        if execution.result is None or execution.blocked:
            patched.append(execution)
            continue
        execution.result.warnings = [*backend_warnings, *execution.result.warnings]
        patched.append(execution)
    return patched


def _print_result(result: SkillResult, run_dir: Path, locale: Locale) -> None:
    cache_note = translate("run.cache_hit_suffix", locale) if result.cache_hit else ""
    header = translate(
        "run.result_line",
        locale,
        skill=result.skill,
        backend=result.backend_used,
        backend_label=translate("run.backend_label", locale),
        duration_s=result.duration_s,
        cache_note=cache_note,
    )
    if _rich_terminal_output():
        console = _console()
        console.print(header)
        if result.metrics:
            table = Table(show_header=True, header_style="bold")
            table.add_column(translate("run.metrics_table_column_name", locale))
            table.add_column(translate("run.metrics_table_column_value", locale))
            for metric_name, metric in result.metrics.items():
                table.add_row(metric_name, metric.render())
            console.print(table)
        warning_prefix = translate("run.warning_prefix", locale)
        for warning in result.warnings:
            console.print(f"[yellow]{warning_prefix}[/yellow] {warning}")
        console.print(translate("run.run_directory", locale, run_dir=run_dir), soft_wrap=False)
    else:
        typer.echo(header)
        for metric_name, metric in result.metrics.items():
            typer.echo(f"  {metric_name}: {metric.render()}")
        warning_prefix = translate("run.warning_prefix", locale)
        for warning in result.warnings:
            typer.echo(f"{warning_prefix} {warning}", err=True)
        typer.echo(translate("run.run_directory", locale, run_dir=run_dir))


def _metrics_to_json(metrics: dict[str, Metric]) -> dict[str, dict[str, object]]:
    return {
        name: {"value": metric.value, "unit": metric.unit, "kind": metric.kind.value}
        for name, metric in metrics.items()
    }


def _metric_value(raw: object, kind: MetricKind) -> float | str:
    # Dispatch on `kind`, not `type(raw)`: a stored value's own JSON type
    # (e.g. a bare `1.0`/`0.0` for a BOOLEAN metric, see `Metric.__doc__`)
    # is not enough to tell floats, counts, booleans, and prose apart.
    if kind is MetricKind.TEXT:
        return str(raw)
    if kind is MetricKind.BOOLEAN:
        return bool(raw)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return 0.0
    return float(raw)


def _metrics_from_json(raw: dict[str, dict[str, object]]) -> dict[str, Metric]:
    rebuilt: dict[str, Metric] = {}
    for name, item in raw.items():
        kind = MetricKind(str(item.get("kind") or MetricKind.FLOAT.value))
        rebuilt[name] = Metric(
            value=_metric_value(item["value"], kind),
            unit=str(item.get("unit") or ""),
            kind=kind,
        )
    return rebuilt


def _previous_step_for_skill(record: TraceRecord, skill_name: str) -> TraceStep | None:
    for step in record.steps:
        if step.skill == skill_name:
            return step
    return None


def _can_reuse(previous: TraceStep | None, fingerprint: str) -> bool:
    if previous is None or not fingerprint:
        return False
    if previous.status not in _REUSABLE_STATUSES:
        return False
    return bool(previous.fingerprint) and previous.fingerprint == fingerprint


def _result_from_cached_step(step: TraceStep, input_files: list[InputFile]) -> SkillResult:
    return SkillResult(
        skill=step.skill,
        status=SkillStatus.SKIPPED,
        metrics=_metrics_from_json(step.metrics or {}),
        warnings=list(step.warnings),
        duration_s=0.0,
        backend_used=step.backend,
        cache_hit=True,
        artifacts=list(step.artifacts),
        input_files=input_files,
    )


def _trace_step_from_result(result: SkillResult, fingerprint: str) -> TraceStep:
    return TraceStep(
        skill=result.skill,
        status=result.status.value,
        backend=result.backend_used,
        duration_s=result.duration_s,
        cache_hit=result.cache_hit,
        warnings=result.warnings,
        artifacts=result.artifacts,
        fingerprint=fingerprint,
        metrics=_metrics_to_json(result.metrics),
    )


def _trace_step_from_execution(
    execution: StepExecution,
    *,
    backend_name: str,
) -> TraceStep:
    if execution.blocked:
        return TraceStep(
            skill=execution.skill,
            status=SkillStatus.BLOCKED.value,
            backend=backend_name,
            duration_s=0.0,
            cache_hit=False,
            warnings=[],
            artifacts=[],
            fingerprint="",
        )
    if execution.error is not None:
        return TraceStep(
            skill=execution.skill,
            status=SkillStatus.FAILED.value,
            backend=backend_name,
            duration_s=execution.duration_s,
            cache_hit=False,
            warnings=[],
            artifacts=[],
            error={"type": type(execution.error).__name__, "message": execution.error.message},
            fingerprint=execution.fingerprint,
        )
    if execution.result is None:
        raise InternalError(
            f"StepExecution for '{execution.skill}' has neither blocked, error, nor result set"
        )
    return _trace_step_from_result(execution.result, execution.fingerprint)


def plan_step_records(
    plan: ExecutionPlan,
    *,
    rationales: dict[str, str] | None = None,
) -> list[PlanStepRecord]:
    layer_index: dict[str, int] = {}
    for layer_num, layer in enumerate(plan.layers):
        for name in layer:
            layer_index[name] = layer_num
    return [
        PlanStepRecord(
            skill=step.skill,
            requires=step.requires,
            auto_added=step.auto_added,
            layer=layer_index[step.skill],
            rationale=(rationales or {}).get(step.skill),
        )
        for step in plan.steps
    ]


def build_params_for_skills(
    skill_names: list[str],
    kwargs: dict[str, Any],
) -> dict[str, BaseModel]:
    params_by_skill: dict[str, BaseModel] = {}
    for name in skill_names:
        skill_cls = get_skill(name)
        field_names = set(skill_cls.Params.model_fields)
        filtered = {key: value for key, value in kwargs.items() if key in field_names}
        params_by_skill[name] = skill_cls.Params(**filtered)
    return params_by_skill


def _fingerprint_for_step(
    skill_cls: type[Skill[Any]],
    params: BaseModel,
    *,
    backend: Backend,
    strict_hash: bool,
    upstream_fingerprints: dict[str, str] | None = None,
) -> tuple[str, list[InputFile]]:
    return fingerprint_for_skill_step(
        skill_cls,
        params,
        backend_name=backend.name,
        strict_hash=strict_hash,
        upstream_fingerprints=upstream_fingerprints,
    )


def _cached_execution(
    skill_name: str,
    *,
    previous_step: TraceStep,
    input_files: list[InputFile],
    fingerprint: str,
) -> StepExecution:
    result = _result_from_cached_step(previous_step, input_files)
    return StepExecution(
        skill=skill_name,
        result=result,
        error=None,
        duration_s=0.0,
        fingerprint=fingerprint,
        input_files=tuple(input_files),
    )


def _execute_plan(
    plan: ExecutionPlan,
    *,
    params_by_skill: dict[str, BaseModel],
    state: AppState,
    started: _StartedRun,
    strict_hash: bool,
    workers: int | None,
    frame_parallel: bool,
    previous_trace: TraceRecord | None,
    use_process_pool: bool,
    executor_factory: Any | None = None,
) -> _RunOutcome:
    backend = started.backend
    failed: set[str] = set()
    requires_by_skill = {step.skill: set(step.requires) for step in plan.steps}
    executions: list[StepExecution] = []
    all_input_files: list[InputFile] = []
    max_workers = default_worker_count(
        step_count=max(len(layer) for layer in plan.layers),
        workers_override=workers,
    )
    accumulated_artifacts: list[Artifact] = []
    artifact_store = ArtifactStore()
    # Fingerprints of steps already placed in this run's layers so far,
    # keyed by skill name. A downstream step's fingerprint must fold in its
    # `requires` deps' fingerprints from here (see core/fingerprint.py) --
    # otherwise a step whose own inputs/params are unchanged is served a
    # stale cache hit even when what it depends on changed.
    computed_fingerprints: dict[str, str] = {}

    for layer in plan.layers:
        layer_start = len(executions)
        to_run: list[str] = []
        for name in layer:
            deps = requires_by_skill.get(name, set())
            if deps & failed:
                executions.append(
                    StepExecution(
                        skill=name,
                        result=None,
                        error=None,
                        duration_s=0.0,
                        fingerprint="",
                        input_files=(),
                        blocked=True,
                    )
                )
                continue

            skill_cls = get_skill(name)
            params = params_by_skill[name]
            upstream_fingerprints = {
                dep: computed_fingerprints[dep] for dep in deps if dep in computed_fingerprints
            }
            fingerprint, input_files = _fingerprint_for_step(
                skill_cls,
                params,
                backend=backend,
                strict_hash=strict_hash,
                upstream_fingerprints=upstream_fingerprints,
            )
            computed_fingerprints[name] = fingerprint
            previous_step = (
                _previous_step_for_skill(previous_trace, name) if previous_trace else None
            )
            if previous_step is not None and _can_reuse(previous_step, fingerprint):
                _logger.info("skipping skill '%s' (cache hit, fingerprint %s)", name, fingerprint)
                cached = _cached_execution(
                    name,
                    previous_step=previous_step,
                    input_files=input_files,
                    fingerprint=fingerprint,
                )
                executions.append(cached)
                if cached.result is not None:
                    for artifact in cached.result.artifacts:
                        artifact_store.add(artifact)
                all_input_files.extend(input_files)
                continue

            to_run.append(name)

        if not to_run:
            continue

        if use_process_pool and len(to_run) > 1:
            layer_outcomes = execute_plan_layer(
                to_run,
                params_by_skill=params_by_skill,
                trace_id=state.trace_id,
                run_dir=started.run_dir,
                backend_name=backend.name,
                settings=state.settings,
                strict_hash=strict_hash,
                max_workers=max_workers,
                frame_parallel=frame_parallel,
                executor_factory=executor_factory,
                upstream_artifacts=tuple(accumulated_artifacts),
                upstream_fingerprints=computed_fingerprints,
            )
        else:
            skill_ctx = SkillContext(
                backend=backend,
                settings=state.settings,
                trace_id=state.trace_id,
                run_dir=started.run_dir,
                artifacts=artifact_store,
                strict_hash=strict_hash,
                frame_parallel=frame_parallel,
            )
            layer_outcomes = []
            for name in to_run:
                skill_cls = get_skill(name)
                layer_outcomes.append(
                    run_skill_in_process(
                        skill_cls,
                        params_by_skill[name],
                        skill_ctx=skill_ctx,
                        strict_hash=strict_hash,
                        frame_parallel=frame_parallel,
                        upstream_fingerprints=computed_fingerprints,
                    )
                )

        for outcome in layer_outcomes:
            executions.append(outcome)
            if outcome.input_files:
                all_input_files.extend(outcome.input_files)
            if outcome.blocked:
                continue
            if outcome.error is not None or (
                outcome.result is not None and outcome.result.status == SkillStatus.FAILED
            ):
                failed.add(outcome.skill)

        for execution in executions[layer_start:]:
            if execution.blocked or execution.result is None:
                continue
            accumulated_artifacts.extend(execution.result.artifacts)

    return _RunOutcome(executions=executions, all_input_files=all_input_files)


def _summarize_and_exit(
    executions: list[StepExecution],
    *,
    trace_id: str,
    verbose: bool,
    multi_skill: bool,
    locale: Locale,
) -> None:
    failed_executions = [e for e in executions if e.error is not None]
    blocked = [e.skill for e in executions if e.blocked]

    if multi_skill and (failed_executions or blocked):
        if failed_executions:
            message = translate(
                "run.failed_steps",
                locale,
                steps=", ".join(e.skill for e in failed_executions),
            )
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message, err=True)
        if blocked:
            message = translate("run.blocked_steps", locale, steps=", ".join(blocked))
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message, err=True)
        ok = [
            e.skill
            for e in executions
            if not e.blocked
            and e.error is None
            and e.result is not None
            and e.result.status in {SkillStatus.OK, SkillStatus.SKIPPED}
        ]
        if ok:
            message = translate("run.ok_steps", locale, steps=", ".join(ok))
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message)

    if failed_executions:
        for execution in failed_executions:
            error_line = f"{execution.error} (trace_id: {trace_id})"
            if _rich_terminal_output():
                _console().print(f"[red]{error_line}[/red]", soft_wrap=False)
            else:
                typer.echo(error_line, err=True)
            if verbose and execution.error is not None:
                typer.echo("", err=True)
                if execution.error.__cause__ is not None:
                    import traceback

                    traceback.print_exception(
                        type(execution.error.__cause__),
                        execution.error.__cause__,
                        execution.error.__cause__.__traceback__,
                    )
        raise typer.Exit(code=1)


def _build_report_interpretation(
    executions: list[StepExecution], *, settings: Settings
) -> ReportInterpretation | None:
    """The optional fifth report section (ticket 26, FR-RPT-4).

    Only already-computed `SkillResult.metrics`/`.warnings` are handed to
    the model (`StepMetricsSummary`) -- never a trajectory/topology path,
    and this function never touches `execution.result.artifacts` or any
    other raw-data reference. `None` here means "no reasoning service", in
    which case `write_report` adds neither a section nor a warning.
    """
    if not is_llm_available(settings):
        return None
    summaries = [
        StepMetricsSummary(
            skill=execution.result.skill,
            metrics=execution.result.metrics,
            warnings=execution.result.warnings,
        )
        for execution in executions
        if execution.result is not None
    ]
    if not summaries:
        return None
    try:
        text = generate_report_interpretation(summaries, settings=settings, generate=generate)
    except LLMError as exc:
        return ReportInterpretation(warning=f"AI interpretation unavailable: {exc}")
    return ReportInterpretation(text=text)


def run_from_targets(
    ctx: typer.Context,
    targets: list[str],
    *,
    verbose: bool = False,
    resume: Path | None = None,
    strict_hash: bool = False,
    workers: int | None = None,
    frame_parallel: bool = False,
    use_process_pool: bool = False,
    executor_factory: Any | None = None,
    thought: str | None = None,
    rationales: dict[str, str] | None = None,
    generation: dict[str, object] | None = None,
    backend_choice: str | None = None,
    **kwargs: Any,
) -> None:
    state: AppState = ctx.obj
    effective_verbose = state.verbose or verbose
    locale = resolve_locale(state.settings)
    started: _StartedRun | None = None
    start = time.monotonic()

    try:
        plan = build_execution_plan(targets, get_skill=get_skill)
        params_by_skill = build_params_for_skills([step.skill for step in plan.steps], kwargs)
        requested_backend = backend_choice or state.settings.default_backend
        resolution = resolve_run_backend(
            requested_backend,
            prefer_gmx=state.settings.prefer_gmx,
            required_capabilities=_collect_required_capabilities(plan),
        )
        resolved_backend = resolution.backend

        previous_trace: TraceRecord | None = None
        if resume is not None:
            run_dir = resolve_resume_directory(resume)
            previous_manifest = read_manifest(run_dir)
            previous_trace = read_trace(run_dir)
            started = _StartedRun(
                run_dir=run_dir,
                created_at=previous_manifest.created_at,
                backend=resolved_backend,
                backend_warnings=resolution.warnings,
                resumed_from=previous_trace.trace_id,
                plan=plan,
            )
        else:
            run_dir, created_at = create_run_directory(
                state.settings.run_root, trace_id=state.trace_id
            )
            started = _StartedRun(
                run_dir=run_dir,
                created_at=created_at,
                backend=resolved_backend,
                backend_warnings=resolution.warnings,
                resumed_from=None,
                plan=plan,
            )

        write_plan(
            started.run_dir,
            trace_id=state.trace_id,
            targets=list(plan.targets),
            layers=[list(layer) for layer in plan.layers],
            steps=plan_step_records(plan, rationales=rationales),
            thought=thought,
            generation=generation,
        )

        status_message = translate("run.status_running", locale, n=len(plan.steps))
        if _rich_terminal_output():
            with _console().status(status_message):
                outcome = _execute_plan(
                    plan,
                    params_by_skill=params_by_skill,
                    state=state,
                    started=started,
                    strict_hash=strict_hash,
                    workers=workers,
                    frame_parallel=frame_parallel,
                    previous_trace=previous_trace,
                    use_process_pool=use_process_pool,
                    executor_factory=executor_factory,
                )
        else:
            outcome = _execute_plan(
                plan,
                params_by_skill=params_by_skill,
                state=state,
                started=started,
                strict_hash=strict_hash,
                workers=workers,
                frame_parallel=frame_parallel,
                previous_trace=previous_trace,
                use_process_pool=use_process_pool,
                executor_factory=executor_factory,
            )
    except Exception as exc:
        if started is not None:
            error = classify(exc)
            write_manifest(
                started.run_dir,
                trace_id=state.trace_id,
                tool_version=tool_version(),
                settings=state.settings,
                input_files=[],
                created_at=started.created_at,
            )
            failed_trace_steps = [
                TraceStep(
                    skill=started.plan.steps[0].skill if started.plan.steps else targets[0],
                    status=SkillStatus.FAILED.value,
                    backend=started.backend.name,
                    duration_s=time.monotonic() - start,
                    cache_hit=False,
                    warnings=[],
                    artifacts=[],
                    error={"type": type(error).__name__, "message": error.message},
                    fingerprint="",
                )
            ]
            write_trace(
                started.run_dir,
                trace_id=state.trace_id,
                resumed_from=started.resumed_from,
                steps=failed_trace_steps,
            )
            write_report(
                started.run_dir,
                trace_id=state.trace_id,
                resumed_from=started.resumed_from,
                steps=failed_trace_steps,
            )
        report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
        return

    if started is None:
        raise InternalError("run_from_targets: no exception but the run never started")
    plan = started.plan
    patched_executions = _apply_backend_warnings(outcome.executions, started.backend_warnings)
    outcome = _RunOutcome(executions=patched_executions, all_input_files=outcome.all_input_files)

    trace_steps = [
        _trace_step_from_execution(execution, backend_name=started.backend.name)
        for execution in outcome.executions
    ]
    deduped_inputs: list[InputFile] = []
    seen_paths: set[str] = set()
    for input_file in outcome.all_input_files:
        key = str(input_file.path)
        if key not in seen_paths:
            seen_paths.add(key)
            deduped_inputs.append(input_file)

    write_manifest(
        started.run_dir,
        trace_id=state.trace_id,
        tool_version=tool_version(),
        settings=state.settings,
        input_files=deduped_inputs,
        created_at=started.created_at,
    )
    write_trace(
        started.run_dir,
        trace_id=state.trace_id,
        resumed_from=started.resumed_from,
        steps=trace_steps,
    )
    interpretation = _build_report_interpretation(outcome.executions, settings=state.settings)
    write_report(
        started.run_dir,
        trace_id=state.trace_id,
        resumed_from=started.resumed_from,
        steps=trace_steps,
        interpretation=interpretation,
    )

    for execution in outcome.executions:
        if execution.result is not None and not execution.blocked:
            _print_result(execution.result, started.run_dir, locale)

    _summarize_and_exit(
        outcome.executions,
        trace_id=state.trace_id,
        verbose=effective_verbose,
        multi_skill=len(plan.targets) > 1,
        locale=locale,
    )


def _common_run_parameters() -> list[inspect.Parameter]:
    return [
        inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context),
        inspect.Parameter(
            "verbose",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--verbose",
                help="On error, print the full traceback instead of a one-line summary.",
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "resume",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--resume",
                help=(
                    "Continue in an existing run directory, skipping steps whose "
                    "fingerprint is unchanged. Does not create a second directory."
                ),
            ),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "strict_hash",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--strict-hash",
                help=(
                    "Identify input files by content hash instead of path, size, and "
                    "mtime. Large trajectories: hashing reads the whole file."
                ),
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "workers",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--workers",
                min=1,
                help=(
                    "Maximum parallel worker processes for multi-skill runs. "
                    f"Default: min(CPU cores, step count) ({os.cpu_count() or 1} cores detected)."
                ),
            ),
            annotation=int | None,
        ),
        inspect.Parameter(
            "frame_parallel",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--frame-parallel/--no-frame-parallel",
                help=(
                    "Split trajectory frames across worker processes within each "
                    "analysis that supports frame-level parallelism. Off by default "
                    "because large frames combined with high worker counts can "
                    "exhaust memory."
                ),
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "backend",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--backend",
                help=(
                    "Compute backend: mdanalysis (default path), gmx (native GROMACS "
                    "when installed), or auto (respect prefer_gmx in config)."
                ),
            ),
            annotation=str | None,
        ),
    ]


def _build_run_command(skill_cls: type[Skill[Any]]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(
        ctx: typer.Context,
        verbose: bool = False,
        resume: Path | None = None,
        strict_hash: bool = False,
        workers: int | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        **kwargs: Any,
    ) -> None:
        _ = workers  # single-skill runs stay in-process; --workers applies to multi only
        run_from_targets(
            ctx,
            [skill_cls.name],
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=False,
            **kwargs,
        )

    _command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [*_common_run_parameters(), *params_signature.parameters.values()]
    )
    _command.__doc__ = skill_cls.description
    _command.__name__ = f"run_{skill_cls.name}"
    return _command


def _merged_params_signature() -> inspect.Signature:
    seen: dict[str, Any] = {}
    for skill_cls in all_skills().values():
        for field_name, field_info in skill_cls.Params.model_fields.items():
            if field_name not in seen:
                seen[field_name] = field_info

    parameters = []
    for field_name, field_info in seen.items():
        cli_flag = f"--{field_name.replace('_', '-')}"
        default = None if field_info.default is PydanticUndefined else field_info.default
        option = typer.Option(default, cli_flag, help=field_info.description or "")
        parameters.append(
            inspect.Parameter(
                field_name,
                inspect.Parameter.KEYWORD_ONLY,
                default=option,
                annotation=field_info.annotation,
            )
        )
    return inspect.Signature(parameters)


def _build_multi_run_command() -> Any:
    params_signature = _merged_params_signature()

    def _multi_command(
        ctx: typer.Context,
        skills: list[str],
        verbose: bool = False,
        resume: Path | None = None,
        strict_hash: bool = False,
        workers: int | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        **kwargs: Any,
    ) -> None:
        run_from_targets(
            ctx,
            skills,
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            workers=workers,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=True,
            **kwargs,
        )

    skills_parameter = inspect.Parameter(
        "skills",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        default=inspect.Parameter.empty,
        annotation=list[str],
    )
    _multi_command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [skills_parameter, *_common_run_parameters(), *params_signature.parameters.values()]
    )
    _multi_command.__doc__ = (
        "Run multiple analysis skills in parallel when they have no dependencies."
    )
    _multi_command.__name__ = "run_multi"
    return _multi_command


def register_skill_commands() -> None:
    """Wire every registered skill up as a `run_app` subcommand. Call once at CLI startup."""
    for skill_name, skill_cls in all_skills().items():
        run_app.command(name=skill_name)(_build_run_command(skill_cls))
    run_app.command(name="_multi", hidden=True)(_build_multi_run_command())
