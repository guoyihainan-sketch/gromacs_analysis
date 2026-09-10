"""Ctrl-C / crash-consistency seam (ticket 01): `run_from_targets` must never
let `KeyboardInterrupt` escape as a bare traceback. A fake skill injects the
interrupt from inside `run()` -- no real signal is sent, so this cannot be
CI-flaky the way a real `SIGINT` delivery would be.

These tests call `run_from_targets` directly (not through `CliRunner`) with a
minimal `ctx.obj`-only stand-in, because the fake skills used here are not
registered as real Typer subcommands (that requires `register_skill_commands()`
at import time, before the fake class exists).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from pydantic import BaseModel

from gmx_agent.cli.run_execute import run_from_targets
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.run_directory import (
    MANIFEST_FILENAME,
    PLAN_FILENAME,
    REPORT_FILENAME,
    TRACE_FILENAME,
)
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills import registry


class _EmptyParams(BaseModel):
    pass


def _fake_ctx(tmp_path: Any, *, trace_id: str = "interrupt-trace") -> SimpleNamespace:
    settings = Settings(run_root=tmp_path / "runs")
    return SimpleNamespace(obj=AppState(settings=settings, trace_id=trace_id, verbose=False))


def _single_run_directory(run_root: Any) -> Any:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


@pytest.fixture
def clean_registry() -> Iterator[None]:
    original = dict(registry._REGISTRY)
    yield
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def _register(skill_cls: type[Skill[Any]]) -> None:
    registry._REGISTRY[skill_cls.name] = skill_cls


def test_keyboard_interrupt_exits_130_with_complete_metadata(
    tmp_path: Path, clean_registry: object
) -> None:
    class InterruptNow(Skill[_EmptyParams]):
        name = "interrupt_now"
        description = "raises KeyboardInterrupt immediately"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            raise KeyboardInterrupt

    _register(InterruptNow)

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(_fake_ctx(tmp_path), ["interrupt_now"], use_process_pool=False)
    assert exc_info.value.exit_code == 130

    run_dir = _single_run_directory(tmp_path / "runs")
    for filename in (MANIFEST_FILENAME, PLAN_FILENAME, TRACE_FILENAME, REPORT_FILENAME):
        assert (run_dir / filename).is_file()

    manifest = json.loads((run_dir / MANIFEST_FILENAME).read_text())
    trace = json.loads((run_dir / TRACE_FILENAME).read_text())
    assert manifest["trace_id"]
    steps = {step["skill"]: step for step in trace["steps"]}
    assert steps["interrupt_now"]["status"] == "interrupted"
    assert (run_dir / REPORT_FILENAME).read_text()


def test_keyboard_interrupt_preserves_earlier_completed_steps(
    tmp_path: Path, clean_registry: object
) -> None:
    class OkFirst(Skill[_EmptyParams]):
        name = "ok_first"
        description = "completes normally"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    class InterruptSecond(Skill[_EmptyParams]):
        name = "interrupt_second"
        description = "raises KeyboardInterrupt"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            raise KeyboardInterrupt

    _register(OkFirst)
    _register(InterruptSecond)

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(
            _fake_ctx(tmp_path),
            ["ok_first", "interrupt_second"],
            use_process_pool=False,
        )
    assert exc_info.value.exit_code == 130

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / TRACE_FILENAME).read_text())
    steps = {step["skill"]: step for step in trace["steps"]}
    assert steps["ok_first"]["status"] == "ok"
    assert steps["interrupt_second"]["status"] == "interrupted"


def test_resume_after_interrupt_reruns_interrupted_step_and_completes(
    tmp_path: Path, clean_registry: object
) -> None:
    calls = {"n": 0}

    class FlakyOnce(Skill[_EmptyParams]):
        name = "flaky_once"
        description = "raises KeyboardInterrupt only on the first call"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            calls["n"] += 1
            if calls["n"] == 1:
                raise KeyboardInterrupt
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    _register(FlakyOnce)

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(_fake_ctx(tmp_path), ["flaky_once"], use_process_pool=False)
    assert exc_info.value.exit_code == 130

    run_dir = _single_run_directory(tmp_path / "runs")

    # --resume into the same directory: the INTERRUPTED step must be
    # re-run (not served as a cache hit), and this time it completes.
    run_from_targets(
        _fake_ctx(tmp_path),
        ["flaky_once"],
        use_process_pool=False,
        resume=run_dir,
    )

    trace = json.loads((run_dir / TRACE_FILENAME).read_text())
    steps = {step["skill"]: step for step in trace["steps"]}
    assert steps["flaky_once"]["status"] == "ok"
    assert calls["n"] == 2


def test_write_failure_after_skill_completes_reports_classified_error_not_traceback(
    tmp_path: Path, clean_registry: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AlwaysOk(Skill[_EmptyParams]):
        name = "always_ok"
        description = "completes normally"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})

    _register(AlwaysOk)

    def _raise_oserror(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk full")

    import gmx_agent.core.run_lifecycle as run_lifecycle_module

    monkeypatch.setattr(run_lifecycle_module, "write_manifest", _raise_oserror)

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(_fake_ctx(tmp_path), ["always_ok"], use_process_pool=False)
    assert exc_info.value.exit_code == 3


def test_corrupt_trace_json_raises_user_input_error_not_json_decode_error(
    tmp_path: Path,
) -> None:
    from gmx_agent.core.run_directory import read_trace

    (tmp_path / TRACE_FILENAME).write_text("{not valid json")

    with pytest.raises(UserInputError, match="trace.json"):
        read_trace(tmp_path)


def test_corrupt_manifest_json_raises_user_input_error_not_json_decode_error(
    tmp_path: Path,
) -> None:
    from gmx_agent.core.run_directory import read_manifest

    (tmp_path / MANIFEST_FILENAME).write_text("{not valid json")

    with pytest.raises(UserInputError, match="manifest.json"):
        read_manifest(tmp_path)


def test_manifest_missing_required_key_raises_user_input_error(tmp_path: Path) -> None:
    from gmx_agent.core.run_directory import read_manifest

    (tmp_path / MANIFEST_FILENAME).write_text(json.dumps({"trace_id": "abc"}))

    with pytest.raises(UserInputError, match="not complete enough"):
        read_manifest(tmp_path)
