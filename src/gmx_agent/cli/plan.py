"""``gmxa plan`` command: file channel (ticket 22) and NL channel (ticket 23)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.tree import Tree

from gmx_agent.backends.resolution import resolve_run_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run import _collect_required_capabilities, run_from_targets
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.core.plan import (
    PlanGenerationResult,
    UserPlan,
    generate_user_plan_from_nl,
    load_user_plan,
    params_for_execution_plan,
    rationales_by_skill,
    validate_user_plan,
)
from gmx_agent.core.react import DEFAULT_MAX_STEPS, ReactResult, run_react_loop, write_react_trace
from gmx_agent.core.run_directory import create_run_directory, write_plan
from gmx_agent.core.skill import SkillContext
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available
from gmx_agent.llm.client import generate
from gmx_agent.skills.registry import get_skill


@dataclass(frozen=True)
class _PreviewStep:
    skill: str
    auto_added: bool
    backend: str
    fingerprint: str
    layer: int
    rationale: str | None


def _layer_index(plan: ExecutionPlan) -> dict[str, int]:
    index: dict[str, int] = {}
    for layer_num, layer in enumerate(plan.layers):
        for name in layer:
            index[name] = layer_num
    return index


def _build_preview_steps(
    user_plan: UserPlan,
    execution_plan: ExecutionPlan,
    *,
    backend_name: str,
    params_by_skill: dict[str, BaseModel],
) -> list[_PreviewStep]:
    layers = _layer_index(execution_plan)
    user_rationales = rationales_by_skill(user_plan)
    preview: list[_PreviewStep] = []
    for dag_step in execution_plan.steps:
        skill_cls = get_skill(dag_step.skill)
        params = params_by_skill[dag_step.skill]
        fingerprint, _ = fingerprint_for_skill_step(
            skill_cls,
            params,
            backend_name=backend_name,
        )
        preview.append(
            _PreviewStep(
                skill=dag_step.skill,
                auto_added=dag_step.auto_added,
                backend=backend_name,
                fingerprint=fingerprint,
                layer=layers[dag_step.skill],
                rationale=user_rationales.get(dag_step.skill),
            )
        )
    return preview


def _render_tree(preview_steps: list[_PreviewStep], *, thought: str) -> str:
    buffer = io.StringIO()
    console = Console(file=buffer, width=120)
    tree = Tree(f"[bold]Execution plan[/bold] — {thought}")
    by_layer: dict[int, list[_PreviewStep]] = {}
    for step in preview_steps:
        by_layer.setdefault(step.layer, []).append(step)

    for layer_num in sorted(by_layer):
        layer_branch = tree.add(f"[cyan]Layer {layer_num}[/cyan]")
        for step in by_layer[layer_num]:
            auto_tag = " [dim](auto)[/dim]" if step.auto_added else ""
            label = (
                f"{step.skill}{auto_tag} — backend={step.backend}, "
                f"fingerprint={step.fingerprint[:16]}..."
            )
            if step.rationale:
                label += f"\n    rationale: {step.rationale}"
            layer_branch.add(label)

    console.print(tree)
    return buffer.getvalue()


def _render_mermaid(preview_steps: list[_PreviewStep]) -> str:
    lines = ["graph TD"]
    node_ids: dict[str, str] = {}
    for index, step in enumerate(preview_steps):
        node_id = f"n{index}"
        node_ids[step.skill] = node_id
        label = step.skill
        if step.auto_added:
            label = f"{step.skill} (auto)"
        lines.append(
            f'    {node_id}["{label}<br/>{step.backend}<br/>fp:{step.fingerprint[:12]}..."]'
        )

    for step in preview_steps:
        skill_cls = get_skill(step.skill)
        for dep in skill_cls.requires:
            if dep in node_ids:
                lines.append(f"    {node_ids[dep]} --> {node_ids[step.skill]}")

    return "\n".join(lines)


def _print_generation_trace(generation: PlanGenerationResult) -> None:
    typer.echo("Plan generation trace:")
    for index, error in enumerate(generation.attempt_errors, start=1):
        typer.echo(f"  attempt {index}: validation failed — {error}")
    if generation.degraded:
        typer.echo(f"  degraded: {generation.degradation_message}")
    else:
        typer.echo(f"  succeeded on attempt {generation.attempt_count}")


def _print_dry_run(user_plan: UserPlan, preview_steps: list[_PreviewStep]) -> None:
    tree_text = _render_tree(preview_steps, thought=user_plan.thought)
    typer.echo(tree_text.rstrip())
    typer.echo("")
    typer.echo("```mermaid")
    typer.echo(_render_mermaid(preview_steps))
    typer.echo("```")


def _params_for_execution_plan(
    user_plan: UserPlan, execution_plan: ExecutionPlan
) -> dict[str, BaseModel]:
    return params_for_execution_plan(user_plan, execution_plan)


def _validate_capabilities(skill_cls: type[Any], backend: Any) -> None:
    from gmx_agent.cli.run import validate_skill_capabilities

    validate_skill_capabilities(skill_cls, backend)


def _execute_user_plan(
    ctx: typer.Context, user_plan: UserPlan, *, generation: PlanGenerationResult
) -> None:
    targets = [step.skill for step in user_plan.steps]
    execution_plan = build_execution_plan(targets, get_skill=get_skill)
    run_from_targets(
        ctx,
        targets,
        thought=user_plan.thought,
        rationales=rationales_by_skill(user_plan),
        use_process_pool=len(targets) > 1,
        generation=generation.to_plan_json_metadata(),
        params_by_skill=params_for_execution_plan(user_plan, execution_plan),
    )


def _resolve_user_plan_from_nl(
    request: str,
    *,
    settings: Settings,
) -> PlanGenerationResult:
    if not is_llm_available(settings):
        raise UserInputError(LLM_UNAVAILABLE_HINT)

    def _generate(prompt: str) -> str:
        return generate(prompt, settings=settings)

    return generate_user_plan_from_nl(request, generate=_generate)


def _print_react_result(result: ReactResult, run_dir: Path) -> None:
    typer.echo(f"ReAct trace (request: {result.request}):")
    for record in result.steps:
        if record.action == "finish":
            typer.echo(f"  step {record.step}: declared done — {record.summary}")
        elif record.status == "rejected":
            typer.echo(f"  step {record.step}: rejected — {record.error}")
        elif record.status == "ok":
            typer.echo(f"  step {record.step}: ran '{record.skill}' — {record.summary}")
        else:
            typer.echo(f"  step {record.step}: '{record.skill}' failed — {record.error}")
    typer.echo(f"Run directory: {run_dir}")
    if result.step_limit_hit:
        typer.echo(f"WARNING: {result.warning}")


def _run_react_mode(
    ctx: typer.Context,
    request: str,
    *,
    max_steps: int,
) -> None:
    """Experimental `--react` path (ticket 25): autonomous step-by-step
    skill selection instead of a deterministic plan-then-execute graph.
    See `core/react.py` for why this is bounded and off by default.
    """
    state: AppState = ctx.obj
    if not is_llm_available(state.settings):
        raise UserInputError(LLM_UNAVAILABLE_HINT)

    def _generate(prompt: str) -> str:
        return generate(prompt, settings=state.settings)

    resolution = resolve_run_backend(
        state.settings.default_backend,
        prefer_gmx=state.settings.prefer_gmx,
        required_capabilities=frozenset(),
    )
    backend = resolution.backend
    for warning in resolution.warnings:
        typer.echo(f"WARNING: {warning}")
    run_dir, _created_at = create_run_directory(state.settings.run_root, trace_id=state.trace_id)
    skill_ctx = SkillContext(
        backend=backend,
        settings=state.settings,
        trace_id=state.trace_id,
        run_dir=run_dir,
        artifacts=ArtifactStore(),
    )

    result = run_react_loop(request, generate=_generate, skill_ctx=skill_ctx, max_steps=max_steps)
    write_react_trace(run_dir, result)
    _print_react_result(result, run_dir)


def plan_command(
    ctx: typer.Context,
    request: Annotated[
        str | None,
        typer.Argument(help="Natural-language analysis request."),
    ] = None,
    from_file: Annotated[
        Path | None,
        typer.Option("--from-file", help="Path to a YAML plan file."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the expanded execution graph without running it."),
    ] = False,
    react: Annotated[
        bool,
        typer.Option(
            "--react",
            help=(
                "EXPERIMENTAL, off by default: let the model choose skills one at a "
                "time and decide for itself when the request is satisfied, instead "
                "of generating one plan and executing it deterministically. See "
                "README's 'Experimental: ReAct mode' section before using this."
            ),
        ),
    ] = False,
    max_steps: Annotated[
        int,
        typer.Option(
            "--max-steps",
            min=1,
            help=(
                "Only meaningful with --react: hard cap on autonomous steps before "
                f"the loop is forcibly stopped. Default: {DEFAULT_MAX_STEPS}."
            ),
        ),
    ] = DEFAULT_MAX_STEPS,
) -> None:
    """Load or generate a plan, expand dependencies, preview or execute."""
    state: AppState = ctx.obj
    try:
        if from_file is not None and request is not None:
            raise UserInputError(
                "provide either --from-file or a natural language request, not both"
            )
        if from_file is None and request is None:
            raise UserInputError("provide --from-file or a natural language request")

        if react:
            if from_file is not None:
                raise UserInputError("--react is not compatible with --from-file")
            if dry_run:
                raise UserInputError("--react is not compatible with --dry-run")
            _run_react_mode(ctx, request or "", max_steps=max_steps)
            return

        generation: PlanGenerationResult | None = None
        if from_file is not None:
            user_plan = load_user_plan(from_file)
            validate_user_plan(user_plan)
        else:
            generation = _resolve_user_plan_from_nl(request or "", settings=state.settings)
            _print_generation_trace(generation)
            if generation.degraded or generation.plan is None:
                degradation_message = generation.degradation_message or "plan generation failed"
                run_dir, _created_at = create_run_directory(
                    state.settings.run_root, trace_id=state.trace_id
                )
                write_plan(
                    run_dir,
                    trace_id=state.trace_id,
                    targets=[],
                    layers=[],
                    steps=[],
                    generation=generation.to_plan_json_metadata(),
                )
                typer.echo(degradation_message)
                raise UserInputError(degradation_message)
            user_plan = generation.plan

        targets = [step.skill for step in user_plan.steps]
        execution_plan = build_execution_plan(targets, get_skill=get_skill)
        resolution = resolve_run_backend(
            state.settings.default_backend,
            prefer_gmx=state.settings.prefer_gmx,
            required_capabilities=_collect_required_capabilities(execution_plan),
        )
        backend = resolution.backend
        for warning in resolution.warnings:
            typer.echo(f"WARNING: {warning}")
        params_by_skill = _params_for_execution_plan(user_plan, execution_plan)
        for dag_step in execution_plan.steps:
            _validate_capabilities(get_skill(dag_step.skill), backend)

        if dry_run:
            preview = _build_preview_steps(
                user_plan,
                execution_plan,
                backend_name=backend.name,
                params_by_skill=params_by_skill,
            )
            _print_dry_run(user_plan, preview)
            return

        if generation is not None:
            _execute_user_plan(ctx, user_plan, generation=generation)
            return

        run_from_targets(
            ctx,
            targets,
            thought=user_plan.thought,
            rationales=rationales_by_skill(user_plan),
            use_process_pool=len(targets) > 1,
            params_by_skill=params_for_execution_plan(user_plan, execution_plan),
        )
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)
