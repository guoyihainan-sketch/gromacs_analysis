"""MCP tool execution: registered skills run through `execute_plan`.

This module must not import the MCP SDK. The optional server wrapper lives
in `gmx_agent.mcp.server` and calls `execute_skill_tool`.
"""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import ValidationError

import gmx_agent.skills  # noqa: F401 -- register built-in skills
from gmx_agent.backends.resolution import resolve_backend_for_plan
from gmx_agent.config.settings import Settings, load_settings
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import GmxAgentError, UserInputError, classify
from gmx_agent.core.logging_setup import set_trace_id
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.params import build_params_for_skills
from gmx_agent.core.run_directory import plan_step_records
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    StartedRun,
    execute_plan,
    finalize_successful_outcome,
    persist_exception_failure,
    persist_run_metadata,
    prepare_started_run,
)
from gmx_agent.core.tool_result import project_tool_result
from gmx_agent.skills.registry import get_skill

_PLOT_LOCK = threading.Lock()


def _reject_paths_outside_cwd(arguments: dict[str, Any]) -> None:
    sandbox = Path.cwd().resolve()
    for key in ("trajectory", "topology"):
        raw = arguments.get(key)
        if raw in (None, ""):
            continue
        resolved = Path(str(raw)).expanduser().resolve()
        if not resolved.is_relative_to(sandbox):
            raise UserInputError(f"{key} path {raw!r} is outside the working directory ({sandbox})")


def _failed_envelope(
    name: str,
    error: GmxAgentError,
    *,
    trace_id: str,
    run_dir: Path | None,
    configured_backend: str | None,
    max_bytes: int,
    duration_s: float = 0.0,
) -> dict[str, Any]:
    return project_tool_result(
        target=name,
        executions=[
            StepExecution(
                skill=name,
                result=None,
                error=error,
                duration_s=duration_s,
                fingerprint="",
                input_files=(),
            )
        ],
        trace_id=trace_id,
        run_dir=run_dir,
        configured_backend=configured_backend,
        max_bytes=max_bytes,
    )


def execute_skill_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    settings: Settings | None = None,
    trace_id: str | None = None,
    backend_choice: str | None = None,
) -> dict[str, Any]:
    """Run one registered skill (dependency-expanded) and return the envelope."""
    resolved_settings = settings if settings is not None else load_settings()
    resolved_trace_id = trace_id or uuid.uuid4().hex[:12]
    set_trace_id(resolved_trace_id)
    max_bytes = resolved_settings.tool_result_max_bytes
    raw_arguments = dict(arguments or {})
    if backend_choice is None:
        raw_backend = raw_arguments.pop("backend", None)
        if isinstance(raw_backend, str):
            backend_choice = raw_backend
    _reject_paths_outside_cwd(raw_arguments)
    start = time.monotonic()
    started: StartedRun | None = None
    outcome: RunOutcome | None = None

    try:
        skill_cls = get_skill(name)
        params = skill_cls.Params(**raw_arguments)
        plan = build_execution_plan([name], get_skill=get_skill)
        params_by_skill = build_params_for_skills(
            [step.skill for step in plan.steps], params.model_dump()
        )
        resolution = resolve_backend_for_plan(plan, resolved_settings, backend_choice)
        started, previous_trace = prepare_started_run(
            settings=resolved_settings,
            trace_id=resolved_trace_id,
            plan=plan,
            resolved_backend=resolution.backend,
            backend_warnings=resolution.warnings,
            resume=None,
            plan_step_records=plan_step_records(plan),
        )
        outcome = RunOutcome(executions=[], all_input_files=[])
        with _PLOT_LOCK:
            execute_plan(
                plan,
                params_by_skill=params_by_skill,
                trace_id=resolved_trace_id,
                started=started,
                strict_hash=False,
                workers=None,
                frame_parallel=False,
                previous_trace=previous_trace,
                use_process_pool=False,
                outcome=outcome,
                settings=resolved_settings,
                step_timeout_s=resolved_settings.step_timeout_s,
            )
        outcome, trace_steps, deduped_inputs = finalize_successful_outcome(started, outcome)
        persist_run_metadata(
            started,
            trace_id=resolved_trace_id,
            settings=resolved_settings,
            trace_steps=trace_steps,
            input_files=deduped_inputs,
        )
        return project_tool_result(
            target=name,
            executions=outcome.executions,
            trace_id=resolved_trace_id,
            run_dir=started.run_dir,
            configured_backend=started.backend.name,
            max_bytes=max_bytes,
        )
    except ValidationError as exc:
        return _failed_envelope(
            name,
            UserInputError(str(exc), cause=exc),
            trace_id=resolved_trace_id,
            run_dir=None,
            configured_backend=None,
            max_bytes=max_bytes,
            duration_s=time.monotonic() - start,
        )
    except Exception as exc:
        error = classify(exc)
        duration_s = time.monotonic() - start
        if started is not None:
            persist_exception_failure(
                started,
                trace_id=resolved_trace_id,
                settings=resolved_settings,
                duration_s=duration_s,
                error=error,
                input_files=outcome.all_input_files if outcome is not None else [],
                executions=outcome.executions if outcome is not None else None,
            )
            run_dir = started.run_dir
            configured = started.backend.name
        else:
            run_dir = None
            configured = None
        return _failed_envelope(
            name,
            error,
            trace_id=resolved_trace_id,
            run_dir=run_dir,
            configured_backend=configured,
            max_bytes=max_bytes,
            duration_s=duration_s,
        )


__all__ = ["execute_skill_tool"]
