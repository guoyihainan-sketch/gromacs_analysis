"""Process-pool orchestrator seam."""

from __future__ import annotations

import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.orchestrator import (
    WorkerPayload,
    _run_skill_worker,
    default_worker_count,
    execute_execution_plan,
    execute_plan_layer,
)
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus


class _SleepParams(BaseModel):
    seconds: float = 0.05


@pytest.fixture
def sleep_skill(monkeypatch: pytest.MonkeyPatch) -> type[Skill[Any]]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class SleepSkill(Skill[_SleepParams]):
        name = "sleep_stub"
        description = "sleep stub"
        produces = ()
        Params = _SleepParams

        def run(self, ctx: SkillContext, params: _SleepParams) -> SkillResult:
            time.sleep(params.seconds)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["sleep_stub"] = SleepSkill
    yield SleepSkill
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


class _EmptyParams(BaseModel):
    pass


@pytest.fixture
def dag_stub_skills(monkeypatch: pytest.MonkeyPatch) -> tuple[type[Skill[Any]], type[Skill[Any]]]:
    """A producer/consumer pair mirroring the real `pca` -> `fel` dependency
    shape, so `execute_execution_plan` (the `gmxa benchmark` DAG loop) is
    exercised the same way `cli/run.py::_execute_plan` already is.
    """
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class ProducerStub(Skill[_EmptyParams]):
        name = "producer_stub"
        description = "producer stub"
        produces = ("thing",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            artifact = Artifact(
                kind="thing",
                path=Path("artifacts/producer_stub/thing.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="deadbeef",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class ConsumerStub(Skill[_EmptyParams]):
        name = "consumer_stub"
        description = "consumer stub"
        produces = ()
        requires = ("producer_stub",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            # Raises InternalError (surfaced as `StepExecution.error`) unless
            # the producer's artifact was actually handed down by the caller.
            ctx.artifacts.get("thing", producer="producer_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["producer_stub"] = ProducerStub
    registry._REGISTRY["consumer_stub"] = ConsumerStub
    yield ProducerStub, ConsumerStub
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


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
            "producer_stub": _EmptyParams(),
            "consumer_stub": _EmptyParams(),
        },
        trace_id="dag-accumulation-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert by_skill["producer_stub"].error is None
    consumer_outcome = by_skill["consumer_stub"]
    assert consumer_outcome.error is None, consumer_outcome.error
    assert consumer_outcome.result is not None
    assert consumer_outcome.result.status == SkillStatus.OK


def test_default_worker_count_uses_cpu_and_step_count() -> None:
    cpu = __import__("os").cpu_count() or 1
    assert default_worker_count(step_count=1, workers_override=None) == 1
    assert default_worker_count(step_count=99, workers_override=None) == cpu
    assert default_worker_count(step_count=99, workers_override=3) == 3


def test_execute_plan_layer_uses_process_pool_executor(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    created: list[ProcessPoolExecutor] = []
    real_cls = ProcessPoolExecutor

    def _factory(max_workers: int) -> ProcessPoolExecutor:
        executor = real_cls(max_workers=max_workers)
        created.append(executor)
        return executor

    params = {"sleep_stub": _SleepParams(seconds=0.01)}
    set_trace_id("parent-trace-001")
    outcomes = execute_plan_layer(
        ["sleep_stub", "sleep_stub"],
        params_by_skill=params,
        trace_id="parent-trace-001",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        executor_factory=_factory,
    )

    assert len(created) == 1
    assert isinstance(created[0], ProcessPoolExecutor)
    assert len(outcomes) == 2
    assert all(outcome.worker_trace_id == "parent-trace-001" for outcome in outcomes)


def test_run_skill_worker_propagates_trace_id(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    payload = WorkerPayload(
        skill_name="sleep_stub",
        params_dict={"seconds": 0.0},
        trace_id="trace-abc-999",
        run_dir=str(tmp_path),
        backend_name="mdanalysis",
        settings_dict=Settings().model_dump(mode="json"),
        strict_hash=False,
    )
    outcome = _run_skill_worker(payload)
    assert outcome.worker_trace_id == "trace-abc-999"
    assert get_trace_id() == "trace-abc-999"
