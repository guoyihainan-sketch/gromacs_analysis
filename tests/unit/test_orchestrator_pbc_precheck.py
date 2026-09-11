"""PBC precheck failures stay on the step; cache hits must not open the trajectory."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.orchestrator_helpers import PbcStubParams

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.orchestrator import StepExecution, execute_execution_plan
from gmx_agent.core.skill import SkillResult, SkillStatus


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
            skill_name: PbcStubParams(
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
            skill_name: PbcStubParams(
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
