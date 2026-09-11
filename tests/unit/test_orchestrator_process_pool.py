"""A process-pool layer must run workers in parallel and keep their identity."""

from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from tests.unit.orchestrator_helpers import EmptyParams, OrderParams, SleepParams, process_pool

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.logging_setup import set_trace_id
from gmx_agent.core.orchestrator import execute_execution_plan, execute_plan_layer
from gmx_agent.core.skill import Skill, SkillStatus


def test_execute_plan_layer_uses_process_pool_executor(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    params = {"sleep_stub": SleepParams(seconds=0.01)}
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


def test_run_skill_worker_propagates_trace_id(
    tmp_path: Path, sleep_skill: type[Skill[Any]]
) -> None:
    with process_pool(workers=1) as executor:
        outcomes = execute_plan_layer(
            ["sleep_stub"],
            params_by_skill={"sleep_stub": SleepParams(seconds=0.0)},
            trace_id="trace-abc-999",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            executor=executor,
        )
    assert outcomes[0].worker_trace_id == "trace-abc-999"
    assert outcomes[0].worker_pid is not None
    assert outcomes[0].worker_pid != os.getpid()


def test_execute_plan_layer_preserves_layer_order_regardless_of_completion_order(
    tmp_path: Path, sentinel_order_skills: tuple[str, str]
) -> None:
    slow_name, fast_name = sentinel_order_skills
    sentinel = tmp_path / "fast-done"
    done_dir = tmp_path / "done"
    done_dir.mkdir()
    params = {
        slow_name: OrderParams(role="slow", sentinel=sentinel, done_dir=done_dir),
        fast_name: OrderParams(role="fast", sentinel=sentinel, done_dir=done_dir),
    }
    with process_pool() as executor:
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


def test_default_execution_plan_pool_uses_forkserver(tmp_path: Path) -> None:
    captured: list[Any] = []
    original_init = ProcessPoolExecutor.__init__

    def _capture_init(self: ProcessPoolExecutor, *args: Any, **kwargs: Any) -> None:
        captured.append(kwargs.get("mp_context"))
        original_init(self, *args, **kwargs)

    ProcessPoolExecutor.__init__ = _capture_init  # type: ignore[method-assign]
    try:
        from gmx_agent.skills.rmsd.skill import RmsdParams

        plan = ExecutionPlan(
            targets=("rmsd",),
            layers=(("rmsd",),),
            steps=(PlanStep(skill="rmsd", requires=(), auto_added=False),),
        )
        outcomes = execute_execution_plan(
            plan,
            params_by_skill={"rmsd": RmsdParams(demo=True)},
            trace_id="default-forkserver-trace",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=Settings(),
            strict_hash=False,
            max_workers=1,
            force_process_pool=True,
        )
    finally:
        ProcessPoolExecutor.__init__ = original_init  # type: ignore[method-assign]

    assert outcomes[0].error is None, outcomes[0].error
    assert captured
    context = captured[0]
    assert context is not None
    assert context.get_start_method() == "forkserver"


def test_forkserver_preload_is_deferred_until_mp_context() -> None:
    """Importing the orchestrator must not mutate process-wide forkserver preload.

    multiprocessing default preload is ``["__main__"]`` (stdlib); this module's
    documented list is the dotted package path, applied only when a pool
    context is actually built. Observation runs in a fresh interpreter so a
    reload cannot replace ``LayerInterrupted`` (a ``KeyboardInterrupt``
    subclass) for the rest of this pytest process.
    """
    script = """
import multiprocessing
import tempfile
from pathlib import Path

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.skills.rmsd.skill import RmsdParams

recorded = []
real_set = multiprocessing.set_forkserver_preload

def _record(module_names):
    recorded.append(list(module_names))
    real_set(module_names)

multiprocessing.set_forkserver_preload = _record
import gmx_agent.core.orchestrator as orch
after_import = list(recorded)
with tempfile.TemporaryDirectory() as run_dir:
    plan = ExecutionPlan(
        targets=("rmsd",),
        layers=(("rmsd",),),
        steps=(PlanStep(skill="rmsd", requires=(), auto_added=False),),
    )
    orch.execute_execution_plan(
        plan,
        params_by_skill={"rmsd": RmsdParams(demo=True)},
        trace_id="preload-trace",
        run_dir=Path(run_dir),
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        force_process_pool=True,
    )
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

    plan = ExecutionPlan(
        targets=("rmsd", "rmsf"),
        layers=(("rmsd", "rmsf"),),
        steps=(
            PlanStep(skill="rmsd", requires=(), auto_added=False),
            PlanStep(skill="rmsf", requires=(), auto_added=False),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "rmsd": RmsdParams(demo=True),
            "rmsf": RmsfParams(demo=True),
        },
        trace_id="forkserver-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        force_process_pool=True,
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
    with process_pool(workers=1) as executor:
        outcomes = execute_plan_layer(
            [log_stub_skill],
            params_by_skill={log_stub_skill: EmptyParams()},
            trace_id="pool-log-trace-c6",
            run_dir=tmp_path,
            backend_name="mdanalysis",
            settings=settings,
            strict_hash=False,
            executor=executor,
        )
    assert outcomes[0].error is None, outcomes[0].error
    assert outcomes[0].worker_pid is not None
    worker_log = log_file.with_name(f"{log_file.stem}.{outcomes[0].worker_pid}{log_file.suffix}")
    records = [
        json.loads(line)
        for line in worker_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    worker_records = [row for row in records if row.get("message") == "worker-pool-log-marker-c6"]
    assert worker_records
    assert worker_records[0]["trace_id"] == "pool-log-trace-c6"
