"""``gmxa plan --from-file`` command (ticket 22)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.tree import Tree

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run import run_from_targets
from gmx_agent.cli.state import AppState
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.fingerprint import HASH_MODE_IDENTITY, compute_step_fingerprint
from gmx_agent.core.plan import (
    UserPlan,
    load_user_plan,
    merged_run_kwargs,
    rationales_by_skill,
    validate_user_plan,
)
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
        skill = skill_cls()
        input_files = skill.describe_inputs(params, strict_hash=False)
        fingerprint = compute_step_fingerprint(
            input_files=input_files,
            params=params,
            skill_version=skill_cls.version,
            backend_name=backend_name,
            hash_mode=HASH_MODE_IDENTITY,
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
    from gmx_agent.cli.run import build_params_for_skills

    return build_params_for_skills(
        [step.skill for step in execution_plan.steps],
        merged_run_kwargs(user_plan),
    )


def plan_from_file(
    ctx: typer.Context,
    from_file: Annotated[Path, typer.Option("--from-file", help="Path to a YAML plan file.")],
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the expanded execution graph without running it."),
    ] = False,
) -> None:
    """Load a YAML plan, expand dependencies, preview or execute."""
    state: AppState = ctx.obj
    try:
        user_plan = load_user_plan(from_file)
        validate_user_plan(user_plan)
        targets = [step.skill for step in user_plan.steps]
        execution_plan = build_execution_plan(targets, get_skill=get_skill)
        backend = resolve_backend(state.settings.default_backend)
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

        run_from_targets(
            ctx,
            targets,
            thought=user_plan.thought,
            rationales=rationales_by_skill(user_plan),
            use_process_pool=len(targets) > 1,
            **merged_run_kwargs(user_plan),
        )
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


def _validate_capabilities(skill_cls: type[Any], backend: Any) -> None:
    from gmx_agent.cli.run import validate_skill_capabilities

    validate_skill_capabilities(skill_cls, backend)
