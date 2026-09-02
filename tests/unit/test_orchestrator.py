"""Process-pool orchestrator seam."""

from __future__ import annotations

import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.orchestrator import (
    WorkerPayload,
    _run_skill_worker,
    default_worker_count,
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
