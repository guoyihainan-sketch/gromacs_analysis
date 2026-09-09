"""Mechanism pins for Phase 6 performance (call counts, not wall-clock)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep, build_execution_plan
from gmx_agent.core.orchestrator import execute_execution_plan
from gmx_agent.core.skill import PbcCheckInputs, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import get_skill


class _EmptyParams(BaseModel):
    pass


class _SelectParams(BaseModel):
    selection: str = "protein and name CA"


def _thread_pool_factory(workers: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=workers)


@pytest.fixture
def sleep_like_skill(monkeypatch: pytest.MonkeyPatch) -> type[Skill[Any]]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class SleepStub(Skill[_EmptyParams]):
        name = "perf_sleep"
        description = "perf sleep"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["perf_sleep"] = SleepStub
    yield SleepStub
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


@pytest.fixture
def two_layer_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class Producer(Skill[_EmptyParams]):
        name = "perf_producer"
        description = "producer"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    class Consumer(Skill[_EmptyParams]):
        name = "perf_consumer"
        description = "consumer"
        produces = ()
        requires = ("perf_producer",)
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    registry._REGISTRY["perf_producer"] = Producer
    registry._REGISTRY["perf_consumer"] = Consumer
    yield
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


@pytest.fixture
def shared_pbc_skills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)
    topology = tmp_path / "top.psf"
    trajectory = tmp_path / "traj.dcd"
    topology.write_text("top")
    trajectory.write_text("traj")

    def _make(name: str, selection: str) -> type[Skill[Any]]:
        class PbcSkill(Skill[_SelectParams]):
            # class body late-binds name via assignment below
            description = "pbc stub"
            produces = ()
            Params = _SelectParams

            def pbc_check_inputs(self, params: _SelectParams) -> PbcCheckInputs:
                return PbcCheckInputs(
                    topology=topology,
                    trajectory=trajectory,
                    selection=params.selection,
                )

            def run(self, ctx: SkillContext, params: _SelectParams) -> SkillResult:
                return SkillResult(
                    skill=self.name,
                    status=SkillStatus.OK,
                    metrics={},
                    backend_used=ctx.backend.name,
                )

        PbcSkill.name = name  # type: ignore[misc]
        return PbcSkill

    for skill_name in ("perf_rmsd", "perf_rmsf", "perf_gyrate"):
        registry._REGISTRY[skill_name] = _make(skill_name, "protein and name CA")
    yield topology, trajectory
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_pooled_step_computes_fingerprint_once_even_under_strict_hash(
    tmp_path: Path,
    sleep_like_skill: type[Skill[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.core import orchestrator as orch

    calls: list[bool] = []
    real = orch.fingerprint_for_skill_step

    def _spy(*args: object, **kwargs: object) -> object:
        calls.append(bool(kwargs.get("strict_hash")))
        return real(*args, **kwargs)

    monkeypatch.setattr(orch, "fingerprint_for_skill_step", _spy)
    plan = ExecutionPlan(
        targets=("perf_sleep",),
        layers=(("perf_sleep",),),
        steps=(PlanStep(skill="perf_sleep", requires=(), auto_added=False),),
    )
    execute_execution_plan(
        plan,
        params_by_skill={"perf_sleep": _EmptyParams()},
        trace_id="fp-once",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=True,
        max_workers=1,
        force_process_pool=True,
        executor_factory=_thread_pool_factory,
    )
    assert calls == [True]


def test_execute_execution_plan_creates_one_executor_across_pooled_layers(
    tmp_path: Path,
    two_layer_stubs: None,
) -> None:
    created: list[int] = []

    def _factory(workers: int) -> ThreadPoolExecutor:
        created.append(workers)
        return ThreadPoolExecutor(max_workers=workers)

    plan = ExecutionPlan(
        targets=("perf_consumer",),
        layers=(("perf_producer",), ("perf_consumer",)),
        steps=(
            PlanStep(skill="perf_producer", requires=(), auto_added=False),
            PlanStep(skill="perf_consumer", requires=("perf_producer",), auto_added=False),
        ),
    )
    execute_execution_plan(
        plan,
        params_by_skill={
            "perf_producer": _EmptyParams(),
            "perf_consumer": _EmptyParams(),
        },
        trace_id="one-pool",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        force_process_pool=True,
        executor_factory=_factory,
    )
    assert created == [2]


def test_pbc_precheck_once_per_topology_trajectory_selection(
    tmp_path: Path,
    shared_pbc_skills: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str]] = []

    def _spy(
        self: MDAnalysisBackend,
        topology: Path,
        trajectory: Path,
        selection: str = "all",
    ) -> list[str]:
        calls.append((str(topology), str(trajectory), selection))
        return []

    monkeypatch.setattr(MDAnalysisBackend, "check_pbc", _spy)
    plan = ExecutionPlan(
        targets=("perf_rmsd", "perf_rmsf", "perf_gyrate"),
        layers=(("perf_rmsd", "perf_rmsf", "perf_gyrate"),),
        steps=(
            PlanStep(skill="perf_rmsd", requires=(), auto_added=False),
            PlanStep(skill="perf_rmsf", requires=(), auto_added=False),
            PlanStep(skill="perf_gyrate", requires=(), auto_added=False),
        ),
    )
    params = _SelectParams(selection="protein and name CA")
    execute_execution_plan(
        plan,
        params_by_skill={
            "perf_rmsd": params,
            "perf_rmsf": params,
            "perf_gyrate": params,
        },
        trace_id="pbc-once",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=3,
        force_process_pool=True,
        executor_factory=_thread_pool_factory,
    )
    assert len(calls) == 1


def test_pca_plus_pbc_constructs_universe_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PBC memoize + existing `in_memory=params.align` already drops the third disk read.

    Default PCA still builds one Universe in check_pbc and one in the skill
    (in-memory when align is on). transform() does not open the trajectory again.
    """
    import MDAnalysis as mda  # noqa: N813

    constructions: list[str] = []
    real_universe = mda.Universe

    def _spy(*args: object, **kwargs: object) -> object:
        constructions.append("universe")
        return real_universe(*args, **kwargs)

    monkeypatch.setattr("gmx_agent.backends.mdanalysis_backend.mda.Universe", _spy)
    monkeypatch.setattr("gmx_agent.skills.pca.skill.mda.Universe", _spy)
    from gmx_agent.skills.pca.skill import PcaParams

    plan = build_execution_plan(["pca"], get_skill=get_skill)
    execute_execution_plan(
        plan,
        params_by_skill={"pca": PcaParams(demo=True)},
        trace_id="pca-universe",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
    )
    assert constructions == ["universe", "universe"]


def test_execute_execution_plan_process_pool_crosses_process_boundary(
    tmp_path: Path,
) -> None:
    """Thread-factory pins never leave the parent PID; C6 hid in that gap."""
    from gmx_agent.skills.fel.skill import FelParams
    from gmx_agent.skills.pca.skill import PcaParams

    plan = build_execution_plan(["fel"], get_skill=get_skill)
    assert plan.layers == (("pca",), ("fel",))
    trace_id = "process-pool-boundary"
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "pca": PcaParams(demo=True),
            "fel": FelParams(demo=True),
        },
        trace_id=trace_id,
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        force_process_pool=True,
    )
    parent_pid = os.getpid()
    by_skill = {outcome.skill: outcome for outcome in outcomes}
    pca_outcome = by_skill["pca"]
    fel_outcome = by_skill["fel"]
    assert pca_outcome.error is None, pca_outcome.error
    assert fel_outcome.error is None, fel_outcome.error
    assert pca_outcome.result is not None
    assert fel_outcome.result is not None
    assert fel_outcome.result.status == SkillStatus.OK
    assert any(artifact.kind == "pca_projection" for artifact in pca_outcome.result.artifacts)
    assert any(artifact.kind == "free_energy_grid" for artifact in fel_outcome.result.artifacts)
    assert pca_outcome.worker_trace_id == trace_id
    assert fel_outcome.worker_trace_id == trace_id
    assert pca_outcome.worker_pid is not None
    assert fel_outcome.worker_pid is not None
    assert pca_outcome.worker_pid != parent_pid
    assert fel_outcome.worker_pid != parent_pid
