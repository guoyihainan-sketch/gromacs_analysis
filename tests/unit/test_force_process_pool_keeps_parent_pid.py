"""force_process_pool must leave the parent PID; parent-side memos still hold.

A thread-injected factory keeps worker_pid == parent and hides process-boundary
bugs. Fingerprint and PBC are computed in the parent before submit, so those
call counts are still observable without sharing memory with the worker.
"""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.orchestrator import StepExecution, execute_execution_plan
from gmx_agent.core.skill import SkillStatus
from gmx_agent.skills.fel.skill import FelParams
from gmx_agent.skills.gyrate.skill import GyrateParams
from gmx_agent.skills.pca.skill import PcaParams
from gmx_agent.skills.registry import get_skill
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams


def _assert_crossed_process_boundary(outcomes: list[StepExecution]) -> None:
    parent_pid = os.getpid()
    assert all(
        outcome.worker_pid is not None and outcome.worker_pid != parent_pid for outcome in outcomes
    )


def test_pooled_step_computes_fingerprint_once_even_under_strict_hash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.core import orchestrator as orch

    calls: list[bool] = []
    real = orch.fingerprint_for_skill_step

    def _spy(*args: object, **kwargs: object) -> object:
        calls.append(bool(kwargs.get("strict_hash")))
        return real(*args, **kwargs)

    monkeypatch.setattr(orch, "fingerprint_for_skill_step", _spy)
    plan = build_execution_plan(["rmsd"], get_skill=get_skill)
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={"rmsd": RmsdParams(demo=True)},
        trace_id="fp-once",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=True,
        max_workers=1,
        force_process_pool=True,
    )
    assert calls == [True]
    assert outcomes[0].error is None, outcomes[0].error
    _assert_crossed_process_boundary(outcomes)


def test_execute_execution_plan_creates_one_executor_across_pooled_layers(
    tmp_path: Path,
) -> None:
    created: list[int] = []

    def _factory(workers: int) -> ProcessPoolExecutor:
        created.append(workers)
        return ProcessPoolExecutor(
            max_workers=workers,
            mp_context=multiprocessing.get_context("forkserver"),
        )

    plan = build_execution_plan(["fel"], get_skill=get_skill)
    assert plan.layers == (("pca",), ("fel",))
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "pca": PcaParams(demo=True),
            "fel": FelParams(demo=True),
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
    assert all(outcome.error is None for outcome in outcomes)
    _assert_crossed_process_boundary(outcomes)


def test_pbc_precheck_once_per_topology_trajectory_selection(
    tmp_path: Path,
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
    plan = build_execution_plan(["rmsd", "rmsf", "gyrate"], get_skill=get_skill)
    params_by_skill = {
        "rmsd": RmsdParams(demo=True),
        "rmsf": RmsfParams(demo=True),
        "gyrate": GyrateParams(demo=True),
    }
    outcomes = execute_execution_plan(
        plan,
        params_by_skill=params_by_skill,
        trace_id="pbc-once",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=3,
        force_process_pool=True,
    )
    assert len(calls) == 1
    assert all(outcome.error is None for outcome in outcomes)
    _assert_crossed_process_boundary(outcomes)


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
    """A thread factory never changes worker_pid; only a process pool can."""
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
