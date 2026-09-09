"""Execute `gmxa run` against an already-built skill target list."""

from __future__ import annotations

import logging
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import typer
from pydantic import BaseModel

from gmx_agent.backends.resolution import resolve_backend_for_plan
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run_output import (
    _announce_interrupted,
    _emit_tool_result_json,
    _emit_tool_result_json_from_run_dir,
    _json_output_mode,
    _print_result,
    _status_console,
    _status_spinner_enabled,
    _summarize_and_exit,
)
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import GmxAgentError, InternalError, UserInputError, classify
from gmx_agent.core.i18n import Locale, resolve_locale, translate
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.params import build_params_for_skills, unowned_param_names
from gmx_agent.core.run_directory import TraceStep, plan_step_records
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    StartedRun,
    execute_plan,
    finalize_successful_outcome,
    interrupted_trace_steps,
    persist_exception_failure,
    persist_interrupted_metadata,
    persist_run_metadata,
    prepare_started_run,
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
) -> None:
    """Finish the run directory for a `KeyboardInterrupt`/`SystemExit` (SIGINT's
    standard exit code): all four metadata files complete and parsable, then
    exit 130 with a one-line `--resume` hint instead of a bare traceback.

    Shared by `gmxa run` and `gmxa chat` so an interrupt never leaves a reused
    run directory looking like a successful complete session.
    """
    persist_interrupted_metadata(
        started,
        trace_id=trace_id,
        settings=settings,
        trace_steps=trace_steps,
        input_files=input_files,
    )
    envelope_target = target if target is not None else started.plan.targets[-1]
    if _json_output_mode(output_format):
        _emit_tool_result_json_from_run_dir(
            started.run_dir,
            target=envelope_target,
            max_bytes=settings.tool_result_max_bytes,
        )
    else:
        _announce_interrupted(started.run_dir, locale)
    raise typer.Exit(code=130)


def _persist_interrupted_and_exit(
    *,
    started: StartedRun,
    state: AppState,
    locale: Locale,
    trace_steps: list[TraceStep],
    input_files: list[InputFile],
    output_format: str = "text",
    target: str,
) -> None:
    persist_interrupted_and_exit(
        started=started,
        trace_id=state.trace_id,
        settings=state.settings,
        locale=locale,
        trace_steps=trace_steps,
        input_files=input_files,
        output_format=output_format,
        target=target,
    )


def run_from_targets(
    ctx: typer.Context,
    targets: list[str],
    *,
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
    params_by_skill: dict[str, BaseModel] | None = None,
    explicit_param_names: list[str] | None = None,
    **kwargs: Any,
) -> None:
    state: AppState = ctx.obj
    locale = resolve_locale(state.settings)
    started: StartedRun | None = None
    outcome: RunOutcome | None = None
    start = time.monotonic()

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
        resolution = resolve_backend_for_plan(plan, state.settings, backend_choice)
        resolved_backend = resolution.backend
        if not _json_output_mode(output_format):
            typer.echo(
                translate(
                    "run.backend_requested",
                    locale,
                    requested=resolution.requested,
                    resolved=resolved_backend.name,
                )
            )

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
        status = (
            _status_console(output_format).status(status_message)
            if _status_spinner_enabled(output_format)
            else None
        )
        status_ctx = status if status is not None else nullcontext()

        def _on_step_start(skill_name: str) -> None:
            if status is not None:
                status.update(translate("run.status_step_running", locale, skill=skill_name))

        def _on_step_done(execution: StepExecution) -> None:
            if status is not None:
                status.update(translate("run.status_step_done", locale, skill=execution.skill))

        with status_ctx:
            execute_plan(
                plan,
                params_by_skill=resolved_params,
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
                on_step_start=_on_step_start,
                on_step_done=_on_step_done,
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
                target=targets[-1],
            )
            return
        if not isinstance(exc, Exception):
            raise
        if started is not None:
            persist_exception_failure(
                started,
                trace_id=state.trace_id,
                settings=state.settings,
                duration_s=time.monotonic() - start,
                error=classify(exc),
                input_files=outcome.all_input_files if outcome is not None else [],
                executions=outcome.executions if outcome is not None else None,
            )
            if _json_output_mode(output_format):
                _emit_tool_result_json_from_run_dir(
                    started.run_dir,
                    target="<run>",
                    max_bytes=state.settings.tool_result_max_bytes,
                )
        elif _json_output_mode(output_format):
            _emit_tool_result_json(
                target=targets[-1],
                executions=[_failed_step(targets[-1], classify(exc))],
                trace_id=state.trace_id,
                run_dir=None,
                max_bytes=state.settings.tool_result_max_bytes,
            )
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose, logger=_logger)
        return

    if started is None or outcome is None:
        raise InternalError("run_from_targets: no exception but the run never started")
    plan = started.plan
    outcome, trace_steps, deduped_inputs = finalize_successful_outcome(started, outcome)

    # From here on, all disk writes for the successful path are protected:
    # a mid-write OSError (full disk, permissions changed, directory
    # removed) must classify and `report_and_exit`, not surface a bare
    # traceback for a skill that actually finished computing. A
    # `KeyboardInterrupt`/`SystemExit` here still has the full,
    # real `trace_steps` on hand -- no need to fall back to a placeholder.
    try:
        interpretation_status = (
            _status_console(output_format).status("Interpreting results…")
            if _status_spinner_enabled(output_format)
            else nullcontext()
        )
        with interpretation_status:
            from gmx_agent.llm.interpretation import build_report_interpretation

            interpretation = build_report_interpretation(
                outcome.executions, settings=state.settings
            )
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
                target=targets[-1],
            )
            return
        if not isinstance(exc, Exception):
            raise
        if _json_output_mode(output_format):
            _emit_tool_result_json(
                target="<run>",
                executions=[*outcome.executions, _failed_step("<run>", classify(exc))],
                trace_id=state.trace_id,
                run_dir=started.run_dir,
                configured_backend=started.backend.name,
                max_bytes=state.settings.tool_result_max_bytes,
            )
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose, logger=_logger)
        return

    if _json_output_mode(output_format):
        _emit_tool_result_json(
            target=targets[-1],
            executions=outcome.executions,
            trace_id=state.trace_id,
            run_dir=started.run_dir,
            configured_backend=resolved_backend.name,
            max_bytes=state.settings.tool_result_max_bytes,
        )
    else:
        for execution in outcome.executions:
            if execution.result is not None and not execution.blocked:
                _print_result(execution.result, started.run_dir, locale)

    _summarize_and_exit(
        outcome.executions,
        trace_id=state.trace_id,
        verbose=state.verbose,
        multi_skill=len(plan.targets) > 1,
        locale=locale,
        output_format=output_format,
    )
