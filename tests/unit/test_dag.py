"""DAG builder: dependency closure, deduplication, cycle detection, layering."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus


class _StubParams(BaseModel):
    pass


def _make_stub(
    skill_name: str,
    *,
    requires: tuple[str, ...] = (),
) -> type[Skill[Any]]:
    deps = requires

    class _StubSkill(Skill[_StubParams]):
        name = skill_name
        description = f"stub {skill_name}"
        produces = ()
        Params = _StubParams
        requires = deps

        def run(self, ctx: SkillContext, params: _StubParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    return _StubSkill


def test_build_execution_plan_expands_dependencies() -> None:
    registry = {
        "a": _make_stub("a"),
        "b": _make_stub("b", requires=("a",)),
        "c": _make_stub("c", requires=("b",)),
    }
    plan = build_execution_plan(["c"], get_skill=registry.__getitem__)

    assert [step.skill for step in plan.steps] == ["a", "b", "c"]
    assert plan.layers == (("a",), ("b",), ("c",))
    assert plan.steps[-1].auto_added is False
    assert plan.steps[0].auto_added is True


def test_build_execution_plan_deduplicates_shared_dependency() -> None:
    registry = {
        "dep": _make_stub("dep"),
        "left": _make_stub("left", requires=("dep",)),
        "right": _make_stub("right", requires=("dep",)),
    }
    plan = build_execution_plan(["left", "right"], get_skill=registry.__getitem__)

    assert [step.skill for step in plan.steps].count("dep") == 1
    assert plan.layers == (("dep",), ("left", "right"))


def test_build_execution_plan_detects_cycle_with_full_path() -> None:
    registry = {
        "a": _make_stub("a", requires=("b",)),
        "b": _make_stub("b", requires=("a",)),
    }

    with pytest.raises(InternalError, match="dependency cycle detected: a -> b -> a"):
        build_execution_plan(["a"], get_skill=registry.__getitem__)


def test_build_execution_plan_parallel_layer_for_independent_targets() -> None:
    registry = {
        "rmsd": _make_stub("rmsd"),
        "rmsf": _make_stub("rmsf"),
    }
    plan = build_execution_plan(["rmsd", "rmsf"], get_skill=registry.__getitem__)

    assert plan.layers == (("rmsd", "rmsf"),)
    assert plan.targets == ("rmsd", "rmsf")


def test_build_execution_plan_rejects_empty_targets() -> None:
    with pytest.raises(InternalError, match="at least one target"):
        build_execution_plan([], get_skill=lambda name: _make_stub(name))
