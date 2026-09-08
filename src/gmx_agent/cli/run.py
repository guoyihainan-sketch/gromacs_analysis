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
import json
import logging
import os
import sys
import time
from contextlib import nullcontext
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
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.capability import Capability
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import BackendError, InternalError, classify
from gmx_agent.core.i18n import Locale, resolve_locale, translate
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.run_directory import PlanStepRecord, TraceStep
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    StartedRun,
    build_report_interpretation_for_outcome,
    execute_plan,
    finalize_successful_outcome,
    interrupted_trace_steps,
    persist_exception_failure,
    persist_interrupted_metadata,
    persist_run_metadata,
    prepare_started_run,
)
from gmx_agent.core.skill import Skill, SkillResult, SkillStatus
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


def _json_output_mode(output_format: str) -> bool:
    return output_format == "json"


def _status_spinner_enabled(output_format: str) -> bool:
    if _json_output_mode(output_format):
        return sys.stderr.isatty() and not isinstance(sys.stderr, io.StringIO)
    return _rich_terminal_output()


def _status_console(output_format: str) -> Console:
    if _json_output_mode(output_format):
        return Console(stderr=True)
    return _console()


def _build_run_output_payload(
    *,
    trace_id: str,
    run_dir: Path | None,
    resumed_from: str | None,
    trace_steps: list[TraceStep],
    status: str,
) -> dict[str, object]:
    from gmx_agent.core.run_directory import _trace_step_to_json

    return {
        "trace_id": trace_id,
        "run_dir": str(run_dir) if run_dir is not None else None,
        "status": status,
        "resumed_from": resumed_from,
        "steps": [_trace_step_to_json(step) for step in trace_steps],
    }


def _emit_json_output(payload: dict[str, object]) -> None:
    typer.echo(json.dumps(payload, indent=2))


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


def _announce_interrupted(run_dir: Path, locale: Locale) -> None:
    message = translate("run.interrupted", locale, run_dir=run_dir)
    if _rich_terminal_output():
        _console().print(f"[yellow]{message}[/yellow]")
    else:
        typer.echo(message, err=True)


def _persist_interrupted_and_exit(
    *,
    started: StartedRun,
    state: AppState,
    locale: Locale,
    trace_steps: list[TraceStep],
    input_files: list[InputFile],
    output_format: str = "text",
) -> None:
    """Finish the run directory for a `KeyboardInterrupt`/`SystemExit` (SIGINT's
    standard exit code): all four metadata files complete and parsable, then
    exit 130 with a one-line `--resume` hint instead of a bare traceback.
    """
    persist_interrupted_metadata(
        started,
        trace_id=state.trace_id,
        settings=state.settings,
        trace_steps=trace_steps,
        input_files=input_files,
    )
    if _json_output_mode(output_format):
        _emit_json_output(
            _build_run_output_payload(
                trace_id=state.trace_id,
                run_dir=started.run_dir,
                resumed_from=started.resumed_from,
                trace_steps=trace_steps,
                status="interrupted",
            )
        )
    else:
        _announce_interrupted(started.run_dir, locale)
    raise typer.Exit(code=130)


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


def _summarize_and_exit(
    executions: list[StepExecution],
    *,
    trace_id: str,
    verbose: bool,
    multi_skill: bool,
    locale: Locale,
    output_format: str = "text",
) -> None:
    failed_executions = [e for e in executions if e.error is not None]
    blocked = [e.skill for e in executions if e.blocked]

    if not _json_output_mode(output_format) and multi_skill and (failed_executions or blocked):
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
        if not _json_output_mode(output_format):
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
    step_timeout: float | None = None,
    thought: str | None = None,
    rationales: dict[str, str] | None = None,
    generation: dict[str, object] | None = None,
    backend_choice: str | None = None,
    output_format: str = "text",
    **kwargs: Any,
) -> None:
    state: AppState = ctx.obj
    effective_verbose = state.verbose or verbose
    locale = resolve_locale(state.settings)
    started: StartedRun | None = None
    outcome: RunOutcome | None = None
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

        started, previous_trace = prepare_started_run(
            settings=state.settings,
            trace_id=state.trace_id,
            plan=plan,
            resolved_backend=resolved_backend,
            backend_warnings=resolution.warnings,
            resume=resume,
            plan_step_records=plan_step_records(plan, rationales=rationales),
            thought=thought,
            generation=generation,
        )

        status_message = translate("run.status_running", locale, n=len(plan.steps))
        outcome = RunOutcome(executions=[], all_input_files=[])
        effective_step_timeout = (
            step_timeout if step_timeout is not None else state.settings.step_timeout_s
        )
        status_ctx = (
            _status_console(output_format).status(status_message)
            if _status_spinner_enabled(output_format)
            else nullcontext()
        )
        with status_ctx:
            execute_plan(
                plan,
                params_by_skill=params_by_skill,
                trace_id=state.trace_id,
                started=started,
                strict_hash=strict_hash,
                workers=workers,
                frame_parallel=frame_parallel,
                previous_trace=previous_trace,
                use_process_pool=use_process_pool,
                outcome=outcome,
                settings=state.settings,
                executor_factory=executor_factory,
                step_timeout_s=effective_step_timeout,
                on_step_cached=lambda execution: _logger.info(
                    "skipping skill '%s' (cache hit, fingerprint %s)",
                    execution.skill,
                    execution.fingerprint,
                ),
            )
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            if started is None:
                # Nothing on disk yet (see `run_directory.py`'s module
                # docstring invariant): no run directory to reconcile, just
                # exit with SIGINT's standard code.
                raise typer.Exit(code=130) from exc
            trace_steps = interrupted_trace_steps(started, outcome)
            _persist_interrupted_and_exit(
                started=started,
                state=state,
                locale=locale,
                trace_steps=trace_steps,
                input_files=outcome.all_input_files if outcome is not None else [],
                output_format=output_format,
            )
            return
        if not isinstance(exc, Exception):
            raise
        if started is not None:
            error = classify(exc)
            failed_trace_steps = persist_exception_failure(
                started,
                trace_id=state.trace_id,
                settings=state.settings,
                skill_name=started.plan.steps[0].skill if started.plan.steps else targets[0],
                duration_s=time.monotonic() - start,
                error=error,
            )
            if _json_output_mode(output_format):
                _emit_json_output(
                    _build_run_output_payload(
                        trace_id=state.trace_id,
                        run_dir=started.run_dir,
                        resumed_from=started.resumed_from,
                        trace_steps=failed_trace_steps,
                        status="failed",
                    )
                )
        elif _json_output_mode(output_format):
            _emit_json_output(
                _build_run_output_payload(
                    trace_id=state.trace_id,
                    run_dir=None,
                    resumed_from=None,
                    trace_steps=[],
                    status="failed",
                )
            )
        report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
        return

    if started is None or outcome is None:
        raise InternalError("run_from_targets: no exception but the run never started")
    plan = started.plan
    outcome, trace_steps, deduped_inputs = finalize_successful_outcome(started, outcome)

    # From here on, all disk writes for the successful path are protected:
    # a mid-write OSError (full disk, permissions changed, directory
    # removed) must classify and `report_and_exit`, not surface a bare
    # traceback for a skill that actually finished computing (ticket 01,
    # item 5). A `KeyboardInterrupt`/`SystemExit` here still has the full,
    # real `trace_steps` on hand -- no need to fall back to a placeholder.
    try:
        interpretation = build_report_interpretation_for_outcome(outcome, settings=state.settings)
        persist_run_metadata(
            started,
            trace_id=state.trace_id,
            settings=state.settings,
            trace_steps=trace_steps,
            input_files=deduped_inputs,
            interpretation=interpretation,
        )
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            _persist_interrupted_and_exit(
                started=started,
                state=state,
                locale=locale,
                trace_steps=trace_steps,
                input_files=deduped_inputs,
                output_format=output_format,
            )
            return
        if not isinstance(exc, Exception):
            raise
        if _json_output_mode(output_format):
            _emit_json_output(
                _build_run_output_payload(
                    trace_id=state.trace_id,
                    run_dir=started.run_dir,
                    resumed_from=started.resumed_from,
                    trace_steps=trace_steps,
                    status="failed",
                )
            )
        report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
        return

    if _json_output_mode(output_format):
        run_status = "failed" if any(e.error is not None for e in outcome.executions) else "ok"
        _emit_json_output(
            _build_run_output_payload(
                trace_id=state.trace_id,
                run_dir=started.run_dir,
                resumed_from=started.resumed_from,
                trace_steps=trace_steps,
                status=run_status,
            )
        )
    else:
        for execution in outcome.executions:
            if execution.result is not None and not execution.blocked:
                _print_result(execution.result, started.run_dir, locale)

    _summarize_and_exit(
        outcome.executions,
        trace_id=state.trace_id,
        verbose=effective_verbose,
        multi_skill=len(plan.targets) > 1,
        locale=locale,
        output_format=output_format,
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
            "step_timeout",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--step-timeout",
                min=0.001,
                help=(
                    "Maximum seconds each skill step may run before termination. "
                    "Default: unlimited. Applies per step, not per run."
                ),
            ),
            annotation=float | None,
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
        inspect.Parameter(
            "output",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                "text",
                "--output",
                help="Output format: text (default, human-readable) or json (machine-readable).",
            ),
            annotation=str,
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
        step_timeout: float | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        output: str = "text",
        **kwargs: Any,
    ) -> None:
        _ = workers  # single-skill runs stay in-process unless --step-timeout is set
        run_from_targets(
            ctx,
            [skill_cls.name],
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            step_timeout=step_timeout,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=False,
            output_format=output,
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
        step_timeout: float | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        output: str = "text",
        **kwargs: Any,
    ) -> None:
        run_from_targets(
            ctx,
            skills,
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            workers=workers,
            step_timeout=step_timeout,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=True,
            output_format=output,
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
