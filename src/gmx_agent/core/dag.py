"""Pure DAG builder: expand skill dependencies, detect cycles, layer for parallel execution."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill


@dataclass(frozen=True)
class PlanStep:
    skill: str
    requires: tuple[str, ...]
    auto_added: bool


@dataclass(frozen=True)
class ExecutionPlan:
    targets: tuple[str, ...]
    layers: tuple[tuple[str, ...], ...]
    steps: tuple[PlanStep, ...]


SkillLookup = Callable[[str], type[Skill[Any]]]


def build_execution_plan(
    targets: Sequence[str],
    *,
    get_skill: SkillLookup,
) -> ExecutionPlan:
    """Expand ``requires`` closures, deduplicate nodes, and assign parallel layers."""
    if not targets:
        raise InternalError("execution plan requires at least one target skill")

    target_set = frozenset(targets)
    ordered_nodes: list[str] = []
    seen: set[str] = set()
    requires_map: dict[str, tuple[str, ...]] = {}

    def _visit(name: str, stack: list[str]) -> None:
        if name in stack:
            cycle_start = stack.index(name)
            cycle = stack[cycle_start:] + [name]
            path = " -> ".join(cycle)
            raise InternalError(f"dependency cycle detected: {path}")
        if name in seen:
            return
        skill_cls = get_skill(name)
        stack.append(name)
        for dep in skill_cls.requires:
            _visit(dep, stack)
        stack.pop()
        seen.add(name)
        ordered_nodes.append(name)
        requires_map[name] = tuple(skill_cls.requires)

    for target in targets:
        _visit(target, [])

    layers = _layers_from_requires(ordered_nodes, requires_map)
    steps = tuple(
        PlanStep(
            skill=name,
            requires=requires_map[name],
            auto_added=name not in target_set,
        )
        for name in ordered_nodes
    )
    return ExecutionPlan(targets=tuple(targets), layers=layers, steps=steps)


def _layers_from_requires(
    ordered_nodes: Sequence[str],
    requires_map: Mapping[str, Sequence[str]],
) -> tuple[tuple[str, ...], ...]:
    depth: dict[str, int] = {}
    for name in ordered_nodes:
        deps = requires_map.get(name, ())
        depth[name] = 0 if not deps else 1 + max(depth[dep] for dep in deps)

    if not ordered_nodes:
        return ()

    max_depth = max(depth.values())
    layer_buckets: list[list[str]] = [[] for _ in range(max_depth + 1)]
    for name in ordered_nodes:
        layer_buckets[depth[name]].append(name)
    return tuple(tuple(layer) for layer in layer_buckets if layer)


__all__ = ["ExecutionPlan", "PlanStep", "build_execution_plan"]
