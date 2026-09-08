"""Process-pool orchestrator seam."""

from __future__ import annotations

import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.errors import BackendError, RetryPolicy
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.orchestrator import (
    StepExecution,
    _run_skill_worker,
    _WorkerPayload,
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


def test_execute_execution_plan_step_cache_policy_skips_execution(
    tmp_path: Path,
    sleep_skill: type[Skill[Any]],
) -> None:
    """Resume-style cache: an injectable step policy can skip running a skill."""
    cached = StepExecution(
        skill="sleep_stub",
        result=SkillResult(
            skill="sleep_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(),
    )
    policy_calls: list[tuple[str, str]] = []

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        policy_calls.append((skill_name, fingerprint))
        assert input_files is not None
        return cached if skill_name == "sleep_stub" else None

    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={"sleep_stub": _SleepParams(seconds=5.0)},
        trace_id="cache-policy-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
    )

    assert len(outcomes) == 1
    assert outcomes[0] is cached
    assert policy_calls and policy_calls[0][0] == "sleep_stub"
    assert policy_calls[0][1]


def test_execute_execution_plan_hooks_fire_for_run_and_cached_steps(
    tmp_path: Path,
    sleep_skill: type[Skill[Any]],
) -> None:
    events: list[str] = []
    cached = StepExecution(
        skill="sleep_stub",
        result=SkillResult(
            skill="sleep_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(),
    )

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        return cached

    from gmx_agent.core.orchestrator import PlanExecutionHooks

    hooks = PlanExecutionHooks(
        on_step_cached=lambda ex: events.append(f"cached:{ex.skill}"),
        on_step_done=lambda ex: events.append(f"done:{ex.skill}"),
    )
    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    execute_execution_plan(
        plan,
        params_by_skill={"sleep_stub": _SleepParams(seconds=0.0)},
        trace_id="hooks-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
        hooks=hooks,
    )

    assert events == ["cached:sleep_stub", "done:sleep_stub"]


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
        # `producer_stub`/`consumer_stub` only exist in this test process's
        # in-memory registry (`dag_stub_skills` monkeypatches it at test run
        # time), which a `forkserver`-context pool's persistent template
        # process -- snapshotted once, earlier in the session -- never sees.
        # `fork` here is test-only, to reach an already-registered child
        # process; ticket 02's fault-domain/classification behavior is
        # covered by the dedicated tests using the real default factory.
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


@pytest.fixture
def slow_and_fast_stubs(
    monkeypatch: pytest.MonkeyPatch, sleep_skill: type[Skill[Any]]
) -> tuple[str, str]:
    """Two registry entries backed by `sleep_skill`, so a layer can submit a
    slow step before a fast one and completion order will invert submission
    order -- the only way to distinguish "returned by submission order" from
    "returned by completion order".
    """
    from gmx_agent.skills import registry

    registry._REGISTRY["slow_stub"] = sleep_skill
    registry._REGISTRY["fast_stub"] = sleep_skill
    return "slow_stub", "fast_stub"


def test_execute_plan_layer_preserves_layer_order_regardless_of_completion_order(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """`execute_plan_layer` must return results in the same order as `layer`,
    not completion order -- downstream `cli/run.py::_execute_plan` and
    `execute_execution_plan` consume outcomes positionally against `layer`.
    Submitting the slow step first and the fast step second, with the fast
    step finishing first, is what would expose a `submit` + `as_completed`
    collection silently reordering results.
    """
    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: _SleepParams(seconds=0.2),
        fast_name: _SleepParams(seconds=0.0),
    }
    outcomes = execute_plan_layer(
        [slow_name, fast_name],
        params_by_skill=params,
        trace_id="order-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        executor_factory=lambda workers: ProcessPoolExecutor(max_workers=workers),
    )

    assert [o.skill for o in outcomes] == [slow_name, fast_name]
    assert all(o.error is None for o in outcomes)


class _SuicideParams(BaseModel):
    pass


@pytest.fixture
def suicide_and_sleep_skills(monkeypatch: pytest.MonkeyPatch, sleep_skill: type[Skill[Any]]) -> str:
    """Registers `suicide_stub`, a skill whose worker process kills itself
    with `os._exit(1)` -- simulating an OOM-killer SIGKILL, which is the
    only realistic way a `ProcessPoolExecutor` worker dies without a Python
    exception being raised or picklable. `sleep_stub` (from `sleep_skill`)
    is the well-behaved skill sharing the layer.
    """
    from gmx_agent.skills import registry

    class SuicideSkill(Skill[_SuicideParams]):
        name = "suicide_stub"
        description = "suicide stub"
        produces = ()
        Params = _SuicideParams

        def run(self, ctx: SkillContext, params: _SuicideParams) -> SkillResult:
            os._exit(1)
            raise AssertionError("unreachable")  # pragma: no cover

    registry._REGISTRY["suicide_stub"] = SuicideSkill
    return "suicide_stub"


def test_execute_plan_layer_survives_a_worker_that_dies_without_returning(
    tmp_path: Path, suicide_and_sleep_skills: str
) -> None:
    """The fault-domain contract: one worker dying (OOM killer, SIGKILL, ...)
    must not lose the rest of the layer's results, and must classify as a
    `BackendError` with an actionable retry hint -- not `InternalError`
    ("framework bug").
    """
    suicide_name = suicide_and_sleep_skills
    params = {
        suicide_name: _SuicideParams(),
        "sleep_stub": _SleepParams(seconds=0.0),
    }
    outcomes = execute_plan_layer(
        [suicide_name, "sleep_stub"],
        params_by_skill=params,
        trace_id="crash-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        executor_factory=lambda workers: ProcessPoolExecutor(max_workers=workers),
    )

    by_skill = {o.skill: o for o in outcomes}
    assert set(by_skill) == {suicide_name, "sleep_stub"}

    sleep_outcome = by_skill["sleep_stub"]
    assert sleep_outcome.error is None
    assert sleep_outcome.result is not None
    assert sleep_outcome.result.status == SkillStatus.OK

    crashed_outcome = by_skill[suicide_name]
    assert crashed_outcome.result is None
    assert isinstance(crashed_outcome.error, BackendError)
    assert crashed_outcome.error.retry_policy == RetryPolicy.RETRIABLE
    assert "--workers 1" in str(crashed_outcome.error)


def test_execute_plan_layer_times_out_slow_step_and_preserves_fast_sibling(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """Per-step timeout must fail only the stuck step, keep sibling results,
    and surface an actionable BackendError (not hang until the skill finishes).
    """
    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: _SleepParams(seconds=0.2),
        fast_name: _SleepParams(seconds=0.0),
    }
    started = time.monotonic()
    outcomes = execute_plan_layer(
        [slow_name, fast_name],
        params_by_skill=params,
        trace_id="timeout-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        step_timeout_s=0.05,
        executor_factory=lambda workers: ProcessPoolExecutor(max_workers=workers),
    )
    elapsed = time.monotonic() - started
    assert elapsed < 0.15, f"expected timeout near 0.05s, took {elapsed:.3f}s"

    by_skill = {o.skill: o for o in outcomes}
    fast_outcome = by_skill[fast_name]
    assert fast_outcome.error is None
    assert fast_outcome.result is not None
    assert fast_outcome.result.status == SkillStatus.OK

    slow_outcome = by_skill[slow_name]
    assert slow_outcome.result is None
    assert isinstance(slow_outcome.error, BackendError)
    assert "--step-timeout" in str(slow_outcome.error)


@pytest.fixture
def slow_producer_and_consumer_stubs(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class SlowProducerStub(Skill[_SleepParams]):
        name = "slow_producer_stub"
        description = "slow producer stub"
        produces = ("thing",)
        Params = _SleepParams

        def run(self, ctx: SkillContext, params: _SleepParams) -> SkillResult:
            time.sleep(params.seconds)
            artifact = Artifact(
                kind="thing",
                path=Path("artifacts/slow_producer_stub/thing.json"),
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
        requires = ("slow_producer_stub",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="slow_producer_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["slow_producer_stub"] = SlowProducerStub
    registry._REGISTRY["consumer_stub"] = ConsumerStub
    yield "slow_producer_stub", "consumer_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_execute_execution_plan_blocks_downstream_when_step_times_out(
    tmp_path: Path,
    slow_producer_and_consumer_stubs: tuple[str, str],
) -> None:
    """A timed-out upstream step must mark dependents BLOCKED without running them."""
    producer_name, consumer_name = slow_producer_and_consumer_stubs
    plan = ExecutionPlan(
        targets=(consumer_name,),
        layers=((producer_name,), (consumer_name,)),
        steps=(
            PlanStep(skill=producer_name, requires=(), auto_added=False),
            PlanStep(skill=consumer_name, requires=(producer_name,), auto_added=True),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            producer_name: _SleepParams(seconds=0.2),
            consumer_name: _EmptyParams(),
        },
        trace_id="timeout-blocked-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        step_timeout_s=0.05,
        executor_factory=lambda workers: ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("fork")
        ),
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    producer_outcome = by_skill[producer_name]
    assert producer_outcome.result is None
    assert isinstance(producer_outcome.error, BackendError)

    consumer_outcome = by_skill[consumer_name]
    assert consumer_outcome.blocked is True
    assert consumer_outcome.result is None
    assert consumer_outcome.error is None


def test_run_skill_worker_propagates_trace_id(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    payload = _WorkerPayload(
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
