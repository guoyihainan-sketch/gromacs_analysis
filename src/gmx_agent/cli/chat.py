"""`gmxa chat`: interactive analysis session.

Structured session state (`core.session.ChatSession`), not conversation
history, is what resolves references a follow-up turn leaves out ("now also
compute hydrogen bonds"): every turn's prompt is built from the session's
current trajectory/topology, completed capabilities, and produced artifacts
(`llm.prompting.build_chat_prompt`), plus a small bounded window of recent
raw messages kept only for tone. All turns in one session share a single run
directory, created on the first turn that actually executes a skill and
never replaced afterwards, so artifacts accumulate instead of each turn
getting its own (unlike `gmxa run`/`gmxa plan`).

This module composes existing, unmodified building blocks -- `core.dag`,
`core.orchestrator`, `core.plan`'s JSON extraction/validation, and
`core.run_directory.plan_step_records` -- rather than reimplementing DAG
expansion or skill execution.
"""

from __future__ import annotations

import inspect
import readline  # noqa: F401 -- import side effect: gives input() history + line editing (Unix)
from collections.abc import Callable
from pathlib import Path
from typing import Any

import typer

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run_commands import _common_run_parameters
from gmx_agent.cli.run_execute import persist_interrupted_and_exit
from gmx_agent.cli.run_output import (
    RunOutputFormat,
    emit_tool_result_json,
    emit_tool_result_json_from_run_dir,
)
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import UserInputError, classify
from gmx_agent.core.i18n import resolve_locale
from gmx_agent.core.plan import (
    UserPlan,
    extract_json_from_model_text,
    params_for_execution_plan,
    rationales_by_skill,
    user_plan_from_model_dict,
    validate_user_plan,
)
from gmx_agent.core.run_directory import (
    TRACE_FILENAME,
    TraceRecord,
    TraceStep,
    read_trace,
)
from gmx_agent.core.run_lifecycle import (
    RunOutcome,
    RunPlanInterrupted,
    RunPlanRequest,
    StartedRun,
    persist_run_metadata,
    run_plan,
)
from gmx_agent.core.session import SESSION_FILENAME, ChatSession
from gmx_agent.core.skill import SkillStatus
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available
from gmx_agent.llm.client import generate
from gmx_agent.llm.prompting import build_chat_prompt, build_skill_catalog_text
from gmx_agent.skills.registry import get_skill

GenerateText = Callable[[str], str]
ReadInput = Callable[[str], str]

_EXIT_COMMANDS = frozenset({"exit", "quit", ":q"})
_STATUS_COMMAND = "status"
_HELP_COMMAND = "help"

_WELCOME_TEXT = (
    "gmx-agent interactive session. Describe an analysis in natural language.\n"
    "Commands: 'status' (completed analyses + artifact locations), "
    "'exit'/'quit' (end session)."
)


def resolve_turn_plan(
    message: str,
    session: ChatSession,
    generate_text: GenerateText,
    skill_catalog: str,
) -> tuple[UserPlan, str]:
    """Build the turn's prompt from `session`'s structured state, call the
    model, and validate its response into a `UserPlan`. Returns the prompt
    text alongside the plan so callers (and tests) can inspect what was
    actually sent -- this is the seam the checklist's "second turn's prompt
    contains the trajectory set in the first turn" assertion runs against.
    """
    prompt = build_chat_prompt(
        message,
        session_context=session.to_prompt_context(),
        skill_catalog=skill_catalog,
        recent_messages=[(m.role, m.text) for m in session.recent_messages],
    )
    raw_text = generate_text(prompt)
    raw_dict = extract_json_from_model_text(raw_text)
    if not isinstance(raw_dict, dict):
        raise UserInputError("model output must be a JSON object")
    user_plan = user_plan_from_model_dict(raw_dict)
    validate_user_plan(user_plan)
    return user_plan, prompt


def _apply_turn_results(session: ChatSession, outcome: RunOutcome) -> None:
    recorded_paths = {artifact.path for artifact in session.artifacts}
    for execution in outcome.executions:
        result = execution.result
        if result is None:
            continue
        if result.status in {SkillStatus.OK, SkillStatus.SKIPPED}:
            session.record_capability(result.skill)
        for artifact in result.artifacts:
            if artifact.path not in recorded_paths:
                session.artifacts.append(artifact)
                recorded_paths.add(artifact.path)


def _persist_turn(
    session: ChatSession,
    started: StartedRun,
    *,
    trace_id: str,
    settings: Settings,
    new_trace_steps: list[TraceStep],
    input_files: list[InputFile],
) -> None:
    session.trace_steps.extend(new_trace_steps)
    persist_run_metadata(
        started,
        trace_id=trace_id,
        settings=settings,
        trace_steps=session.trace_steps,
        input_files=input_files,
    )
    session.save(started.run_dir / SESSION_FILENAME)


def execute_turn(
    session: ChatSession,
    user_plan: UserPlan,
    *,
    settings: Settings,
    trace_id: str,
    workers: int | None = None,
    frame_parallel: bool = False,
    step_timeout: float | None = None,
    backend_choice: str | None = None,
    strict_hash: bool = False,
    output_format: str = "text",
) -> list[TraceStep]:
    """Run every skill in `user_plan` (dependency-expanded) against the
    session's single, reused run directory, updating `session` in place.

    Raises the first skill's classified error, if any, after persisting the
    steps that did complete this turn -- a failed follow-up turn does not
    erase earlier turns' recorded results.
    """
    targets = [step.skill for step in user_plan.steps]
    plan = build_execution_plan(targets, get_skill=get_skill)
    params_by_skill = params_for_execution_plan(user_plan, plan)

    session.update_inputs(trajectory=user_plan.trajectory, topology=user_plan.topology)
    previous_trace = (
        TraceRecord(trace_id=trace_id, steps=list(session.trace_steps))
        if session.trace_steps
        else None
    )
    try:
        result = run_plan(
            RunPlanRequest(
                targets=targets,
                settings=settings,
                trace_id=trace_id,
                params_by_skill=params_by_skill,
                backend_choice=backend_choice,
                run_dir=session.run_dir,
                created_at=session.created_at,
                previous_trace=previous_trace,
                thought=user_plan.thought,
                rationales=rationales_by_skill(user_plan),
                strict_hash=strict_hash,
                workers=workers,
                frame_parallel=frame_parallel,
                use_process_pool=len(plan.targets) > 1,
                step_timeout_s=step_timeout,
                persist=False,
                initial_input_files=list(session.input_files),
            )
        )
    except KeyboardInterrupt as exc:
        if not isinstance(exc, RunPlanInterrupted):
            raise
        started = exc.result.started
        session.run_dir = started.run_dir
        session.created_at = started.created_at
        session.trace_steps.extend(exc.result.trace_steps)
        session.save(started.run_dir / SESSION_FILENAME)
        persist_interrupted_and_exit(
            started=started,
            trace_id=trace_id,
            settings=settings,
            locale=resolve_locale(settings),
            trace_steps=list(session.trace_steps),
            input_files=exc.result.input_files,
            output_format=output_format,
            target=targets[-1],
        )
    except SystemExit:
        raise
    session.run_dir = result.started.run_dir
    session.created_at = result.started.created_at
    _apply_turn_results(session, result.outcome)
    session.input_files = list(result.input_files)
    _persist_turn(
        session,
        result.started,
        trace_id=trace_id,
        settings=settings,
        new_trace_steps=result.trace_steps,
        input_files=result.input_files,
    )
    turn_error = next(
        (execution.error for execution in result.outcome.executions if execution.error), None
    )
    if turn_error is not None:
        raise turn_error
    return result.trace_steps


def render_status(session: ChatSession) -> str:
    """The seam behind the `status` command: query completed analyses and
    where their artifacts live, without replaying the conversation."""
    lines = ["Session status:"]
    lines.append(
        f"  run directory: {session.run_dir if session.run_dir is not None else '(none yet)'}"
    )
    lines.append(
        f"  trajectory: {session.trajectory if session.trajectory is not None else '(none set)'}"
    )
    lines.append(
        f"  topology: {session.topology if session.topology is not None else '(none set)'}"
    )
    if session.completed_capabilities:
        lines.append("  completed analyses: " + ", ".join(session.completed_capabilities))
    else:
        lines.append("  completed analyses: (none yet)")
    if session.artifacts:
        lines.append("  produced artifacts:")
        for artifact in session.artifacts:
            lines.append(f"    - [{artifact.producer}] {artifact.kind}: {artifact.path}")
    else:
        lines.append("  produced artifacts: (none yet)")
    return "\n".join(lines)


def _summarize_trace_steps(trace_steps: list[TraceStep]) -> str:
    lines: list[str] = []
    for step in trace_steps:
        lines.append(f"{step.skill}: {step.status} ({step.duration_s:.3f}s)")
        for name, item in (step.metrics or {}).items():
            lines.append(f"  {name}: {item.get('value')} {item.get('unit') or ''}".rstrip())
    return "\n".join(lines) if lines else "(no steps executed)"


def resolve_resume_session_directory(value: Path, run_root: Path) -> Path:
    expanded = value.expanduser()
    if expanded.is_dir():
        run_dir = expanded.resolve()
    else:
        token = str(value)
        matches = [
            path
            for path in run_root.iterdir()
            if path.is_dir() and (path.name == token or path.name.endswith(f"-{token}"))
        ]
        if not matches:
            raise UserInputError(
                f"--resume-session is not an existing run directory or session id: {value}. "
                "Pass a run directory produced by a previous `gmxa chat`."
            )
        if len(matches) > 1:
            names = ", ".join(path.name for path in matches)
            raise UserInputError(
                f"--resume-session {value} matches multiple run directories: {names}"
            )
        run_dir = matches[0]
    if not (run_dir / SESSION_FILENAME).is_file():
        raise UserInputError(
            f"--resume-session directory has no {SESSION_FILENAME}: {run_dir}. "
            "Pass a run directory produced by a previous `gmxa chat`."
        )
    return run_dir


def load_resumed_chat_session(run_dir: Path) -> ChatSession:
    session = ChatSession.load(run_dir / SESSION_FILENAME)
    session.run_dir = run_dir
    if (run_dir / TRACE_FILENAME).is_file():
        session.trace_steps = list(read_trace(run_dir).steps)
    return session


def run_chat_loop(
    ctx: typer.Context,
    *,
    read_input: ReadInput = input,
    generate_text: GenerateText | None = None,
    workers: int | None = None,
    frame_parallel: bool = False,
    step_timeout: float | None = None,
    backend_choice: str | None = None,
    resume_session: Path | None = None,
    strict_hash: bool = False,
    output_format: str = "text",
) -> None:
    """The interactive REPL. `read_input`/`generate_text` are injectable so
    tests can drive a session without a terminal or a real inference
    service -- the same injectable-transport pattern `llm.client.generate`
    and `generate_user_plan_from_nl` already use.
    """
    state: AppState = ctx.obj
    if resume_session is not None:
        session = load_resumed_chat_session(
            resolve_resume_session_directory(resume_session, state.settings.run_root)
        )
    else:
        session = ChatSession()
    catalog = build_skill_catalog_text()
    text_generator = generate_text or (lambda prompt: generate(prompt, settings=state.settings))

    typer.echo(_WELCOME_TEXT, err=output_format == "json")
    any_turn_failed = False
    while True:
        try:
            message = read_input("gmxa> ").strip()
        except EOFError:
            typer.echo("", err=output_format == "json")
            break
        except KeyboardInterrupt:
            typer.echo("", err=output_format == "json")
            continue
        if not message:
            continue
        lowered = message.lower()
        if lowered in _EXIT_COMMANDS:
            break
        if lowered == _STATUS_COMMAND:
            typer.echo(render_status(session), err=output_format == "json")
            continue
        if lowered == _HELP_COMMAND:
            typer.echo(_WELCOME_TEXT, err=output_format == "json")
            continue

        session.record_message("user", message)
        try:
            user_plan, _prompt = resolve_turn_plan(message, session, text_generator, catalog)
            trace_steps = execute_turn(
                session,
                user_plan,
                settings=state.settings,
                trace_id=state.trace_id,
                workers=workers,
                frame_parallel=frame_parallel,
                step_timeout=step_timeout,
                backend_choice=backend_choice,
                strict_hash=strict_hash,
                output_format=output_format,
            )
        except typer.Exit:
            raise
        except KeyboardInterrupt:
            raise typer.Exit(code=130) from None
        except SystemExit:
            raise
        except Exception as exc:
            error = classify(exc)
            typer.echo(f"error: {error.message}", err=output_format == "json")
            session.record_message("assistant", f"error: {error.message}")
            any_turn_failed = True
            continue

        summary = _summarize_trace_steps(trace_steps)
        typer.echo(summary, err=output_format == "json")
        session.record_message("assistant", summary)
    if output_format == "json" and not any_turn_failed:
        envelope_target = session.trace_steps[-1].skill if session.trace_steps else "<chat>"
        if session.run_dir is not None:
            emit_tool_result_json_from_run_dir(
                session.run_dir,
                target=envelope_target,
                max_bytes=state.settings.tool_result_max_bytes,
            )
        else:
            emit_tool_result_json(
                target=envelope_target,
                executions=[],
                trace_id=state.trace_id,
                run_dir=None,
                max_bytes=state.settings.tool_result_max_bytes,
            )
    if any_turn_failed:
        raise typer.Exit(code=1)


def _chat_unique_parameters() -> list[inspect.Parameter]:
    return [
        inspect.Parameter(
            "resume_session",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--resume-session",
                help=(
                    "Continue a previous `gmxa chat` session from its run directory "
                    "(or the directory name / short id under the run root). Reloads "
                    "session.json and reuses that run directory."
                ),
            ),
            annotation=Path | None,
        ),
    ]


def chat_command(ctx: typer.Context, **kwargs: Any) -> None:
    """Start an interactive analysis session."""
    state: AppState = ctx.obj
    resume: Path | None = kwargs.get("resume")
    resume_session: Path | None = kwargs.get("resume_session")
    strict_hash: bool = kwargs["strict_hash"]
    workers: int | None = kwargs.get("workers")
    step_timeout: float | None = kwargs.get("step_timeout")
    frame_parallel: bool = kwargs["frame_parallel"]
    backend: str | None = kwargs.get("backend")
    output: RunOutputFormat = kwargs["output"]
    if resume is not None and resume_session is not None:
        raise UserInputError("pass only one of --resume and --resume-session")
    if not is_llm_available(state.settings):
        typer.echo(LLM_UNAVAILABLE_HINT, err=output.value == "json")
        raise typer.Exit(code=1)
    try:
        run_chat_loop(
            ctx,
            workers=workers,
            frame_parallel=frame_parallel,
            step_timeout=step_timeout,
            backend_choice=backend,
            resume_session=resume_session or resume,
            strict_hash=strict_hash,
            output_format=output.value,
        )
    except typer.Exit:
        raise
    except KeyboardInterrupt as exc:
        raise typer.Exit(code=130) from exc
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover -- defensive; turn errors are caught in-loop
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


chat_command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
    [
        inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context),
        *_common_run_parameters(),
        *_chat_unique_parameters(),
    ]
)


__all__ = [
    "chat_command",
    "execute_turn",
    "render_status",
    "resolve_turn_plan",
    "run_chat_loop",
]
