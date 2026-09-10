"""CLI stdout seam: `gmxa run --output json` emits the shared tool-result envelope."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.cli.run_execute import run_from_targets
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings

runner = CliRunner()
_ANSI_ESCAPE = re.compile(r"\x1b\[")


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_run_demo_output_json_stdout_is_pure_json() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--output", "json"])

    assert result.exit_code == 0, result.output
    assert result.stdout.strip()
    assert not _ANSI_ESCAPE.search(result.stdout)
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["trace_id"]
    assert payload["run_dir"]
    assert payload["backend"] == "mdanalysis"
    assert "rmsd_mean" in payload["metrics"]
    assert "steps" not in payload


def test_run_output_json_metrics_match_trace_json_file() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--output", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    run_dir = Path(payload["run_dir"])
    trace = json.loads((run_dir / "trace.json").read_text())
    assert payload["trace_id"] == trace["trace_id"]
    step = next(item for item in trace["steps"] if item["skill"] == "rmsd")
    assert payload["status"] == step["status"]
    assert payload["metrics"] == step["metrics"]


def test_run_output_json_failure_exits_one_with_valid_json() -> None:
    bad_selection = "totally not valid @@@ syntax((("

    result = runner.invoke(
        app,
        ["run", "rmsd", "--demo", "--selection", bad_selection, "--output", "json"],
    )

    assert result.exit_code == 1, result.output
    assert result.stdout.strip()
    assert not _ANSI_ESCAPE.search(result.stdout)
    payload = json.loads(result.stdout)
    assert payload["status"] == "failed"
    assert payload["trace_id"]
    assert payload["run_dir"]
    assert payload["error_type"]
    assert payload["user_actionable_message"]
    assert "steps" not in payload


def test_run_output_json_pre_start_failure_has_minimal_payload(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(run_root=tmp_path / "runs")
    ctx = SimpleNamespace(obj=AppState(settings=settings, trace_id="pre-start", verbose=False))

    with pytest.raises(typer.Exit) as exc_info:
        run_from_targets(ctx, ["no_such_skill"], output_format="json")
    assert exc_info.value.exit_code == 2

    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert payload["trace_id"] == "pre-start"
    assert payload["run_dir"] is None
    assert payload["error_type"] == "UserInputError"
    assert payload["user_actionable_message"]
    assert "steps" not in payload


def test_run_text_output_unchanged_without_output_flag() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.stdout)


def test_run_output_jsonl_is_rejected() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--output", "jsonl"])

    assert result.exit_code != 0, result.output
    combined = (result.stdout + result.stderr).lower()
    assert "jsonl" in combined
    assert "text" in combined
    assert "json" in combined
