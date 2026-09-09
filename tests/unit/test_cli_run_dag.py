"""Unit tests for multi-skill run orchestration (stub skills)."""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


@pytest.fixture
def stub_registry(monkeypatch: pytest.MonkeyPatch) -> dict[str, type[Skill[Any]]]:
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)

    class _BaseParams(BaseModel):
        fail: bool = False

    class StubDep(Skill[_BaseParams]):
        name = "stub_dep"
        description = "dependency stub"
        produces = ()
        Params = _BaseParams

        def run(self, ctx: SkillContext, params: _BaseParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    class StubMain(Skill[_BaseParams]):
        name = "stub_main"
        description = "main stub"
        produces = ()
        Params = _BaseParams
        requires = ("stub_dep",)

        def run(self, ctx: SkillContext, params: _BaseParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    class StubFail(Skill[_BaseParams]):
        name = "stub_fail"
        description = "failing stub"
        produces = ()
        Params = _BaseParams

        def run(self, ctx: SkillContext, params: _BaseParams) -> SkillResult:
            raise UserInputError("stub failure")

    class StubOk(Skill[_BaseParams]):
        name = "stub_ok"
        description = "ok stub"
        produces = ()
        Params = _BaseParams

        def run(self, ctx: SkillContext, params: _BaseParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    stubs = {
        "stub_dep": StubDep,
        "stub_main": StubMain,
        "stub_fail": StubFail,
        "stub_ok": StubOk,
    }
    registry._REGISTRY.update(stubs)
    yield stubs
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_multi_stub_partial_failure_continues(
    stub_registry: dict[str, type[Skill[Any]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `stub_fail`/`stub_ok` only exist in this test process's in-memory
    # registry (`stub_registry` monkeypatches it at test run time). The
    # production default process-pool context is `forkserver`, whose
    # persistent template process is snapshotted once, possibly by an
    # earlier test, and never sees this test's registry mutation. `fork`
    # here is test-only, to reach a child process that still has these
    # dynamically-registered classes; ticket 02's fault-domain/classification
    # behavior is covered by the dedicated orchestrator tests using the real
    # default factory.
    monkeypatch.setattr(
        "gmx_agent.core.orchestrator._default_mp_context",
        lambda: multiprocessing.get_context("fork"),
    )
    result = runner.invoke(app, ["run", "stub_fail", "stub_ok"])
    assert result.exit_code != 0
    assert "stub failure" in result.output
    assert "ok step(s): stub_ok" in result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())
    statuses = {step["skill"]: step["status"] for step in trace["steps"]}
    assert statuses["stub_fail"] == "failed"
    assert statuses["stub_ok"] == "ok"


def test_single_stub_main_auto_completes_dependency_in_plan(
    stub_registry: dict[str, type[Skill[Any]]],
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    from gmx_agent.cli.run_execute import run_from_targets
    from gmx_agent.cli.state import AppState
    from gmx_agent.config.settings import Settings

    ctx = SimpleNamespace(
        obj=AppState(
            settings=Settings(run_root=tmp_path / "runs"),
            trace_id="dag-stub",
            verbose=False,
        )
    )
    run_from_targets(ctx, ["stub_main"], use_process_pool=False)

    run_dir = _single_run_directory(tmp_path / "runs")
    plan = json.loads((run_dir / "plan.json").read_text())
    assert [step["skill"] for step in plan["steps"]] == ["stub_dep", "stub_main"]
    assert plan["layers"] == [["stub_dep"], ["stub_main"]]
