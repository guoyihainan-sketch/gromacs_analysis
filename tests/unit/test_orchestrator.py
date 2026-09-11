"""Process-pool orchestrator seam."""

from __future__ import annotations

import inspect
import json
import logging
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Self

import pytest
from pydantic import BaseModel

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, InputFile
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.errors import (
    BackendError,
    ProcessPoolBrokenError,
    RetryPolicy,
    StepTimeoutError,
    classify,
)
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.orchestrator import (
    LayerInterrupted,
    StepExecution,
    _default_mp_context,
    _run_skill_worker,
    _step_broke_process_pool,
    _WorkerPayload,
    default_worker_count,
    execute_execution_plan,
    execute_plan_layer,
)
from gmx_agent.core.skill import (
    Metric,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
)


def _process_pool(workers: int = 2, *, start_method: str = "fork") -> ProcessPoolExecutor:
    return ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context(start_method)
    )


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


class _RanFlagParams(BaseModel):
    ran_flag: Path


class _OrderParams(BaseModel):
    role: str
    sentinel: Path
    done_dir: Path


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


def test_cache_hit_absorbs_artifacts_and_cached_input_files(
    tmp_path: Path,
    dag_stub_skills: tuple[type[Skill[Any]], type[Skill[Any]]],
) -> None:
    """A cache hit must go through the same bookkeeping as a live step.

    Partition used to copy five lines of ``absorb`` and extend
    ``all_input_files`` from the freshly fingerprinted inputs, not from the
    cached ``StepExecution``. Downstream skills still need the cached
    artifacts, ``on_step_done`` must fire, and the manifest snapshot must
    record the cached input identity.
    """
    from gmx_agent.core.orchestrator import PlanExecutionHooks

    cached_input = InputFile(
        path=tmp_path / "cached-producer.dcd",
        size_bytes=42,
        mtime_ns=123,
    )
    cached_artifact = Artifact(
        kind="thing",
        path=Path("artifacts/producer_stub/thing.json"),
        producer="producer_stub",
        units=None,
        meta={},
        fingerprint="deadbeef",
    )
    cached = StepExecution(
        skill="producer_stub",
        result=SkillResult(
            skill="producer_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
            artifacts=[cached_artifact],
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(cached_input,),
    )
    events: list[str] = []
    collected: list[InputFile] = []

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        return cached if skill_name == "producer_stub" else None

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
        trace_id="cache-absorb-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
        hooks=PlanExecutionHooks(
            on_step_done=lambda ex: events.append(f"done:{ex.skill}"),
        ),
        all_input_files=collected,
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert events == ["done:producer_stub", "done:consumer_stub"]
    assert by_skill["producer_stub"] is cached
    consumer = by_skill["consumer_stub"]
    assert consumer.error is None
    assert consumer.result is not None
    assert consumer.result.status == SkillStatus.OK
    assert collected == [
        InputFile(
            path=tmp_path / "cached-producer.dcd",
            size_bytes=42,
            mtime_ns=123,
        )
    ]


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


def test_default_worker_count_uses_cpu_and_step_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert default_worker_count(step_count=1, workers_override=None) == 1
    assert default_worker_count(step_count=4, workers_override=None) == 4
    assert default_worker_count(step_count=99, workers_override=None) == 8
    assert default_worker_count(step_count=99, workers_override=3) == 3


def test_run_from_targets_does_not_accept_executor_factory() -> None:
    from gmx_agent.cli.run_execute import run_from_targets

    assert "executor_factory" not in inspect.signature(run_from_targets).parameters


def test_execute_plan_does_not_accept_executor_factory() -> None:
    from gmx_agent.core.run_lifecycle import execute_plan

    assert "executor_factory" not in inspect.signature(execute_plan).parameters


def test_execute_plan_layer_requires_existing_executor() -> None:
    params = inspect.signature(execute_plan_layer).parameters
    assert "executor_factory" not in params
    assert params["executor"].default is inspect.Parameter.empty


def test_plan_execution_request_is_not_public() -> None:
    import gmx_agent.core.orchestrator as orchestrator

    assert "PlanExecutionRequest" not in orchestrator.__all__
    assert not hasattr(orchestrator, "PlanExecutionRequest")


def test_persist_interrupted_metadata_is_not_public() -> None:
    import gmx_agent.core.run_lifecycle as run_lifecycle

    assert "persist_interrupted_metadata" not in run_lifecycle.__all__
    assert not hasattr(run_lifecycle, "persist_interrupted_metadata")


def test_interrupt_exit_has_no_private_wrapper() -> None:
    import gmx_agent.cli.run_execute as run_execute

    assert hasattr(run_execute, "persist_interrupted_and_exit")
    assert not hasattr(run_execute, "_persist_interrupted_and_exit")


def test_execute_plan_layer_uses_process_pool_executor(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    params = {"sleep_stub": _SleepParams(seconds=0.01)}
    set_trace_id("parent-trace-001")
    with ProcessPoolExecutor(max_workers=2) as executor:
        outcomes = execute_plan_layer(
            ["sleep_stub", "sleep_stub"],
            params_by_skill=params,
            trace_id="parent-trace-001",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )

    assert len(outcomes) == 2
    assert all(outcome.worker_trace_id == "parent-trace-001" for outcome in outcomes)
    parent_pid = os.getpid()
    assert all(
        outcome.worker_pid is not None and outcome.worker_pid != parent_pid for outcome in outcomes
    )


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


@pytest.fixture
def sentinel_order_skills(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class OrderSkill(Skill[_OrderParams]):
        name = "order_stub"
        description = "sentinel-ordered stub"
        produces = ()
        Params = _OrderParams

        def run(self, ctx: SkillContext, params: _OrderParams) -> SkillResult:
            if params.role == "slow":
                deadline = time.monotonic() + 5.0
                while not params.sentinel.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow step never saw fast sentinel; pool was serial")
                    time.sleep(0.01)
                (params.done_dir / "slow").write_text("1")
            else:
                (params.done_dir / "fast").write_text("1")
                params.sentinel.write_text("go")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["slow_stub"] = OrderSkill
    registry._REGISTRY["fast_stub"] = OrderSkill
    yield "slow_stub", "fast_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_execute_plan_layer_preserves_layer_order_regardless_of_completion_order(
    tmp_path: Path, sentinel_order_skills: tuple[str, str]
) -> None:
    slow_name, fast_name = sentinel_order_skills
    sentinel = tmp_path / "fast-done"
    done_dir = tmp_path / "done"
    done_dir.mkdir()
    params = {
        slow_name: _OrderParams(role="slow", sentinel=sentinel, done_dir=done_dir),
        fast_name: _OrderParams(role="fast", sentinel=sentinel, done_dir=done_dir),
    }
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [slow_name, fast_name],
            params_by_skill=params,
            trace_id="order-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )

    assert (done_dir / "fast").is_file()
    assert (done_dir / "slow").is_file()
    assert (done_dir / "fast").stat().st_mtime_ns <= (done_dir / "slow").stat().st_mtime_ns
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
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [suicide_name, "sleep_stub"],
            params_by_skill=params,
            trace_id="crash-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )

    by_skill = {o.skill: o for o in outcomes}
    assert set(by_skill) == {suicide_name, "sleep_stub"}

    sleep_outcome = by_skill["sleep_stub"]
    assert sleep_outcome.error is None
    assert sleep_outcome.result is not None
    assert sleep_outcome.result.status == SkillStatus.OK

    crashed_outcome = by_skill[suicide_name]
    assert crashed_outcome.result is None
    assert isinstance(crashed_outcome.error, ProcessPoolBrokenError)
    assert isinstance(crashed_outcome.error, BackendError)
    assert crashed_outcome.error.retry_policy == RetryPolicy.RETRIABLE
    assert "--workers 1" in str(crashed_outcome.error)
    assert _step_broke_process_pool(crashed_outcome) is True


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
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [slow_name, fast_name],
            params_by_skill=params,
            trace_id="timeout-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            step_timeout_s=0.05,
            executor=executor,
        )
    elapsed = time.monotonic() - started
    # Bound is "did not wait out the 0.2s sleep". Cold ProcessPoolExecutor
    # spawn is often 0.10–0.25s on this host, so 0.15 measured pool+timeout.
    assert elapsed < 0.45, f"expected timeout near 0.05s plus pool spawn, took {elapsed:.3f}s"

    by_skill = {o.skill: o for o in outcomes}
    fast_outcome = by_skill[fast_name]
    assert fast_outcome.error is None
    assert fast_outcome.result is not None
    assert fast_outcome.result.status == SkillStatus.OK

    slow_outcome = by_skill[slow_name]
    assert slow_outcome.result is None
    assert isinstance(slow_outcome.error, BackendError)
    assert "--step-timeout" in str(slow_outcome.error)


def test_step_timeout_leaves_still_running_sibling_ok(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """Timeout must not SIGTERM an in-flight sibling into BrokenProcessPool.

    Both steps share --step-timeout. The sibling sleep is longer than that
    deadline so it is still running when the hung step expires. A clean
    per-worker SIGALRM times it out as StepTimeoutError; killing the pool
    would surface the OOM BrokenProcessPool message instead.
    """
    from concurrent.futures.process import BrokenProcessPool

    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: _SleepParams(seconds=2.0),
        fast_name: _SleepParams(seconds=0.25),
    }
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [slow_name, fast_name],
            params_by_skill=params,
            trace_id="timeout-sibling-alive-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            step_timeout_s=0.08,
            executor=executor,
        )
    by_skill = {outcome.skill: outcome for outcome in outcomes}

    sibling = by_skill[fast_name]
    assert sibling.result is None
    assert isinstance(sibling.error, StepTimeoutError)
    assert not isinstance(sibling.error.__cause__, BrokenProcessPool)

    timed_out = by_skill[slow_name]
    assert timed_out.result is None
    assert isinstance(timed_out.error, StepTimeoutError)
    assert not isinstance(timed_out.error.__cause__, BrokenProcessPool)


def test_error_message_mentioning_step_timeout_does_not_poison_pool() -> None:
    """A skill failure that only mentions --step-timeout must not rebuild the pool."""
    outcome = StepExecution(
        skill="rmsd",
        result=None,
        error=BackendError("could not parse Increase --step-timeout from the report footer"),
        duration_s=0.1,
        fingerprint="msg-only-fp",
        input_files=(),
    )
    assert outcome.error is not None
    assert "--step-timeout" in outcome.error.message
    assert not isinstance(outcome.error, StepTimeoutError)
    assert _step_broke_process_pool(outcome) is False


def test_broken_process_pool_is_detected_after_cause_is_stripped() -> None:
    """Parent-side pool-poison detection must not depend on ``__cause__``.

    ``classify(BrokenProcessPool)`` attaches the raw exception as cause, but
    pickle does not preserve ``__cause__`` across the worker boundary. Detection
    has to stay true after that link is gone.
    """
    from concurrent.futures.process import BrokenProcessPool

    error = classify(BrokenProcessPool("A process in the process pool was terminated"))
    error.__cause__ = None
    outcome = StepExecution(
        skill="rmsd",
        result=None,
        error=error,
        duration_s=0.1,
        fingerprint="poison-fp",
        input_files=(),
    )
    assert isinstance(outcome.error, BackendError)
    assert not isinstance(outcome.error, StepTimeoutError)
    assert _step_broke_process_pool(outcome) is True


def test_timed_out_step_records_the_computed_fingerprint(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """A timeout must still leave the precomputed step fingerprint on the outcome."""
    from gmx_agent.core.fingerprint import fingerprint_for_skill_step
    from gmx_agent.skills.registry import get_skill

    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: _SleepParams(seconds=0.2),
        fast_name: _SleepParams(seconds=0.0),
    }
    expected, _ = fingerprint_for_skill_step(
        get_skill(slow_name),
        params[slow_name],
        backend_name="mdanalysis",
    )
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [slow_name, fast_name],
            params_by_skill=params,
            trace_id="timeout-fp-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            step_timeout_s=0.05,
            executor=executor,
            fingerprints_by_skill={slow_name: expected},
        )
    by_skill = {outcome.skill: outcome for outcome in outcomes}
    timed_out = by_skill[slow_name]
    assert timed_out.result is None
    assert isinstance(timed_out.error, BackendError)
    assert timed_out.fingerprint == expected
    assert len(expected) == 64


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
    assert outcome.worker_pid == os.getpid()


def test_default_mp_context_is_forkserver() -> None:
    assert _default_mp_context().get_start_method() == "forkserver"


def test_forkserver_preload_is_deferred_until_mp_context() -> None:
    """Importing the orchestrator must not mutate process-wide forkserver preload.

    multiprocessing default preload is ``["__main__"]`` (stdlib); this module's
    documented list is the dotted package path, applied only when a pool
    context is actually built. Observation runs in a fresh interpreter so a
    reload cannot replace ``LayerInterrupted`` (a ``KeyboardInterrupt``
    subclass) for the rest of this pytest process.
    """
    import ast
    import subprocess
    import sys

    script = """
import multiprocessing

recorded = []
real_set = multiprocessing.set_forkserver_preload

def _record(module_names):
    recorded.append(list(module_names))
    real_set(module_names)

multiprocessing.set_forkserver_preload = _record
import gmx_agent.core.orchestrator as orch
after_import = list(recorded)
orch._default_mp_context()
after_context = list(recorded)
print(repr((after_import, after_context)))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )
    after_import, after_context = ast.literal_eval(completed.stdout.strip().splitlines()[-1])
    assert after_import == []
    assert after_context == [["gmx_agent.core.orchestrator"]]


def test_execute_plan_layer_runs_under_forkserver(tmp_path: Path) -> None:
    from gmx_agent.skills.rmsd.skill import RmsdParams
    from gmx_agent.skills.rmsf.skill import RmsfParams

    with ProcessPoolExecutor(max_workers=2, mp_context=_default_mp_context()) as executor:
        outcomes = execute_plan_layer(
            ["rmsd", "rmsf"],
            params_by_skill={
                "rmsd": RmsdParams(demo=True),
                "rmsf": RmsfParams(demo=True),
            },
            trace_id="forkserver-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )
    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert by_skill["rmsd"].error is None, by_skill["rmsd"].error
    assert by_skill["rmsf"].error is None, by_skill["rmsf"].error
    assert by_skill["rmsd"].result is not None
    assert by_skill["rmsf"].result is not None
    assert by_skill["rmsd"].result.status == SkillStatus.OK
    assert by_skill["rmsf"].result.status == SkillStatus.OK
    pids = {by_skill["rmsd"].worker_pid, by_skill["rmsf"].worker_pid}
    assert None not in pids
    assert len(pids) == 2


class _HoldParams(BaseModel):
    role: str
    slow_started: Path
    hold: Path


class _RaiseKeyboardInterruptOnResult:
    """Parent-side wait is Ctrl-C'd while the real worker is still running."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def result(self, timeout: float | None = None) -> Any:
        if self._inner.done():
            raise AssertionError("in-flight worker finished before parent Ctrl-C")
        raise KeyboardInterrupt

    def done(self) -> bool:
        return bool(self._inner.done())


class _ParentCtrlCExecutor:
    """Real pool; the second submitted future's parent wait raises KeyboardInterrupt."""

    def __init__(self, inner: ProcessPoolExecutor, hold: Path) -> None:
        self._inner = inner
        self._hold = hold
        self._submits = 0

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
        future = self._inner.submit(fn, *args, **kwargs)
        self._submits += 1
        if self._submits == 2:
            return _RaiseKeyboardInterruptOnResult(future)
        return future

    def __enter__(self) -> Self:
        self._inner.__enter__()
        return self

    def __exit__(self, *args: Any) -> bool | None:
        self._hold.unlink(missing_ok=True)
        result = self._inner.__exit__(*args)
        return None if result is None else bool(result)


class _RecordingShutdownPool(ProcessPoolExecutor):
    """Real process pool; parent records shutdown(wait, cancel_futures)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.last_shutdown_wait: bool | None = None
        self.last_shutdown_cancel_futures: bool | None = None

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.last_shutdown_wait = wait
        self.last_shutdown_cancel_futures = cancel_futures
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


class _ParentCtrlCRecordingPool(_RecordingShutdownPool):
    """Ctrl-C on the second parent wait; records how the plan closes the pool."""

    def __init__(self, hold: Path, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._hold = hold
        self._submits = 0

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
        future = super().submit(fn, *args, **kwargs)
        self._submits += 1
        if self._submits == 2:
            return _RaiseKeyboardInterruptOnResult(future)
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._hold.unlink(missing_ok=True)
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


@pytest.fixture
def parent_ctrl_c_skills(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class HoldSkill(Skill[_HoldParams]):
        name = "hold_stub"
        description = "fast completes after slow starts; slow waits on a hold file"
        produces = ()
        Params = _HoldParams

        def run(self, ctx: SkillContext, params: _HoldParams) -> SkillResult:
            if params.role == "slow":
                params.slow_started.write_text("1")
                deadline = time.monotonic() + 10.0
                while params.hold.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow step was never released")
                    time.sleep(0.01)
            else:
                deadline = time.monotonic() + 5.0
                while not params.slow_started.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow sibling never started; pool was serial")
                    time.sleep(0.01)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["fast_hold_stub"] = HoldSkill
    registry._REGISTRY["slow_hold_stub"] = HoldSkill
    yield "fast_hold_stub", "slow_hold_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


@pytest.fixture
def interrupt_and_ok_skills(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class InterruptSkill(Skill[_EmptyParams]):
        name = "interrupt_stub"
        description = "raises KeyboardInterrupt"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            raise KeyboardInterrupt

    class OkSkill(Skill[_EmptyParams]):
        name = "ok_stub"
        description = "completes"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["interrupt_stub"] = InterruptSkill
    registry._REGISTRY["ok_stub"] = OkSkill
    yield "interrupt_stub", "ok_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_process_pool_keyboard_interrupt_does_not_lose_sibling(
    tmp_path: Path, interrupt_and_ok_skills: tuple[str, str]
) -> None:
    interrupt_name, ok_name = interrupt_and_ok_skills
    with _process_pool() as executor:
        outcomes = execute_plan_layer(
            [interrupt_name, ok_name],
            params_by_skill={
                interrupt_name: _EmptyParams(),
                ok_name: _EmptyParams(),
            },
            trace_id="pool-interrupt-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )
    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert set(by_skill) == {interrupt_name, ok_name}
    assert by_skill[ok_name].error is None
    assert by_skill[ok_name].result is not None
    assert by_skill[ok_name].result.status == SkillStatus.OK
    interrupted = by_skill[interrupt_name]
    assert interrupted.result is not None
    assert interrupted.result.status == SkillStatus.INTERRUPTED


def test_parent_keyboard_interrupt_drains_done_futures(
    tmp_path: Path, parent_ctrl_c_skills: tuple[str, str]
) -> None:
    """Ctrl-C in the parent while collecting a pooled layer.

    Worker-raised KeyboardInterrupt never hits execute_plan_layer's drain.
    This raises KeyboardInterrupt on the parent's future.result() after the
    fast sibling has finished and the slow sibling is still running.
    """
    fast_name, slow_name = parent_ctrl_c_skills
    slow_started = tmp_path / "slow-started"
    hold = tmp_path / "hold"
    hold.write_text("1")
    params = {
        fast_name: _HoldParams(role="fast", slow_started=slow_started, hold=hold),
        slow_name: _HoldParams(role="slow", slow_started=slow_started, hold=hold),
    }

    inner = ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("fork"))
    try:
        with pytest.raises(LayerInterrupted) as exc_info:
            execute_plan_layer(
                [fast_name, slow_name],
                params_by_skill=params,
                trace_id="parent-ctrl-c-trace",
                run_dir=tmp_path,
                backend_name="mdanalysis",
                settings=Settings(),
                strict_hash=False,
                executor=_ParentCtrlCExecutor(inner, hold),  # type: ignore[arg-type]
            )
    finally:
        hold.unlink(missing_ok=True)
        inner.shutdown(wait=True, cancel_futures=True)

    by_skill = {outcome.skill: outcome for outcome in exc_info.value.outcomes}
    assert set(by_skill) == {fast_name, slow_name}
    assert by_skill[fast_name].error is None
    assert by_skill[fast_name].result is not None
    assert by_skill[fast_name].result.status == SkillStatus.OK
    interrupted = by_skill[slow_name]
    assert interrupted.result is not None
    assert interrupted.result.status == SkillStatus.INTERRUPTED


def test_execute_execution_plan_absorbs_layer_before_ctrl_c(
    tmp_path: Path,
    sleep_skill: type[Skill[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    completed = StepExecution(
        skill="sleep_stub",
        result=SkillResult(
            skill="sleep_stub",
            status=SkillStatus.OK,
            metrics={},
            backend_used="mdanalysis",
        ),
        error=None,
        duration_s=0.01,
        fingerprint="fp",
        input_files=(),
        worker_pid=12345,
    )

    def _raise_interrupt(*_args: object, **_kwargs: object) -> list[StepExecution]:
        raise LayerInterrupted([completed])

    monkeypatch.setattr(
        "gmx_agent.core.orchestrator.execute_plan_layer",
        _raise_interrupt,
    )
    sink: list[StepExecution] = []
    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    with pytest.raises(KeyboardInterrupt):
        execute_execution_plan(
            plan,
            params_by_skill={"sleep_stub": _SleepParams(seconds=0.0)},
            trace_id="layer-interrupt-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            max_workers=2,
            use_process_pool=True,
            force_process_pool=True,
            outcomes=sink,
        )
    assert len(sink) == 1
    assert sink[0] is completed


def test_execute_execution_plan_does_not_wait_for_pool_on_parent_ctrl_c(
    tmp_path: Path, parent_ctrl_c_skills: tuple[str, str]
) -> None:
    """Plan-level Ctrl-C must close the shared pool without waiting on workers.

    execute_execution_plan owns the pool via ``with _PoolLifecycle``. A
    parent-side KeyboardInterrupt while collecting a layer must not call
    shutdown(wait=True), or programmatic interrupt blocks until the current
    step finishes.
    """
    fast_name, slow_name = parent_ctrl_c_skills
    slow_started = tmp_path / "slow-started"
    hold = tmp_path / "hold"
    hold.write_text("1")
    params = {
        fast_name: _HoldParams(role="fast", slow_started=slow_started, hold=hold),
        slow_name: _HoldParams(role="slow", slow_started=slow_started, hold=hold),
    }
    pool: _ParentCtrlCRecordingPool | None = None

    def _factory(workers: int) -> ProcessPoolExecutor:
        nonlocal pool
        pool = _ParentCtrlCRecordingPool(
            hold,
            max_workers=workers,
            mp_context=multiprocessing.get_context("fork"),
        )
        return pool

    plan = ExecutionPlan(
        targets=(fast_name, slow_name),
        layers=((fast_name, slow_name),),
        steps=(
            PlanStep(skill=fast_name, requires=(), auto_added=False),
            PlanStep(skill=slow_name, requires=(), auto_added=False),
        ),
    )
    with pytest.raises(KeyboardInterrupt):
        execute_execution_plan(
            plan,
            params_by_skill=params,
            trace_id="plan-ctrl-c-pool-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            max_workers=2,
            force_process_pool=True,
            executor_factory=_factory,
        )

    assert pool is not None
    assert pool.last_shutdown_wait is False
    assert pool.last_shutdown_cancel_futures is True


def test_execute_execution_plan_waits_for_pool_on_success(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    """A finished plan still shuts the pool down with wait=True."""
    pool: _RecordingShutdownPool | None = None

    def _factory(workers: int) -> ProcessPoolExecutor:
        nonlocal pool
        pool = _RecordingShutdownPool(
            max_workers=workers,
            mp_context=multiprocessing.get_context("fork"),
        )
        return pool

    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={"sleep_stub": _SleepParams(seconds=0.0)},
        trace_id="plan-success-pool-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        force_process_pool=True,
        executor_factory=_factory,
    )
    assert outcomes[0].error is None, outcomes[0].error
    assert pool is not None
    assert pool.last_shutdown_wait is True
    assert pool.last_shutdown_cancel_futures is False


class _LifecycleEventPool(ProcessPoolExecutor):
    """Real process pool; parent records shutdown completion vs factory calls."""

    def __init__(self, events: list[str], *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._events = events

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._events.append(f"shutdown_begin wait={wait}")
        super().shutdown(wait=wait, cancel_futures=cancel_futures)
        self._events.append(f"shutdown_end wait={wait}")


def test_execute_execution_plan_waits_for_poisoned_workers_before_opening_a_new_pool(
    tmp_path: Path, suicide_and_sleep_skills: str
) -> None:
    """A poisoned pool must finish shutting workers down before a replacement opens.

    After a worker dies, the next pooled layer would otherwise spawn a full
    ``max_workers`` set while the old processes are still exiting — doubling
    memory on the path that already ran out of it.
    """
    suicide_name = suicide_and_sleep_skills
    events: list[str] = []

    def _factory(workers: int) -> ProcessPoolExecutor:
        events.append(f"factory {workers}")
        return _LifecycleEventPool(
            events,
            max_workers=workers,
            mp_context=multiprocessing.get_context("fork"),
        )

    plan = ExecutionPlan(
        targets=(suicide_name, "sleep_stub"),
        layers=((suicide_name,), ("sleep_stub",)),
        steps=(
            PlanStep(skill=suicide_name, requires=(), auto_added=False),
            PlanStep(skill="sleep_stub", requires=(), auto_added=False),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            suicide_name: _SuicideParams(),
            "sleep_stub": _SleepParams(seconds=0.0),
        },
        trace_id="rebuild-wait-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        force_process_pool=True,
        executor_factory=_factory,
    )
    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert isinstance(by_skill[suicide_name].error, ProcessPoolBrokenError)
    assert by_skill["sleep_stub"].error is None, by_skill["sleep_stub"].error

    factory_indexes = [index for index, event in enumerate(events) if event.startswith("factory ")]
    assert len(factory_indexes) == 2
    between_pools = events[factory_indexes[0] + 1 : factory_indexes[1]]
    assert "shutdown_end wait=True" in between_pools


@pytest.fixture
def three_layer_timeout_chain_skills(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str, str, str]:
    """Independent producer chain plus a layer-0 timeout sibling.

    Layer 0 runs the producer first, then a step that will exceed --step-timeout.
    Layers 1 and 2 depend only on the producer, so they must still run after
    the pool workers are killed.
    """
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class TimeoutStub(Skill[_SleepParams]):
        name = "timeout_stub"
        description = "sleeps past the step timeout"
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

    class ProducerStub(Skill[_EmptyParams]):
        name = "producer_stub"
        description = "fast producer"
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

    class MidStub(Skill[_EmptyParams]):
        name = "mid_stub"
        description = "layer 1 consumer"
        produces = ("mid",)
        requires = ("producer_stub",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="producer_stub")
            artifact = Artifact(
                kind="mid",
                path=Path("artifacts/mid_stub/mid.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="cafebabe",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class FinalStub(Skill[_EmptyParams]):
        name = "final_stub"
        description = "layer 2 consumer"
        produces = ()
        requires = ("mid_stub",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            ctx.artifacts.get("mid", producer="mid_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={"completed": Metric(1.0)},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["timeout_stub"] = TimeoutStub
    registry._REGISTRY["producer_stub"] = ProducerStub
    registry._REGISTRY["mid_stub"] = MidStub
    registry._REGISTRY["final_stub"] = FinalStub
    yield "timeout_stub", "producer_stub", "mid_stub", "final_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_later_layer_still_runs_after_unrelated_step_timeout(
    tmp_path: Path,
    three_layer_timeout_chain_skills: tuple[str, str, str, str],
) -> None:
    """A timed-out layer must not poison the reused process pool.

    Layer 0 times out one step after its independent producer has finished.
    Layers 1 and 2 depend only on that producer. They must still complete
    instead of raising BrokenProcessPool on the killed workers.
    """
    timeout_name, producer_name, mid_name, final_name = three_layer_timeout_chain_skills
    plan = ExecutionPlan(
        targets=(final_name, timeout_name),
        layers=((producer_name, timeout_name), (mid_name,), (final_name,)),
        steps=(
            PlanStep(skill=producer_name, requires=(), auto_added=True),
            PlanStep(skill=timeout_name, requires=(), auto_added=False),
            PlanStep(skill=mid_name, requires=(producer_name,), auto_added=True),
            PlanStep(skill=final_name, requires=(mid_name,), auto_added=False),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            timeout_name: _SleepParams(seconds=2.0),
            producer_name: _EmptyParams(),
            mid_name: _EmptyParams(),
            final_name: _EmptyParams(),
        },
        trace_id="pool-recycle-trace",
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
    assert set(by_skill) == {timeout_name, producer_name, mid_name, final_name}

    timeout_outcome = by_skill[timeout_name]
    assert timeout_outcome.result is None
    assert isinstance(timeout_outcome.error, BackendError)
    assert "--step-timeout" in str(timeout_outcome.error)

    producer_outcome = by_skill[producer_name]
    assert producer_outcome.error is None
    assert producer_outcome.result is not None
    assert producer_outcome.result.status == SkillStatus.OK

    final_outcome = by_skill[final_name]
    assert final_outcome.error is None, final_outcome.error
    assert final_outcome.result is not None
    assert final_outcome.result.status == SkillStatus.OK
    assert final_outcome.result.metrics["completed"].value == 1.0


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


@pytest.fixture
def three_level_fail_chain_skills(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, str]:
    """A→B→C stubs: A fails; B and C must stay blocked without running."""
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class FailAncestorStub(Skill[_EmptyParams]):
        name = "fail_ancestor_stub"
        description = "fails so dependents must block"
        produces = ("thing",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            raise ValueError("ancestor failed on purpose")

    class MidStub(Skill[_EmptyParams]):
        name = "mid_stub"
        description = "depends on fail_ancestor_stub"
        produces = ("mid",)
        requires = ("fail_ancestor_stub",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="fail_ancestor_stub")
            artifact = Artifact(
                kind="mid",
                path=Path("artifacts/mid_stub/mid.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="cafebabe",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class GrandchildStub(Skill[_RanFlagParams]):
        name = "grandchild_stub"
        description = "depends on mid_stub"
        produces = ()
        requires = ("mid_stub",)
        Params = _RanFlagParams

        def run(self, ctx: SkillContext, params: _RanFlagParams) -> SkillResult:
            params.ran_flag.write_text("ran")
            ctx.artifacts.get("mid", producer="mid_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["fail_ancestor_stub"] = FailAncestorStub
    registry._REGISTRY["mid_stub"] = MidStub
    registry._REGISTRY["grandchild_stub"] = GrandchildStub
    yield "fail_ancestor_stub", "mid_stub", "grandchild_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_partition_layer_blocks_grandchild_when_mid_already_failed(tmp_path: Path) -> None:
    """C1 at the partition seam: a failed mid must block the grandchild
    without fingerprinting or running it.
    """
    from gmx_agent.core.orchestrator import PlanRunState, _partition_layer

    ran_flag = tmp_path / "grandchild-ran"
    state = PlanRunState()
    state.failed.add("mid_stub")
    to_run = _partition_layer(
        ("grandchild_stub",),
        state,
        requires_by_skill={"grandchild_stub": {"mid_stub"}},
        params_by_skill={"grandchild_stub": _RanFlagParams(ran_flag=ran_flag)},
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
            ancestor: _EmptyParams(),
            mid: _EmptyParams(),
            grandchild: _RanFlagParams(ran_flag=ran_flag),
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


class _PbcStubParams(BaseModel):
    topology: Path
    trajectory: Path


@pytest.fixture
def pbc_stub_skill(tmp_path: Path) -> str:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)
    topology = tmp_path / "pbc-stub.psf"
    trajectory = tmp_path / "pbc-stub.dcd"
    topology.write_text("top")
    trajectory.write_text("traj")

    class PbcStub(Skill[_PbcStubParams]):
        name = "pbc_stub"
        description = "declares PBC inputs so check_pbc is reached"
        produces = ()
        Params = _PbcStubParams

        def pbc_check_inputs(self, params: _PbcStubParams) -> PbcCheckInputs:
            return PbcCheckInputs(
                topology=params.topology,
                trajectory=params.trajectory,
                selection="protein",
            )

        def run(self, ctx: SkillContext, params: _PbcStubParams) -> SkillResult:
            (ctx.run_dir / "pbc-stub-ran").write_text("ran")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["pbc_stub"] = PbcStub
    yield "pbc_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_pbc_precheck_exception_becomes_step_failure_not_plan_exception(
    tmp_path: Path,
    pbc_stub_skill: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_pbc raising must fail that step, not escape execute_execution_plan."""
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    def _boom(
        self: MDAnalysisBackend,
        topology: Path,
        trajectory: Path,
        selection: str = "all",
    ) -> list[str]:
        raise RuntimeError("pbc precheck exploded")

    monkeypatch.setattr(MDAnalysisBackend, "check_pbc", _boom)
    skill_name = pbc_stub_skill
    plan = ExecutionPlan(
        targets=(skill_name,),
        layers=((skill_name,),),
        steps=(PlanStep(skill=skill_name, requires=(), auto_added=False),),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            skill_name: _PbcStubParams(
                topology=tmp_path / "pbc-stub.psf",
                trajectory=tmp_path / "pbc-stub.dcd",
            )
        },
        trace_id="pbc-exc-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
    )

    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.skill == skill_name
    assert outcome.result is None
    assert outcome.error is not None
    assert outcome.error.message == "pbc precheck exploded"
    assert not (tmp_path / "pbc-stub-ran").is_file()


def test_cache_hit_skips_pbc_precheck(
    tmp_path: Path,
    pbc_stub_skill: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A full cache hit must not read the trajectory for PBC."""
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    def _must_not_run(
        self: MDAnalysisBackend,
        topology: Path,
        trajectory: Path,
        selection: str = "all",
    ) -> list[str]:
        raise AssertionError("check_pbc must not run on cache hit")

    monkeypatch.setattr(MDAnalysisBackend, "check_pbc", _must_not_run)
    skill_name = pbc_stub_skill
    cached = StepExecution(
        skill=skill_name,
        result=SkillResult(
            skill=skill_name,
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-pbc-fp",
        input_files=(),
    )

    def _always_cached(name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        return cached

    plan = ExecutionPlan(
        targets=(skill_name,),
        layers=((skill_name,),),
        steps=(PlanStep(skill=skill_name, requires=(), auto_added=False),),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            skill_name: _PbcStubParams(
                topology=tmp_path / "pbc-stub.psf",
                trajectory=tmp_path / "pbc-stub.dcd",
            )
        },
        trace_id="pbc-cache-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_always_cached,
    )

    assert outcomes == [cached]


@pytest.fixture
def log_stub_skill() -> str:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class LogStub(Skill[_EmptyParams]):
        name = "log_stub"
        description = "logs from the worker so the pool log file can be checked"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            logging.getLogger("gmx_agent.worker").info("worker-pool-log-marker-c6")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["log_stub"] = LogStub
    yield "log_stub"
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_process_pool_worker_writes_configured_log_file(
    tmp_path: Path, log_stub_skill: str
) -> None:
    """forkserver/spawn workers do not inherit parent handlers; they must configure logging."""
    log_file = tmp_path / "pool-worker.log"
    logger = logging.getLogger("gmx_agent")
    for handler in logger.handlers:
        handler.close()
    logger.handlers.clear()
    settings = Settings(log_file=log_file)
    with _process_pool(workers=1) as executor:
        outcomes = execute_plan_layer(
            [log_stub_skill],
            params_by_skill={log_stub_skill: _EmptyParams()},
            trace_id="pool-log-trace-c6",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=settings,
            strict_hash=False,
            executor=executor,
        )
    assert outcomes[0].error is None, outcomes[0].error
    assert outcomes[0].worker_pid is not None
    # Spec: a pool worker writes stem.<pid>.suffix, not settings.log_file.
    # pid comes from the step record (OS getpid in the worker), not logging_setup.
    worker_log = log_file.with_name(f"{log_file.stem}.{outcomes[0].worker_pid}{log_file.suffix}")
    records = [
        json.loads(line)
        for line in worker_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    worker_records = [row for row in records if row.get("message") == "worker-pool-log-marker-c6"]
    assert worker_records
    assert worker_records[0]["trace_id"] == "pool-log-trace-c6"
