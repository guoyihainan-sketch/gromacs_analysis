"""Corrupt on-disk inputs must fail with UserInputError, not raw decoder noise."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.config.settings import load_settings
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import load_user_plan, validate_user_plan
from gmx_agent.core.run_directory import TRACE_FILENAME, read_trace

runner = CliRunner()


def test_truncated_trace_json_is_corrupt_metadata(tmp_path: Path) -> None:
    (tmp_path / TRACE_FILENAME).write_text('{"trace_id": "x", "steps": [', encoding="utf-8")
    with pytest.raises(UserInputError, match="trace.json"):
        read_trace(tmp_path)


def test_resume_truncated_trace_json_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))
    first = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = next(p for p in (tmp_path / "runs").iterdir() if p.is_dir())
    (run_dir / TRACE_FILENAME).write_text('{"trace_id": "', encoding="utf-8")
    second = runner.invoke(app, ["run", "rmsd", "--demo", "--resume", str(run_dir)])
    assert second.exit_code == 1
    assert "not complete enough to use with --resume" in second.output


def test_unknown_skill_in_plan_json_is_rejected(tmp_path: Path) -> None:
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(
        '{"trajectory": "t.dcd", "topology": "t.psf", "thought": "x",'
        ' "steps": [{"skill": "not-a-real-skill", "params": {}, "rationale": "y"}]}',
        encoding="utf-8",
    )
    plan = load_user_plan(plan_path)
    with pytest.raises(UserInputError, match="unknown skill 'not-a-real-skill'"):
        validate_user_plan(plan)

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])
    assert result.exit_code == 1
    assert "unknown skill" in result.output


def test_type_wrong_gmxa_toml_names_the_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)
    (tmp_path / "gmxa.toml").write_text('gmx_timeout_s = "not-an-int"\n', encoding="utf-8")
    with pytest.raises(UserInputError) as exc_info:
        load_settings()
    message = str(exc_info.value)
    assert "gmx_timeout_s" in message
    assert "not-an-int" in message
