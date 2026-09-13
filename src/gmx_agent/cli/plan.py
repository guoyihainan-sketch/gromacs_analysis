"""``gmxa plan`` command: file channel and NL channel."""

from __future__ import annotations

import inspect
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.tree import Tree

from gmx_agent.backends.resolution import resolve_backend_for_plan
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run_commands import _common_run_parameters
from gmx_agent.cli.run_execute import run_from_targets
from gmx_agent.cli.run_output import RunOutputFormat
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.data_discovery import DiscoveredInputs, discover_inputs_from_data_dir
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.core.input_resolution import require_existing_trajectory_files
from gmx_agent.core.plan import (
    PlanGenerationResult,
    UserPlan,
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
from gmx_agent.llm.plan_gen import generate_user_plan_from_nl
from gmx_agent.llm.prompting import build_react_prompt, build_skill_catalog_text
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


def _print_generation_trace(generation: PlanGenerationResult, *, err: bool = False) -> None:
    typer.echo("Plan generation trace:", err=err)
    for index, error in enumerate(generation.attempt_errors, start=1):
        typer.echo(f"  attempt {index}: validation failed — {error}", err=err)
    if generation.degraded:
        # UserInputError carries the same degradation sentence; do not echo it again.
        return
    typer.echo(f"  succeeded on attempt {generation.attempt_count}", err=err)


def _write_degraded_plan_json(
    generation: PlanGenerationResult,
    *,
    settings: Settings,
    trace_id: str,
) -> None:
    run_dir, _created_at = create_run_directory(settings.run_root, trace_id=trace_id)
    write_plan(
        run_dir,
        trace_id=trace_id,
        targets=[],
        layers=[],
        steps=[],
        generation=generation.to_plan_json_metadata(),
    )


def _print_dry_run(
    user_plan: UserPlan, preview_steps: list[_PreviewStep], *, err: bool = False
) -> None:
    tree_text = _render_tree(preview_steps, thought=user_plan.thought)
    typer.echo(tree_text.rstrip(), err=err)
    typer.echo("", err=err)
    typer.echo("```mermaid", err=err)
    typer.echo(_render_mermaid(preview_steps), err=err)
    typer.echo("```", err=err)


def _execute_user_plan(
    ctx: typer.Context,
    user_plan: UserPlan,
    *,
    generation: PlanGenerationResult | None = None,
    backend_choice: str | None = None,
    workers: int | None = None,
    step_timeout: float | None = None,
    frame_parallel: bool = False,
    strict_hash: bool = False,
    resume: Path | None = None,
    output_format: str = "text",
) -> None:
    targets = [step.skill for step in user_plan.steps]
    execution_plan = build_execution_plan(targets, get_skill=get_skill)
    run_from_targets(
        ctx,
        targets,
        thought=user_plan.thought,
        rationales=rationales_by_skill(user_plan),
        use_process_pool=len(targets) > 1,
        generation=generation.to_plan_json_metadata() if generation is not None else None,
        params_by_skill=params_for_execution_plan(user_plan, execution_plan),
        backend_choice=backend_choice,
        workers=workers,
        step_timeout=step_timeout,
        frame_parallel=frame_parallel,
        strict_hash=strict_hash,
        resume=resume,
        output_format=output_format,
    )


def _resolve_plan_discovered_inputs(
    *,
    data_dir: Path | None,
    topology: Path | None,
    trajectory: Path | None,
) -> DiscoveredInputs | None:
    if topology is not None and trajectory is not None:
        require_existing_trajectory_files(topology, trajectory)
        return DiscoveredInputs(
            topology=topology.resolve(),
            trajectory=trajectory.resolve(),
            index=None,
        )
    if topology is not None or trajectory is not None:
        raise UserInputError("Pass both --topology and --trajectory, or use --data-dir.")
    if data_dir is not None:
        return discover_inputs_from_data_dir(data_dir)
    return None


def _resolve_user_plan_from_nl(
    request: str,
    *,
    settings: Settings,
    discovered: DiscoveredInputs | None = None,
) -> PlanGenerationResult:
    if not is_llm_available(settings):
        raise UserInputError(LLM_UNAVAILABLE_HINT)

    def _generate(prompt: str) -> str:
        return generate(prompt, settings=settings)

    return generate_user_plan_from_nl(request, generate=_generate, discovered=discovered)


def _print_react_result(result: ReactResult, run_dir: Path, *, err: bool = False) -> None:
    typer.echo(f"ReAct trace (request: {result.request}):", err=err)
    for record in result.steps:
        if record.action == "finish":
            typer.echo(f"  step {record.step}: declared done — {record.summary}", err=err)
        elif record.status == "rejected":
            typer.echo(f"  step {record.step}: rejected — {record.error}", err=err)
        elif record.status == "ok":
            typer.echo(f"  step {record.step}: ran '{record.skill}' — {record.summary}", err=err)
        else:
            typer.echo(f"  step {record.step}: '{record.skill}' failed — {record.error}", err=err)
    typer.echo(f"Run directory: {run_dir}", err=err)
    if result.step_limit_hit:
        typer.echo(f"WARNING: {result.warning}", err=err)


def _run_react_mode(
    ctx: typer.Context,
    request: str,
    *,
    max_steps: int,
    backend_choice: str | None = None,
    workers: int | None = None,
    step_timeout: float | None = None,
    frame_parallel: bool = False,
    strict_hash: bool = False,
    resume: Path | None = None,
    output_format: str = "text",
) -> None:
    """Experimental `--react` path: autonomous step-by-step
    skill selection instead of a deterministic plan-then-execute graph.
    See `core/react.py` for why this is bounded and off by default.
    """
    state: AppState = ctx.obj
    if not is_llm_available(state.settings):
        raise UserInputError(LLM_UNAVAILABLE_HINT)

    def _generate(prompt: str) -> str:
        return generate(prompt, settings=state.settings)

    resolution = resolve_backend_for_plan(
        ExecutionPlan(targets=(), layers=(), steps=()),
        state.settings,
        backend_choice,
    )
    backend = resolution.backend
    run_dir, _created_at = create_run_directory(state.settings.run_root, trace_id=state.trace_id)
    skill_ctx = SkillContext(
        backend=backend,
        settings=state.settings,
        trace_id=state.trace_id,
        run_dir=run_dir,
        artifacts=ArtifactStore(),
    )

    rejected: list[str] = []
    if resume is not None:
        rejected.append("--resume")
    if workers is not None:
        rejected.append("--workers")
    if step_timeout is not None:
        rejected.append("--step-timeout")
    if frame_parallel:
        rejected.append("--frame-parallel")
    if strict_hash:
        rejected.append("--strict-hash")
    if rejected:
        raise UserInputError(
            "--react does not accept " + ", ".join(rejected) + "; generate a plan without --react"
        )
    result = run_react_loop(
        request,
        generate=_generate,
        skill_ctx=skill_ctx,
        max_steps=max_steps,
        skill_catalog=build_skill_catalog_text(),
        build_prompt=build_react_prompt,
    )
    write_react_trace(run_dir, result)
    _print_react_result(result, run_dir, err=output_format == "json")


def _validate_plan_channel_flags(
    *,
    request: str | None,
    from_file: Path | None,
    dry_run: bool,
    react: bool,
    max_steps: int | None,
    data_dir: Path | None = None,
) -> None:
    if from_file is not None and request is not None:
        raise UserInputError("provide either --from-file or a natural language request, not both")
    if from_file is None and request is None:
        raise UserInputError("provide --from-file or a natural language request")
    if from_file is not None and data_dir is not None:
        raise UserInputError(
            "--data-dir is a natural-language-only flag and cannot be used with --from-file"
        )
    if max_steps is not None and not react:
        raise UserInputError("--max-steps requires --react")
    if react and from_file is not None:
        raise UserInputError("--react is not compatible with --from-file")
    if react and dry_run:
        raise UserInputError("--react is not compatible with --dry-run")


def _load_or_generate_user_plan(
    *,
    request: str | None,
    from_file: Path | None,
    settings: Settings,
    trace_id: str,
    output_format: str,
    discovered: DiscoveredInputs | None = None,
) -> tuple[UserPlan, PlanGenerationResult | None]:
    if from_file is not None:
        user_plan = load_user_plan(from_file)
        validate_user_plan(user_plan)
        return user_plan, None

    generation = _resolve_user_plan_from_nl(request or "", settings=settings, discovered=discovered)
    _print_generation_trace(generation, err=output_format == "json")
    if generation.degraded or generation.plan is None:
        _write_degraded_plan_json(generation, settings=settings, trace_id=trace_id)
        raise UserInputError(generation.degradation_message or "plan generation failed")
    return generation.plan, generation


def _dry_run_user_plan(
    user_plan: UserPlan,
    *,
    settings: Settings,
    backend_choice: str | None,
    output_format: str,
) -> None:
    targets = [step.skill for step in user_plan.steps]
    execution_plan = build_execution_plan(targets, get_skill=get_skill)
    params_by_skill = params_for_execution_plan(user_plan, execution_plan)
    resolution = resolve_backend_for_plan(execution_plan, settings, backend_choice)
    preview = _build_preview_steps(
        user_plan,
        execution_plan,
        backend_name=resolution.backend.name,
        params_by_skill=params_by_skill,
    )
    _print_dry_run(user_plan, preview, err=output_format == "json")


def _plan_unique_parameters() -> list[inspect.Parameter]:
    return [
        inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context),
        inspect.Parameter(
            "request",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            default=typer.Argument(None, help="Natural-language analysis request."),
            annotation=str | None,
        ),
        inspect.Parameter(
            "from_file",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(None, "--from-file", help="Path to a YAML plan file."),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "data_dir",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--data-dir",
                help=(
                    "Directory of MD outputs used to discover topology and "
                    "trajectory files before planning."
                ),
            ),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "topology",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--topology",
                help="Explicit topology file. Must be paired with --trajectory.",
            ),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "trajectory",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--trajectory",
                help="Explicit trajectory file. Must be paired with --topology.",
            ),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "dry_run",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False, "--dry-run", help="Print the expanded execution graph without running it."
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "react",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--react",
                help=(
                    "EXPERIMENTAL, off by default: let the model choose skills one at a "
                    "time and decide for itself when the request is satisfied, instead "
                    "of generating one plan and executing it deterministically. See "
                    "README's 'Experimental: ReAct mode' section before using this."
                ),
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "max_steps",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--max-steps",
                min=1,
                help=(
                    "Requires --react: hard cap on autonomous steps before the loop is "
                    f"forcibly stopped. Default with --react: {DEFAULT_MAX_STEPS}."
                ),
            ),
            annotation=int | None,
        ),
    ]


def plan_command(ctx: typer.Context, **kwargs: Any) -> None:
    """Load or generate a plan, expand dependencies, preview or execute."""
    state: AppState = ctx.obj
    request: str | None = kwargs.get("request")
    from_file: Path | None = kwargs.get("from_file")
    data_dir: Path | None = kwargs.get("data_dir")
    topology: Path | None = kwargs.get("topology")
    trajectory: Path | None = kwargs.get("trajectory")
    dry_run: bool = kwargs["dry_run"]
    react: bool = kwargs["react"]
    max_steps: int | None = kwargs.get("max_steps")
    resume: Path | None = kwargs.get("resume")
    strict_hash: bool = kwargs["strict_hash"]
    workers: int | None = kwargs.get("workers")
    step_timeout: float | None = kwargs.get("step_timeout")
    frame_parallel: bool = kwargs["frame_parallel"]
    backend: str | None = kwargs.get("backend")
    output: RunOutputFormat = kwargs["output"]
    output_format = output.value
    try:
        _validate_plan_channel_flags(
            request=request,
            from_file=from_file,
            dry_run=dry_run,
            react=react,
            max_steps=max_steps,
            data_dir=data_dir,
        )
        discovered = None
        if from_file is None:
            discovered = _resolve_plan_discovered_inputs(
                data_dir=data_dir,
                topology=topology,
                trajectory=trajectory,
            )
        if react:
            _run_react_mode(
                ctx,
                request or "",
                max_steps=max_steps if max_steps is not None else DEFAULT_MAX_STEPS,
                backend_choice=backend,
                workers=workers,
                step_timeout=step_timeout,
                frame_parallel=frame_parallel,
                strict_hash=strict_hash,
                resume=resume,
                output_format=output_format,
            )
            return

        user_plan, generation = _load_or_generate_user_plan(
            request=request,
            from_file=from_file,
            settings=state.settings,
            trace_id=state.trace_id,
            output_format=output_format,
            discovered=discovered,
        )
        if dry_run:
            _dry_run_user_plan(
                user_plan,
                settings=state.settings,
                backend_choice=backend,
                output_format=output_format,
            )
            return

        _execute_user_plan(
            ctx,
            user_plan,
            generation=generation,
            backend_choice=backend,
            workers=workers,
            step_timeout=step_timeout,
            frame_parallel=frame_parallel,
            strict_hash=strict_hash,
            resume=resume,
            output_format=output_format,
        )
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


plan_command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
    [*_plan_unique_parameters(), *_common_run_parameters()]
)
