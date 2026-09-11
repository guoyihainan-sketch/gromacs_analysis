"""A timed-out or dead worker must not wipe siblings or poison later layers."""

from __future__ import annotations

import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

from tests.unit.orchestrator_helpers import EmptyParams, SleepParams, SuicideParams, process_pool

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.errors import (
    BackendError,
    ProcessPoolBrokenError,
    RetryPolicy,
    StepTimeoutError,
    classify,
)
from gmx_agent.core.orchestrator import StepExecution, execute_execution_plan, execute_plan_layer
from gmx_agent.core.skill import SkillStatus


class _LifecycleEventPool(ProcessPoolExecutor):
    """Real process pool; parent records shutdown completion vs factory calls."""

    def __init__(self, events: list[str], *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._events = events

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._events.append(f"shutdown_begin wait={wait}")
        super().shutdown(wait=wait, cancel_futures=cancel_futures)
        self._events.append(f"shutdown_end wait={wait}")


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
        suicide_name: SuicideParams(),
        "sleep_stub": SleepParams(seconds=0.0),
    }
    with process_pool() as executor:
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


def test_execute_plan_layer_times_out_slow_step_and_preserves_fast_sibling(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """Per-step timeout must fail only the stuck step, keep sibling results,
    and surface an actionable BackendError (not hang until the skill finishes).
    """
    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: SleepParams(seconds=0.2),
        fast_name: SleepParams(seconds=0.0),
    }
    started = time.monotonic()
    with process_pool() as executor:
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
    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: SleepParams(seconds=2.0),
        fast_name: SleepParams(seconds=0.25),
    }
    with process_pool() as executor:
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
    assert not isinstance(outcome.error, ProcessPoolBrokenError)


def test_broken_process_pool_is_detected_after_cause_is_stripped() -> None:
    """Parent-side pool-poison detection must not depend on ``__cause__``.

    ``classify(BrokenProcessPool)`` attaches the raw exception as cause, but
    pickle does not preserve ``__cause__`` across the worker boundary. Detection
    has to stay true after that link is gone.
    """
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
    assert isinstance(outcome.error, ProcessPoolBrokenError)


def test_timed_out_step_records_the_computed_fingerprint(
    tmp_path: Path, slow_and_fast_stubs: tuple[str, str]
) -> None:
    """A timeout must still leave the precomputed step fingerprint on the outcome."""
    from gmx_agent.core.fingerprint import fingerprint_for_skill_step
    from gmx_agent.skills.registry import get_skill

    slow_name, fast_name = slow_and_fast_stubs
    params = {
        slow_name: SleepParams(seconds=0.2),
        fast_name: SleepParams(seconds=0.0),
    }
    expected, _ = fingerprint_for_skill_step(
        get_skill(slow_name),
        params[slow_name],
        backend_name="mdanalysis",
    )
    with process_pool() as executor:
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
            producer_name: SleepParams(seconds=0.2),
            consumer_name: EmptyParams(),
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
            timeout_name: SleepParams(seconds=2.0),
            producer_name: EmptyParams(),
            mid_name: EmptyParams(),
            final_name: EmptyParams(),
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
            suicide_name: SuicideParams(),
            "sleep_stub": SleepParams(seconds=0.0),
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
