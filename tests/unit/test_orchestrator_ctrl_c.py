"""Ctrl-C must keep finished siblings and close the pool without waiting."""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Self

import pytest
from tests.unit.orchestrator_helpers import EmptyParams, HoldParams, SleepParams, process_pool

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.orchestrator import (
    LayerInterrupted,
    StepExecution,
    execute_execution_plan,
    execute_plan_layer,
)
from gmx_agent.core.skill import Skill, SkillResult, SkillStatus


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


def test_process_pool_keyboard_interrupt_does_not_lose_sibling(
    tmp_path: Path, interrupt_and_ok_skills: tuple[str, str]
) -> None:
    interrupt_name, ok_name = interrupt_and_ok_skills
    with process_pool() as executor:
        outcomes = execute_plan_layer(
            [interrupt_name, ok_name],
            params_by_skill={
                interrupt_name: EmptyParams(),
                ok_name: EmptyParams(),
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
        fast_name: HoldParams(role="fast", slow_started=slow_started, hold=hold),
        slow_name: HoldParams(role="slow", slow_started=slow_started, hold=hold),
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
            params_by_skill={"sleep_stub": SleepParams(seconds=0.0)},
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
        fast_name: HoldParams(role="fast", slow_started=slow_started, hold=hold),
        slow_name: HoldParams(role="slow", slow_started=slow_started, hold=hold),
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
        params_by_skill={"sleep_stub": SleepParams(seconds=0.0)},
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
