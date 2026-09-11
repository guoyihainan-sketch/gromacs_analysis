"""Execute `gmxa run` against an already-built skill target list."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any, NoReturn

import typer
from pydantic import BaseModel

from gmx_agent.backends.resolution import BackendResolution
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run_output import (
    announce_interrupted,
    emit_tool_result_json,
    emit_tool_result_json_from_run_dir,
    json_output_mode,
    print_result,
    status_console,
    status_spinner_enabled,
    summarize_and_exit,
)
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import GmxAgentError, UserInputError, classify
from gmx_agent.core.i18n import Locale, resolve_locale, translate
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.params import build_params_for_skills, unowned_param_names
from gmx_agent.core.report import ReportInterpretation
from gmx_agent.core.run_directory import TraceStep
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    RunPlanInterrupted,
    RunPlanRequest,
    StartedRun,
    persist_run_metadata,
    run_plan,
)
from gmx_agent.skills.registry import get_skill

_logger = logging.getLogger("gmx_agent.cli.run")


def _failed_step(skill: str, error: GmxAgentError, *, duration_s: float = 0.0) -> StepExecution:
    return StepExecution(
        skill=skill,
        result=None,
        error=error,
        duration_s=duration_s,
        fingerprint="",
        input_files=(),
    )


def persist_interrupted_and_exit(
    *,
    started: StartedRun,
    trace_id: str,
    settings: Settings,
    locale: Locale,
    trace_steps: list[TraceStep],
    input_files: list[InputFile],
    output_format: str = "text",
    target: str | None = None,
) -> NoReturn:
    """Finish the run directory for a `KeyboardInterrupt`/`SystemExit` (SIGINT's
    standard exit code): all four metadata files complete and parsable, then
    exit 130 with a one-line `--resume` hint instead of a bare traceback.

    Shared by `gmxa run` and `gmxa chat` so an interrupt never leaves a reused
    run directory looking like a successful complete session.
    """
    persist_run_metadata(
        started,
        trace_id=trace_id,
        settings=settings,
        trace_steps=trace_steps,
        input_files=input_files,
    )
    envelope_target = target if target is not None else started.plan.targets[-1]
    if json_output_mode(output_format):
        emit_tool_result_json_from_run_dir(
            started.run_dir,
            target=envelope_target,
            max_bytes=settings.tool_result_max_bytes,
        )
    else:
        announce_interrupted(started.run_dir, locale)
    raise typer.Exit(code=130)


def run_from_targets(
    ctx: typer.Context,
    targets: list[str],
    *,
    resume: Path | None = None,
    strict_hash: bool = False,
    workers: int | None = None,
    frame_parallel: bool = False,
    use_process_pool: bool = False,
    step_timeout: float | None = None,
    thought: str | None = None,
    rationales: dict[str, str] | None = None,
    generation: dict[str, object] | None = None,
    backend_choice: str | None = None,
    output_format: str = "text",
    params_by_skill: dict[str, BaseModel] | None = None,
    explicit_param_names: list[str] | None = None,
    **kwargs: Any,
) -> None:
    state: AppState = ctx.obj
    locale = resolve_locale(state.settings)

    try:
        plan = build_execution_plan(targets, get_skill=get_skill)
        if explicit_param_names:
            unowned = unowned_param_names([step.skill for step in plan.steps], explicit_param_names)
            if unowned:
                flagged = ", ".join(f"--{name.replace('_', '-')}" for name in unowned)
                raise UserInputError(f"option(s) not applicable to this run: {flagged}")
        resolved_params = (
            params_by_skill
            if params_by_skill is not None
            else build_params_for_skills([step.skill for step in plan.steps], kwargs)
        )

        status_message = translate("run.status_running", locale, n=len(plan.steps))
        status = (
            status_console(output_format).status(status_message)
            if status_spinner_enabled(output_format)
            else None
        )
        status_ctx = status if status is not None else nullcontext()

        def _on_step_start(skill_name: str) -> None:
            if status is not None:
                status.update(translate("run.status_step_running", locale, skill=skill_name))

        def _on_step_done(execution: StepExecution) -> None:
            if status is not None:
                status.update(translate("run.status_step_done", locale, skill=execution.skill))

        def _on_backend_resolved(resolution: BackendResolution) -> None:
            if json_output_mode(output_format):
                return
            typer.echo(
                translate(
                    "run.backend_requested",
                    locale,
                    requested=resolution.requested,
                    resolved=resolution.backend.name,
                )
            )

        def _around_execute(run: Callable[[], None]) -> None:
            with status_ctx:
                run()

        interpretation_status = (
            status_console(output_format).status("Interpreting results…")
            if status_spinner_enabled(output_format)
            else nullcontext()
        )

        def _interpret(executions: list[StepExecution]) -> ReportInterpretation | None:
            with interpretation_status:
                from gmx_agent.llm.interpretation import build_report_interpretation

                return build_report_interpretation(executions, settings=state.settings)

        result = run_plan(
            RunPlanRequest(
                targets=targets,
                settings=state.settings,
                trace_id=state.trace_id,
                params_by_skill=resolved_params,
                backend_choice=backend_choice,
                resume=resume,
                thought=thought,
                generation=generation,
                rationales=rationales,
                strict_hash=strict_hash,
                workers=workers,
                frame_parallel=frame_parallel,
                use_process_pool=use_process_pool,
                step_timeout_s=step_timeout,
                on_step_cached=lambda execution: _logger.info(
                    "skipping skill '%s' (cache hit, fingerprint %s)",
                    execution.skill,
                    execution.fingerprint,
                ),
                on_step_start=_on_step_start,
                on_step_done=_on_step_done,
                around_execute=_around_execute,
                interpret=_interpret,
                on_backend_resolved=_on_backend_resolved,
            )
        )
    except typer.Exit:
        raise
    except KeyboardInterrupt as exc:
        interrupted = exc.result if isinstance(exc, RunPlanInterrupted) else None
        if interrupted is None:
            raise typer.Exit(code=130) from exc
        persist_interrupted_and_exit(
            started=interrupted.started,
            trace_id=state.trace_id,
            settings=state.settings,
            locale=locale,
            trace_steps=interrupted.trace_steps,
            input_files=interrupted.input_files,
            output_format=output_format,
            target=targets[-1],
        )
    except SystemExit:
        raise
    except Exception as exc:
        started = getattr(exc, "run_plan_started", None)
        outcome = getattr(exc, "run_plan_outcome", None)
        finalized = bool(getattr(exc, "run_plan_finalized", False))
        if isinstance(started, StartedRun) and not finalized:
            if json_output_mode(output_format):
                emit_tool_result_json_from_run_dir(
                    started.run_dir,
                    target="<run>",
                    max_bytes=state.settings.tool_result_max_bytes,
                )
        elif json_output_mode(output_format):
            if isinstance(started, StartedRun) and isinstance(outcome, RunOutcome):
                emit_tool_result_json(
                    target="<run>",
                    executions=[*outcome.executions, _failed_step("<run>", classify(exc))],
                    trace_id=state.trace_id,
                    run_dir=started.run_dir,
                    configured_backend=started.backend.name,
                    max_bytes=state.settings.tool_result_max_bytes,
                )
            else:
                emit_tool_result_json(
                    target=targets[-1],
                    executions=[_failed_step(targets[-1], classify(exc))],
                    trace_id=state.trace_id,
                    run_dir=None,
                    max_bytes=state.settings.tool_result_max_bytes,
                )
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose, logger=_logger)

    if json_output_mode(output_format):
        emit_tool_result_json(
            target=targets[-1],
            executions=result.outcome.executions,
            trace_id=state.trace_id,
            run_dir=result.started.run_dir,
            configured_backend=result.started.backend.name,
            max_bytes=state.settings.tool_result_max_bytes,
        )
    else:
        for execution in result.outcome.executions:
            if execution.result is not None and not execution.blocked:
                print_result(execution.result, result.started.run_dir, locale)

    summarize_and_exit(
        result.outcome.executions,
        trace_id=state.trace_id,
        verbose=state.verbose,
        multi_skill=len(result.started.plan.targets) > 1,
        locale=locale,
        output_format=output_format,
    )
