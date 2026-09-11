"""A failed, timed-out, or interrupted ancestor must block every descendant."""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from tests.unit.orchestrator_helpers import EmptyParams, RanFlagParams

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.orchestrator import PlanRunState, execute_execution_plan
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus


def test_execute_execution_plan_carries_upstream_artifacts_across_layers(
    tmp_path: Path,
    dag_stub_skills: tuple[type[Skill[Any]], type[Skill[Any]]],
) -> None:
    """Regression test for ticket 32 item 1: `execute_execution_plan` (used
    by `gmxa benchmark`) must accumulate completed steps' artifacts and
    fingerprints across layers, the same way `cli/run.py::_execute_plan`
    (used by `gmxa run`) already does. Before the fix, a downstream step
    whose `requires` are non-empty (e.g. `fel` needing `pca`) always failed
    here with "no artifact of kind ...", because `execute_plan_layer()` was
    never given `upstream_artifacts=`/`upstream_fingerprints=`.
    """
    plan = ExecutionPlan(
        targets=("consumer_stub",),
        layers=(("producer_stub",), ("consumer_stub",)),
        steps=(
            PlanStep(skill="producer_stub", requires=(), auto_added=False),
            PlanStep(skill="consumer_stub", requires=("producer_stub",), auto_added=True),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "producer_stub": EmptyParams(),
            "consumer_stub": EmptyParams(),
        },
        trace_id="dag-accumulation-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        executor_factory=lambda workers: ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("fork")
        ),
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert by_skill["producer_stub"].error is None
    consumer_outcome = by_skill["consumer_stub"]
    assert consumer_outcome.error is None, consumer_outcome.error
    assert consumer_outcome.result is not None
    assert consumer_outcome.result.status == SkillStatus.OK


def test_interrupted_pca_blocks_fel_instead_of_failing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INTERRUPTED is a terminal upstream outcome: fel must be BLOCKED.

    KeyboardInterrupt in a worker records status=INTERRUPTED with error=None.
    Treating that as success lets fel run and fail with a missing-artifact
    UserInputError instead of a clean BLOCKED.
    """
    from gmx_agent.skills.fel.skill import FelParams
    from gmx_agent.skills.pca.skill import PcaParams, PcaSkill

    def _interrupt(self: PcaSkill, ctx: SkillContext, params: PcaParams) -> SkillResult:
        return SkillResult(
            skill=self.name,
            status=SkillStatus.INTERRUPTED,
            metrics={},
            backend_used=ctx.backend.name,
        )

    monkeypatch.setattr(PcaSkill, "run", _interrupt)
    plan = ExecutionPlan(
        targets=("fel",),
        layers=(("pca",), ("fel",)),
        steps=(
            PlanStep(skill="pca", requires=(), auto_added=True),
            PlanStep(skill="fel", requires=("pca",), auto_added=False),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "pca": PcaParams(demo=True),
            "fel": FelParams(demo=True),
        },
        trace_id="interrupted-blocks-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    pca_outcome = by_skill["pca"]
    assert pca_outcome.result is not None
    assert pca_outcome.result.status == SkillStatus.INTERRUPTED
    assert pca_outcome.error is None

    fel_outcome = by_skill["fel"]
    assert fel_outcome.blocked is True
    assert fel_outcome.result is None
    assert fel_outcome.error is None


def test_partition_layer_blocks_grandchild_when_mid_already_failed(tmp_path: Path) -> None:
    """C1 at the partition seam: a failed mid must block the grandchild
    without fingerprinting or running it.
    """
    from gmx_agent.core.orchestrator import _partition_layer

    ran_flag = tmp_path / "grandchild-ran"
    state = PlanRunState()
    state.failed.add("mid_stub")
    to_run = _partition_layer(
        ("grandchild_stub",),
        state,
        requires_by_skill={"grandchild_stub": {"mid_stub"}},
        params_by_skill={"grandchild_stub": RanFlagParams(ran_flag=ran_flag)},
        backend_name="mdanalysis",
        strict_hash=False,
        step_cache_policy=None,
    )

    assert to_run == []
    assert [outcome.skill for outcome in state.sink] == ["grandchild_stub"]
    assert state.sink[0].blocked is True
    assert state.sink[0].fingerprint == ""
    assert "grandchild_stub" in state.failed
    assert not ran_flag.is_file()


def test_execute_execution_plan_blocks_grandchild_when_ancestor_fails(
    tmp_path: Path,
    three_level_fail_chain_skills: tuple[str, str, str],
) -> None:
    """A failed ancestor must block every descendant, not just the next hop.

    Existing two-level tests miss this: B is blocked but never recorded as
    failed, so C's deps & failed is empty and C actually runs.
    """
    ancestor, mid, grandchild = three_level_fail_chain_skills
    ran_flag = tmp_path / "grandchild-ran"
    plan = ExecutionPlan(
        targets=(grandchild,),
        layers=((ancestor,), (mid,), (grandchild,)),
        steps=(
            PlanStep(skill=ancestor, requires=(), auto_added=True),
            PlanStep(skill=mid, requires=(ancestor,), auto_added=True),
            PlanStep(skill=grandchild, requires=(mid,), auto_added=False),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            ancestor: EmptyParams(),
            mid: EmptyParams(),
            grandchild: RanFlagParams(ran_flag=ran_flag),
        },
        trace_id="grandchild-blocked-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    ancestor_outcome = by_skill[ancestor]
    assert ancestor_outcome.error is not None
    assert ancestor_outcome.blocked is False

    mid_outcome = by_skill[mid]
    assert mid_outcome.blocked is True
    assert mid_outcome.result is None
    assert mid_outcome.error is None
    assert mid_outcome.fingerprint == ""

    grandchild_outcome = by_skill[grandchild]
    assert grandchild_outcome.blocked is True
    assert grandchild_outcome.result is None
    assert grandchild_outcome.error is None
    assert grandchild_outcome.fingerprint == ""
    assert grandchild_outcome.input_files == ()
    assert not ran_flag.is_file()
