"""`gmxa chat`: interactive analysis session (ticket 24).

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
`core.orchestrator`, `core.plan`'s JSON extraction/validation, and a few
public helpers re-exported from `cli.run` -- rather than reimplementing DAG
expansion or skill execution.
"""

from __future__ import annotations

import readline  # noqa: F401 -- import side effect: gives input() history + line editing (Unix)
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import typer

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run import (
    build_params_for_skills,
    plan_step_records,
    validate_skill_capabilities,
)
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore, InputFile
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import UserInputError, classify
from gmx_agent.core.orchestrator import run_skill_in_process
from gmx_agent.core.plan import (
    UserPlan,
    extract_json_from_model_text,
    merged_run_kwargs,
    rationales_by_skill,
    user_plan_from_model_dict,
    validate_user_plan,
)
from gmx_agent.core.run_directory import (
    TRACE_FILENAME,
    TraceStep,
    create_run_directory,
    read_trace,
    write_manifest,
    write_plan,
    write_report,
    write_trace,
)
from gmx_agent.core.session import SESSION_FILENAME, ChatSession
from gmx_agent.core.skill import Metric, SkillContext, SkillStatus
from gmx_agent.core.version import tool_version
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


class ChatTurnError(UserInputError):
    """One chat turn's request could not be parsed, validated, or executed."""


def _metrics_to_json(metrics: dict[str, Metric]) -> dict[str, dict[str, object]]:
    return {
        name: {"value": metric.value, "unit": metric.unit, "kind": metric.kind.value}
        for name, metric in metrics.items()
    }


def _dedupe_input_files(input_files: Sequence[InputFile]) -> list[InputFile]:
    seen: set[str] = set()
    deduped: list[InputFile] = []
    for input_file in input_files:
        key = str(input_file.path)
        if key not in seen:
            seen.add(key)
            deduped.append(input_file)
    return deduped


def _read_previous_trace_steps(run_dir: Path) -> list[TraceStep]:
    if not (run_dir / TRACE_FILENAME).is_file():
        return []
    return read_trace(run_dir).steps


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
        raise ChatTurnError("model output must be a JSON object")
    user_plan = user_plan_from_model_dict(raw_dict)
    validate_user_plan(user_plan)
    return user_plan, prompt


def _persist_turn(
    session: ChatSession,
    *,
    trace_id: str,
    settings: Settings,
    plan: ExecutionPlan,
    rationales: dict[str, str],
    thought: str,
    new_trace_steps: list[TraceStep],
) -> None:
    run_dir = session.run_dir
    assert run_dir is not None
    combined_steps = [*_read_previous_trace_steps(run_dir), *new_trace_steps]
    write_manifest(
        run_dir,
        trace_id=trace_id,
        tool_version=tool_version(),
        settings=settings,
        input_files=_dedupe_input_files(session.input_files),
        created_at=session.created_at or datetime.now(UTC).isoformat(),
    )
    write_plan(
        run_dir,
        trace_id=trace_id,
        targets=list(plan.targets),
        layers=[list(layer) for layer in plan.layers],
        steps=plan_step_records(plan, rationales=rationales),
        thought=thought,
    )
    write_trace(run_dir, trace_id=trace_id, steps=combined_steps)
    write_report(run_dir, trace_id=trace_id, steps=combined_steps)
    session.save(run_dir / SESSION_FILENAME)


def execute_turn(
    session: ChatSession,
    user_plan: UserPlan,
    *,
    settings: Settings,
    trace_id: str,
) -> list[TraceStep]:
    """Run every skill in `user_plan` (dependency-expanded) against the
    session's single, reused run directory, updating `session` in place.

    Raises the first skill's classified error, if any, after persisting the
    steps that did complete this turn -- a failed follow-up turn does not
    erase earlier turns' recorded results.
    """
    backend = resolve_backend(settings.default_backend)
    targets = [step.skill for step in user_plan.steps]
    plan = build_execution_plan(targets, get_skill=get_skill)
    params_by_skill = build_params_for_skills(
        [step.skill for step in plan.steps], merged_run_kwargs(user_plan)
    )
    for step in plan.steps:
        validate_skill_capabilities(get_skill(step.skill), backend)

    if session.run_dir is None:
        run_dir, created_at = create_run_directory(settings.run_root, trace_id=trace_id)
        session.run_dir = run_dir
        session.created_at = created_at
    session.update_inputs(trajectory=user_plan.trajectory, topology=user_plan.topology)

    artifact_store = ArtifactStore()
    for artifact in session.artifacts:
        artifact_store.add(artifact)

    skill_ctx = SkillContext(
        backend=backend,
        settings=settings,
        trace_id=trace_id,
        run_dir=session.run_dir,
        artifacts=artifact_store,
    )

    new_trace_steps: list[TraceStep] = []
    turn_error: Exception | None = None
    for name in [step.skill for step in plan.steps]:
        skill_cls = get_skill(name)
        params = params_by_skill[name]
        execution = run_skill_in_process(
            skill_cls, params, skill_ctx=skill_ctx, strict_hash=False, frame_parallel=False
        )
        session.input_files.extend(execution.input_files)
        if execution.error is not None:
            turn_error = execution.error
            new_trace_steps.append(
                TraceStep(
                    skill=name,
                    status=SkillStatus.FAILED.value,
                    backend=backend.name,
                    duration_s=execution.duration_s,
                    cache_hit=False,
                    warnings=[],
                    artifacts=[],
                    error={
                        "type": type(execution.error).__name__,
                        "message": execution.error.message,
                    },
                    fingerprint=execution.fingerprint,
                )
            )
            break
        result = execution.result
        assert result is not None
        session.artifacts.extend(result.artifacts)
        session.record_capability(name)
        new_trace_steps.append(
            TraceStep(
                skill=result.skill,
                status=result.status.value,
                backend=result.backend_used,
                duration_s=result.duration_s,
                cache_hit=result.cache_hit,
                warnings=result.warnings,
                artifacts=result.artifacts,
                fingerprint=execution.fingerprint,
                metrics=_metrics_to_json(result.metrics),
            )
        )

    _persist_turn(
        session,
        trace_id=trace_id,
        settings=settings,
        plan=plan,
        rationales=rationales_by_skill(user_plan),
        thought=user_plan.thought,
        new_trace_steps=new_trace_steps,
    )
    if turn_error is not None:
        raise turn_error
    return new_trace_steps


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


def run_chat_loop(
    ctx: typer.Context,
    *,
    read_input: ReadInput = input,
    generate_text: GenerateText | None = None,
) -> None:
    """The interactive REPL. `read_input`/`generate_text` are injectable so
    tests can drive a session without a terminal or a real inference
    service -- the same injectable-transport pattern `llm.client.generate`
    and ticket 23's `generate_user_plan_from_nl` already use.
    """
    state: AppState = ctx.obj
    session = ChatSession()
    catalog = build_skill_catalog_text()
    text_generator = generate_text or (lambda prompt: generate(prompt, settings=state.settings))

    typer.echo(_WELCOME_TEXT)
    while True:
        try:
            message = read_input("gmxa> ").strip()
        except EOFError:
            typer.echo("")
            break
        if not message:
            continue
        lowered = message.lower()
        if lowered in _EXIT_COMMANDS:
            break
        if lowered == _STATUS_COMMAND:
            typer.echo(render_status(session))
            continue
        if lowered == _HELP_COMMAND:
            typer.echo(_WELCOME_TEXT)
            continue

        session.record_message("user", message)
        try:
            user_plan, _prompt = resolve_turn_plan(message, session, text_generator, catalog)
            trace_steps = execute_turn(
                session, user_plan, settings=state.settings, trace_id=state.trace_id
            )
        except Exception as exc:
            error = classify(exc)
            typer.echo(f"error: {error.message}")
            session.record_message("assistant", f"error: {error.message}")
            continue

        summary = _summarize_trace_steps(trace_steps)
        typer.echo(summary)
        session.record_message("assistant", summary)


def chat_command(ctx: typer.Context) -> None:
    """Start an interactive analysis session."""
    state: AppState = ctx.obj
    if not is_llm_available(state.settings):
        typer.echo(LLM_UNAVAILABLE_HINT)
        raise typer.Exit(code=0)
    try:
        run_chat_loop(ctx)
    except Exception as exc:  # pragma: no cover -- defensive; turn errors are caught in-loop
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


__all__ = [
    "ChatTurnError",
    "chat_command",
    "execute_turn",
    "render_status",
    "resolve_turn_plan",
    "run_chat_loop",
]
