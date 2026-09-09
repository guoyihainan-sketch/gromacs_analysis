"""Exit code + JSON stdout seam for interrupted runs (ticket 05)."""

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
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.skills import registry


class _EmptyParams(BaseModel):
    pass


def _fake_ctx(tmp_path: Any, *, trace_id: str = "json-interrupt") -> SimpleNamespace:
    settings = Settings(run_root=tmp_path / "runs")
    return SimpleNamespace(obj=AppState(settings=settings, trace_id=trace_id, verbose=False))


@pytest.fixture
def clean_registry() -> Iterator[None]:
    original = dict(registry._REGISTRY)
    yield
    registry._REGISTRY.clear()
    registry._REGISTRY.update(original)


def test_interrupt_output_json_exits_130_with_interrupted_status(
    tmp_path: Path, clean_registry: object, capsys: pytest.CaptureFixture[str]
) -> None:
    class InterruptNow(Skill[_EmptyParams]):
        name = "interrupt_now"
        description = "raises KeyboardInterrupt immediately"
        produces = ()
        Params = _EmptyParams

        def run(self, ctx: SkillContext, params: _EmptyParams) -> SkillResult:
            raise KeyboardInterrupt

    registry._REGISTRY[InterruptNow.name] = InterruptNow

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(
            _fake_ctx(tmp_path),
            ["interrupt_now"],
            use_process_pool=False,
            output_format="json",
        )
    assert exc_info.value.exit_code == 130

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "interrupted"
    assert payload["user_actionable_message"]
    assert "steps" not in payload
